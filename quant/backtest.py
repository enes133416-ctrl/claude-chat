"""Walk-forward bölmeleri, metrikler ve basit işlem simülasyonu."""
from __future__ import annotations

import numpy as np

DAY = 86_400_000
MIN = 60_000

SESSION_GROUPS = {"AÇIK": (2,), "PRE": (1,), "AFTER": (3,), "GECE": (0,), "HAFTASONU/TATİL": (4, 5)}


# ----------------------------------------------------------------------------- bölmeler
def walk_forward_splits(ot: np.ndarray, first_train_days: float, fold_days: float, embargo_min: int,
                        end_ms: int | None = None):
    """Genişleyen pencere: [başlangıç, katman_başı - embargo) eğitim, [katman_başı, katman_sonu) test."""
    t0 = ot.min()
    end = ot.max() + 1 if end_ms is None else end_ms
    s = t0 + first_train_days * DAY
    out = []
    while s < end:
        e = min(s + fold_days * DAY, end)
        tr = np.where(ot < s - embargo_min * MIN)[0]
        te = np.where((ot >= s) & (ot < e))[0]
        if len(te) > 0 and len(tr) > 0:
            out.append((tr, te))
        s = e
    return out


def block_split(ot: np.ndarray, start_ms: int, cal_days: float, embargo_min: int, train_from: int | None = None):
    """Bir 'blok' (eğitim + kalibrasyon) : test/katman başlangıcı start_ms'ten önce.
    [.., cal_başı - embargo) eğitim | [cal_başı, start - embargo) kalibrasyon.
    Kalibrasyon ikiye bölünür: ilk yarı erken durdurma, ikinci yarı izotonik/konformal."""
    cal0 = start_ms - cal_days * DAY
    lo = ot.min() if train_from is None else train_from
    tr = np.where((ot >= lo) & (ot < cal0 - embargo_min * MIN))[0]
    cal = np.where((ot >= cal0) & (ot < start_ms - embargo_min * MIN))[0]
    half = len(cal) // 2
    es = cal[: max(0, half - embargo_min)]
    iso = cal[half:]
    return tr, es, iso


# ----------------------------------------------------------------------------- metrikler
def log_loss(P: np.ndarray, y: np.ndarray, K: int) -> float:
    P = np.clip(P, 1e-6, 1)
    if K == 2:
        p = P[:, -1]
        return float(-np.mean(y * np.log(p) + (1 - y) * np.log(np.clip(1 - p, 1e-6, 1))))
    return float(-np.mean(np.log(P[np.arange(len(y)), y.astype(int)])))


def brier(P: np.ndarray, y: np.ndarray, K: int) -> float:
    if K == 2:
        return float(np.mean((P[:, -1] - y) ** 2))
    Y = np.eye(K)[y.astype(int)]
    return float(np.mean(np.sum((P - Y) ** 2, axis=1)))


def auc(score: np.ndarray, pos: np.ndarray) -> float:
    from sklearn.metrics import roc_auc_score
    pos = pos.astype(bool)
    if pos.all() or (~pos).all():
        return float("nan")
    return float(roc_auc_score(pos, score))


def dir_metrics(P: np.ndarray, y: np.ndarray, ret: np.ndarray) -> dict:
    pred = P.argmax(1)
    call = pred != 1
    nz = ret != 0
    hit = (np.sign(ret[call & nz]) == np.where(pred[call & nz] == 2, 1, -1))
    return {"n": int(len(y)), "logloss": log_loss(P, y, 3), "brier": brier(P, y, 3),
            "acc3": float(np.mean(pred == y)),
            "call_rate": float(call.mean()), "dir_hit": float(hit.mean()) if hit.size else float("nan"),
            "sign_auc": auc(P[nz, 2] - P[nz, 0], ret[nz] > 0)}


def class_metrics(P: np.ndarray, y: np.ndarray, K: int) -> dict:
    return {"n": int(len(y)), "logloss": log_loss(P, y, K), "brier": brier(P, y, K)}


def pr_metrics(p: np.ndarray, pos: np.ndarray, thr: float = 0.5) -> dict:
    pred = p >= thr
    tp = np.sum(pred & pos)
    prec = tp / pred.sum() if pred.sum() else float("nan")
    rec = tp / pos.sum() if pos.sum() else float("nan")
    # ortalama hassasiyet (AP)
    o = np.argsort(-p)
    pp = pos[o].astype(float)
    cum = np.cumsum(pp)
    ap = float(np.sum((cum / np.arange(1, len(pp) + 1)) * pp) / max(pp.sum(), 1))
    return {"precision": float(prec), "recall": float(rec), "n_pred": int(pred.sum()), "n_pos": int(pos.sum()),
            "ap": ap, "base_rate": float(pos.mean())}


def pinball(q: np.ndarray, y: np.ndarray, alpha: float) -> float:
    d = y - q
    return float(np.mean(np.maximum(alpha * d, (alpha - 1) * d)))


def reliability(p: np.ndarray, hit: np.ndarray, bins: int = 10) -> list[dict]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        m = (p >= a) & (p < b if b < 1 else p <= b)
        if m.sum() >= 30:
            out.append({"p": float(p[m].mean()), "freq": float(hit[m].mean()), "n": int(m.sum())})
    return out


def ece(p: np.ndarray, hit: np.ndarray, bins: int = 10) -> float:
    rel = reliability(p, hit, bins)
    n = sum(r["n"] for r in rel)
    return float(sum(r["n"] * abs(r["p"] - r["freq"]) for r in rel) / max(n, 1))


# ----------------------------------------------------------------------------- işlem simülasyonu
def simulate_long(signal: np.ndarray, o: np.ndarray, c: np.ndarray, h: int, fee: float, half_spread_bps: float,
                  slip_bps: float, latency: int = 1) -> dict:
    """Sadece alım (spot). Karar i. bar kapanışında; giriş i+latency barının açılışı (+spread+kayma),
    çıkış i+h barının kapanışı (-spread-kayma). Komisyon her iki yönde. Pozisyonlar çakışmaz."""
    n = len(c)
    cost = (half_spread_bps + slip_bps) / 1e4
    eq = [0.0]
    trades = []
    i = 0
    while i < n - h - latency:
        if signal[i]:
            ent = o[i + latency] * (1 + cost)
            ex_i = i + max(h, latency)
            ext = c[ex_i] * (1 - cost)
            r = np.log(ext / ent) + 2 * np.log(1 - fee)
            trades.append(r)
            eq.append(eq[-1] + r)
            i = ex_i + 1
        else:
            i += 1
    eq = np.array(eq)
    dd = float(np.max(np.maximum.accumulate(eq) - eq)) if len(eq) else 0.0
    tr = np.array(trades)
    return {"trades": int(len(tr)), "net_logret": float(eq[-1]), "net_pct": float((np.exp(eq[-1]) - 1) * 100),
            "win_rate": float((tr > 0).mean()) if len(tr) else float("nan"),
            "avg_trade_bps": float(tr.mean() * 1e4) if len(tr) else float("nan"),
            "max_drawdown_pct": float((1 - np.exp(-dd)) * 100)}
