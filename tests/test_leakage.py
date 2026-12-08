"""Geleceğe bakma (data leakage) testleri.

1) Nedensellik: t anındaki özellikler, t'den sonraki veriler değiştirildiğinde DEĞİŞMEZ.
2) Sonlu hafıza: son LOOKBACK barla hesaplanan özellik = tüm geçmişle hesaplanan (canlı = eğitim).
3) Etiketler sadece i+1..i+h'yi kullanır; i+h'den sonrası değişince etiket değişmez.
4) Walk-forward bölmelerinde eğitim etiketleri test başlangıcından önce biter (embargo).
"""
import numpy as np
import pandas as pd

from quant.features import ALL_FEATURES, LOOKBACK, compute_features
from quant.labels import make_labels
from quant.config import HORIZONS, MAX_H


def _eq(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    both_nan = np.isnan(a) & np.isnan(b)
    return np.all(both_nan | np.isclose(a, b, rtol=1e-9, atol=1e-12))


def _perturb_after(df, t, seed=1):
    rng = np.random.default_rng(seed)
    d = df.copy()
    k = len(d) - t - 1
    for col in ["o", "h", "l", "c", "v", "qv", "tbqv", "fut_c", "ref_c", "bigbuy", "rv1s", "nact", "fut_qv"]:
        d.loc[t + 1:, col] = d.loc[t + 1:, col].to_numpy() * rng.uniform(0.5, 1.5, k)
    return d


def test_features_are_causal(minutes):
    full = compute_features(minutes)
    for t in (1500, 2222, 3100, len(minutes) - 30):
        pert = compute_features(_perturb_after(minutes, t))
        trunc = compute_features(minutes.iloc[: t + 1].reset_index(drop=True))
        for col in ALL_FEATURES + ["sigma", "band_hi", "band_lo"]:
            assert _eq(full[col].iloc[: t + 1], pert[col].iloc[: t + 1]), f"{col} geleceğe bakıyor (t={t})"
            assert _eq(full[col].iloc[t], trunc[col].iloc[t]), f"{col} kesik veride farklı (t={t})"


def test_features_finite_memory(minutes):
    full = compute_features(minutes)
    for t in (LOOKBACK + 10, 2500, len(minutes) - 1):
        part = compute_features(minutes.iloc[t - LOOKBACK + 1: t + 1].reset_index(drop=True))
        for col in ALL_FEATURES:
            assert _eq(full[col].iloc[t], part[col].iloc[-1]), f"{col} {LOOKBACK} bardan uzun hafıza kullanıyor"


def test_labels_use_only_horizon(minutes):
    feats = compute_features(minutes)
    lab = make_labels(minutes, feats, 0.01)
    for t in (1600, 2800):
        cut = t + MAX_H
        lab2 = make_labels(_perturb_after(minutes, cut), feats, 0.01)
        for H in HORIZONS:
            for name in ("ret", "upx", "dnx", "dir", "tb", "bo", "fake", "bo_t", "bo_r1", "bo_r2", "bo_t1f", "bo_ext"):
                col = f"{name}_{H}"
                assert _eq(lab[col].iloc[: t + 1], lab2[col].iloc[: t + 1]), f"{col} ufuk dışını kullanıyor"
    # son H satırın etiketi olmamalı
    for H in HORIZONS:
        assert lab[f"ret_{H}"].iloc[-H:].isna().all()
        assert lab[f"dir_{H}"].iloc[-H:].isna().all()


def test_label_values_simple():
    df = pd.DataFrame({"ot": np.arange(6) * 60000, "o": [10, 10, 11, 12, 9, 10.0],
                       "h": [10, 11, 12, 12, 10, 10.0], "l": [10, 10, 11, 9, 9, 10.0],
                       "c": [10, 11, 12, 9, 10, 10.0]})
    feats = pd.DataFrame({"sigma": [0.01] * 6, "band_hi": [10.5] * 6, "band_lo": [9.5] * 6})
    lab = make_labels(df, feats, 0.01, horizons=(1, 2))
    assert np.isclose(lab["ret_1"].iloc[0], np.log(11 / 10))
    assert np.isclose(lab["upx_2"].iloc[0], np.log(12 / 10))
    assert lab["dir_1"].iloc[0] == 2 and lab["dir_1"].iloc[2] == 0
    assert lab["bo_1"].iloc[0] == 2 and lab["bo_t_1"].iloc[0] == 1


def test_walkforward_embargo(minutes):
    from quant.backtest import walk_forward_splits
    ot = minutes["ot"].to_numpy()
    splits = walk_forward_splits(ot, first_train_days=1, fold_days=0.5, embargo_min=MAX_H)
    assert len(splits) >= 2
    for tr, te in splits:
        assert ot[tr].max() + MAX_H * 60_000 < ot[te].min(), "eğitim etiketleri test dönemine taşıyor"
        assert len(np.intersect1d(tr, te)) == 0
