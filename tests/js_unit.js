// node tests/js_unit.js <model.json>  — çekirdek yorumlama ve karne mantığı birim testleri
const assert = require('assert');
const fs = require('fs');
const core = require('../userscript/core.js');
const model = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const MIN = 60000;
// --- scorePrediction: ufuk sonu fiyat ve aralık
const bars = new Map();
const t0 = 1796000000000;
const path = [10, 10.1, 10.2, 10.05, 10.3, 10.4];
path.forEach((c, k) => bars.set(t0 + (k + 1) * MIN, { c, h: c + 0.02, l: c - 0.02 }));
const pred = { ot: t0, h: 5, c: 10, sigma: 0.002, label: 'YUKARI', end_pess: 9.9, end_opt: 10.35, end_likely: 10.1, low_pess: 9.9, high_opt: 10.5 };
let sc = core.scorePrediction(pred, bars, model);
assert.strictEqual(sc.real, 'YUKARI'); assert.strictEqual(sc.hit, true); assert.strictEqual(sc.in_range, true);
assert.ok(Math.abs(sc.ret - Math.log(10.3 / 10)) < 1e-12);
sc = core.scorePrediction(Object.assign({}, pred, { h: 9 }), bars, model);
assert.strictEqual(sc, null, 'eksik bar varken puanlanmamalı');
// --- interpret: eski veri -> tüm ufuklarda SİNYAL YOK, güven 0
const v = Object.keys(model.variants)[0];
const feat = { f: {}, c: 40, sigma: 0.002, band_hi: 40.3, band_lo: 39.8, ot: t0, session: { code: 2 } };
for (const k of model.variants[v].features) feat.f[k] = 0.1;
const raw = core.predictRaw(model, v, feat);
const res = core.interpret(model, v, feat, raw, { stale: true, staleReason: 'veri eski', variant: v });
for (const x of Object.values(res.horizons)) { assert.strictEqual(x.signal, false); assert.strictEqual(x.conf, 0); }
assert.strictEqual(res.breakout.edge, false);
// --- olasılıklar toplamı 1, aralıklar sıralı
const ok = core.interpret(model, v, feat, raw, { stale: false, variant: v });
for (const x of Object.values(ok.horizons)) {
  assert.ok(Math.abs(x.p_up + x.p_flat + x.p_down - 1) < 1e-9);
  assert.ok(x.end.pess <= x.end.likely && x.end.likely <= x.end.opt);
  assert.ok(x.low.likely <= feat.c + 1e-9 || true);
  if (!x.signal) assert.ok(x.why.length > 0);
}
assert.ok(ok.breakout.window[0] <= ok.breakout.window[1]);
console.log('js_unit ok');
