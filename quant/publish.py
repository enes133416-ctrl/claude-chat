"""Yayın kapısı: yeni model, ESKİ (şu an yayında olan) modelden aynı dokunulmamış test döneminde
daha iyiyse yayınlanır; değilse eskisi kalır.

Skor = her ufuk için yön + önce-dokunma + kırılım log-loss'u + 3 quantile hedefinin pinball kaybı (standart birim)
toplamı; 'full' ve 'spot' varyantlarının toplamı. Düşük daha iyi.

Kullanım (GitHub Actions içinde):
  python -m quant.publish --old old/model.json --decision artifacts/SOXLBUSDT/decision.json
Çıktı: decision.json {"publish": bool, "reason": "...", "new_score":..., "old_score":...}
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .config import ARTIFACT_DIR, Cfg
from .train import prepare, verify_bundle


def compatible(old: dict, new: dict, feats: set) -> str | None:
    if old.get("format") != new.get("format"):
        return "format farklı"
    if old.get("symbol") != new.get("symbol"):
        return "sembol farklı"
    for v in new["variants"]:
        if v not in old.get("variants", {}):
            return f"eski modelde {v} varyantı yok"
        if not set(old["variants"][v]["features"]) <= feats:
            return "eski modelin özellikleri artık hesaplanmıyor"
        if set(old["variants"][v]["heads"]) != set(new["variants"][v]["heads"]):
            return "ufuklar farklı"
    return None


def decide(cfg: Cfg, new_path: Path, old_path: Path | None, force: bool = False) -> dict:
    new = json.loads(new_path.read_text())
    metrics = json.loads((new_path.parent / "metrics.json").read_text())
    new_score = sum(v["score"] for v in metrics["bundle_check"].values())
    if force:
        return {"publish": True, "reason": "zorla yayın (--force)", "new_score": new_score, "old_score": None}
    if old_path is None or not old_path.exists():
        return {"publish": True, "reason": "yayında model yok (ilk yayın)", "new_score": new_score, "old_score": None}
    old = json.loads(old_path.read_text())
    from .features import ALL_FEATURES
    why = compatible(old, new, set(ALL_FEATURES))
    if why:
        return {"publish": True, "reason": f"eski model karşılaştırılamaz ({why})", "new_score": new_score, "old_score": None}
    df, F, L, keep = prepare(cfg)
    ot = F["ot"].to_numpy()
    test_start = int(pd.Timestamp(new["test_start"]).value // 1_000_000)
    rows = np.where(keep & (ot >= test_start))[0]
    old_check = verify_bundle(old, F, L, rows)
    old_score = sum(v["score"] for v in old_check.values())
    better = new_score < old_score - 1e-9
    return {"publish": bool(better), "new_score": new_score, "old_score": old_score,
            "old_created": old.get("created"), "per_variant_new": {k: v["score"] for k, v in metrics["bundle_check"].items()},
            "per_variant_old": {k: v["score"] for k, v in old_check.items()},
            "reason": ("yeni model test döneminde daha iyi" if better else "yeni model daha iyi DEĞİL; eski model yayında kalıyor")
                      + f" (yeni {new_score:.4f} / eski {old_score:.4f}, düşük=iyi)"}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="SOXLBUSDT")
    ap.add_argument("--fut-symbol", default="SOXLUSDT")
    ap.add_argument("--old", default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--decision", default=None)
    a = ap.parse_args(argv)
    cfg = Cfg(symbol=a.symbol, fut_symbol=a.fut_symbol or None)
    new_path = ARTIFACT_DIR / cfg.symbol / "model.json"
    d = decide(cfg, new_path, Path(a.old) if a.old else None, a.force)
    out = Path(a.decision) if a.decision else new_path.parent / "decision.json"
    out.write_text(json.dumps(d, indent=1))
    print(json.dumps(d, indent=1))


if __name__ == "__main__":
    main()
