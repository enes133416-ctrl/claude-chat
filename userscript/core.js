/* ==== core.js — SOXLB tahmin çekirdeği (saf mantık, DOM yok) ====
 * Python karşılıkları: quant/sessions.py, quant/features.py, quant/engine.py, quant/download.py (agg fonksiyonları)
 * Bu dosya hem Node (testler) hem Tampermonkey içinde çalışır. Değiştirirseniz `python -m pytest tests/test_parity.py` çalıştırın.
 */
(function (root) {
  'use strict';
  const MIN = 60000;
  const K_ZERO = 1e-35;

  // ------------------------------------------------------------------ seans
  function nthSundayUTC(year, month, n) { // month 1-12
    const d = new Date(Date.UTC(year, month - 1, 1));
    const firstSun = 1 + ((7 - d.getUTCDay()) % 7);
    return firstSun + 7 * (n - 1);
  }
  function dstBounds(year) {
    const s = Date.UTC(year, 2, nthSundayUTC(year, 3, 2), 7);
    const e = Date.UTC(year, 10, nthSundayUTC(year, 11, 1), 6);
    return [s, e];
  }
  function etOffsetMin(ts) {
    const y = new Date(ts).getUTCFullYear();
    const [s, e] = dstBounds(y);
    return (ts >= s && ts < e) ? -240 : -300;
  }
  function isoDay(ms) { return new Date(ms).toISOString().slice(0, 10); }
  const SESSION_NAMES = { 0: 'KAPALI', 1: 'PRE-MARKET', 2: 'AÇIK', 3: 'AFTER-HOURS', 4: 'HAFTA SONU', 5: 'TATİL' };
  function sessionInfo(ts, cal) {
    const off = etOffsetMin(ts);
    const etMs = ts + off * MIN;
    const etMin = Math.floor(etMs / MIN) % 1440;
    const etDayNum = Math.floor(etMs / 86400000);
    const dow = ((etDayNum + 3) % 7 + 7) % 7;  // 0 = Pazartesi
    const day = isoDay(etDayNum * 86400000);
    const hol = cal.holidays.indexOf(day) >= 0;
    const early = cal.early_closes.indexOf(day) >= 0;
    const close = early ? 780 : 960, ahEnd = early ? 1020 : 1200;
    let code = 0;
    if (etMin >= 240 && etMin < 570) code = 1;
    if (etMin >= 570 && etMin < close) code = 2;
    if (etMin >= close && etMin < ahEnd) code = 3;
    if (hol) code = 5;
    if (dow >= 5 || (dow === 4 && !hol && etMin >= ahEnd) || (dow === 4 && hol && etMin >= 1200)) code = 4;
    return { code, name: SESSION_NAMES[code], et_min: etMin, dow, dst: off === -240,
      min_to_open: (code === 0 || code === 1) && etMin < 570 ? 570 - etMin : -1 };
  }

  // ------------------------------------------------------------------ ham veri özetleri
  /** 1 sn mumlar (REST dizileri [ot,o,h,l,c,v,ct,qv,n,...]) -> dakika başına {rv1s,r10s,maxabs1s,nact} */
  function agg1sToMinute(rows) {
    const byMin = new Map();
    for (const r of rows) {
      const ot = Number(r[0]); const m = Math.floor(ot / MIN) * MIN;
      if (!byMin.has(m)) byMin.set(m, []);
      byMin.get(m).push([Math.floor((ot - m) / 1000), Number(r[1]), Number(r[4]), Number(r[8])]);
    }
    const out = new Map();
    for (const [m, arr] of byMin) {
      arr.sort((a, b) => a[0] - b[0]);
      const closes = new Array(60).fill(NaN), trades = new Array(60).fill(0);
      for (const [s, , c, n] of arr) { closes[s] = c; trades[s] = n; }
      const firstOpen = arr[0][1];
      let prev = firstOpen;
      for (let i = 0; i < 60; i++) { if (Number.isNaN(closes[i])) closes[i] = prev; prev = closes[i]; }
      let rv = 0, mx = 0, nact = 0;
      for (let i = 0; i < 60; i++) {
        const lr = Math.log(closes[i] / (i === 0 ? firstOpen : closes[i - 1]));
        rv += lr * lr; if (Math.abs(lr) > mx) mx = Math.abs(lr);
        if (trades[i] > 0) nact++;
      }
      out.set(m, { rv1s: rv, r10s: Math.log(closes[59] / closes[49]), maxabs1s: mx, nact, complete: arr.length >= 60 });
    }
    return out;
  }
  /** aggTrades (REST nesneleri {a,p,q,T,m}) -> dakika başına {bigbuy,bigsell,ntr} */
  function aggTradesToMinute(trades, bigUsd) {
    const out = new Map();
    for (const t of trades) {
      const m = Math.floor(Number(t.T) / MIN) * MIN;
      const notional = Number(t.p) * Number(t.q);
      if (!out.has(m)) out.set(m, { bigbuy: 0, bigsell: 0, ntr: 0 });
      const o = out.get(m); o.ntr++;
      if (notional >= bigUsd) { if (t.m) o.bigsell += notional; else o.bigbuy += notional; }
    }
    return out;
  }

  // ------------------------------------------------------------------ özellikler
  const SPOT_FEATURES = ['r1', 'r2', 'r5', 'r15', 'r60', 'r240', 'r1440', 'z1', 'z5', 'z15', 'z60',
    'sd30', 'sd240', 'sd1440', 'volratio', 'rng30', 'pos30', 'pos240', 'pos1440', 'dh240', 'dl240', 'dh1440', 'dl1440',
    'ma7', 'ma25', 'ma99', 'ma1440', 'vw60', 'vw240', 'vw1440', 'clv', 'lqv', 'va1', 'va5', 'va30', 'na5',
    'ofi1', 'ofi5', 'ofi15', 'ofi60', 'bti5', 'bti15', 'bti60', 'big15', 'rvr', 'rv5', 'r10s', 'mx1s', 'nact', 'nact5',
    'bt1', 'bt5', 'bt15', 'bt60', 'sess', 'et_min', 'dow'];
  const FUT_FEATURES = ['basis', 'dbasis5', 'basisdev30', 'fr1', 'fr5', 'fr15', 'fofi1', 'fofi5', 'fva5'];
  const LOOKBACK = 1446;

  function num(x) { return (x === null || x === undefined) ? NaN : Number(x); }
  // pencere fonksiyonları: [i-n+1, i] aralığında; herhangi biri NaN ise NaN (pandas min_periods=n)
  function wsum(a, i, n) { if (i - n + 1 < 0) return NaN; let s = 0; for (let k = i - n + 1; k <= i; k++) { const v = a[k]; if (Number.isNaN(v)) return NaN; s += v; } return s; }
  function wmean(a, i, n) { const s = wsum(a, i, n); return s / n; }
  function wstd(a, i, n) {
    const m = wmean(a, i, n); if (Number.isNaN(m)) return NaN;
    let s = 0; for (let k = i - n + 1; k <= i; k++) { const d = a[k] - m; s += d * d; } return Math.sqrt(s / n);
  }
  function wmax(a, i, n) { if (i - n + 1 < 0) return NaN; let m = -Infinity; for (let k = i - n + 1; k <= i; k++) { if (Number.isNaN(a[k])) return NaN; if (a[k] > m) m = a[k]; } return m; }
  function wmin(a, i, n) { if (i - n + 1 < 0) return NaN; let m = Infinity; for (let k = i - n + 1; k <= i; k++) { if (Number.isNaN(a[k])) return NaN; if (a[k] < m) m = a[k]; } return m; }
  function lagLog(a, i, k) { return i - k < 0 ? NaN : Math.log(a[i] / a[i - k]); }
  function sdiv(nu, den, fb) { if (Number.isNaN(den)) return NaN; return den > 0 ? nu / den : fb; }

  /** bars: dakika barları (artan, eksiksiz). i: hesaplanacak bar (kapanmış). Dönen: özellik sözlüğü. */
  function computeFeatures(bars, i, cal) {
    const col = (k) => bars.map((b) => num(b[k]));
    const lo0 = Math.max(0, i - LOOKBACK - 2);
    const B = bars.slice(lo0, i + 1); const j = B.length - 1;
    const g = (k) => B.map((b) => num(b[k]));
    const c = g('c'), h = g('h'), l = g('l'), o = g('o'), qv = g('qv'), v = g('v'), n = g('n'), tbq = g('tbqv');
    const lr = c.map((x, k) => (k === 0 ? NaN : Math.log(x / c[k - 1])));
    const f = {};
    for (const k of [1, 2, 5, 15, 60, 240, 1440]) f['r' + k] = lagLog(c, j, k);
    const sd30 = wstd(lr, j, 30), sd240 = wstd(lr, j, 240), sd1440 = wstd(lr, j, 1440);
    const s = Math.max(sd240, 1e-5);
    for (const k of [1, 5, 15, 60]) f['z' + k] = f['r' + k] / (s * Math.sqrt(k));
    f.sd30 = sd30; f.sd240 = sd240; f.sd1440 = sd1440; f.volratio = sd30 / s;
    const hh30 = wmax(h, j, 30), ll30 = wmin(l, j, 30);
    f.rng30 = Math.log(hh30 / ll30) / (s * Math.sqrt(30));
    for (const N of [30, 240, 1440]) {
      const hh = wmax(h, j, N), ll = wmin(l, j, N), w = hh - ll;
      f['pos' + N] = sdiv(c[j] - ll, w, 0.5);
      if (N !== 30) { f['dh' + N] = Math.log(hh / c[j]) / s; f['dl' + N] = Math.log(c[j] / ll) / s; }
    }
    for (const N of [7, 25, 99, 1440]) f['ma' + N] = Math.log(c[j] / wmean(c, j, N)) / s;
    for (const N of [60, 240, 1440]) {
      const sq = wsum(qv, j, N), sv = wsum(v, j, N);
      const vw = sdiv(sq, sv, c[j]);
      f['vw' + N] = Math.log(c[j] / vw) / s;
    }
    f.clv = sdiv((c[j] - l[j]) - (h[j] - c[j]), h[j] - l[j], 0.0);
    const mq = wmean(qv, j, 1440);
    f.lqv = Math.log1p(qv[j]);
    f.va1 = Math.log((qv[j] + 1) / (mq + 1));
    f.va5 = Math.log((wmean(qv, j, 5) + 1) / (mq + 1));
    f.va30 = Math.log((wmean(qv, j, 30) + 1) / (mq + 1));
    const mn = wmean(n, j, 1440);
    f.na5 = Math.log((wmean(n, j, 5) + 1) / (mn + 1));
    for (const k of [1, 5, 15, 60]) { const sq = wsum(qv, j, k), st = wsum(tbq, j, k); f['ofi' + k] = (2 * st - sq) / (sq + 1.0); }
    const bb = g('bigbuy'), bs = g('bigsell');
    for (const k of [5, 15, 60]) f['bti' + k] = (wsum(bb, j, k) - wsum(bs, j, k)) / (wsum(qv, j, k) + 1.0);
    f.big15 = (wsum(bb, j, 15) + wsum(bs, j, 15)) / (wsum(qv, j, 15) + 1.0);
    const rv = g('rv1s');
    f.rvr = Math.sqrt(rv[j]) / s;
    f.rv5 = Math.sqrt(wmean(rv, j, 5)) / s;
    f.r10s = num(B[j].r10s) / s;
    f.mx1s = num(B[j].maxabs1s) / s;
    const na = g('nact');
    f.nact = na[j]; f.nact5 = wmean(na, j, 5);
    const rc = g('ref_c');
    for (const k of [1, 5, 15, 60]) f['bt' + k] = lagLog(rc, j, k);
    const si = sessionInfo(num(B[j].ot) + MIN, cal);
    f.sess = si.code; f.et_min = si.et_min; f.dow = si.dow;
    const fc = g('fut_c');
    const basis = fc.map((x, k) => Math.log(x / c[k]) * 1e4);
    f.basis = basis[j];
    f.dbasis5 = j - 5 < 0 ? NaN : basis[j] - basis[j - 5];
    f.basisdev30 = basis[j] - wmean(basis, j, 30);
    for (const k of [1, 5, 15]) f['fr' + k] = lagLog(fc, j, k) / (s * Math.sqrt(k));
    const fq = g('fut_qv'), ft = g('fut_tbqv');
    for (const k of [1, 5]) { const sq = wsum(fq, j, k), st = wsum(ft, j, k); f['fofi' + k] = (2 * st - sq) / (sq + 1.0); }
    f.fva5 = Math.log((wmean(fq, j, 5) + 1) / (wmean(fq, j, 1440) + 1));
    return { f, c: c[j], sigma: s, band_hi: hh30, band_lo: ll30, ot: num(B[j].ot), session: si };
  }

  // ------------------------------------------------------------------ model motoru
  function treePredict(t, x) {
    let nd = 0;
    while (t.f[nd] >= 0) {
      let v = x[t.f[nd]];
      const xx = t.x[nd], m = xx % 3, dl = xx >= 3;
      const isnan = Number.isNaN(v);
      if (isnan && m !== 2) v = 0.0;
      let left;
      if ((m === 1 && Math.abs(v) <= K_ZERO) || (m === 2 && isnan)) left = dl; else left = v <= t.t[nd];
      nd = left ? nd + 1 : t.r[nd];
    }
    return t.v[nd];
  }
  function gbdtRaw(p, x) {
    const out = new Array(p.K).fill(0);
    for (let i = 0; i < p.trees.length; i++) out[i % p.K] += treePredict(p.trees[i], x);
    return out;
  }
  function softmax(z) { const m = Math.max(...z); const e = z.map((v) => Math.exp(v - m)); const s = e.reduce((a, b) => a + b, 0); return e.map((v) => v / s); }
  function sigmoid(z) { return 1 / (1 + Math.exp(-z)); }
  /** numpy.interp ile aynı */
  function interp(x, xs, ys) {
    const n = xs.length;
    if (Number.isNaN(x)) return NaN;
    if (x <= xs[0]) return ys[0];
    if (x >= xs[n - 1]) return ys[n - 1];
    let lo = 0, hi = n - 1;
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] <= x) lo = mid; else hi = mid; }
    const dx = xs[hi] - xs[lo];
    if (dx === 0) return ys[hi];
    return ys[lo] + (x - xs[lo]) * (ys[hi] - ys[lo]) / dx;
  }
  function applyCal(P, cal) {
    if (!cal) return P;
    const Q = cal.map((c, k) => interp(P[k], c.x, c.y));
    if (Q.length === 1) return [Math.min(1, Math.max(0, Q[0]))];
    const s = Q.reduce((a, b) => a + b, 0);
    if (s <= 1e-12) return P;
    return Q.map((v) => v / s);
  }
  function searchRight(edges, x) { let k = 0; while (k < edges.length && edges[k] <= x) k++; return k; }
  function predictClass(p, x) {
    let P;
    if (p.type === 'prior') P = p.p.slice();
    else if (p.type === 'bins') { const v = x[p.feat]; P = p.p[searchRight(p.edges, Number.isNaN(v) ? 0 : v)].slice(); }
    else if (p.type === 'logit') {
      const z = p.feats.map((fi, k) => { let v = (x[fi] - p.mean[k]) / p.scale[k]; if (Number.isNaN(v)) v = 0; return Math.min(p.clip, Math.max(-p.clip, v)); });
      const S = p.W.map((w, r) => w.reduce((a, wk, k) => a + wk * z[k], 0) + p.b[r]);
      P = S.length > 1 ? softmax(S) : [sigmoid(S[0])];
    } else if (p.type === 'gbdt') {
      const S = gbdtRaw(p, x);
      P = p.obj === 'binary' ? [sigmoid(S[0])] : softmax(S);
    } else throw new Error('bilinmeyen tip ' + p.type);
    return applyCal(P, p.cal);
  }
  function predictQuant(p, x) {
    const y = p.type === 'const' ? p.v : gbdtRaw(p, x)[0];
    return y + (p.shift || 0);
  }
  const QS = ['0.1', '0.5', '0.9'];
  /** Tüm ufuklar için ham model çıktıları (Python engine.predict_bundle ile aynı). */
  function predictRaw(model, variant, feat) {
    const V = model.variants[variant];
    const x = V.features.map((k) => num(feat.f[k]));
    const out = {};
    for (const hs of Object.keys(V.heads)) {
      const h = Number(hs), head = V.heads[hs];
      const scale = feat.sigma * Math.sqrt(h);
      const r = { dir: predictClass(head.dir, x), tb: predictClass(head.tb, x), bo: predictClass(head.bo, x), q: {} };
      for (const tgt of ['ret', 'upx', 'dnx']) {
        r.q[tgt] = QS.map((a) => predictQuant(head.q[tgt][a], x) * scale).sort((a, b) => a - b);
      }
      const fu = predictClass(head.fake, x.concat([1])); const fd = predictClass(head.fake, x.concat([-1]));
      r.fake_up = fu[fu.length - 1]; r.fake_dn = fd[fd.length - 1];
      const bar = Math.max(model.tb_k * scale, model.tick / feat.c);
      r.tb_up = feat.c * Math.exp(bar); r.tb_dn = feat.c * Math.exp(-bar);
      r.trig_up = feat.band_hi + model.tick; r.trig_dn = feat.band_lo - model.tick;
      out[h] = r;
    }
    return out;
  }

  // ------------------------------------------------------------------ yorumlama (panel için)
  function clamp(x, a, b) { return Math.min(b, Math.max(a, x)); }
  /**
   * ctx: {stale:bool, staleReason:str, variant:'full'|'spot'}
   * Dönen: ufuk başına özet + kırılım kutusu. Avantaj yoksa veya veri eskiyse 'SİNYAL YOK'.
   */
  function interpret(model, variant, feat, raw, ctx) {
    const V = model.variants[variant];
    const res = { horizons: {}, breakout: null, variant, c: feat.c, ot: feat.ot };
    const c = feat.c, tick = model.tick;
    const width = feat.band_hi - feat.band_lo, mid = (feat.band_hi + feat.band_lo) / 2;
    const cum = [];
    for (const hs of Object.keys(raw)) {
      const h = Number(hs), r = raw[hs], sk = V.heads[hs].skill || {};
      const [pd, pf, pu] = r.dir;
      const prior = sk.prior_dir || [1 / 3, 1 / 3, 1 / 3];
      const probs = [pd, pf, pu];
      const best = probs.indexOf(Math.max(pd, pf, pu));
      const label = best === 2 ? 'YUKARI' : (best === 0 ? 'AŞAĞI' : 'YATAY');
      // güven: seçilen sınıfın olasılığının taban orana göre fazlası x modelin geçmiş becerisi
      const strength = clamp((probs[best] - prior[best]) / Math.max(1e-6, 1 - prior[best]), 0, 1);
      const skillRaw = Math.min(sk.wf_dir_skill || 0, sk.test_dir_skill === undefined ? 1 : sk.test_dir_skill);
      const skill = clamp(skillRaw / 0.04, 0, 1);
      let conf = Math.round(100 * Math.sqrt(strength * skill));
      let signal = true, why = '';
      if (ctx.stale) { signal = false; why = ctx.staleReason || 'veri eski'; conf = 0; }
      else if (best !== 1 && !sk.edge_dir) { signal = false; why = 'geçmiş testte yön avantajı yok'; conf = 0; }
      else if (best === 1 && !(skillRaw > 0)) { signal = false; why = 'geçmiş testte avantaj yok'; conf = 0; }
      else if (conf < 15) { signal = false; why = 'zayıf olasılık'; }
      const px = (lr) => c * Math.exp(lr);
      const [r10, r50, r90] = r.q.ret, [u10, u50, u90] = r.q.upx, [d10, d50, d90] = r.q.dnx;
      const pStay = r.bo[1];
      res.horizons[h] = {
        h, p_up: pu, p_flat: pf, p_down: pd, label, signal, why, conf,
        end: { likely: px(r50), pess: px(r10), opt: px(r90) },
        low: { likely: px(d50), pess: px(d10), opt: px(Math.max(d90, d50)) },
        high: { likely: px(u50), pess: px(Math.min(u10, u50)), opt: px(u90) },
        band: { lo: feat.band_lo, hi: feat.band_hi, p_stay: pStay },
        first_touch: { up: r.tb_up, dn: r.tb_dn, p_up_first: r.tb[2], p_dn_first: r.tb[0], p_none: r.tb[1] },
        bo: { p_up: r.bo[2], p_dn: r.bo[0], fake_up: r.fake_up, fake_dn: r.fake_dn },
      };
      cum.push([h, r.bo[0] + r.bo[2], r.bo[2], r.bo[0]]);
    }
    // kırılım kutusu: en uzun ufka göre; zaman penceresi kümülatif olasılıklardan
    cum.sort((a, b) => a[0] - b[0]);
    for (let k = 1; k < cum.length; k++) cum[k][1] = Math.max(cum[k][1], cum[k - 1][1]);
    const last = cum[cum.length - 1];
    if (last) {
      const H = last[0], pAny = last[1], up = last[2] >= last[3];
      const tAt = (frac) => {
        const target = frac * pAny; let pt = [0, 0];
        for (const [hh, p] of cum) { if (p >= target) { const t0 = pt[0], p0 = pt[1]; return p === p0 ? hh : t0 + (target - p0) * (hh - t0) / (p - p0); } pt = [hh, p]; }
        return H;
      };
      const hd = res.horizons[H], emp = (model.empirical || {})[String(H)] || {};
      const sk = V.heads[String(H)].skill || {};
      const trig = up ? feat.band_hi + tick : feat.band_lo - tick, sgn = up ? 1 : -1;
      res.breakout = {
        horizon: H, p: pAny, dir: up ? 'YUKARI' : 'AŞAĞI', p_dir: up ? last[2] : last[3],
        trigger: trig, t1: trig + sgn * model.t1_w * width, t2: trig + sgn * model.t2_w * width,
        invalid: mid, fake: up ? hd.bo.fake_up : hd.bo.fake_dn,
        window: [Math.max(0, tAt(0.25)), tAt(0.75)],
        p_t1_first: emp.p_t1_first, p_inval_first: emp.p_inval_first, p_reach_t2: emp.p_reach_t2,
        base_rate: emp.base_rate, edge: !!sk.edge_bo && !ctx.stale,
      };
    }
    return res;
  }

  /** Süresi dolan tahmini gerçekleşenle karşılaştır. bars: dakika barları (Map ot->bar veya dizi). */
  function scorePrediction(pred, barsByOt, model) {
    const end = pred.ot + pred.h * MIN;
    const b = barsByOt.get(end);
    if (!b) return null;
    let hi = -Infinity, lo = Infinity;
    for (let k = 1; k <= pred.h; k++) { const x = barsByOt.get(pred.ot + k * MIN); if (!x) return null; hi = Math.max(hi, x.h); lo = Math.min(lo, x.l); }
    const ret = Math.log(b.c / pred.c);
    const thr = Math.max(model.dir_k * pred.sigma * Math.sqrt(pred.h), model.tick / pred.c);
    const real = ret > thr ? 'YUKARI' : (ret < -thr ? 'AŞAĞI' : 'YATAY');
    return { real, ret, hit: pred.label === real, in_range: b.c >= pred.end_pess && b.c <= pred.end_opt,
      lo_ok: lo >= pred.low_pess, hi_ok: hi <= pred.high_opt, err_bps: Math.abs(b.c / pred.end_likely - 1) * 1e4 };
  }

  const API = { sessionInfo, etOffsetMin, agg1sToMinute, aggTradesToMinute, computeFeatures, treePredict, predictClass,
    predictQuant, predictRaw, interpret, scorePrediction, interp, SPOT_FEATURES, FUT_FEATURES, LOOKBACK, SESSION_NAMES };
  if (typeof module !== 'undefined' && module.exports) module.exports = API; else root.SoxCore = API;
})(typeof window !== 'undefined' ? window : globalThis);
