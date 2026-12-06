"""Günlük parquet dosyalarını tek bir 1 dakikalık tabloya birleştirir ve kalite kontrolü yapar.

Kontroller:
  * zaman damgası birimi (ms/µs) -> download.to_ms ile normalize edilir, burada doğrulanır
  * tekrar eden kayıtlar (aynı dakika birden fazla) -> ilk kayıt tutulur, sayılır
  * eksik dakikalar -> fiyat ileri taşınır, hacim 0; sayılır ve 'filled' bayrağı konur
  * anormal sıçramalar (|1dk getiri| > 8 sigma ve > %5) -> listelenir
  * olası split (fiyat bir dakikada ~1/2, 1/3, 2x, 3x ... değişip orada kalırsa) -> uyarı
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Cfg

MIN_MS = 60_000


def _load(dirpath: Path, extra: Path | None = None) -> pd.DataFrame:
    files = sorted(dirpath.glob("*.parquet")) if dirpath.exists() else []
    parts = [pd.read_parquet(f) for f in files]
    if extra is not None and extra.exists():
        parts.append(pd.read_parquet(extra))
    parts = [p for p in parts if len(p)]
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True)


def quality_report(raw: pd.DataFrame, key: str = "ot") -> dict:
    t = raw[key].to_numpy(dtype=np.int64)
    rep = {"rows": int(len(t))}
    rep["unit_ok"] = bool(len(t) == 0 or (t.max() < 10**13 and t.min() > 10**12))
    rep["misaligned"] = int(np.sum(t % MIN_MS != 0))
    rep["duplicates"] = int(len(t) - len(np.unique(t)))
    if len(t):
        span = (t.max() - t.min()) // MIN_MS + 1
        rep["missing_minutes"] = int(span - len(np.unique(t)))
        rep["first"] = pd.Timestamp(int(t.min()), unit="ms", tz="UTC").isoformat()
        rep["last"] = pd.Timestamp(int(t.max()), unit="ms", tz="UTC").isoformat()
    return rep


def detect_jumps(df: pd.DataFrame) -> tuple[list, list]:
    """Anormal sıçrama ve split adaylarını bulur (veriyi değiştirmez)."""
    c = df["c"].to_numpy()
    o = df["o"].to_numpy()
    r = np.diff(np.log(c), prepend=np.log(c[0]))
    sd = pd.Series(r).rolling(240, min_periods=60).std().shift(1).to_numpy()
    jumps, splits = [], []
    idx = np.where((np.abs(r) > 0.05) & (np.abs(r) > 8 * np.nan_to_num(sd, nan=1.0)))[0]
    for i in idx:
        jumps.append({"t": pd.Timestamp(int(df["ot"].iat[i]), unit="ms", tz="UTC").isoformat(),
                      "ret_pct": round(float(r[i]) * 100, 2)})
    # split: açılış bir önceki kapanışa göre tam sayılı oranda değiştiyse ve 30 dk sonra da orada ise
    prev_c = np.roll(c, 1)
    ratio = o[1:] / prev_c[1:]
    for k in (2, 3, 4, 5, 10, 1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 10):
        cand = np.where(np.abs(ratio / k - 1) < 0.03)[0] + 1
        for i in cand:
            j = min(i + 30, len(c) - 1)
            if abs(c[j] / prev_c[i] / k - 1) < 0.08:
                splits.append({"t": pd.Timestamp(int(df["ot"].iat[i]), unit="ms", tz="UTC").isoformat(),
                               "ratio": round(float(ratio[i - 1]), 4)})
    return jumps, splits


def build_minute_frame(cfg: Cfg, write: bool = True) -> tuple[pd.DataFrame, dict]:
    d = cfg.data_dir
    days = d / "days"
    report: dict = {}
    spot = _load(days / "spot_1m", d / "today" / "spot_1m.parquet")
    if spot.empty:
        raise SystemExit("Spot veri yok. Önce: python -m quant.download")
    report["spot_1m_raw"] = quality_report(spot)
    spot = spot.drop_duplicates("ot", keep="first").sort_values("ot")
    spot = spot[spot["ot"] % MIN_MS == 0]
    grid = np.arange(spot["ot"].min(), spot["ot"].max() + MIN_MS, MIN_MS, dtype=np.int64)
    df = spot.set_index("ot").reindex(grid)
    df.index.name = "ot"
    filled = df["c"].isna()
    df["c"] = df["c"].ffill()
    for col in ("o", "h", "l"):
        df[col] = df[col].fillna(df["c"])
    for col in ("v", "qv", "n", "tbv", "tbqv"):
        df[col] = df[col].fillna(0.0)
    df["filled"] = filled.astype(np.int8)
    report["spot_1m_filled_minutes"] = int(filled.sum())

    s1 = _load(days / "spot_1s")
    if not s1.empty:
        report["spot_1s_agg"] = quality_report(s1)
        s1 = s1.drop_duplicates("ot").set_index("ot")
        df = df.join(s1, how="left")
    ag = _load(days / "spot_aggt")
    if not ag.empty:
        report["spot_aggt_agg"] = quality_report(ag)
        ag = ag.drop_duplicates("ot").set_index("ot")
        df = df.join(ag, how="left")
        for col in ("bigbuy", "bigsell", "ntr_agg"):
            df[col] = df[col].fillna(0.0)
    ref = _load(days / "ref_1m", d / "today" / "ref_1m.parquet")
    if not ref.empty:
        report["ref_1m"] = quality_report(ref)
        ref = ref.drop_duplicates("ot").set_index("ot").rename(columns={"c": "ref_c", "qv": "ref_qv"})
        df = df.join(ref, how="left")
        df["ref_c"] = df["ref_c"].ffill()
    fut = _load(days / "fut_1m")
    if not fut.empty:
        report["fut_1m"] = quality_report(fut)
        fut = fut.drop_duplicates("ot").set_index("ot").rename(
            columns={"c": "fut_c", "qv": "fut_qv", "tbqv": "fut_tbqv", "n": "fut_n"})
        df = df.join(fut, how="left")
        report["fut_last_minute"] = pd.Timestamp(int(fut.index.max()), unit="ms", tz="UTC").isoformat()
    met = _load(days / "fut_metrics")
    if not met.empty:
        met = met.drop_duplicates("t").sort_values("t")
        report["fut_metrics_rows"] = int(len(met))
        # metrik zaman damgası = ölçüm anı. Dakika barı [ot, ot+60s) kapanışında bilinebilmesi için
        # t <= ot + 60s olan en son değer kullanılır (as-of, geleceğe bakmaz).
        tmp = pd.DataFrame({"key": df.index.to_numpy() + MIN_MS})
        m2 = pd.merge_asof(tmp, met.rename(columns={"t": "key"}), on="key", direction="backward")
        for col in ("oi", "taker_ls", "ls_all"):
            df["m_" + col] = m2[col].to_numpy()
    df = df.reset_index()
    jumps, splits = detect_jumps(df)
    report["jumps"] = jumps[:50]
    report["n_jumps"] = len(jumps)
    report["split_candidates"] = splits[:20]
    report["first"] = pd.Timestamp(int(df["ot"].iat[0]), unit="ms", tz="UTC").isoformat()
    report["last"] = pd.Timestamp(int(df["ot"].iat[-1]), unit="ms", tz="UTC").isoformat()
    report["rows"] = int(len(df))
    if write:
        df.to_parquet(d / "minute.parquet", index=False)
        (d / "quality_report.json").write_text(json.dumps(report, indent=1))
    return df, report


def load_minute(cfg: Cfg) -> pd.DataFrame:
    return pd.read_parquet(cfg.data_dir / "minute.parquet")


if __name__ == "__main__":
    df, rep = build_minute_frame(Cfg())
    print(json.dumps({k: v for k, v in rep.items() if k not in ("jumps",)}, indent=1))
    print("jumps:", rep["jumps"][:10])
