"""Python ve JavaScript aynı ham veriden aynı özellikleri ve aynı tahminleri üretmeli."""
import json
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant import engine
from quant.config import Cfg
from quant.features import ALL_FEATURES, LOOKBACK, SPOT_FEATURES, compute_features
from quant.labels import make_labels
from quant.sessions import CALENDAR
from tests.conftest import synthetic_minutes

ROOT = Path(__file__).resolve().parent.parent
N_LAST = 60
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node yok")


def _tiny_bundle(df):
    """CI için küçük ama gerçek bir model paketi (LightGBM ağaçları + izotonik + logit + bins)."""
    import quant.models as M
    from quant.train import assemble_head, fit_block
    old = dict(M.LGB_BASE)
    M.LGB_BASE.update(min_data_in_leaf=20, num_leaves=7)
    try:
        F = compute_features(df)
        L = make_labels(df, F, 0.01, horizons=(1, 5))
        idx = np.arange(LOOKBACK, len(df) - 10)
        tr, es, iso = idx[: len(idx) * 6 // 10], idx[len(idx) * 6 // 10: len(idx) * 8 // 10], idx[len(idx) * 8 // 10:]
        variants = {}
        for vn, feats in (("full", ALL_FEATURES), ("spot", SPOT_FEATURES)):
            heads = {}
            for h in (1, 5):
                m = fit_block(F, L, tr, es, iso, h, feats)
                sel = {"dir": "lgbm", "tb": "logit", "bo": "mom", "q": {"ret": "lgbm", "upx": "const", "dnx": "lgbm"}}
                heads[str(h)] = assemble_head(m, sel)
            variants[vn] = {"features": feats, "heads": heads}
    finally:
        M.LGB_BASE.clear(); M.LGB_BASE.update(old)
    return {"format": 1, "tick": 0.01, "tb_k": 1.0, "dir_k": 0.5, "t1_w": 0.5, "t2_w": 1.0,
            "calendar": CALENDAR, "variants": variants, "empirical": {}}


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("parity")
    cfg = Cfg()
    real = cfg.data_dir / "minute.parquet"
    model_path = ROOT / "artifacts" / cfg.symbol / "model.json"
    import os
    if real.exists() and model_path.exists() and not os.environ.get("PARITY_SYNTHETIC"):
        df = pd.read_parquet(real)
        df = df[df["fut_c"].notna()].iloc[-(LOOKBACK + N_LAST + 200):].reset_index(drop=True)
        model = json.loads(model_path.read_text())
    else:
        df = synthetic_minutes(n=4500, seed=3)
        model = _tiny_bundle(df)
        df = df.iloc[-(LOOKBACK + N_LAST + 50):].reset_index(drop=True)
    bars = [{k: (None if isinstance(v, float) and math.isnan(v) else (int(v) if k == "ot" else float(v)))
             for k, v in r.items()} for r in df.to_dict("records")]
    (tmp / "bars.json").write_text(json.dumps(bars))
    (tmp / "model.json").write_text(json.dumps(model))
    subprocess.run(["node", str(ROOT / "tests" / "js_parity.js"), str(tmp / "bars.json"), str(tmp / "model.json"),
                    str(N_LAST), str(tmp / "out.json")], check=True)
    js = json.loads((tmp / "out.json").read_text())
    F = compute_features(df).iloc[-N_LAST:].reset_index(drop=True)
    return df, F, model, js


def test_features_equal(setup):
    df, F, model, js = setup
    worst = 0.0
    for i, rec in enumerate(js):
        assert rec["ot"] == int(F["ot"].iat[i])
        for k in ALL_FEATURES + ["sigma", "band_hi", "band_lo", "c"]:
            a = F[k].iat[i]
            b = rec["f"].get(k) if k in rec["f"] else rec[k]
            b = np.nan if b is None else b
            if np.isnan(a) or np.isnan(b):
                assert np.isnan(a) and np.isnan(b), f"{k} NaN uyuşmazlığı satır {i}: py={a} js={b}"
                continue
            d = abs(a - b) / max(1.0, abs(a))
            worst = max(worst, d)
            assert d < 1e-9, f"{k} farklı: py={a} js={b}"
    print("en büyük göreli özellik farkı", worst)


def test_predictions_equal(setup):
    df, F, model, js = setup
    worst = 0.0
    for vn, var in model["variants"].items():
        X = F[var["features"]].to_numpy(float)
        py = engine.predict_bundle(model, vn, X, F["c"].to_numpy(), F["sigma"].to_numpy(),
                                   F["band_hi"].to_numpy(), F["band_lo"].to_numpy())
        for i, rec in enumerate(js):
            for hs, r in py.items():
                jr = rec["pred"][vn][str(hs)]
                for task in ("dir", "tb", "bo"):
                    d = np.max(np.abs(np.asarray(jr[task]) - r[task][i]))
                    worst = max(worst, d)
                    assert d < 1e-9, (vn, hs, task, jr[task], r[task][i])
                for tgt in ("ret", "upx", "dnx"):
                    d = np.max(np.abs(np.asarray(jr["q"][tgt]) - r["q"][tgt][i]))
                    assert d < 1e-12, (vn, hs, tgt)
                for k in ("fake_up", "fake_dn", "tb_up", "tb_dn", "trig_up", "trig_dn"):
                    assert abs(jr[k] - r[k][i]) < 1e-9, (vn, hs, k)
    print("en büyük olasılık farkı", worst)


def test_session_js_matches_python():
    from quant.sessions import session_info
    rng = np.random.default_rng(1)
    ts = (1767225600000 + rng.integers(0, 3 * 365 * 1440, 3000) * 60000).tolist()
    code = ("const c=require(%r);const cal=%s;const ts=%s;"
            "console.log(JSON.stringify(ts.map(t=>{const s=c.sessionInfo(t,cal);return [s.code,s.et_min,s.dow]})))"
            % (str(ROOT / "userscript" / "core.js"), json.dumps(CALENDAR), json.dumps(ts)))
    out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
    for t, (cd, em, dw) in zip(ts, out):
        s = session_info(t)
        assert (s["code"], s["et_min"], s["dow"]) == (cd, em, dw), t
