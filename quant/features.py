"""Özellikler (tamamen geçmişe dayalı, sabit pencereli).

Kural: i. satırın özellikleri yalnızca 0..i satırlarını kullanır (i. dakika barı kapanmıştır).
Hiçbir özellik özyinelemeli (EMA gibi sonsuz hafızalı) değildir; en uzun pencere 1440+1 bar.
Bu sayede tarayıcıda son LOOKBACK mumla hesaplanan değer, tüm geçmişle hesaplananla aynıdır.
JavaScript karşılığı: userscript/core.js -> computeFeatures(). İkisi testle karşılaştırılır.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .sessions import session_arrays

LOOKBACK = 1441 + 5          # bir özellik satırı için gereken en az geçmiş bar
EPS = 1e-12

SPOT_FEATURES = [
    "r1", "r2", "r5", "r15", "r60", "r240", "r1440",
    "z1", "z5", "z15", "z60",
    "sd30", "sd240", "sd1440", "volratio", "rng30",
    "pos30", "pos240", "pos1440", "dh240", "dl240", "dh1440", "dl1440",
    "ma7", "ma25", "ma99", "ma1440",
    "vw60", "vw240", "vw1440", "clv",
    "lqv", "va1", "va5", "va30", "na5",
    "ofi1", "ofi5", "ofi15", "ofi60",
    "bti5", "bti15", "bti60", "big15",
    "rvr", "rv5", "r10s", "mx1s", "nact", "nact5",
    "bt1", "bt5", "bt15", "bt60",
    "sess", "et_min", "dow",
]
FUT_FEATURES = ["basis", "dbasis5", "basisdev30", "fr1", "fr5", "fr15", "fofi1", "fofi5", "fva5"]
ALL_FEATURES = SPOT_FEATURES + FUT_FEATURES


def _sdiv(num, den, fallback):
    """num/den; den<=0 ise fallback; den NaN ise NaN (ısınma dönemini korur)."""
    num, den = np.asarray(num, float), np.asarray(den, float)
    ok = den > 0
    out = np.where(ok, num / np.where(ok, den, 1.0), fallback)
    return np.where(np.isnan(den), np.nan, out)


def _roll(x: pd.Series, n: int):
    return x.rolling(n, min_periods=n)


def _lag_ratio_log(a: np.ndarray, k: int) -> np.ndarray:
    out = np.full(a.shape, np.nan)
    out[k:] = np.log(a[k:] / a[:-k])
    return out


def compute_features(df: pd.DataFrame) -> pd.DataFrame:
    """df: dataset.build_minute_frame çıktısı (ot artan, dakikalar eksiksiz)."""
    c = df["c"].to_numpy(float)
    o = df["o"].to_numpy(float)
    h = df["h"].to_numpy(float)
    lo = df["l"].to_numpy(float)
    C, H, L = pd.Series(c), pd.Series(h), pd.Series(lo)
    qv = pd.Series(df["qv"].to_numpy(float))
    v = pd.Series(df["v"].to_numpy(float))
    n = pd.Series(df["n"].to_numpy(float))
    tbq = pd.Series(df["tbqv"].to_numpy(float))
    f: dict[str, np.ndarray] = {}

    lr = pd.Series(_lag_ratio_log(c, 1))
    for k in (1, 2, 5, 15, 60, 240, 1440):
        f[f"r{k}"] = _lag_ratio_log(c, k)
    sd30 = _roll(lr, 30).std(ddof=0).to_numpy()
    sd240 = _roll(lr, 240).std(ddof=0).to_numpy()
    sd1440 = _roll(lr, 1440).std(ddof=0).to_numpy()
    s = np.maximum(sd240, 1e-5)                       # ölçek (sıfıra bölmeyi engeller)
    for k in (1, 5, 15, 60):
        f[f"z{k}"] = f[f"r{k}"] / (s * np.sqrt(k))
    f["sd30"], f["sd240"], f["sd1440"] = sd30, sd240, sd1440
    f["volratio"] = sd30 / s
    hh30, ll30 = _roll(H, 30).max().to_numpy(), _roll(L, 30).min().to_numpy()
    f["rng30"] = np.log(hh30 / ll30) / (s * np.sqrt(30))
    for N in (30, 240, 1440):
        hh, ll = _roll(H, N).max().to_numpy(), _roll(L, N).min().to_numpy()
        w = hh - ll
        f[f"pos{N}"] = _sdiv(c - ll, w, 0.5)
        if N != 30:
            f[f"dh{N}"] = np.log(hh / c) / s
            f[f"dl{N}"] = np.log(c / ll) / s
    for N in (7, 25, 99, 1440):
        f[f"ma{N}"] = np.log(c / _roll(C, N).mean().to_numpy()) / s
    for N in (60, 240, 1440):
        sq, sv = _roll(qv, N).sum().to_numpy(), _roll(v, N).sum().to_numpy()
        vw = _sdiv(sq, sv, c)
        f[f"vw{N}"] = np.log(c / vw) / s
    rngb = h - lo
    f["clv"] = _sdiv((c - lo) - (h - c), rngb, 0.0)

    mq = _roll(qv, 1440).mean().to_numpy()
    f["lqv"] = np.log1p(qv.to_numpy())
    f["va1"] = np.log((qv.to_numpy() + 1) / (mq + 1))
    f["va5"] = np.log((_roll(qv, 5).mean().to_numpy() + 1) / (mq + 1))
    f["va30"] = np.log((_roll(qv, 30).mean().to_numpy() + 1) / (mq + 1))
    mn = _roll(n, 1440).mean().to_numpy()
    f["na5"] = np.log((_roll(n, 5).mean().to_numpy() + 1) / (mn + 1))
    for k in (1, 5, 15, 60):
        sq, st = _roll(qv, k).sum().to_numpy(), _roll(tbq, k).sum().to_numpy()
        f[f"ofi{k}"] = (2 * st - sq) / (sq + 1.0)

    if "bigbuy" in df:
        bb, bs = pd.Series(df["bigbuy"].to_numpy(float)), pd.Series(df["bigsell"].to_numpy(float))
        for k in (5, 15, 60):
            f[f"bti{k}"] = (_roll(bb, k).sum().to_numpy() - _roll(bs, k).sum().to_numpy()) / (_roll(qv, k).sum().to_numpy() + 1.0)
        f["big15"] = (_roll(bb, 15).sum().to_numpy() + _roll(bs, 15).sum().to_numpy()) / (_roll(qv, 15).sum().to_numpy() + 1.0)
    else:
        for k in ("bti5", "bti15", "bti60", "big15"):
            f[k] = np.full(len(df), np.nan)

    if "rv1s" in df:
        rv = pd.Series(df["rv1s"].to_numpy(float))
        f["rvr"] = np.sqrt(rv.to_numpy()) / s
        f["rv5"] = np.sqrt(_roll(rv, 5).mean().to_numpy()) / s
        f["r10s"] = df["r10s"].to_numpy(float) / s
        f["mx1s"] = df["maxabs1s"].to_numpy(float) / s
        f["nact"] = df["nact"].to_numpy(float)
        f["nact5"] = _roll(pd.Series(df["nact"].to_numpy(float)), 5).mean().to_numpy()
    else:
        for k in ("rvr", "rv5", "r10s", "mx1s", "nact", "nact5"):
            f[k] = np.full(len(df), np.nan)

    if "ref_c" in df:
        rc = df["ref_c"].to_numpy(float)
        for k in (1, 5, 15, 60):
            f[f"bt{k}"] = _lag_ratio_log(rc, k)
    else:
        for k in (1, 5, 15, 60):
            f[f"bt{k}"] = np.full(len(df), np.nan)

    sa = session_arrays(df["ot"].to_numpy(np.int64) + 60_000)
    f["sess"], f["et_min"], f["dow"] = sa["sess"].astype(float), sa["et_min"].astype(float), sa["dow"].astype(float)

    if "fut_c" in df:
        fc = df["fut_c"].to_numpy(float)
        basis = np.log(fc / c) * 1e4                        # baz puan
        B = pd.Series(basis)
        f["basis"] = basis
        f["dbasis5"] = basis - B.shift(5).to_numpy()
        f["basisdev30"] = basis - _roll(B, 30).mean().to_numpy()
        for k in (1, 5, 15):
            f[f"fr{k}"] = _lag_ratio_log(fc, k) / (s * np.sqrt(k))
        fq, ft = pd.Series(df["fut_qv"].to_numpy(float)), pd.Series(df["fut_tbqv"].to_numpy(float))
        for k in (1, 5):
            sq, st = _roll(fq, k).sum().to_numpy(), _roll(ft, k).sum().to_numpy()
            f[f"fofi{k}"] = (2 * st - sq) / (sq + 1.0)
        mfq = _roll(fq, 1440).mean().to_numpy()
        f["fva5"] = np.log((_roll(fq, 5).mean().to_numpy() + 1) / (mfq + 1))
    else:
        for k in FUT_FEATURES:
            f[k] = np.full(len(df), np.nan)

    out = pd.DataFrame({k: f[k] for k in ALL_FEATURES})
    out.insert(0, "ot", df["ot"].to_numpy(np.int64))
    out["c"] = c
    out["sigma"] = s
    # yatay bant (son 30 dk) — kırılım kutusu için (özellik değil, seviye)
    out["band_hi"], out["band_lo"] = hh30, ll30
    return out
