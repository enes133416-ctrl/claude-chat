import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def synthetic_minutes(n=4000, seed=0, start_ms=1_783_382_400_000):
    """Gerçek veri yokken (ör. CI) kullanılan, tüm sütunları içeren yapay dakika tablosu."""
    rng = np.random.default_rng(seed)
    r = rng.standard_t(4, n) * 0.002
    c = 40 * np.exp(np.cumsum(r))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.001, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.001, n)))
    v = rng.lognormal(3, 1, n)
    qv = v * c
    fc = c * np.exp(rng.normal(0, 0.0005, n))
    df = pd.DataFrame({
        "ot": start_ms + 60_000 * np.arange(n, dtype=np.int64),
        "o": np.round(o, 2), "h": np.round(h, 2), "l": np.round(l, 2), "c": np.round(c, 2),
        "v": v, "qv": qv, "n": rng.integers(0, 50, n).astype(float),
        "tbv": v * rng.uniform(0, 1, n), "filled": 0,
        "rv1s": rng.uniform(0, 1e-5, n), "r10s": rng.normal(0, 1e-3, n),
        "maxabs1s": rng.uniform(0, 3e-3, n), "nact": rng.integers(0, 60, n).astype(float),
        "bigbuy": rng.uniform(0, 1, n) * qv * 0.2, "bigsell": rng.uniform(0, 1, n) * qv * 0.2,
        "ntr_agg": rng.integers(0, 60, n).astype(float),
        "ref_c": 90000 * np.exp(np.cumsum(rng.normal(0, 5e-4, n))), "ref_qv": rng.lognormal(10, 1, n),
        "fut_c": np.round(fc, 2), "fut_qv": qv * 200, "fut_tbqv": qv * 200 * rng.uniform(0, 1, n),
        "fut_n": rng.integers(100, 9000, n).astype(float),
    })
    df["h"] = df[["o", "h", "c"]].max(axis=1)
    df["l"] = df[["o", "l", "c"]].min(axis=1)
    df["tbqv"] = df["tbv"] * df["c"]
    return df


@pytest.fixture(scope="session")
def minutes():
    return synthetic_minutes()
