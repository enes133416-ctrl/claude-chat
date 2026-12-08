// Kullanım: node tests/js_parity.js <bars.json> <model.json> <n_last> <out.json>
const fs = require('fs');
const core = require('../userscript/core.js');
const [barsPath, modelPath, nLast, outPath] = process.argv.slice(2);
const bars = JSON.parse(fs.readFileSync(barsPath, 'utf8')).map((b) => {
  for (const k of Object.keys(b)) if (b[k] === null) b[k] = NaN; return b; });
const model = JSON.parse(fs.readFileSync(modelPath, 'utf8'));
const out = [];
for (let i = bars.length - Number(nLast); i < bars.length; i++) {
  const feat = core.computeFeatures(bars, i, model.calendar);
  const rec = { ot: feat.ot, f: feat.f, c: feat.c, sigma: feat.sigma, band_hi: feat.band_hi, band_lo: feat.band_lo, pred: {} };
  for (const v of Object.keys(model.variants)) rec.pred[v] = core.predictRaw(model, v, feat);
  out.push(rec);
}
fs.writeFileSync(outPath, JSON.stringify(out, (k, v) => (typeof v === 'number' && !Number.isFinite(v) ? null : v)));
