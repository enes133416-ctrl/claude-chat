"""Model aileleri: referanslar (prior / momentum / sabit quantile), lojistik regresyon, LightGBM.
Her `fit_*` fonksiyonu doğrudan engine.py'nin anladığı JSON sözlüğünü döndürür."""
from __future__ import annotations

import numpy as np
import lightgbm as lgb
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

LGB_BASE = dict(num_leaves=15, learning_rate=0.1, min_data_in_leaf=400, feature_fraction=0.7,
                bagging_fraction=0.5, bagging_freq=1, lambda_l2=10.0, max_bin=63, verbose=-1,
                num_threads=4, seed=7, deterministic=True, force_row_wise=True)
MAX_ROUNDS = 400
STRIDE = 2            # eğitimde her 2. dakika (etiketler zaten örtüşüyor; hız için)

LOGIT_FEATS = ["z1", "z5", "z15", "z60", "volratio", "rng30", "pos30", "pos240", "ma7", "ma25", "ma99",
               "vw60", "vw240", "clv", "va5", "ofi1", "ofi5", "ofi15", "bti15", "rvr", "rv5", "r10s",
               "nact5", "bt1", "bt5", "basis", "dbasis5", "basisdev30", "fr1", "fr5", "fofi1", "fofi5"]


# ----------------------------------------------------------------------------- referanslar
def fit_prior(y: np.ndarray, K: int) -> dict:
    cnt = np.bincount(y.astype(int), minlength=K).astype(float) + 1.0
    p = cnt / cnt.sum()
    return {"type": "prior", "p": (p[1:] if K == 2 else p).tolist()}


def fit_bins(X: np.ndarray, y: np.ndarray, K: int, feat_idx: int, edges=(-0.5, 0.5)) -> dict:
    """Momentum referansı: z5 (son 5 dk getirisi / volatilite) kutularına göre sınıf frekansları."""
    x = np.nan_to_num(X[:, feat_idx], nan=0.0)
    b = np.searchsorted(np.asarray(edges), x, side="right")
    P = []
    for k in range(len(edges) + 1):
        cnt = np.bincount(y[b == k].astype(int), minlength=K).astype(float) + 1.0
        P.append((cnt / cnt.sum()).tolist())
    return {"type": "bins", "feat": int(feat_idx), "edges": list(edges), "p": P}


def fit_logit(X: np.ndarray, y: np.ndarray, K: int, names: list[str]) -> dict:
    cols = [names.index(f) for f in LOGIT_FEATS if f in names]
    Z = X[:, cols]
    ok = ~np.all(np.isnan(Z), axis=1)
    mean = np.nanmean(Z[ok], axis=0)
    scale = np.nanstd(Z[ok], axis=0)
    mean = np.nan_to_num(mean, nan=0.0)
    scale = np.where(~np.isfinite(scale) | (scale < 1e-12), 1.0, scale)
    Zs = np.clip(np.nan_to_num((Z - mean) / scale, nan=0.0), -5, 5)
    m = LogisticRegression(C=0.05, max_iter=300)
    m.fit(Zs[::STRIDE], y[::STRIDE].astype(int))
    W, b = m.coef_, m.intercept_
    return {"type": "logit", "feats": cols, "mean": mean.tolist(), "scale": scale.tolist(), "clip": 5.0,
            "W": W.tolist(), "b": b.tolist()}


# ----------------------------------------------------------------------------- LightGBM
def _r(x: float, sig: int) -> float:
    return float(f"{x:.{sig}g}")


