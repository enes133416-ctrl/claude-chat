"""Veri indirme.

Geçmiş: data.binance.vision günlük ZIP arşivleri.
Arşivde henüz olmayan son günler: data-api.binance.vision REST (sadece spot).
Vadeli (SOXLUSDT) için yalnızca arşiv kullanılır: fapi.binance.com bazı bölgelerden
(ör. GitHub Actions sunucuları) HTTP 451 ile engellidir.

Her gün ayrı bir parquet dosyasına işlenir: data/<SYMBOL>/days/<dataset>/<YYYY-MM-DD>.parquet
Ham ZIP'ler diske yazılmaz; ham veri git'e asla girmez (data/ .gitignore'da).

Kullanım:  python -m quant.download [--symbol SOXLBUSDT] [--days 0] [--no-aggtrades]
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .config import ARCHIVE_BASE, BIG_TRADE_USD, REST_BASE, Cfg

SESSION = requests.Session()
SESSION.headers["User-Agent"] = "quant-research-client/1.0"
DAY_MS = 86_400_000
MIN_MS = 60_000


# ----------------------------------------------------------------------------- yardımcılar
def to_ms(ts: np.ndarray) -> np.ndarray:
    """Zaman damgası birimini algıla ve milisaniyeye çevir.
    2025'ten beri spot arşivleri mikrosaniye (16 hane), vadeli arşivler milisaniye (13 hane)."""
    ts = np.asarray(ts, dtype=np.int64)
    if ts.size == 0:
        return ts
    mx = int(np.max(ts))
    if mx > 10**17:      # nanosaniye
        return ts // 1_000_000
    if mx > 10**14:      # mikrosaniye
        return ts // 1000
    return ts


def http_get(url: str, params=None, tries: int = 5, binary=False):
    last = None
    for i in range(tries):
        try:
            r = SESSION.get(url, params=params, timeout=60)
            if r.status_code == 404:
                return None
            if r.status_code in (418, 429):
                time.sleep(int(r.headers.get("Retry-After", "10")))
                continue
            r.raise_for_status()
            return r.content if binary else r.json()
        except Exception as e:  # ağ hatası -> tekrar dene
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"İndirilemedi: {url} ({last})")


def read_zip_csv(content: bytes, ncols: int) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        name = z.namelist()[0]
        raw = z.read(name)
    first = raw[:200].split(b"\n", 1)[0]
    header = 0 if any(c.isalpha() for c in first.decode(errors="ignore").split(",")[0]) else None
    df = pd.read_csv(io.BytesIO(raw), header=header)
    df = df.iloc[:, :ncols]
    df.columns = list(range(df.shape[1]))
    return df


def day_range(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def day_ms(d: dt.date) -> int:
    return int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp() * 1000)


# ----------------------------------------------------------------------------- dönüştürücüler
KL_COLS = ["ot", "o", "h", "l", "c", "v", "ct", "qv", "n", "tbv", "tbqv"]


def klines_frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df.iloc[:, :11].copy()
    df.columns = KL_COLS
    df["ot"] = to_ms(df["ot"].astype("int64").to_numpy())
    for c in ["o", "h", "l", "c", "v", "qv", "tbv", "tbqv"]:
        df[c] = df[c].astype("float64")
    df["n"] = df["n"].astype("int64")
    return df.drop(columns=["ct"])


