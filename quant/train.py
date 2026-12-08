"""Eğitim + walk-forward + dokunulmamış test + model.json üretimi.

Dönemler (zaman sırasıyla, aralarında MAX_H dakikalık embargo):
  geliştirme (dev)  : test başlangıcından önceki her şey -> walk-forward katmanları burada
  kalibrasyon       : testten önceki cal_days gün (ilk yarı erken durdurma, ikinci yarı izotonik/konformal)
  TEST              : son test_days gün; model seçimi/ayarı için ASLA kullanılmaz, sadece raporlanır.

Model seçimi (her ufuk ve görev için hangi aile yayınlanacak) yalnızca walk-forward (dev) sonuçlarına göre yapılır.

Kullanım:  python -m quant.train [--quick]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import time

import numpy as np
import pandas as pd

from . import engine
from .backtest import (SESSION_GROUPS, block_split, class_metrics, dir_metrics, ece, pinball, pr_metrics,
                       reliability, simulate_long, walk_forward_splits)
from .config import ARTIFACT_DIR, BAND_WINDOW, BIG_TRADE_USD, MAX_H, Cfg
from .dataset import load_minute
from .features import ALL_FEATURES, LOOKBACK, SPOT_FEATURES, compute_features
from .labels import DIR_K, T1_W, T2_W, TB_K, make_labels
from .models import (conformal_shift, fit_bins, fit_const_quant, fit_isotonic, fit_lgbm_class, fit_lgbm_quant,
                     fit_logit, fit_prior)
from .sessions import CALENDAR

DAY = 86_400_000
CLASS_TASKS = {"dir": 3, "tb": 3, "bo": 3}
CLASS_FAMS = ("prior", "mom", "logit", "lgbm")
QT = ("ret", "upx", "dnx")
QS = (0.1, 0.5, 0.9)
QUANT_FAMS = ("const", "lgbm")
VARIANTS = {"full": ALL_FEATURES, "spot": SPOT_FEATURES}
FORMAT = 1


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ----------------------------------------------------------------------------- hazırlık
def prepare(cfg: Cfg):
    df = load_minute(cfg)
    F = compute_features(df)
    L = make_labels(df, F, cfg.tick)
    end = int(df["ot"].iloc[-1])
    if cfg.fut_symbol and "fut_c" in df:
        fut_last = int(df.loc[df["fut_c"].notna(), "ot"].max())
        end = min(end, fut_last)          # vadeli verisi olan son dakikaya kadar (iki varyant aynı pencerede)
    keep = (np.arange(len(df)) >= LOOKBACK) & (df["ot"].to_numpy() <= end)
    return df, F, L, keep


def _cal(pred: dict, X, y, K):
    P = engine.predict_class(pred, X)
    pred["cal"] = fit_isotonic(P if K > 2 else P, y, K)
    return pred


# ----------------------------------------------------------------------------- blok eğitimi
def fit_block(F, L, tr, es, iso, h: int, feats: list[str], fams=CLASS_FAMS, qfams=QUANT_FAMS) -> dict:
    X = F[feats].to_numpy(float)
    out: dict = {"features": feats}
    mom_idx = feats.index("z5")
    for task, K in CLASS_TASKS.items():
        y = L[f"{task}_{h}"].to_numpy()
        t_, e_, i_ = [ix[~np.isnan(y[ix])] for ix in (tr, es, iso)]
        res = {}
        for fam in fams:
            if fam == "prior":
                res[fam] = fit_prior(y[t_], K)
            elif fam == "mom":
                res[fam] = _cal(fit_bins(X[t_], y[t_], K, mom_idx), X[i_], y[i_], K)
            elif fam == "logit":
                res[fam] = _cal(fit_logit(X[t_], y[t_], K, feats), X[i_], y[i_], K)
            elif fam == "lgbm":
                res[fam] = _cal(fit_lgbm_class(X[t_], y[t_], X[e_], y[e_], K), X[i_], y[i_], K)
        out[task] = res
    # sahte kırılım (yalnız kırılım olan satırlar; yön özelliği eklenir)
    bo = L[f"bo_{h}"].to_numpy()
    fk = L[f"fake_{h}"].to_numpy()
    def aug(ix):
        ix = ix[~np.isnan(fk[ix]) & (bo[ix] != 1)]
        return np.column_stack([X[ix], np.where(bo[ix] == 2, 1.0, -1.0)]), fk[ix], ix
    Xt, yt, _ = aug(tr)
    Xe, ye, _ = aug(es)
    Xi, yi, _ = aug(iso)
    out["fake"] = {"prior": fit_prior(yt, 2)}
    if "lgbm" in fams and len(yt) > 2000 and len(ye) > 200:
        out["fake"]["lgbm"] = _cal(fit_lgbm_class(Xt, yt, Xe, ye, 2), Xi, yi, 2)
    # quantile (standart birim: hedef / (sigma*sqrt(h)))
    sc = F["sigma"].to_numpy() * math.sqrt(h)
    out["q"] = {}
    for tgt in QT:
        ys = L[f"{tgt}_{h}"].to_numpy() / sc
        t_, e_, i_ = [ix[~np.isnan(ys[ix])] for ix in (tr, es, iso)]
        out["q"][tgt] = {}
        for a in QS:
            r = {}
            for fam in qfams:
                p = fit_const_quant(ys[t_], a) if fam == "const" else fit_lgbm_quant(X[t_], ys[t_], X[e_], ys[e_], a)
                p["shift"] = conformal_shift(engine.predict_quant(dict(p, shift=0.0), X[i_]), ys[i_], a)
                r[fam] = p
            out["q"][tgt][str(a)] = r
    return out


def predict_block(models: dict, F, rows, h: int) -> dict:
    """Her aile için tahminler (değerlendirme amaçlı)."""
    X = F[models["features"]].to_numpy(float)[rows]
    sc = F["sigma"].to_numpy()[rows] * math.sqrt(h)
    out = {}
    for task in CLASS_TASKS:
        out[task] = {fam: engine.predict_class(p, X) for fam, p in models[task].items()}
    out["q"] = {tgt: {a: {fam: engine.predict_quant(p, X) * sc for fam, p in d.items()}
                      for a, d in models["q"][tgt].items()} for tgt in QT}
    return out


# ----------------------------------------------------------------------------- değerlendirme
def eval_preds(pred: dict, L, rows, h: int, sess: np.ndarray) -> dict:
    res: dict = {}
    ret = L[f"ret_{h}"].to_numpy()[rows]
    for task, K in CLASS_TASKS.items():
        y = L[f"{task}_{h}"].to_numpy()[rows]
        ok = ~np.isnan(y)
        res[task] = {}
        for fam, P in pred[task].items():
            m = dir_metrics(P[ok], y[ok], ret[ok]) if task == "dir" else class_metrics(P[ok], y[ok], K)
            if task == "bo":
                for k, nm in ((2, "up"), (0, "down")):
                    m[nm] = pr_metrics(P[ok, k], y[ok] == k)
                anyb = P[ok, 0] + P[ok, 2]
                m["any"] = pr_metrics(anyb, y[ok] != 1)
            if task == "dir":
                m["ece_up"] = ece(P[ok, 2], y[ok] == 2)
                m["ece_down"] = ece(P[ok, 0], y[ok] == 0)
                m["by_session"] = {}
                for g, codes in SESSION_GROUPS.items():
                    s = ok & np.isin(sess, codes)
                    if s.sum() > 200:
                        mm = dir_metrics(P[s], y[s], ret[s])
                        m["by_session"][g] = {k: mm[k] for k in ("n", "logloss", "acc3", "dir_hit", "sign_auc")}
            res[task][fam] = m
    res["q"] = {}
    for tgt in QT:
        y = L[f"{tgt}_{h}"].to_numpy()[rows]
        ok = ~np.isnan(y)
        res["q"][tgt] = {}
        fams = pred["q"][tgt]["0.1"].keys()
        for fam in fams:
            q10, q50, q90 = (pred["q"][tgt][str(a)][fam][ok] for a in QS)
            lo, hi = np.minimum(q10, q90), np.maximum(q10, q90)
            m = {"coverage80": float(np.mean((y[ok] >= lo) & (y[ok] <= hi))),
                 "below_q10": float(np.mean(y[ok] < lo)), "above_q90": float(np.mean(y[ok] > hi)),
                 "pinball": float(np.mean([pinball(pred["q"][tgt][str(a)][fam][ok], y[ok], a) for a in QS])),
                 "mae_q50_bps": float(np.mean(np.abs(y[ok] - q50)) * 1e4),
                 "width_bps": float(np.mean(hi - lo) * 1e4)}
            if tgt == "ret":
                m["mae_nochange_bps"] = float(np.mean(np.abs(y[ok])) * 1e4)
                cov_s = {}
                for g, codes in SESSION_GROUPS.items():
                    s = np.isin(sess[ok], codes)
                    if s.sum() > 200:
                        cov_s[g] = float(np.mean((y[ok][s] >= lo[s]) & (y[ok][s] <= hi[s])))
                m["coverage80_by_session"] = cov_s
            res["q"][tgt][fam] = m
    return res


def select_families(wf: dict) -> dict:
    """Walk-forward (dev) sonuçlarına göre her görev için en iyi aileyi seç."""
    sel = {}
    for h, r in wf.items():
        s = {}
        for task in CLASS_TASKS:
            s[task] = min(r[task], key=lambda f: r[task][f]["logloss"])
        s["q"] = {tgt: min(r["q"][tgt], key=lambda f: r["q"][tgt][f]["pinball"]) for tgt in QT}
        sel[h] = s
    return sel


def concat_preds(parts: list[dict]) -> dict:
    def cat(xs):
        if isinstance(xs[0], dict):
            return {k: cat([x[k] for x in xs]) for k in xs[0]}
        return np.concatenate(xs)
    return cat(parts)


# ----------------------------------------------------------------------------- deneysel istatistikler
def empirical_breakout(L, rows, h) -> dict:
    bo = L[f"bo_{h}"].to_numpy()[rows]
    m = bo != 1
    m &= ~np.isnan(bo)
    t = L[f"bo_t_{h}"].to_numpy()[rows][m]
    r1 = L[f"bo_r1_{h}"].to_numpy()[rows][m]
    r2 = L[f"bo_r2_{h}"].to_numpy()[rows][m]
    t1f = L[f"bo_t1f_{h}"].to_numpy()[rows][m]
    fk = L[f"fake_{h}"].to_numpy()[rows][m]
    return {"n": int(m.sum()), "base_rate": float(m.mean()) if len(m) else 0.0,
            "t_q25": float(np.nanquantile(t, 0.25)) if len(t) else None,
            "t_q50": float(np.nanquantile(t, 0.5)) if len(t) else None,
            "t_q75": float(np.nanquantile(t, 0.75)) if len(t) else None,
            "p_reach_t1": float(np.nanmean(r1)) if len(r1) else None,
            "p_reach_t2": float(np.nanmean(r2)) if len(r2) else None,
            "p_t1_first": float(np.mean(t1f == 1)) if len(t1f) else None,
            "p_inval_first": float(np.mean(t1f == 0)) if len(t1f) else None,
            "p_fake": float(np.nanmean(fk)) if len(fk) else None}


def assemble_head(models: dict, sel: dict) -> dict:
    head = {t: models[t][sel[t]] for t in CLASS_TASKS}
    head["fake"] = models["fake"].get("lgbm", models["fake"]["prior"])
    head["q"] = {tgt: {a: models["q"][tgt][a][sel["q"][tgt]] for a in models["q"][tgt]} for tgt in QT}
    head["families"] = {t: sel[t] for t in CLASS_TASKS} | {"q": sel["q"], "fake": "lgbm" if "lgbm" in models["fake"] else "prior"}
    return head


# ----------------------------------------------------------------------------- işlem simülasyonu
def trade_study(cfg: Cfg, df, L, rows_dev, P_dev, rows_test, P_test, h, mom_dev, mom_test) -> dict:
    """Eşik dev (walk-forward) tahminlerinde seçilir, testte uygulanır."""
    o, c = df["o"].to_numpy(), df["c"].to_numpy()
    res = {}
    for scen, fee in (("taker_%0.1", cfg.fee_taker), ("maker_%0", 0.0)):
        def run(rows, sig):
            full = np.zeros(len(c), dtype=bool)
            full[rows] = sig
            sub = np.zeros(len(c), dtype=bool)
            sub[rows.min(): rows.max() + 1] = full[rows.min(): rows.max() + 1]
            return simulate_long(sub, o, c, h, fee, cfg.half_spread_bps, cfg.slippage_bps, cfg.latency_bars)
        best = None
        for th in (0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5):
            r = run(rows_dev, (P_dev[:, 2] - P_dev[:, 0]) >= th)
            if r["trades"] >= 30 and (best is None or r["net_logret"] > best[1]["net_logret"]):
                best = (th, r)
        th = best[0] if best else 0.3
        res[scen] = {"threshold_from_dev": th, "dev": best[1] if best else None,
                     "test_model": run(rows_test, (P_test[:, 2] - P_test[:, 0]) >= th),
                     "test_momentum": run(rows_test, mom_test),
                     "test_always_long": run(rows_test, np.ones(len(rows_test), dtype=bool)),
                     "buy_and_hold_pct": float((c[rows_test.max()] / c[rows_test.min()] - 1) * 100)}
    return res


# ----------------------------------------------------------------------------- ana akış
def run(cfg: Cfg, quick: bool = False, out_dir=None) -> dict:
    out_dir = out_dir or ARTIFACT_DIR / cfg.symbol
    out_dir.mkdir(parents=True, exist_ok=True)
    df, F, L, keep = prepare(cfg)
    ot = F["ot"].to_numpy()
    end = int(ot[keep].max())
    test_start = (end // DAY + 1) * DAY - cfg.test_days * DAY
    sess = F["sess"].to_numpy().astype(int)
    idx_all = np.where(keep)[0]
    dev_rows = idx_all[ot[idx_all] < test_start - MAX_H * 60_000]
    test_rows = idx_all[ot[idx_all] >= test_start]
    horizons = cfg.horizons if not quick else (1, 5)
    variants = VARIANTS if cfg.fut_symbol else {"spot": SPOT_FEATURES}
    log(f"veri {pd.Timestamp(int(ot[idx_all[0]]), unit='ms')} -> {pd.Timestamp(end, unit='ms')}; "
        f"test başlangıcı {pd.Timestamp(test_start, unit='ms')}; dev={len(dev_rows)} test={len(test_rows)}")

    # walk-forward katmanları (dev içinde)
    first = 56 + cfg.cal_days
    splits = walk_forward_splits(ot[dev_rows], first, cfg.wf_fold_days, MAX_H, end_ms=test_start - MAX_H * 60_000)
    if quick:
        splits = splits[-2:]
    report: dict = {"symbol": cfg.symbol, "fut_symbol": cfg.fut_symbol, "created": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "data_start": pd.Timestamp(int(ot[idx_all[0]]), unit="ms", tz="UTC").isoformat(),
                    "data_end": pd.Timestamp(end, unit="ms", tz="UTC").isoformat(),
                    "test_start": pd.Timestamp(test_start, unit="ms", tz="UTC").isoformat(),
                    "n_dev": int(len(dev_rows)), "n_test": int(len(test_rows)),
                    "wf_folds": [[pd.Timestamp(int(ot[dev_rows][te].min()), unit="ms", tz="UTC").isoformat(),
                                  pd.Timestamp(int(ot[dev_rows][te].max()), unit="ms", tz="UTC").isoformat()] for _, te in splits],
                    "variants": {}}
    bundle = {"format": FORMAT, "symbol": cfg.symbol, "fut_symbol": cfg.fut_symbol, "ref_symbol": cfg.ref_symbol,
              "created": report["created"], "data_end": report["data_end"], "test_start": report["test_start"],
              "tick": cfg.tick, "horizons": list(horizons), "lookback": LOOKBACK, "band_window": BAND_WINDOW,
              "dir_k": DIR_K, "tb_k": TB_K, "t1_w": T1_W, "t2_w": T2_W, "big_trade_usd": BIG_TRADE_USD,
              "calendar": CALENDAR, "variants": {}, "empirical": {}}
    final_tr, final_es, final_iso = block_split(ot, test_start, cfg.cal_days, MAX_H)
    final_tr = np.intersect1d(final_tr, idx_all)
    for h in horizons:
        bundle["empirical"][str(h)] = empirical_breakout(L, final_tr, h)

    for vname, feats in variants.items():
        vrep = {"wf": {}, "test": {}, "selected": {}, "trading": {}, "calibration": {}}
        heads = {}
        for h in horizons:
            # ---- walk-forward
            parts, rows_parts = [], []
            for k, (_, te) in enumerate(splits):
                rows_te = dev_rows[te]
                s = int(ot[rows_te].min())
                tr, es, iso = block_split(ot, s, cfg.cal_days, MAX_H)
                tr = np.intersect1d(tr, idx_all)
                m = fit_block(F, L, tr, es, iso, h, feats)
                parts.append(predict_block(m, F, rows_te, h))
                rows_parts.append(rows_te)
                log(f"[{vname}] h={h} WF katman {k + 1}/{len(splits)} tamam")
            wf_pred = concat_preds(parts)
            wf_rows = np.concatenate(rows_parts)
            wf_res = eval_preds(wf_pred, L, wf_rows, h, sess[wf_rows])
            vrep["wf"][h] = wf_res
            sel = select_families({h: wf_res})[h]
            vrep["selected"][h] = sel
            # ---- son model (test öncesi verilerle) ve TEST
            m = fit_block(F, L, final_tr, final_es, final_iso, h, feats)
            heads[str(h)] = assemble_head(m, sel)
            test_pred = predict_block(m, F, test_rows, h)
            vrep["test"][h] = eval_preds(test_pred, L, test_rows, h, sess[test_rows])
            # edge bayrağı yalnızca dev (WF) sonuçlarından
            d = wf_res["dir"]
            heads[str(h)]["skill"] = {
                "dir_family": sel["dir"],
                "wf_dir_skill": 1 - d[sel["dir"]]["logloss"] / d["prior"]["logloss"],
                "wf_sign_auc": d[sel["dir"]]["sign_auc"],
                "wf_bo_skill": 1 - wf_res["bo"][sel["bo"]]["logloss"] / wf_res["bo"]["prior"]["logloss"],
                "wf_tb_skill": 1 - wf_res["tb"][sel["tb"]]["logloss"] / wf_res["tb"]["prior"]["logloss"],
                "edge_dir": bool(d[sel["dir"]]["sign_auc"] >= 0.52 and d[sel["dir"]]["logloss"] < d["prior"]["logloss"]),
                "edge_bo": bool(wf_res["bo"][sel["bo"]]["logloss"] < wf_res["bo"]["prior"]["logloss"] * 0.995),
                "prior_dir": m["dir"]["prior"]["p"],
            }
            # kalibrasyon eğrileri (test)
            P = test_pred["dir"][sel["dir"]]
            y = L[f"dir_{h}"].to_numpy()[test_rows]
            ok = ~np.isnan(y)
            vrep["calibration"][h] = {"up": reliability(P[ok, 2], y[ok] == 2), "down": reliability(P[ok, 0], y[ok] == 0),
                                      "bo_any": reliability(test_pred["bo"][sel["bo"]][ok][:, [0, 2]].sum(1),
                                                            L[f"bo_{h}"].to_numpy()[test_rows][ok] != 1)}
            # işlem simülasyonu
            z5i = feats.index("z5")
            Xd = F[feats].to_numpy(float)
            vrep["trading"][h] = trade_study(cfg, df, L, wf_rows, wf_pred["dir"][sel["dir"]], test_rows, P,
                                             h, Xd[wf_rows, z5i] > 0.5, Xd[test_rows, z5i] > 0.5)
            log(f"[{vname}] h={h} seçim={sel} test dir={vrep['test'][h]['dir'][sel['dir']]['logloss']:.4f} "
                f"prior={vrep['test'][h]['dir']['prior']['logloss']:.4f} auc={vrep['test'][h]['dir'][sel['dir']]['sign_auc']:.3f}")
        bundle["variants"][vname] = {"features": feats, "heads": heads}
        report["variants"][vname] = vrep

    apply_edge_rules(bundle, report)
    # yayınlanacak modeli JSON motoruyla yeniden değerlendir (tarayıcıdakiyle aynı kod yolu)
    report["bundle_check"] = verify_bundle(bundle, F, L, test_rows)
    (out_dir / "model.json").write_text(json.dumps(bundle, separators=(",", ":")))
    (out_dir / "metrics.json").write_text(json.dumps(report, indent=1, default=float))
    log(f"model.json {len((out_dir / 'model.json').read_bytes()) / 1e6:.2f} MB yazıldı -> {out_dir}")
    return {"bundle": bundle, "report": report}


def apply_edge_rules(bundle: dict, report: dict) -> None:
    """Yayın kuralı (sadece sinyali BASTIRIR, raporlanan sayıları değiştirmez):
    yön sinyali ancak hem walk-forward hem dokunulmamış testte avantaj varsa gösterilir:
    işaret AUC >= 0.52 ve log-loss < 'fiyat değişmez' (sabit olasılık) referansı."""
    for vname, var in bundle["variants"].items():
        vr = report["variants"][vname]
        for hs, head in var["heads"].items():
            h = int(hs)
            t = vr["test"].get(h) or vr["test"].get(hs)
            fam = head["families"]["dir"]
            td, tb = t["dir"], t["bo"]
            sk = head["skill"]
            sk["test_sign_auc"] = td[fam]["sign_auc"]
            sk["test_dir_skill"] = 1 - td[fam]["logloss"] / td["prior"]["logloss"]
            sk["test_dir_hit"] = td[fam]["dir_hit"]
            sk["test_bo_skill"] = 1 - tb[head["families"]["bo"]]["logloss"] / tb["prior"]["logloss"]
            sk["edge_dir_wf"] = sk["edge_dir"] if "edge_dir_wf" not in sk else sk["edge_dir_wf"]
            sk["edge_dir"] = bool(sk["edge_dir_wf"] and td[fam]["sign_auc"] >= 0.52 and td[fam]["logloss"] < td["prior"]["logloss"])
            sk["edge_bo"] = bool(sk["edge_bo"] and tb[head["families"]["bo"]]["logloss"] < tb["prior"]["logloss"] * 0.995)


def verify_bundle(bundle: dict, F, L, rows) -> dict:
    """Yayın paketinin test skorları (paket motoruyla). Kapı (gating) karşılaştırmasında kullanılır."""
    out = {}
    for vname, var in bundle["variants"].items():
        X = F[var["features"]].to_numpy(float)[rows]
        res = engine.predict_bundle(bundle, vname, X, F["c"].to_numpy()[rows], F["sigma"].to_numpy()[rows],
                                    F["band_hi"].to_numpy()[rows], F["band_lo"].to_numpy()[rows])
        tot = 0.0
        per = {}
        for hs, r in res.items():
            h = int(hs)
            sc = {}
            for task in CLASS_TASKS:
                y = L[f"{task}_{h}"].to_numpy()[rows]
                ok = ~np.isnan(y)
                sc[task] = class_metrics(r[task][ok], y[ok], 3)["logloss"]
            for tgt in QT:
                y = L[f"{tgt}_{h}"].to_numpy()[rows]
                ok = ~np.isnan(y)
                s = F["sigma"].to_numpy()[rows][ok] * math.sqrt(h)
                sc[f"pin_{tgt}"] = float(np.mean([pinball(r["q"][tgt][ok, j] / s, y[ok] / s, a) for j, a in enumerate(QS)]))
            per[h] = sc
            tot += sum(sc.values())
        out[vname] = {"score": tot, "per_h": per}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="SOXLBUSDT")
    ap.add_argument("--fut-symbol", default="SOXLUSDT")
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args(argv)
    cfg = Cfg(symbol=a.symbol, fut_symbol=a.fut_symbol or None)
    run(cfg, quick=a.quick)


if __name__ == "__main__":
    main()
