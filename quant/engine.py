"""JSON model motoru (Python). userscript/core.js içindeki motorun birebir karşılığıdır.

Yayınlanan model.json yalnızca bu motorla değerlendirilir; böylece raporlanan test sonuçları
tarayıcıda çalışan modelin aynısına aittir. Python=JS eşitliği tests/test_parity.py ile sınanır.

Tahminci tipleri:
  prior : {"type":"prior","p":[...]}                         sabit sınıf olasılıkları
  bins  : {"type":"bins","feat":i,"edges":[..],"p":[[..],..]} tek özelliğe göre kutu frekansları (momentum)
  logit : {"type":"logit","feats":[..],"mean":[..],"scale":[..],"clip":c,"W":[[..]],"b":[..]}
  gbdt  : {"type":"gbdt","K":k,"obj":"multiclass|binary|quantile","trees":[ağaç..]}
  const : {"type":"const","v":x}                              (quantile referansı)
Sınıflandırıcılarda isteğe bağlı "cal": sınıf başına izotonik {x:[..],y:[..]} (sonra normalize edilir).
Quantile tahmincilerinde "shift": konformal düzeltme (standart birim).
Ağaç (ön-sıralı): {"f":[..],"t":[..],"r":[..],"v":[..],"x":[..]}; f=-1 yaprak; sol çocuk = düğüm+1;
  x = default_left*3 + missing_type (0=None,1=Zero,2=NaN).
"""
from __future__ import annotations

import math

import numpy as np

K_ZERO = 1e-35


def tree_predict(tree: dict, X: np.ndarray) -> np.ndarray:
    f = np.asarray(tree["f"])
    t = np.asarray(tree["t"], dtype=float)
    rch = np.asarray(tree["r"])
    val = np.asarray(tree["v"], dtype=float)
    xx = np.asarray(tree["x"])
    dl, mt = xx >= 3, xx % 3
    n = X.shape[0]
    node = np.zeros(n, dtype=np.int64)
    active = f[node] >= 0
    while active.any():
        idx = np.where(active)[0]
        nd = node[idx]
        x = X[idx, f[nd]].astype(float)
        m = mt[nd]
        isnan = np.isnan(x)
        x = np.where(isnan & (m != 2), 0.0, x)
        use_default = ((m == 1) & (np.abs(x) <= K_ZERO)) | ((m == 2) & isnan)
        go_left = np.where(use_default, dl[nd], x <= t[nd])
        node[idx] = np.where(go_left, nd + 1, rch[nd])
        active = f[node] >= 0
    return val[node]


def gbdt_raw(p: dict, X: np.ndarray) -> np.ndarray:
    K = p["K"]
    out = np.zeros((X.shape[0], K))
    for i, tr in enumerate(p["trees"]):
        out[:, i % K] += tree_predict(tr, X)
    return out


def softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def interp(x, xs, ys):
    return np.interp(x, np.asarray(xs, float), np.asarray(ys, float))


def apply_cal(P: np.ndarray, cal) -> np.ndarray:
    if not cal:
        return P
    Q = np.column_stack([interp(P[:, k], c["x"], c["y"]) for k, c in enumerate(cal)])
    if Q.shape[1] == 1:                       # ikili: yalnız pozitif sınıf
        return np.clip(Q, 0, 1)
    s = Q.sum(axis=1, keepdims=True)
    bad = s[:, 0] <= 1e-12
    Q[~bad] = Q[~bad] / s[~bad]
    Q[bad] = P[bad]
    return Q


def predict_class(p: dict, X: np.ndarray) -> np.ndarray:
    """Sınıf olasılıkları. İkili modellerde tek sütun (pozitif sınıf)."""
    typ = p["type"]
    n = X.shape[0]
    if typ == "prior":
        P = np.tile(np.asarray(p["p"], float), (n, 1))
    elif typ == "bins":
        x = X[:, p["feat"]]
        b = np.searchsorted(np.asarray(p["edges"], float), np.nan_to_num(x, nan=0.0), side="right")
        P = np.asarray(p["p"], float)[b]
    elif typ == "logit":
        Z = (X[:, p["feats"]] - np.asarray(p["mean"])) / np.asarray(p["scale"])
        Z = np.clip(np.nan_to_num(Z, nan=0.0), -p["clip"], p["clip"])
        S = Z @ np.asarray(p["W"], float).T + np.asarray(p["b"], float)
        P = softmax(S) if S.shape[1] > 1 else 1 / (1 + np.exp(-S))
    elif typ == "gbdt":
        S = gbdt_raw(p, X)
        if p["obj"] == "binary":
            P = 1 / (1 + np.exp(-S))
        else:
            P = softmax(S)
    else:
        raise ValueError(typ)
    return apply_cal(P, p.get("cal"))


def predict_quant(p: dict, X: np.ndarray) -> np.ndarray:
    """Standart birimde (sigma*sqrt(h)) quantile tahmini."""
    if p["type"] == "const":
        y = np.full(X.shape[0], float(p["v"]))
    else:
        y = gbdt_raw(p, X)[:, 0]
    return y + float(p.get("shift", 0.0))


def feature_matrix(rows: list[dict] | dict, names: list[str]) -> np.ndarray:
    if isinstance(rows, dict):
        rows = [rows]
    return np.array([[float("nan") if r.get(k) is None else float(r[k]) for k in names] for r in rows], dtype=float)


QS = ("0.1", "0.5", "0.9")


def predict_bundle(model: dict, variant: str, X: np.ndarray, c: np.ndarray, sigma: np.ndarray,
                   band_hi: np.ndarray, band_lo: np.ndarray) -> dict:
    """Tüm ufuklar için ham çıktılar (vektörel). X: model['features'] sırasında tüm özellikler."""
    var = model["variants"][variant]
    tick = model["tick"]
    out = {}
    for hs, head in var["heads"].items():
        h = int(hs)
        scale = sigma * math.sqrt(h)
        r = {"dir": predict_class(head["dir"], X), "tb": predict_class(head["tb"], X),
             "bo": predict_class(head["bo"], X)}
        q = {}
        for tgt in ("ret", "upx", "dnx"):
            q[tgt] = np.column_stack([predict_quant(head["q"][tgt][qq], X) for qq in QS]) * scale[:, None]
            q[tgt].sort(axis=1)                       # quantile çaprazlamasını önle
        r["q"] = q
        # sahte kırılım: yön özelliği eklenerek iki kez
        Xu = np.column_stack([X, np.ones(len(X))])
        Xd = np.column_stack([X, -np.ones(len(X))])
        r["fake_up"] = predict_class(head["fake"], Xu)[:, -1]
        r["fake_dn"] = predict_class(head["fake"], Xd)[:, -1]
        bar = np.maximum(model["tb_k"] * scale, tick / c)
        r["tb_up"], r["tb_dn"] = c * np.exp(bar), c * np.exp(-bar)
        r["trig_up"], r["trig_dn"] = band_hi + tick, band_lo - tick
        out[h] = r
    return out