def _dump_trees(booster: lgb.Booster, n_iter: int) -> list[dict]:
    """Ağaçları kompakt JSON'a çevirir. Düğümler ön-sıralı (pre-order): sol çocuk = düğüm+1.
    f: özellik (-1 = yaprak), t: eşik, r: sağ çocuk, v: yaprak değeri, x: default_left*3 + missing_type.
    Eşikler 7, yaprak değerleri 6 anlamlı haneye yuvarlanır; değerlendirme her yerde bu JSON ile yapılır."""
    dump = booster.dump_model(num_iteration=n_iter)
    out = []
    for ti in dump["tree_info"]:
        f, t, r, v, x = [], [], [], [], []

        def walk(node):
            i = len(f)
            f.append(-1); t.append(0); r.append(-1); v.append(0); x.append(0)
            if "split_feature" not in node:
                v[i] = _r(float(node["leaf_value"]), 6)
                return i
            if node.get("decision_type", "<=") != "<=":
                raise ValueError("Kategorik bölünme desteklenmiyor")
            f[i] = int(node["split_feature"])
            t[i] = _r(float(node["threshold"]), 7)
            x[i] = (3 if node["default_left"] else 0) + {"None": 0, "Zero": 1, "NaN": 2}[node["missing_type"]]
            walk(node["left_child"])
            r[i] = walk(node["right_child"])
            return i

        walk(ti["tree_structure"])
        out.append({"f": f, "t": t, "r": r, "v": v, "x": x})
    return out


def fit_lgbm_class(X, y, Xv, yv, K: int) -> dict:
    params = dict(LGB_BASE)
    if K == 2:
        params.update(objective="binary")
    else:
        params.update(objective="multiclass", num_class=K)
    dtr = lgb.Dataset(X[::STRIDE], y[::STRIDE], free_raw_data=True)
    dva = lgb.Dataset(Xv, yv, reference=dtr)
    b = lgb.train(params, dtr, MAX_ROUNDS, valid_sets=[dva], callbacks=[lgb.early_stopping(20, verbose=False)])
    it = max(1, b.best_iteration or MAX_ROUNDS)
    return {"type": "gbdt", "K": 1 if K == 2 else K, "obj": "binary" if K == 2 else "multiclass",
            "trees": _dump_trees(b, it), "n_iter": it}


def fit_lgbm_quant(X, y, Xv, yv, alpha: float) -> dict:
    params = dict(LGB_BASE, objective="quantile", alpha=alpha)
    dtr = lgb.Dataset(X[::STRIDE], y[::STRIDE])
    dva = lgb.Dataset(Xv, yv, reference=dtr)
    b = lgb.train(params, dtr, 200, valid_sets=[dva], callbacks=[lgb.early_stopping(20, verbose=False)])
    it = max(1, b.best_iteration or 200)
    return {"type": "gbdt", "K": 1, "obj": "quantile", "trees": _dump_trees(b, it), "n_iter": it}


def fit_const_quant(y: np.ndarray, alpha: float) -> dict:
    return {"type": "const", "v": float(np.nanquantile(y, alpha))}


# ----------------------------------------------------------------------------- kalibrasyon
def fit_isotonic(P: np.ndarray, y: np.ndarray, K: int) -> list[dict]:
    """Sınıf başına izotonik kalibrasyon. Ikili için yalnız pozitif sınıf (P tek sütun)."""
    cal = []
    cols = [0] if K == 2 else range(K)
    for k in cols:
        target = (y == (1 if K == 2 else k)).astype(float)
        ir = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
        ir.fit(P[:, k], target)
        xs, ys = ir.X_thresholds_, ir.y_thresholds_
        # aşırı uzun tabloları seyrelt (JSON boyutu); doğrusal ara değerleme korunur
        if len(xs) > 60:
            keep = np.unique(np.r_[0, np.linspace(0, len(xs) - 1, 60).astype(int), len(xs) - 1])
            xs, ys = xs[keep], ys[keep]
        # uç olasılıkları biraz yumuşat (0 veya 1 kesinlik verme)
        ys = np.clip(ys, 0.002, 0.998)
        cal.append({"x": [float(a) for a in xs], "y": [float(a) for a in ys]})
    return cal


def conformal_shift(pred_std: np.ndarray, y_std: np.ndarray, alpha: float) -> float:
    """Kalibrasyon döneminde P(y <= pred + s) = alpha olacak şekilde kaydırma."""
    ok = ~np.isnan(y_std) & ~np.isnan(pred_std)
    return float(np.quantile(y_std[ok] - pred_std[ok], alpha))
