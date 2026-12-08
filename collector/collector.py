"""Canlı emir defteri + işlem toplayıcı (Binance geçmiş spot emir defteri sunmadığı için).

Kaydedilenler (UTC günlerine göre klasörlenir, gzip):
  data/<SYMBOL>/<YYYY-MM-DD>/depth_<HH>.jsonl.gz   ham derinlik farkları (alınma zamanı ile) -> birebir yeniden oynatılabilir
  data/<SYMBOL>/<YYYY-MM-DD>/snapshot_<ms>.json.gz  her eşitlemede REST anlık görüntü
  data/<SYMBOL>/<YYYY-MM-DD>/trades_<HH>.jsonl.gz  aggTrade akışı
  data/<SYMBOL>/<YYYY-MM-DD>/book1s.csv.gz         saniyelik özet (spread, derinlik, dengesizlik, eklenen/çekilen likidite)

Bağlantı koparsa üstel bekleme ile yeniden bağlanır; sıra numarası boşluğu görürse defteri yeniden eşitler.
Sadece herkese açık piyasa verisi okur; API anahtarı kullanmaz.

Kullanım:  python collector.py [--symbol SOXLBUSDT] [--out data]
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import signal
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

import requests
import websocket  # websocket-client

REST = "https://data-api.binance.vision/api/v3"
WS_HOSTS = ["wss://data-stream.binance.vision/stream?streams=", "wss://stream.binance.com:9443/stream?streams="]
BANDS = (0.001, 0.005, 0.01, 0.02)
BOOK1S_COLS = (["ts", "bid", "ask", "bidq", "askq", "spread_bps", "mid"]
               + [f"bid_{b}" for b in BANDS] + [f"ask_{b}" for b in BANDS]
               + ["imb_0.005", "imb_0.01", "add_bid", "add_ask", "rem_bid", "rem_ask", "buy_q", "sell_q", "n_bid", "n_ask"])


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


class Writers:
    """Saatlik/günlük gzip dosyalarını açık tutar, döndürür."""

    def __init__(self, base: Path):
        self.base = base
        self.files: dict[str, tuple[str, gzip.GzipFile]] = {}
        self.lock = threading.Lock()

    def _path(self, kind: str, ts_ms: int) -> Path:
        t = time.gmtime(ts_ms / 1000)
        day = time.strftime("%Y-%m-%d", t)
        d = self.base / day
        d.mkdir(parents=True, exist_ok=True)
        if kind == "book1s":
            return d / "book1s.csv.gz"
        return d / f"{kind}_{t.tm_hour:02d}.jsonl.gz"

    def write(self, kind: str, ts_ms: int, line: str):
        p = str(self._path(kind, ts_ms))
        with self.lock:
            cur = self.files.get(kind)
            if cur is None or cur[0] != p:
                if cur:
                    cur[1].close()
                new = not os.path.exists(p)
                f = gzip.open(p, "at", encoding="utf-8")
                if kind == "book1s" and new:
                    f.write(",".join(BOOK1S_COLS) + "\n")
                self.files[kind] = (p, f)
            self.files[kind][1].write(line + "\n")

    def flush(self):
        with self.lock:
            for _, f in self.files.values():
                f.flush()

    def close(self):
        with self.lock:
            for _, f in self.files.values():
                f.close()
            self.files.clear()


class Collector:
    def __init__(self, symbol: str, out: Path):
        self.symbol = symbol.upper()
        self.base = out / self.symbol
        self.w = Writers(self.base)
        self.bids: dict[str, float] = {}
        self.asks: dict[str, float] = {}
        self.last_id = 0
        self.synced = False
        self.buffer: list[dict] = []
        self.flow = defaultdict(float)     # bu saniyedeki eklenen/çekilen/işlem
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.host_i = 0
        self.stats = defaultdict(int)
        self.last_msg = time.time()
        self.ws = None

    # ------------------------------------------------------------------ defter
    def sync(self):
        for attempt in range(10):
            try:
                r = requests.get(f"{REST}/depth", params={"symbol": self.symbol, "limit": 5000}, timeout=20)
                r.raise_for_status()
                snap = r.json()
                with self.lock:
                    self.bids = {p: float(q) for p, q in snap["bids"]}
                    self.asks = {p: float(q) for p, q in snap["asks"]}
                    self.last_id = snap["lastUpdateId"]
                    buf, self.buffer = self.buffer, []
                    self.synced = True
                    for d in buf:
                        if d["u"] > self.last_id:
                            self._apply(d, from_buffer=True)
                ts = int(time.time() * 1000)
                p = self.w._path("snapshot", ts).with_name(f"snapshot_{ts}.json.gz")
                with gzip.open(p, "wt", encoding="utf-8") as f:
                    json.dump({"ts": ts, **snap}, f)
                self.stats["sync"] += 1
                log(f"defter eşitlendi (lastUpdateId={snap['lastUpdateId']}, {len(snap['bids'])}+{len(snap['asks'])} seviye)")
                return
            except Exception as e:
                log("eşitleme hatası:", e)
                time.sleep(min(30, 2 ** attempt))

    def _apply(self, d: dict, from_buffer=False):
        if d["u"] <= self.last_id:
            return
        if not from_buffer and d["U"] > self.last_id + 1:
            log(f"sıra boşluğu (beklenen {self.last_id + 1}, gelen {d['U']}) -> yeniden eşitleme")
            self.synced = False
            self.buffer = [d]
            self.stats["gaps"] += 1
            threading.Thread(target=self.sync, daemon=True).start()
            return
        for side, book in (("bid", self.bids), ("ask", self.asks)):
            for p, qs in d["b" if side == "bid" else "a"]:
                q = float(qs)
                dq = (q - book.get(p, 0.0)) * float(p)
                if dq > 0:
                    self.flow["add_" + side] += dq
                else:
                    self.flow["rem_" + side] += -dq
                if q == 0:
                    book.pop(p, None)
                else:
                    book[p] = q
        self.last_id = d["u"]

    # ------------------------------------------------------------------ websocket
    def on_message(self, _ws, raw):
        self.last_msg = time.time()
        recv = int(time.time() * 1000)
        msg = json.loads(raw)
        d = msg.get("data", msg)
        e = d.get("e")
        if e == "depthUpdate":
            self.w.write("depth", recv, json.dumps({"r": recv, **d}, separators=(",", ":")))
            with self.lock:
                if not self.synced:
                    self.buffer.append(d)
                else:
                    self._apply(d)
            self.stats["depth"] += 1
        elif e == "aggTrade":
            self.w.write("trades", recv, json.dumps({"r": recv, **d}, separators=(",", ":")))
            with self.lock:
                self.flow["sell_q" if d["m"] else "buy_q"] += float(d["p"]) * float(d["q"])
            self.stats["trades"] += 1

    def on_open(self, _ws):
        log("WebSocket bağlandı:", WS_HOSTS[self.host_i % len(WS_HOSTS)].split("/stream")[0])
        self.synced = False
        self.buffer = []
        threading.Thread(target=self.sync, daemon=True).start()

    def run_ws(self):
        backoff = 1
        sym = self.symbol.lower()
        while not self.stop.is_set():
            url = WS_HOSTS[self.host_i % len(WS_HOSTS)] + f"{sym}@depth@100ms/{sym}@aggTrade"
            t0 = time.time()
            self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open,
                                             on_error=lambda _w, e: log("WS hata:", e),
                                             on_close=lambda _w, c, m: log("WS kapandı", c, m or ""))
            self.ws.run_forever(ping_interval=20, ping_timeout=10)
            if self.stop.is_set():
                break
            if time.time() - t0 < 30:          # hemen koptuysa diğer sunucuyu dene, beklemeyi büyüt
                self.host_i += 1
                backoff = min(60, backoff * 2)
            else:
                backoff = 1
            log(f"{backoff} sn sonra yeniden bağlanılıyor…")
            self.stop.wait(backoff)

    # ------------------------------------------------------------------ saniyelik özet
    def snapshot_row(self, ts_ms: int) -> str | None:
        with self.lock:
            if not self.synced or not self.bids or not self.asks:
                self.flow.clear()
                return None
            bids = sorted(((float(p), q) for p, q in self.bids.items()), reverse=True)
            asks = sorted((float(p), q) for p, q in self.asks.items())
            fl = dict(self.flow)
            self.flow.clear()
        bb, bq = bids[0]
        ba, aq = asks[0]
        mid = (bb + ba) / 2
        row = [ts_ms, bb, ba, bq, aq, round((ba - bb) / mid * 1e4, 3), mid]
        def depth(arr, band):
            return round(sum(p * q for p, q in arr if abs(p / mid - 1) <= band), 2)
        bd = [depth(bids, b) for b in BANDS]
        ad = [depth(asks, b) for b in BANDS]
        imb = [round((bd[i] - ad[i]) / max(1.0, bd[i] + ad[i]), 4) for i in (1, 2)]
        row += bd + ad + imb
        row += [round(fl.get(k, 0.0), 2) for k in ("add_bid", "add_ask", "rem_bid", "rem_ask", "buy_q", "sell_q")]
        row += [len(bids), len(asks)]
        return ",".join(str(x) for x in row)

    def run_sampler(self):
        nxt = (int(time.time()) + 1)
        last_status = time.time()
        while not self.stop.is_set():
            self.stop.wait(max(0.0, nxt - time.time()))
            ts = nxt * 1000
            nxt += 1
            line = self.snapshot_row(ts)
            if line:
                self.w.write("book1s", ts, line)
                self.stats["book1s"] += 1
            if time.time() - self.last_msg > 60 and self.ws is not None:
                log("60 sn veri yok -> bağlantı yenileniyor")
                self.last_msg = time.time()
                try:
                    self.ws.close()
                except Exception:
                    pass
            if time.time() - last_status > 60:
                self.w.flush()
                last_status = time.time()
                log(f"durum: derinlik={self.stats['depth']} işlem={self.stats['trades']} saniye={self.stats['book1s']} "
                    f"eşitleme={self.stats['sync']} boşluk={self.stats['gaps']} eşitli={self.synced}")

    def run(self, seconds: float | None = None):
        log(f"{self.symbol} toplayıcı başladı -> {self.base.resolve()}")
        th = [threading.Thread(target=self.run_ws, daemon=True), threading.Thread(target=self.run_sampler, daemon=True)]
        for t in th:
            t.start()
        try:
            t_end = time.time() + seconds if seconds else None
            while not self.stop.is_set():
                time.sleep(0.5)
                if t_end and time.time() > t_end:
                    break
        except KeyboardInterrupt:
            pass
        self.stop.set()
        if self.ws:
            try:
                self.ws.close()
            except Exception:
                pass
        self.w.close()
        log("durduruldu")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="SOXLBUSDT")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "data"))
    ap.add_argument("--seconds", type=float, default=None, help="test için: belirtilen süre sonra dur")
    a = ap.parse_args()
    c = Collector(a.symbol, Path(a.out))
    signal.signal(signal.SIGTERM, lambda *_: c.stop.set())
    c.run(a.seconds)


if __name__ == "__main__":
    sys.exit(main())
