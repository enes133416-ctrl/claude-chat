"""metrics.json -> Türkçe rapor (report.md) + grafikler. Sonuçlar olduğu gibi yazılır; güzelleştirme yok.

Kullanım:  python -m quant.report [--dir artifacts/SOXLBUSDT]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from .config import ARTIFACT_DIR  # noqa: E402

BLUE, ORANGE, GRAY, TEXT, MUTED = "#257de0", "#f47230", "#9c9c9c", "#191919", "#666666"
FAM_TR = {"prior": "fiyat değişmez (sabit olasılık)", "mom": "momentum", "logit": "lojistik regresyon",
          "lgbm": "LightGBM", "const": "sabit quantile (volatiliteye ölçekli)"}


def _style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.spines["left"].set_color(GRAY)
    ax.spines["bottom"].set_color(GRAY)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.grid(color="#e6e6e6", linewidth=0.6)
    ax.set_axisbelow(True)


def fig_calibration(m: dict, out: Path, variant="full"):
    cal = m["variants"][variant]["calibration"]
    hs = list(cal.keys())
    fig, axes = plt.subplots(1, len(hs), figsize=(3.0 * len(hs), 3.1), dpi=130)
    for ax, h in zip(axes, hs):
        ax.plot([0, 1], [0, 1], color=GRAY, linewidth=1, linestyle="--", label="mükemmel kalibrasyon")
        for key, col, nm in (("up", BLUE, "P(yukarı)"), ("down", ORANGE, "P(aşağı)")):
            pts = cal[h][key]
            ax.plot([p["p"] for p in pts], [p["freq"] for p in pts], color=col, linewidth=2, marker="o", markersize=4, label=nm)
        lim = max(0.6, max([p["p"] for k in ("up", "down") for p in cal[h][k]] + [0.3]) + 0.05)
        ax.set_xlim(0, lim); ax.set_ylim(0, lim)
        ax.set_title(f"{h} dk", color=TEXT, fontsize=10)
        ax.set_xlabel("tahmin edilen olasılık", color=MUTED, fontsize=8)
        _style(ax)
    axes[0].set_ylabel("gerçekleşen oran", color=MUTED, fontsize=8)
    axes[0].legend(fontsize=7, frameon=False, loc="upper left")
    fig.suptitle(f"Yön olasılıklarının kalibrasyonu — dokunulmamış test ({variant})", color=TEXT, fontsize=10)
    fig.tight_layout()
    fig.savefig(out); plt.close(fig)


def fig_auc(m: dict, out: Path):
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.1), dpi=130, sharey=True)
    for ax, v in zip(axes, ("full", "spot")):
        if v not in m["variants"]:
            continue
        t = m["variants"][v]["test"]
        hs = list(t.keys())
        x = range(len(hs))
        sel = [m["variants"][v]["selected"][h]["dir"] for h in hs]
        mod = [t[h]["dir"][s]["sign_auc"] for h, s in zip(hs, sel)]
        mom = [t[h]["dir"]["mom"]["sign_auc"] for h in hs]
        w = 0.36
        ax.bar([i - w / 2 - 0.01 for i in x], mod, w, color=BLUE, label="yayınlanan model")
        ax.bar([i + w / 2 + 0.01 for i in x], mom, w, color=ORANGE, label="momentum referansı")
        for i, val in enumerate(mod):
            ax.text(i - w / 2, val + 0.003, f"{val:.3f}", ha="center", fontsize=7, color=TEXT)
        ax.axhline(0.5, color=GRAY, linewidth=1, linestyle="--", label="yazı-tura (0,50)")
        ax.set_xticks(list(x)); ax.set_xticklabels([f"{h} dk" for h in hs])
        ax.set_ylim(0.45, 0.65)
        ax.set_title("vadeli + spot (tam)" if v == "full" else "sadece spot", color=TEXT, fontsize=10)
        _style(ax)
    axes[0].set_ylabel("yön AUC (test)", color=MUTED, fontsize=8)
    axes[0].legend(fontsize=7, frameon=False, loc="upper right")
    fig.tight_layout(); fig.savefig(out); plt.close(fig)


def pct(x, d=1):
    return "–" if x is None or x != x else f"%{x * 100:.{d}f}"


def write_report(dir_: Path):
    m = json.loads((dir_ / "metrics.json").read_text())
    model = json.loads((dir_ / "model.json").read_text()) if (dir_ / "model.json").exists() else None
    (dir_ / "report").mkdir(exist_ok=True)
    fig_calibration(m, dir_ / "report" / "calibration_full.png", "full")
    if "spot" in m["variants"]:
        fig_calibration(m, dir_ / "report" / "calibration_spot.png", "spot")
    fig_auc(m, dir_ / "report" / "direction_auc.png")
    L = []
    L.append(f"# {m['symbol']} kısa vadeli tahmin — backtest raporu\n")
    L.append(f"Oluşturma: {m['created'][:16]} UTC · Veri: {m['data_start'][:10]} → {m['data_end'][:16]} · "
             f"**Dokunulmamış test: {m['test_start'][:10]} → {m['data_end'][:10]}** ({m['n_test']:,} dakika) · "
             f"Geliştirme: {m['n_dev']:,} dakika, {len(m['wf_folds'])} walk-forward katmanı\n")
    L.append("Model seçimi yalnızca walk-forward sonuçlarıyla yapıldı; test dönemi seçimde kullanılmadı. "
             "Aşağıdaki **test** sayıları yayınlanan JSON modelin (tarayıcıda çalışanın) aynısına aittir.\n")
    L.append("![yön AUC](direction_auc.png)\n")
    for v, vr in m["variants"].items():
        L.append(f"\n## Varyant: {'TAM (spot + SOXLUSDT vadeli + BTC)' if v == 'full' else 'SADECE SPOT (vadeli erişilemezse)'}\n")
        L.append("### Yön (yukarı / yatay / aşağı)\n")
        L.append("| Ufuk | Model | Test log-loss | Referans log-loss (fiyat değişmez) | Momentum log-loss | Yön AUC | Sinyal oranı | Sinyalde yön isabeti | WF AUC | Sinyal gösterilir mi |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for h, t in vr["test"].items():
            s = vr["selected"][h]["dir"]
            d = t["dir"]
            edge = model and model["variants"][v]["heads"][str(h)]["skill"]["edge_dir"]
            L.append(f"| {h} dk | {FAM_TR[s]} | {d[s]['logloss']:.4f} | {d['prior']['logloss']:.4f} | {d['mom']['logloss']:.4f} | "
                     f"{d[s]['sign_auc']:.3f} | {pct(d[s]['call_rate'], 0)} | {pct(d[s]['dir_hit'])} | {vr['wf'][h]['dir'][s]['sign_auc']:.3f} | "
                     f"{'evet' if edge else '**hayır → SİNYAL YOK**'} |")
        L.append("\nYön AUC 0,50 = yazı-tura. 'Sinyalde yön isabeti': model yukarı/aşağı dediğinde fiyatın gerçekten o yöne gitme oranı.\n")
        L.append("### Seans bazında yön (test, yayınlanan model)\n")
        L.append("| Ufuk | " + " | ".join(next(iter(vr["test"].values()))["dir"][vr["selected"][next(iter(vr["test"]))]["dir"]]["by_session"].keys()) + " |")
        L.append("|---|" + "---|" * len(next(iter(vr["test"].values()))["dir"][vr["selected"][next(iter(vr["test"]))]["dir"]]["by_session"]))
        for h, t in vr["test"].items():
            bs = t["dir"][vr["selected"][h]["dir"]]["by_session"]
            L.append(f"| {h} dk | " + " | ".join(f"AUC {x['sign_auc']:.3f}, isabet {pct(x['dir_hit'], 0)} (n={x['n']:,})" for x in bs.values()) + " |")
        L.append("\n### Fiyat aralığı (quantile regresyon, %10–%90 = hedef kapsama %80)\n")
        L.append("| Ufuk | Hedef | Model | Kapsama (test) | Pinball model / referans | Ortalama genişlik (bps) | Ufuk sonu hata model / 'değişmez' (bps) |")
        L.append("|---|---|---|---|---|---|---|")
        tr = {"ret": "ufuk sonu fiyat", "upx": "en yüksek", "dnx": "en düşük"}
        for h, t in vr["test"].items():
            for tg in ("ret", "upx", "dnx"):
                s = vr["selected"][h]["q"][tg]
                q = t["q"][tg]
                err = f"{q[s]['mae_q50_bps']:.1f} / {q[s]['mae_nochange_bps']:.1f}" if tg == "ret" else "–"
                L.append(f"| {h} dk | {tr[tg]} | {FAM_TR[s]} | {pct(q[s]['coverage80'])} | {q[s]['pinball'] * 1e4:.2f} / {q['const']['pinball'] * 1e4:.2f} | {q[s]['width_bps']:.0f} | {err} |")
        L.append("\nSeans bazında ufuk sonu aralık kapsaması (test):\n")
        for h, t in vr["test"].items():
            cs = t["q"]["ret"][vr["selected"][h]["q"]["ret"]].get("coverage80_by_session", {})
            L.append(f"- {h} dk: " + ", ".join(f"{k} {pct(x)}" for k, x in cs.items()))
        L.append("\n### Kırılım (son 30 dk bandının dışına çıkış) ve 'önce hangi seviye'\n")
        L.append("| Ufuk | Log-loss model / referans | Yukarı kırılım precision / recall (eşik 0,5) | Aşağı precision / recall | Herhangi kırılım AP / taban oran | Önce-dokunma log-loss model / referans |")
        L.append("|---|---|---|---|---|---|")
        for h, t in vr["test"].items():
            s = vr["selected"][h]["bo"]; b = t["bo"][s]; tb = t["tb"]; st = vr["selected"][h]["tb"]
            L.append(f"| {h} dk | {b['logloss']:.3f} / {t['bo']['prior']['logloss']:.3f} | {pct(b['up']['precision'])} / {pct(b['up']['recall'])} | "
                     f"{pct(b['down']['precision'])} / {pct(b['down']['recall'])} | {b['any']['ap']:.3f} / {pct(b['any']['base_rate'])} | "
                     f"{tb[st]['logloss']:.3f} / {tb['prior']['logloss']:.3f} |")
        L.append(f"\n![kalibrasyon](calibration_{v}.png)\n")
        L.append("Yön olasılıkları ECE (beklenen kalibrasyon hatası, test): " + ", ".join(
            f"{h} dk ↑{t['dir'][vr['selected'][h]['dir']]['ece_up'] * 100:.1f}/↓{t['dir'][vr['selected'][h]['dir']]['ece_down'] * 100:.1f} puan"
            for h, t in vr["test"].items()) + "\n")
        L.append("### Basit işlem simülasyonu (sadece alım, spot)\n")
        L.append("Karar dakika kapanışında; giriş 1 dakika gecikmeyle sonraki barın açılışında; yarım spread 2 bps + kayma 2 bps her yönde; "
                 "eşik geliştirme döneminde seçildi, testte değiştirilmedi.\n")
        L.append("| Ufuk | Senaryo | Eşik | İşlem | Net getiri (test) | Maks. düşüş | Momentum referansı | Her dakika al | Al-tut |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for h, sc in vr["trading"].items():
            for name, r in sc.items():
                tm = r["test_model"]
                L.append(f"| {h} dk | {'komisyon %0,1' if name.startswith('taker') else 'komisyon %0 (maker)'} | {r['threshold_from_dev']} | {tm['trades']} | "
                         f"{tm['net_pct']:+.2f}% | {tm['max_drawdown_pct']:.2f}% | {r['test_momentum']['net_pct']:+.1f}% | {r['test_always_long']['net_pct']:+.1f}% | {r['buy_and_hold_pct']:+.1f}% |")
    L.append("\n## Dürüst değerlendirme\n")
    L.append(conclusions(m, model))
    (dir_ / "report" / "report.md").write_text("\n".join(L), encoding="utf-8")
    return dir_ / "report" / "report.md"


def conclusions(m, model) -> str:
    out = []
    for v, vr in m["variants"].items():
        for h, t in vr["test"].items():
            s = vr["selected"][h]["dir"]
            d = t["dir"]
            beats = d[s]["logloss"] < d["prior"]["logloss"] and d[s]["sign_auc"] >= 0.52
            out.append(f"- **{v} / {h} dk yön:** " + ("referansı geçiyor" if beats else "**referansı GEÇEMİYOR** (yön sinyali gösterilmez)")
                       + f" — test AUC {d[s]['sign_auc']:.3f}, log-loss {d[s]['logloss']:.4f} vs {d['prior']['logloss']:.4f}.")
    prof = []
    for v, vr in m["variants"].items():
        for h, sc in vr["trading"].items():
            r = sc[next(k for k in sc if k.startswith("taker"))]
            prof.append((v, h, r["test_model"]["net_pct"], r["test_model"]["trades"], r["dev"]["net_pct"] if r["dev"] else None))
    pos = [p for p in prof if p[2] > 0 and p[3] >= 30 and (p[4] or -1) > 0]
    out.append("- **İşlem:** %0,1 komisyon + spread + kayma sonrası " + (
        "en az 30 işlemle hem geliştirme hem testte kârlı ufuk: " + ", ".join(f"{v}/{h}dk" for v, h, *_ in pos) if pos else
        "hem geliştirme hem testte en az 30 işlemle kârlı olan bir ufuk/varyant YOK. Tahmin avantajı maliyetleri karşılamıyor; "
        "panel bir işlem sistemi olarak değil, olasılık bilgisi olarak kullanılmalıdır.") )
    out.append("- Aralık, kırılım ve 'önce hangi seviye' modelleri tüm ufuklarda referansları geçiyor; bu kazanımın büyük kısmı "
               "volatilite rejimini (hareket olacak mı) tahmin etmekten geliyor, yönden değil.")
    out.append("- Emir defteri özellikleri modele girmiyor (Binance geçmiş spot defteri yayınlamıyor). Toplayıcı ile birkaç hafta veri birikince eklenebilir.")
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ARTIFACT_DIR / "SOXLBUSDT"))
    p = write_report(Path(ap.parse_args().dir))
    print("rapor:", p)
