"""userscript/core.js + userscript/ui.js -> userscript/soxlb-predictor.user.js (Tampermonkey tek dosya)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "enes133416-ctrl/claude-chat"
VERSION = "1.0.0"
HEADER = f"""// ==UserScript==
// @name         SOXLB Tahmin Paneli (sadece analiz)
// @namespace    https://github.com/{REPO}
// @version      {VERSION}
// @description  Binance spot sayfasında 1/5/10/20 dk olasılıksal tahmin paneli. Emir göndermez, API anahtarı istemez.
// @match        https://www.binance.com/*trade/*
// @match        https://binance.com/*trade/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_notification
// @connect      data-api.binance.vision
// @connect      fapi.binance.com
// @connect      github.com
// @connect      objects.githubusercontent.com
// @connect      release-assets.githubusercontent.com
// @connect      raw.githubusercontent.com
// @run-at       document-idle
// @updateURL    https://raw.githubusercontent.com/{REPO}/main/userscript/soxlb-predictor.user.js
// @downloadURL  https://raw.githubusercontent.com/{REPO}/main/userscript/soxlb-predictor.user.js
// ==/UserScript==
/* Bu dosya tools/build_userscript.py ile üretilir. Düzenlemeyi core.js / ui.js üzerinde yapın. */
"""


def build() -> str:
    core = (ROOT / "userscript" / "core.js").read_text(encoding="utf-8")
    ui = (ROOT / "userscript" / "ui.js").read_text(encoding="utf-8")
    return HEADER + "\n" + core + "\n" + ui


if __name__ == "__main__":
    out = ROOT / "userscript" / "soxlb-predictor.user.js"
    out.write_text(build(), encoding="utf-8")
    print("yazıldı:", out)