def agg_1s_to_minute(k1s: pd.DataFrame) -> pd.DataFrame:
    """1 saniyelik mumlardan dakika bazlı mikro-yapı özetleri.
    Bu fonksiyonun birebir aynısı userscript'te `agg1sToMinute` olarak vardır."""
    if k1s.empty:
        return pd.DataFrame(columns=["ot", "rv1s", "r10s", "maxabs1s", "nact"])
    k = k1s[["ot", "o", "c", "n"]].copy()
    k["m"] = (k["ot"] // MIN_MS) * MIN_MS
    k["s"] = ((k["ot"] - k["m"]) // 1000).astype(int)
    out = []
    for m, g in k.groupby("m", sort=True):
        out.append((m, *minute_micro(g["s"].to_numpy(), g["o"].to_numpy(), g["c"].to_numpy(), g["n"].to_numpy())))
    return pd.DataFrame(out, columns=["ot", "rv1s", "r10s", "maxabs1s", "nact"])


def minute_micro(sec, o, c, n):
    """sec: saniye indeksleri (0..59), o/c: açılış/kapanış, n: işlem sayısı."""
    closes = np.full(60, np.nan)
    trades = np.zeros(60)
    order = np.argsort(sec)
    sec, o, c, n = sec[order], o[order], c[order], n[order]
    closes[sec] = c
    trades[sec] = n
    first_open = o[0]
    # eksik saniyeleri bir önceki kapanışla doldur
    prev = first_open
    for i in range(60):
        if np.isnan(closes[i]):
            closes[i] = prev
        prev = closes[i]
    lr = np.empty(60)
    lr[0] = np.log(closes[0] / first_open)
    lr[1:] = np.log(closes[1:] / closes[:-1])
    rv = float(np.sum(lr * lr))
    r10 = float(np.log(closes[59] / closes[49]))
    mx = float(np.max(np.abs(lr)))
    nact = float(np.sum(trades > 0))
    return rv, r10, mx, nact


def aggtrades_to_minute(df: pd.DataFrame, big_usd: float = BIG_TRADE_USD) -> pd.DataFrame:
    """aggTrades -> dakika bazlı büyük alış/satış hacmi (USDT).
    isBuyerMaker=True  => agresif taraf SATICI."""
    if df.empty:
        return pd.DataFrame(columns=["ot", "bigbuy", "bigsell", "ntr_agg"])
    price = df[1].astype("float64").to_numpy()
    qty = df[2].astype("float64").to_numpy()
    ts = to_ms(df[5].astype("int64").to_numpy())
    ibm = df[6].astype(str).str.lower().eq("true").to_numpy()
    notional = price * qty
    m = (ts // MIN_MS) * MIN_MS
    big = notional >= big_usd
    frame = pd.DataFrame({"ot": m,
                          "bigbuy": np.where(big & ~ibm, notional, 0.0),
                          "bigsell": np.where(big & ibm, notional, 0.0),
                          "ntr_agg": 1})
    return frame.groupby("ot", as_index=False).sum()


# ----------------------------------------------------------------------------- arşiv
def archive_url(kind: str, symbol: str, d: dt.date, interval: str | None = None) -> str:
    ds = d.isoformat()
    if kind == "spot_klines":
        return f"{ARCHIVE_BASE}/spot/daily/klines/{symbol}/{interval}/{symbol}-{interval}-{ds}.zip"
    if kind == "spot_aggtrades":
        return f"{ARCHIVE_BASE}/spot/daily/aggTrades/{symbol}/{symbol}-aggTrades-{ds}.zip"
    if kind == "fut_klines":
        return f"{ARCHIVE_BASE}/futures/um/daily/klines/{symbol}/{interval}/{symbol}-{interval}-{ds}.zip"
    if kind == "fut_metrics":
        return f"{ARCHIVE_BASE}/futures/um/daily/metrics/{symbol}/{symbol}-metrics-{ds}.zip"
    raise ValueError(kind)


# ----------------------------------------------------------------------------- REST (spot)
def rest_klines(symbol: str, interval: str, start_ms: int, end_ms: int) -> pd.DataFrame:
    rows, cur = [], start_ms
    step = 1000 if interval == "1s" else 60_000
    while cur < end_ms:
        data = http_get(f"{REST_BASE}/klines", {"symbol": symbol, "interval": interval,
                                                "startTime": cur, "endTime": end_ms - 1, "limit": 1000})
        if not data:
            break
        rows.extend(data)
        nxt = int(data[-1][0]) + step
        if nxt <= cur:
            break
        cur = nxt
    if not rows:
        return pd.DataFrame(columns=KL_COLS[:6] + KL_COLS[7:])
    return klines_frame(pd.DataFrame(rows))


def rest_aggtrades(symbol: str, start_ms: int, end_ms: int) -> pd.DataFrame:
    """Saatlik pencerelerle aggTrades; pencere içinde fromId ile sayfalama."""
    rows, last_id, w = [], None, start_ms
    while w < end_ms:
        we = min(end_ms, w + 3_600_000)
        data = http_get(f"{REST_BASE}/aggTrades", {"symbol": symbol, "startTime": w, "endTime": we - 1, "limit": 1000})
        while data:
            new = [x for x in data if int(x["T"]) < we and (last_id is None or int(x["a"]) > last_id)]
            rows.extend(new)
            if new:
                last_id = int(new[-1]["a"])
            if len(data) < 1000 or int(data[-1]["T"]) >= we:
                break
            data = http_get(f"{REST_BASE}/aggTrades", {"symbol": symbol, "fromId": int(data[-1]["a"]) + 1, "limit": 1000})
        w = we
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame({0: [r["a"] for r in rows], 1: [r["p"] for r in rows], 2: [r["q"] for r in rows],
                         3: [r["f"] for r in rows], 4: [r["l"] for r in rows], 5: [r["T"] for r in rows],
                         6: [r["m"] for r in rows], 7: [r.get("M", True) for r in rows]})


# ----------------------------------------------------------------------------- günlük işlem
DATASETS = ["spot_1m", "spot_1s", "spot_aggt", "ref_1m", "fut_1m", "fut_metrics"]


def process_day(cfg: Cfg, ds: str, d: dt.date, allow_rest: bool) -> tuple[str, str]:
    out = cfg.data_dir / "days" / ds / f"{d.isoformat()}.parquet"
    if out.exists():
        return ds, "cached"
    out.parent.mkdir(parents=True, exist_ok=True)
    start, end = day_ms(d), day_ms(d) + DAY_MS
    df = None
    if ds == "spot_1m":
        c = http_get(archive_url("spot_klines", cfg.symbol, d, "1m"), binary=True)
        df = klines_frame(read_zip_csv(c, 12)) if c else (rest_klines(cfg.symbol, "1m", start, end) if allow_rest else None)
    elif ds == "ref_1m":
        c = http_get(archive_url("spot_klines", cfg.ref_symbol, d, "1m"), binary=True)
        df = klines_frame(read_zip_csv(c, 12)) if c else (rest_klines(cfg.ref_symbol, "1m", start, end) if allow_rest else None)
        if df is not None:
            df = df[["ot", "c", "qv"]]
    elif ds == "spot_1s":
        c = http_get(archive_url("spot_klines", cfg.symbol, d, "1s"), binary=True)
        k = klines_frame(read_zip_csv(c, 12)) if c else (rest_klines(cfg.symbol, "1s", start, end) if allow_rest else None)
        df = agg_1s_to_minute(k) if k is not None else None
    elif ds == "spot_aggt":
        c = http_get(archive_url("spot_aggtrades", cfg.symbol, d), binary=True)
        raw = read_zip_csv(c, 8) if c else (rest_aggtrades(cfg.symbol, start, end) if allow_rest else None)
        df = aggtrades_to_minute(raw) if raw is not None else None
    elif ds == "fut_1m":
        if not cfg.fut_symbol:
            return ds, "skip"
        c = http_get(archive_url("fut_klines", cfg.fut_symbol, d, "1m"), binary=True)
        if c:
            df = klines_frame(read_zip_csv(c, 12))[["ot", "c", "qv", "tbqv", "n"]]
    elif ds == "fut_metrics":
        if not cfg.fut_symbol:
            return ds, "skip"
        c = http_get(archive_url("fut_metrics", cfg.fut_symbol, d), binary=True)
        if c:
            m = read_zip_csv(c, 8)
            df = pd.DataFrame({
                "t": (pd.to_datetime(m[0], utc=True).astype("int64") // 1_000_000).astype("int64"),
                "oi": m[2].astype(float), "oiv": m[3].astype(float),
                "ls_top": m[5].astype(float), "ls_all": m[6].astype(float), "taker_ls": m[7].astype(float)})
    if df is None:
        return ds, "missing"
    df = df.sort_values(df.columns[0]).reset_index(drop=True)
    df.to_parquet(out, index=False)
    return ds, f"ok({len(df)})"


def listing_date(cfg: Cfg) -> dt.date:
    data = http_get(f"{REST_BASE}/klines", {"symbol": cfg.symbol, "interval": "1d", "startTime": 0, "limit": 1})
    if not data:
        raise SystemExit(f"{cfg.symbol} bulunamadı")
    return dt.datetime.fromtimestamp(data[0][0] / 1000, dt.timezone.utc).date()


def download(cfg: Cfg, datasets=DATASETS, last_days: int = 0, workers: int = 8, verbose=True) -> dict:
    today = dt.datetime.now(dt.timezone.utc).date()
    start = listing_date(cfg)
    if last_days:
        start = max(start, today - dt.timedelta(days=last_days))
    yesterday = today - dt.timedelta(days=1)
    jobs = []
    for d in day_range(start, yesterday):
        recent = (today - d).days <= 3
        for ds in datasets:
            jobs.append((ds, d, recent))
    status: dict = {}
    with ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(process_day, cfg, ds, d, recent): (ds, d) for ds, d, recent in jobs}
        for i, f in enumerate(as_completed(futs)):
            ds, d = futs[f]
            try:
                _, st = f.result()
            except Exception as e:
                st = f"error: {e}"
            status.setdefault(ds, {})[d.isoformat()] = st
            if verbose and (st.startswith("ok") or st.startswith("error")) and i % 25 == 0:
                print(f"  {ds} {d} {st}", flush=True)
    # bugünün tamamlanmış dakikaları (REST) -> canlı dosya, her seferinde yenilenir
    now_ms = int(time.time() * 1000)
    cut = (now_ms // MIN_MS) * MIN_MS
    t0 = day_ms(today)
    live_dir = cfg.data_dir / "today"
    live_dir.mkdir(parents=True, exist_ok=True)
    if "spot_1m" in datasets and cut > t0:
        rest_klines(cfg.symbol, "1m", t0, cut).to_parquet(live_dir / "spot_1m.parquet", index=False)
    if "ref_1m" in datasets and cut > t0:
        rest_klines(cfg.ref_symbol, "1m", t0, cut)[["ot", "c", "qv"]].to_parquet(live_dir / "ref_1m.parquet", index=False)
    summary = {ds: {k: sum(1 for v in st.values() if v.startswith(k)) for k in ("ok", "cached", "missing", "error", "skip")}
               for ds, st in status.items()}
    missing = {ds: sorted(d for d, v in st.items() if v in ("missing",) or v.startswith("error")) for ds, st in status.items()}
    (cfg.data_dir / "download_status.json").write_text(json.dumps({"summary": summary, "missing": missing,
                                                                     "listing": start.isoformat()}, indent=1))
    return {"summary": summary, "missing": missing}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="SOXLBUSDT")
    ap.add_argument("--fut-symbol", default="SOXLUSDT")
    ap.add_argument("--days", type=int, default=0, help="0 = listelendiği günden itibaren")
    ap.add_argument("--no-aggtrades", action="store_true")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args(argv)
    cfg = Cfg(symbol=a.symbol, fut_symbol=(a.fut_symbol or None))
    ds = [d for d in DATASETS if not (a.no_aggtrades and d == "spot_aggt")]
    res = download(cfg, ds, a.days, a.workers)
    print(json.dumps(res["summary"], indent=1))
    for k, v in res["missing"].items():
        if v:
            print(f"EKSİK {k}: {len(v)} gün, ör. {v[:5]}")


if __name__ == "__main__":
    sys.exit(main())
