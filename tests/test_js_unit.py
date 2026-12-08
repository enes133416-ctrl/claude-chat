import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node yok")


def _model(tmp_path):
    p = ROOT / "artifacts" / "SOXLBUSDT" / "model.json"
    if p.exists():
        return p
    from tests.test_parity import _tiny_bundle
    from tests.conftest import synthetic_minutes
    m = _tiny_bundle(synthetic_minutes(n=4000, seed=5))
    for var in m["variants"].values():
        for head in var["heads"].values():
            head["skill"] = {"edge_dir": True, "edge_bo": True, "wf_dir_skill": 0.05, "prior_dir": [0.25, 0.5, 0.25]}
    out = tmp_path / "m.json"
    out.write_text(json.dumps(m))
    return out


def test_js_core_unit(tmp_path):
    r = subprocess.run(["node", str(ROOT / "tests" / "js_unit.js"), str(_model(tmp_path))], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "js_unit ok" in r.stdout


def test_userscript_built_and_fresh():
    from tools.build_userscript import build
    built = (ROOT / "userscript" / "soxlb-predictor.user.js").read_text(encoding="utf-8")
    assert built == build(), "userscript güncel değil: python tools/build_userscript.py çalıştırın"
    assert "@connect      data-api.binance.vision" in built
    for bad in ("/api/v3/order", "X-MBX-APIKEY", "signature="):
        assert bad not in built, "eklenti emir/anahtar kodu içermemeli"
