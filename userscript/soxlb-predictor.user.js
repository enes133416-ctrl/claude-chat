// ==UserScript==
// @name         SOXLB Tahmin Paneli (sadece analiz)
// @namespace    https://github.com/enes133416-ctrl/claude-chat
// @version      1.2.0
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
// @updateURL    https://raw.githubusercontent.com/enes133416-ctrl/claude-chat/main/userscript/soxlb-predictor.user.js
// @downloadURL  https://raw.githubusercontent.com/enes133416-ctrl/claude-chat/main/userscript/soxlb-predictor.user.js
// ==/UserScript==
/* Bu dosya tools/build_userscript.py ile üretilir. Düzenlemeyi core.js / ui.js üzerinde yapın. */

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

/* ==== ui.js — Tampermonkey paneli: veri toplama, tahmin, kayıt, karne, uyarılar ====
 * SADECE ANALİZ: emir göndermez, API anahtarı istemez, hesabınıza erişmez.
 */
(function () {
  'use strict';
  const C = (typeof SoxCore !== 'undefined') ? SoxCore : window.SoxCore;
  const MIN = 60000;
  const REPO = 'enes133416-ctrl/claude-chat';
  const DEFAULTS = {
    symbol: 'SOXLBUSDT', futSymbol: 'SOXLUSDT', refSymbol: 'BTCUSDT',
    modelUrl: `https://github.com/${REPO}/releases/download/model-{SYMBOL}/model.json.gz`,
    alertProb: 0.6, sound: true, desktop: true, useWs: true,
    bookLevels: 15, bookStep: 0.01, bookScale: 'lin',
  };
  const BOOT_URLS = [`https://raw.githubusercontent.com/${REPO}/main/model/{SYMBOL}/model.json.gz`,
    `https://raw.githubusercontent.com/${REPO}/claude/amazing-goodall-uy9aen/model/{SYMBOL}/model.json.gz`];
  const REST = 'https://data-api.binance.vision/api/v3';
  const FAPI = 'https://fapi.binance.com/fapi/v1';
  const WS_HOSTS = ['wss://data-stream.binance.vision/stream?streams=', 'wss://stream.binance.com:9443/stream?streams='];

  // ---------------------------------------------------------------- yardımcılar
  const gmGet = (k, d) => { try { const v = GM_getValue(k); return v === undefined ? d : v; } catch (e) { return d; } };
  const gmSet = (k, v) => { try { GM_setValue(k, v); } catch (e) { /* yok say */ } };
  let S = Object.assign({}, DEFAULTS, gmGet('sox_settings', {}));
  const now = () => Date.now();
  const fmt = (x, d = 2) => (x === null || x === undefined || !Number.isFinite(x)) ? '–' : x.toFixed(d);
  const pct = (x) => (Number.isFinite(x) ? Math.round(x * 100) + '%' : '–');

  function xhr(url, opts = {}) {
    return new Promise((resolve, reject) => {
      GM_xmlhttpRequest({
        method: 'GET', url, timeout: opts.timeout || 15000, responseType: opts.binary ? 'arraybuffer' : 'text',
        onload: (r) => {
          if (r.status >= 200 && r.status < 300) {
            if (opts.binary) resolve(r.response);
            else { try { resolve(JSON.parse(r.responseText)); } catch (e) { reject(new Error('JSON hatası')); } }
          } else reject(new Error('HTTP ' + r.status));
        },
        onerror: () => reject(new Error('ağ hatası')), ontimeout: () => reject(new Error('zaman aşımı')),
      });
    });
  }

  // ---------------------------------------------------------------- durum
  const st = {
    model: null, modelInfo: '', bars: new Map(), ref: new Map(), fut: new Map(), micro: new Map(), big: new Map(),
    aggLastId: null, aggThrough: 0, futOK: null, futErr: '', lastRestOk: 0, lastErr: '', lastPred: null,
    book: { bids: new Map(), asks: new Map(), lastUpdateId: 0, synced: false, buffer: [] },
    flow: [], trades: [], ws: null, wsHostIdx: 0, wsLast: 0, wsState: 'kapalı', lastPrice: NaN,
    alertedAt: 0, crossAlertedAt: 0, selH: 5, busy: false,
    tape: [], tapeIds: new Set(), bookPrev: new Map(), bookFlash: new Map(),
  };
  const LOGKEY = () => 'sox_log_' + S.symbol;

  // ---------------------------------------------------------------- model
  async function gunzip(buf) {
    const u8 = new Uint8Array(buf);
    if (u8[0] !== 0x1f || u8[1] !== 0x8b) return new TextDecoder().decode(u8);
    const ds = new DecompressionStream('gzip');
    const txt = await new Response(new Blob([u8]).stream().pipeThrough(ds)).text();
    return txt;
  }
  async function loadModel(force) {
    const key = 'sox_model_' + S.symbol;
    const cached = gmGet(key, null);
    if (cached && !force && now() - cached.fetched < 6 * 3600 * 1000) { setModel(JSON.parse(cached.json), 'önbellek'); return; }
    // 1) Releases (günlük eğitimin yayını)  2) depodaki başlangıç modeli (Releases henüz yoksa)
    const urls = [S.modelUrl.replace('{SYMBOL}', S.symbol)].concat(BOOT_URLS.map((u) => u.replace('{SYMBOL}', S.symbol)));
    let lastErr = '';
    for (const url of urls) {
      try {
        const buf = await xhr(url, { binary: true, timeout: 60000 });
        const txt = await gunzip(buf);
        const m = JSON.parse(txt);
        gmSet(key, { fetched: now(), json: txt });
        setModel(m, url === urls[0] ? 'indirildi' : 'depodaki başlangıç modeli');
        return;
      } catch (e) { lastErr = e.message; }
    }
    if (cached) setModel(JSON.parse(cached.json), 'önbellek (indirme hatası: ' + lastErr + ')');
    else { st.model = null; st.modelInfo = 'Model indirilemedi: ' + lastErr; }
  }
  function setModel(m, how) {
    if (m.symbol && m.symbol !== S.symbol) { st.model = null; st.modelInfo = `Bu sembol (${S.symbol}) için model yok`; return; }
    st.model = m; st.modelInfo = `model ${String(m.data_end || '').slice(0, 10)} (${how})`;
  }

  // ---------------------------------------------------------------- veri
  function putKlines(map, rows, kind) {
    for (const r of rows) {
      const ot = Number(r[0]);
      if (kind === 'spot') map.set(ot, { ot, o: +r[1], h: +r[2], l: +r[3], c: +r[4], v: +r[5], qv: +r[7], n: +r[8], tbqv: +r[10], ct: +r[6] });
      else if (kind === 'ref') map.set(ot, { c: +r[4], ct: +r[6] });
      else map.set(ot, { c: +r[4], qv: +r[7], tbqv: +r[10], n: +r[8], ct: +r[6] });
    }
  }
  function trim(map, keep) { if (map.size <= keep) return; const ks = [...map.keys()].sort((a, b) => a - b); for (let i = 0; i < ks.length - keep; i++) map.delete(ks[i]); }

  async function fetchSpot(initial) {
    const sym = S.symbol;
    if (initial) {
      const a = await xhr(`${REST}/klines?symbol=${sym}&interval=1m&limit=1000`);
      const b = await xhr(`${REST}/klines?symbol=${sym}&interval=1m&endTime=${a[0][0] - 1}&limit=600`);
      putKlines(st.bars, b, 'spot'); putKlines(st.bars, a, 'spot');
    } else putKlines(st.bars, await xhr(`${REST}/klines?symbol=${sym}&interval=1m&limit=5`), 'spot');
    trim(st.bars, 1700);
    const ref = await xhr(`${REST}/klines?symbol=${S.refSymbol}&interval=1m&limit=${initial ? 120 : 5}`);
    putKlines(st.ref, ref, 'ref'); trim(st.ref, 200);
    // 1 sn mumlar: son ~6 dakika (rv5, nact5 için)
    const startMin = Math.floor(now() / MIN) * MIN - 6 * MIN;
    const s1 = await xhr(`${REST}/klines?symbol=${sym}&interval=1s&startTime=${startMin}&limit=1000`);
    for (const [m, v] of C.agg1sToMinute(s1)) st.micro.set(m, v);
    trim(st.micro, 30);
    await fetchAggTrades(initial);
    st.lastRestOk = now();
  }
  async function fetchAggTrades(initial) {
    const big = (st.model && st.model.big_trade_usd) || 5000;
    let trades = [];
    if (initial || st.aggLastId === null) {
      st.big.clear();
      const start = Math.floor(now() / MIN) * MIN - 62 * MIN;
      let page = await xhr(`${REST}/aggTrades?symbol=${S.symbol}&startTime=${start}&endTime=${start + 3600000 - 1}&limit=1000`);
      trades = trades.concat(page);
      while (page.length === 1000) { page = await xhr(`${REST}/aggTrades?symbol=${S.symbol}&fromId=${page[999].a + 1}&limit=1000`); trades = trades.concat(page); }
      st.aggFrom = start;
    } else {
      let page; let guard = 0;
      do { page = await xhr(`${REST}/aggTrades?symbol=${S.symbol}&fromId=${st.aggLastId + 1}&limit=1000`); trades = trades.concat(page); st.aggLastId = page.length ? page[page.length - 1].a : st.aggLastId; } while (page.length === 1000 && ++guard < 20);
    }
    if (trades.length) st.aggLastId = trades[trades.length - 1].a;
    const agg = C.aggTradesToMinute(trades, big);
    for (const [m, v] of agg) {
      const o = st.big.get(m) || { bigbuy: 0, bigsell: 0, ntr: 0 };
      o.bigbuy += v.bigbuy; o.bigsell += v.bigsell; o.ntr += v.ntr; st.big.set(m, o);
    }
    st.aggThrough = now() - 1500;   // bu ana kadar olan işlemler alındı (küçük güvenlik payı)
    trim(st.big, 120);
  }
  async function fetchFut(initial) {
    if (!S.futSymbol) { st.futOK = false; st.futErr = 'kapalı (ayar)'; return; }
    try {
      const rows = await xhr(`${FAPI}/klines?symbol=${S.futSymbol}&interval=1m&limit=${initial ? 1500 : 5}`);
      putKlines(st.fut, rows, 'fut'); trim(st.fut, 1700); st.futOK = true; st.futErr = '';
    } catch (e) { st.futOK = false; st.futErr = e.message; }
  }

  /** Kapanmış dakika M için tüm kaynaklar hazır mı? Hazırsa birleşik bar dizisi döner. */
  function buildBars(M) {
    const ks = [...st.bars.keys()].sort((a, b) => a - b);
    if (!ks.length) return null;
    const out = [];
    let prev = null;
    for (let t = Math.max(ks[0], M - (C.LOOKBACK + 5) * MIN); t <= M; t += MIN) {
      let b = st.bars.get(t);
      if (!b) { if (!prev) continue; b = { ot: t, o: prev.c, h: prev.c, l: prev.c, c: prev.c, v: 0, qv: 0, n: 0, tbqv: 0 }; }
      const r = st.ref.get(t), f = st.fut.get(t), mi = st.micro.get(t), bg = st.big.get(t);
      const inAgg = st.aggFrom !== undefined && t >= st.aggFrom;
      out.push(Object.assign({}, b, {
        ref_c: r ? r.c : (prev ? prev.ref_c : NaN),
        fut_c: f ? f.c : NaN, fut_qv: f ? f.qv : NaN, fut_tbqv: f ? f.tbqv : NaN,
        rv1s: mi ? mi.rv1s : NaN, r10s: mi ? mi.r10s : NaN, maxabs1s: mi ? mi.maxabs1s : NaN, nact: mi ? mi.nact : NaN,
        bigbuy: bg ? bg.bigbuy : (inAgg ? 0 : NaN), bigsell: bg ? bg.bigsell : (inAgg ? 0 : NaN),
      }));
      prev = out[out.length - 1];
    }
    const last = out[out.length - 1];
    if (!last || last.ot !== M) return null;
    return out;
  }

  // ---------------------------------------------------------------- tahmin döngüsü
  async function cycle(initial) {
    if (st.busy) return; st.busy = true;
    try {
      await Promise.all([fetchSpot(initial), fetchFut(initial)]);
      st.lastErr = '';
      const M = Math.floor(now() / MIN) * MIN - MIN;          // son kapanmış dakika
      const bars = buildBars(M);
      if (!st.model) { render(); return; }
      if (!bars || bars.length < C.LOOKBACK) { st.lastErr = 'yetersiz geçmiş veri'; render(); return; }
      const lastBar = bars[bars.length - 1];
      const missing = [];
      if (!(st.micro.get(M) && st.micro.get(M).complete)) missing.push('1sn mum');
      if (st.aggThrough < M + MIN) missing.push('işlemler');
      const variant = (st.futOK && st.fut.has(M) && st.model.variants.full) ? 'full' : 'spot';
      const feat = C.computeFeatures(bars, bars.length - 1, st.model.calendar);
      const raw = C.predictRaw(st.model, variant, feat);
      const stale = !Number.isFinite(lastBar.c) || now() - (M + MIN) > 150000 || missing.length > 0;
      const ctx = { stale, staleReason: missing.length ? 'eksik: ' + missing.join(', ') : 'veri eski', variant };
      const res = C.interpret(st.model, variant, feat, raw, ctx);
      res.made = now(); res.session = feat.session;
      st.lastPred = res;
      logPrediction(res, feat);
      scoreLog();
      maybeAlert(res);
    } catch (e) {
      st.lastErr = e.message || String(e);
    } finally { st.busy = false; render(); }
  }

  // ---------------------------------------------------------------- kayıt ve karne
  function logPrediction(res, feat) {
    const log = gmGet(LOGKEY(), []);
    if (log.length && log[log.length - 1].ot === res.ot + MIN) return;
    for (const h of Object.keys(res.horizons)) {
      const x = res.horizons[h];
      log.push({ ot: res.ot + MIN, h: Number(h), c: res.c, sigma: feat.sigma, label: x.label, signal: x.signal, conf: x.conf,
        p: [x.p_down, x.p_flat, x.p_up], end_likely: x.end.likely, end_pess: x.end.pess, end_opt: x.end.opt,
        low_pess: x.low.pess, high_opt: x.high.opt, variant: res.variant, t: new Date(res.ot + MIN).toISOString() });
    }
    // not: ot = kararın verildiği an (bar kapanışı); sonuç bar ot'ları ot..ot+h-1 dakika
    while (log.length > 4000) log.shift();
    gmSet(LOGKEY(), log);
  }
  function scoreLog() {
    if (!st.model) return;
    const log = gmGet(LOGKEY(), []);
    const byOt = new Map();
    for (const [ot, b] of st.bars) byOt.set(ot + MIN, b);   // anahtar = barın kapanış anı
    let changed = false;
    for (const p of log) {
      if (p.score) continue;
      const end = p.ot + p.h * MIN;
      if (now() < end + 5000) continue;
      const sc = C.scorePrediction(Object.assign({}, p, { ot: p.ot }), byOt, st.model);
      if (sc) { p.score = sc; changed = true; } else if (now() - end > 3 * 3600 * 1000) { p.score = { lost: true }; changed = true; }
    }
    if (changed) gmSet(LOGKEY(), log);
  }
  function scorecard() {
    const log = gmGet(LOGKEY(), []);
    const out = {};
    for (const h of [1, 5, 10, 20]) {
      const all = log.filter((p) => p.h === h && p.score && !p.score.lost);
      const sig = all.filter((p) => p.signal && p.label !== 'YATAY').slice(-100);
      const last = all.slice(-100);
      out[h] = { n: sig.length, hit: sig.length ? sig.filter((p) => p.score.hit).length / sig.length : NaN,
        cov: last.length ? last.filter((p) => p.score.in_range).length / last.length : NaN, nall: last.length,
        err: last.length ? last.reduce((a, p) => a + p.score.err_bps, 0) / last.length : NaN };
    }
    return out;
  }

  // ---------------------------------------------------------------- uyarılar
  function beep() {
    if (!S.sound) return;
    try { const a = new (window.AudioContext || window.webkitAudioContext)(); const o = a.createOscillator(); const g = a.createGain();
      o.connect(g); g.connect(a.destination); o.frequency.value = 880; g.gain.value = 0.08; o.start(); setTimeout(() => { o.frequency.value = 1320; }, 150); setTimeout(() => { o.stop(); a.close(); }, 320); } catch (e) { /* */ }
  }
  function notify(title, text) {
    beep();
    if (S.desktop) { try { GM_notification({ title, text, timeout: 8000 }); } catch (e) { /* */ } }
  }
  function maybeAlert(res) {
    const b = res.breakout;
    if (!b || !b.edge) return;
    if (b.p >= S.alertProb && now() - st.alertedAt > 10 * MIN) {
      st.alertedAt = now();
      notify(`${S.symbol} kırılım olasılığı ${pct(b.p)} (${b.dir})`, `Tetik ${fmt(b.trigger)} · pencere ${fmt(b.window[0], 0)}-${fmt(b.window[1], 0)} dk · H1 ${fmt(b.t1)} · sahte ${pct(b.fake)}`);
    }
  }
  function checkCross(price) {
    const r = st.lastPred; if (!r || !r.breakout || !r.breakout.edge || now() - r.made > 2 * MIN) return;
    const b = r.breakout;
    const crossed = b.dir === 'YUKARI' ? price >= b.trigger : price <= b.trigger;
    if (crossed && b.p >= S.alertProb * 0.75 && now() - st.crossAlertedAt > 10 * MIN) {
      st.crossAlertedAt = now();
      notify(`${S.symbol} tetik geçildi: ${fmt(price)}`, `${b.dir} kırılım · H1 ${fmt(b.t1)} H2 ${fmt(b.t2)} · geçersiz ${fmt(b.invalid)}`);
    }
  }

  // ---------------------------------------------------------------- emir defteri (WebSocket, yedek: REST)
  function connectWs() {
    if (!S.useWs) { pollDepth(); return; }
    const sym = S.symbol.toLowerCase();
    const url = WS_HOSTS[st.wsHostIdx % WS_HOSTS.length] + `${sym}@depth@100ms/${sym}@aggTrade/${sym}@bookTicker`;
    let ws;
    const fallback = () => { st.wsState = 'WS engelli (sayfa güvenliği) → REST yoklama'; pollDepth(); };
    try { ws = new WebSocket(url); } catch (e) {
      // Binance sayfasının güvenlik kuralı (CSP) WebSocket'i engelleyebilir -> diğer adresi dene, olmazsa REST
      st.wsHostIdx++;
      if (st.wsHostIdx >= WS_HOSTS.length) fallback(); else setTimeout(connectWs, 500);
      return;
    }
    st.ws = ws; st.wsState = 'bağlanıyor'; st.book.synced = false; st.book.buffer = [];
    let opened = false, failed = false;
    // CSP engelinde Chrome ne hata fırlatır ne de onclose çağırır: ihlal olayı veya zaman aşımıyla algıla
    const fail = () => {
      if (opened || failed) return; failed = true; clearTimeout(openTimer);
      document.removeEventListener('securitypolicyviolation', onCsp);
      try { ws.close(); } catch (e) { /* */ }
      st.wsHostIdx++;
      if (st.wsHostIdx >= WS_HOSTS.length) fallback(); else setTimeout(connectWs, 300);
    };
    const onCsp = (ev) => { if (String(ev.blockedURI || '').startsWith('wss:')) fail(); };
    document.addEventListener('securitypolicyviolation', onCsp);
    const openTimer = setTimeout(fail, 8000);
    ws.onopen = () => { if (failed) return; opened = true; clearTimeout(openTimer); document.removeEventListener('securitypolicyviolation', onCsp); st.wsState = 'bağlı'; st.wsLast = now(); syncBook(); };
    ws.onmessage = (ev) => {
      st.wsLast = now();
      const msg = JSON.parse(ev.data); const d = msg.data || msg; const s = msg.stream || '';
      if (s.endsWith('@bookTicker') || d.e === undefined && d.b && d.a && d.u) {
        st.lastPrice = (Number(d.b) + Number(d.a)) / 2; checkCross(st.lastPrice);
      } else if (d.e === 'aggTrade') {
        st.trades.push({ t: now(), side: d.m ? 'bid' : 'ask', q: Number(d.p) * Number(d.q) }); st.lastPrice = Number(d.p);
        pushTape({ a: d.a, T: d.T, p: d.p, q: d.q, m: d.m });
      } else if (d.e === 'depthUpdate') {
        if (!st.book.synced) { st.book.buffer.push(d); return; }
        applyDiff(d);
      }
    };
    ws.onclose = () => {
      if (failed) return;
      if (!opened) { fail(); return; }
      st.wsState = 'koptu, yeniden bağlanıyor';
      setTimeout(connectWs, 3000);
    };
    ws.onerror = () => { try { ws.close(); } catch (e) { /* */ } };
  }
  async function syncBook() {
    try {
      const snap = await xhr(`${REST}/depth?symbol=${S.symbol}&limit=1000`);
      const B = st.book; B.bids.clear(); B.asks.clear();
      for (const [p, q] of snap.bids) B.bids.set(p, Number(q));
      for (const [p, q] of snap.asks) B.asks.set(p, Number(q));
      B.lastUpdateId = snap.lastUpdateId; B.synced = true;
      for (const d of B.buffer) if (d.u > B.lastUpdateId) applyDiff(d, true);
      B.buffer = [];
    } catch (e) { setTimeout(syncBook, 5000); }
  }
  function applyDiff(d, fromBuffer) {
    const B = st.book;
    if (d.u <= B.lastUpdateId) return;
    if (!fromBuffer && d.U > B.lastUpdateId + 1) { B.synced = false; B.buffer = [d]; syncBook(); return; }   // boşluk: yeniden eşitle
    const t = now();
    const side = (arr, map, nm) => {
      for (const [p, qs] of arr) {
        const q = Number(qs), old = map.get(p) || 0, dq = (q - old) * Number(p);
        if (dq > 0) st.flow.push({ t, side: nm, add: dq, rem: 0 }); else if (dq < 0) st.flow.push({ t, side: nm, add: 0, rem: -dq });
        if (q === 0) map.delete(p); else map.set(p, q);
      }
    };
    side(d.b, B.bids, 'bid'); side(d.a, B.asks, 'ask');
    B.lastUpdateId = d.u;
  }
  let pollTimer = null;
  async function pollDepth() {
    clearTimeout(pollTimer);
    try { (await xhr(`${REST}/aggTrades?symbol=${S.symbol}&limit=60`)).forEach(pushTape); } catch (e) { /* işlem şeridi bu tur atlanır */ }
    try {
      const snap = await xhr(`${REST}/depth?symbol=${S.symbol}&limit=100`);   // ağırlık 5; 1,5 sn'de bir
      const B = st.book; const t = now();
      const upd = (arr, map, nm) => {
        const seen = new Set();
        for (const [p, qs] of arr) { const q = Number(qs); seen.add(p); const dq = (q - (map.get(p) || 0)) * Number(p);
          if (B.synced) { if (dq > 0) st.flow.push({ t, side: nm, add: dq, rem: 0 }); else if (dq < 0) st.flow.push({ t, side: nm, add: 0, rem: -dq }); }
          map.set(p, q); }
        for (const p of [...map.keys()]) if (!seen.has(p)) map.delete(p);
      };
      upd(snap.bids, B.bids, 'bid'); upd(snap.asks, B.asks, 'ask'); B.synced = true; st.wsLast = now();
      const bb = Number(snap.bids[0][0]), ba = Number(snap.asks[0][0]); st.lastPrice = (bb + ba) / 2; checkCross(st.lastPrice);
      st.wsState = S.useWs ? 'WS engelli → REST (1,5 sn)' : 'REST yoklama (1,5 sn)';
    } catch (e) { st.wsState = 'derinlik alınamadı'; }
    pollTimer = setTimeout(pollDepth, 1500);
  }
  // ---------------------------------------------------------------- işlem şeridi + derinlik merdiveni
  function pushTape(t) {
    const id = Number(t.a);
    if (st.tapeIds.has(id)) return;
    st.tapeIds.add(id);
    st.tape.push({ id, t: Number(t.T), p: Number(t.p), q: Number(t.q), usd: Number(t.p) * Number(t.q), buy: !t.m });
    if (st.tape.length > 300) { const old = st.tape.splice(0, st.tape.length - 300); for (const o of old) st.tapeIds.delete(o.id); }
  }
  function groupLevels(map, step, isBid) {
    const g = new Map(); const k = Math.round(step * 100);
    for (const [ps, q] of map) {
      const c = Math.round(Number(ps) * 100);
      const key = isBid ? Math.floor(c / k) * k : Math.ceil(c / k) * k;
      g.set(key, (g.get(key) || 0) + q * Number(ps));
    }
    return [...g].sort((a, b) => (isBid ? b[0] - a[0] : a[0] - b[0]));     // en iyi fiyat önce
  }
  const kfmt = (usd) => (usd >= 1e6 ? (usd / 1e6).toFixed(2) + 'M' : usd >= 1e3 ? (usd / 1e3).toFixed(1) + 'k' : usd.toFixed(0));
  function renderBook() {
    const el = document.getElementById('soxbook'); if (!el) return;
    const B = st.book;
    if (!B.synced || !B.bids.size || !B.asks.size) { el.innerHTML = '<div class="mut">Emir defteri bekleniyor… (' + st.wsState + ')</div>'; return; }
    const n = S.bookLevels, step = S.bookStep;
    const bids = groupLevels(B.bids, step, true).slice(0, n);
    const asks = groupLevels(B.asks, step, false).slice(0, n);
    const all = bids.concat(asks).map((x) => x[1]);
    const mx = Math.max(...all, 1);
    const sorted = all.slice().sort((a, b) => a - b);
    const med = sorted[Math.floor(sorted.length / 2)] || 0;
    const bigThr = Math.max(2 * med, 5000);                 // "büyük emir" = tipik seviyenin 2 katı ve en az $5k
    const w = (v) => Math.max(1.5, 100 * (S.bookScale === 'sqrt' ? Math.sqrt(v / mx) : v / mx));
    const t = now(), prev = st.bookPrev, next = new Map();
    const row = (side, key, usd, cum) => {
      const id = side + key; next.set(id, usd);
      const old = prev.get(id);
      if (old !== undefined && Math.abs(usd - old) >= Math.max(300, 0.15 * old)) st.bookFlash.set(id, { t, d: usd - old });
      const fl = st.bookFlash.get(id); const live = fl && t - fl.t < 2500;
      const big = usd >= bigThr;
      const price = (key / 100).toFixed(2);
      const delta = live ? `<span class="${fl.d > 0 ? 'up' : 'dn'}" style="font-size:10px">${fl.d > 0 ? '+' : '−'}${kfmt(Math.abs(fl.d))}</span>` : '';
      return `<div class="lv ${side}${big ? ' big' : ''}${live ? (fl.d > 0 ? ' fadd' : ' frem') : ''}" title="${side === 'b' ? 'ALIŞ' : 'SATIŞ'} ${price} · $${Math.round(usd).toLocaleString()} · ${(usd / (key / 100)).toFixed(2)} adet · kümülatif $${Math.round(cum).toLocaleString()}">
        <span class="lp">${price}</span><span class="lb"><i class="cum" style="width:${Math.min(100, 100 * cum / (mx * n))}%"></i><i class="v" style="width:${w(usd)}%;opacity:${big ? 1 : (0.3 + 0.6 * usd / mx).toFixed(2)}"></i></span>
        <span class="la">${big ? '◆ ' : ''}$${kfmt(usd)} ${delta}</span></div>`;
    };
    let h = '';
    let cum = 0; const askRows = [];
    for (const [k, v] of asks) { cum += v; askRows.push(row('a', k, v, cum)); }
    h += askRows.reverse().join('');
    const bb = bids[0][0] / 100, ba = asks[0][0] / 100, mid = (bb + ba) / 2;
    const bs = bookStats();
    h += `<div class="mid">${fmt(mid, 3)} · spread ${fmt(ba - bb)} (${fmt((ba - bb) / mid * 1e4, 1)} bps)${bs ? ` · denge <span class="${bs.imb05 > 0 ? 'up' : 'dn'}">${fmt(bs.imb05 * 100, 0)}%</span>` : ''}</div>`;
    cum = 0;
    for (const [k, v] of bids) { cum += v; h += row('b', k, v, cum); }
    st.bookPrev = next;
    for (const [id, f] of st.bookFlash) if (t - f.t > 4000) st.bookFlash.delete(id);
    // gerçekleşen işlemler (piyasa alımı yeşil / satımı kırmızı), boy = tutar
    const tape = st.tape.slice(-22).reverse();
    const tmx = Math.max(...tape.map((x) => x.usd), 1000);
    const bigT = (st.model && st.model.big_trade_usd) || 5000;
    const m1 = st.tape.filter((x) => x.t >= t - 60000);
    const bv = m1.filter((x) => x.buy).reduce((a, x) => a + x.usd, 0), sv = m1.filter((x) => !x.buy).reduce((a, x) => a + x.usd, 0);
    let tp = `<div class="mut" style="margin:6px 0 2px">Son 1 dk piyasa alımı <span class="up">$${kfmt(bv)}</span> / satımı <span class="dn">$${kfmt(sv)}</span></div>
      <div class="bar" style="height:8px"><div style="width:${100 * bv / Math.max(1, bv + sv)}%;background:#0ecb81"></div><div style="flex:1;background:#f6465d"></div></div>`;
    tp += tape.map((x) => `<div class="lv ${x.buy ? 'b' : 'a'}${x.usd >= bigT ? ' big' : ''}" title="${x.buy ? 'PİYASA ALIMI' : 'PİYASA SATIMI'} ${x.p.toFixed(2)} · ${x.q} adet · $${Math.round(x.usd).toLocaleString()}">
      <span class="lp">${new Date(x.t).toLocaleTimeString().slice(0, 8)}</span><span class="lb"><i class="v" style="width:${Math.max(1.5, 100 * Math.sqrt(x.usd / tmx))}%"></i></span>
      <span class="la">${x.usd >= bigT ? '★ ' : ''}$${kfmt(x.usd)} @${x.p.toFixed(2)}</span></div>`).join('') || '<div class="mut">işlem bekleniyor…</div>';
    el.innerHTML = `<div class="bkcols"><div>${h}</div><div>${tp}</div></div>`;
  }

  function bookStats() {
    const B = st.book; if (!B.synced || !B.bids.size || !B.asks.size) return null;
    const bids = [...B.bids].map(([p, q]) => [Number(p), q]).sort((a, b) => b[0] - a[0]);
    const asks = [...B.asks].map(([p, q]) => [Number(p), q]).sort((a, b) => a[0] - b[0]);
    const bb = bids[0][0], ba = asks[0][0], mid = (bb + ba) / 2;
    const within = (arr, pctv) => arr.filter(([p]) => Math.abs(p / mid - 1) <= pctv).reduce((a, [p, q]) => a + p * q, 0);
    const imb = (x) => { const b = within(bids, x), a = within(asks, x); return (b - a) / Math.max(1, b + a); };
    const near = bids.filter(([p]) => p >= mid * 0.98).concat(asks.filter(([p]) => p <= mid * 1.02));
    const notional = near.map(([p, q]) => p * q).sort((a, b) => a - b);
    const med = notional.length ? notional[Math.floor(notional.length / 2)] : 0;
    const wallThr = Math.max(5 * med, 5000);
    const walls = (arr) => arr.filter(([p, q]) => Math.abs(p / mid - 1) <= 0.02 && p * q >= wallThr).sort((a, b) => b[0] * b[1] - a[0] * a[1]).slice(0, 2);
    const t0 = now() - 10000;
    st.flow = st.flow.filter((f) => f.t >= now() - 60000); st.trades = st.trades.filter((f) => f.t >= now() - 60000);
    const fl = { bid: { add: 0, rem: 0, tr: 0 }, ask: { add: 0, rem: 0, tr: 0 } };
    for (const f of st.flow) if (f.t >= t0) { fl[f.side].add += f.add; fl[f.side].rem += f.rem; }
    for (const tr of st.trades) if (tr.t >= t0) fl[tr.side].tr += tr.q;
    return { bb, ba, spread: ba - bb, spreadBps: (ba - bb) / mid * 1e4, imb05: imb(0.005), imb1: imb(0.01),
      wallsB: walls(bids), wallsA: walls(asks),
      addB: fl.bid.add, addA: fl.ask.add, canB: Math.max(0, fl.bid.rem - fl.bid.tr), canA: Math.max(0, fl.ask.rem - fl.ask.tr) };
  }

  // ---------------------------------------------------------------- arayüz
  const CSS = `
  #soxp{position:fixed;z-index:2147483000;top:90px;right:16px;width:520px;background:#0f1216;color:#d7dbe0;border:1px solid #2b3139;
    border-radius:8px;font:12px/1.35 -apple-system,Segoe UI,Roboto,Arial,sans-serif;box-shadow:0 8px 30px rgba(0,0,0,.5)}
  #soxp *{box-sizing:border-box}
  #soxp .hd{display:flex;align-items:center;gap:8px;padding:6px 8px;background:#181c22;border-bottom:1px solid #2b3139;cursor:move;border-radius:8px 8px 0 0}
  #soxp .hd b{color:#f0b90b} #soxp .hd .sp{flex:1}
  #soxp .btn{cursor:pointer;background:#2b3139;border:0;color:#d7dbe0;border-radius:4px;padding:1px 7px;font-size:12px}
  #soxp .dot{width:8px;height:8px;border-radius:50%;display:inline-block}
  #soxp .bd{padding:6px 8px;max-height:78vh;overflow:auto}
  #soxp .st{color:#8a919a;font-size:11px;margin-bottom:4px}
  #soxp .warn{background:#3a2a10;color:#f0b90b;padding:3px 6px;border-radius:4px;margin:3px 0}
  #soxp .bad{background:#3b1418;color:#f6465d;padding:3px 6px;border-radius:4px;margin:3px 0}
  #soxp table{width:100%;border-collapse:collapse;font-size:12px;color:inherit} #soxp td{padding:3px 3px;border-bottom:1px solid #1f242b;white-space:nowrap;font:inherit}
  #soxp tr.row{cursor:pointer} #soxp tr.row.sel{background:#1b2028}
  #soxp .up{color:#0ecb81} #soxp .dn{color:#f6465d} #soxp .fl{color:#b7bdc6} #soxp .mut{color:#6b7380}
  #soxp .box{border:1px solid #2b3139;border-radius:6px;padding:5px 6px;margin-top:6px}
  #soxp .box h4{margin:0 0 3px;font-size:11px;color:#f0b90b;font-weight:600;text-transform:uppercase;letter-spacing:.4px}
  #soxp .grid{display:grid;grid-template-columns:1fr 1fr;gap:1px 10px}
  #soxp .bar{height:6px;background:#2b3139;border-radius:3px;overflow:hidden;display:flex}
  #soxp canvas{width:100%;height:120px;display:block;margin-top:6px;background:#0b0e11;border-radius:4px}
  #soxp .set input,#soxp .set select{width:100%;background:#0b0e11;color:#d7dbe0;border:1px solid #2b3139;border-radius:4px;padding:3px}
  #soxp .set label{display:block;margin:4px 0 1px;color:#8a919a}
  #soxp.min .bd{display:none}
  #soxp .bkctl{display:flex;gap:6px;align-items:center;color:#8a919a;font-size:11px;margin-bottom:4px}
  #soxp .bkctl select{background:#0b0e11;color:#d7dbe0;border:1px solid #2b3139;border-radius:3px;font-size:11px}
  #soxp .bkcols{display:grid;grid-template-columns:1.15fr 1fr;gap:8px}
  #soxp .lv{display:grid;grid-template-columns:44px 1fr 86px;align-items:center;gap:4px;height:15px;font-size:11px;font-variant-numeric:tabular-nums}
  #soxp .lv .lp{color:#b7bdc6} #soxp .lv.a .lp{color:#f6465d} #soxp .lv.b .lp{color:#0ecb81}
  #soxp .lv .lb{position:relative;height:11px;background:#151a20;border-radius:2px;overflow:hidden}
  #soxp .lv .lb i{position:absolute;left:0;top:0;bottom:0;border-radius:0 3px 3px 0}
  #soxp .lv .lb i.cum{opacity:.18} #soxp .lv.b .lb i{background:#0ecb81} #soxp .lv.a .lb i{background:#f6465d}
  #soxp .lv .lb i.v{opacity:.55} #soxp .lv.big .lb i.v{opacity:1;box-shadow:0 0 6px currentColor}
  #soxp .lv.big .la{font-weight:700;color:#fff} #soxp .lv.big.b .lp,#soxp .lv.big.b .la{color:#5dffb5} #soxp .lv.big.a .lp,#soxp .lv.big.a .la{color:#ff8a98}
  #soxp .lv .la{text-align:right;white-space:nowrap;overflow:hidden}
  #soxp .lv.fadd{background:rgba(14,203,129,.15)} #soxp .lv.frem{background:rgba(246,70,93,.15)}
  #soxp .mid{text-align:center;font-size:11px;color:#f0b90b;border-top:1px solid #2b3139;border-bottom:1px solid #2b3139;margin:2px 0;padding:1px 0}
  `;
  let root, body;
  function mount() {
    const style = document.createElement('style'); style.textContent = CSS; document.head.appendChild(style);
    root = document.createElement('div'); root.id = 'soxp';
    const pos = gmGet('sox_pos', null); if (pos) { root.style.top = pos.top; root.style.left = pos.left; root.style.right = 'auto'; }
    if (gmGet('sox_min', false)) root.classList.add('min');
    root.innerHTML = `<div class="hd"><span class="dot" id="soxdot"></span><b id="soxtitle">SOXLB Tahmin</b><span class="mut" id="soxsess"></span>
      <span class="sp"></span><button class="btn" id="soxset" title="Ayarlar">⚙</button><button class="btn" id="soxmin" title="Küçült">_</button></div>
      <div class="bd" id="soxbody">Yükleniyor…</div>`;
    document.body.appendChild(root); body = root.querySelector('#soxbody');
    // sürükleme
    const hd = root.querySelector('.hd'); let drag = null;
    hd.addEventListener('mousedown', (e) => { if (e.target.tagName === 'BUTTON') return; const r = root.getBoundingClientRect(); drag = [e.clientX - r.left, e.clientY - r.top]; e.preventDefault(); });
    window.addEventListener('mousemove', (e) => { if (!drag) return; root.style.left = Math.max(0, e.clientX - drag[0]) + 'px'; root.style.top = Math.max(0, e.clientY - drag[1]) + 'px'; root.style.right = 'auto'; });
    window.addEventListener('mouseup', () => { if (drag) gmSet('sox_pos', { top: root.style.top, left: root.style.left }); drag = null; });
    root.querySelector('#soxmin').onclick = () => { root.classList.toggle('min'); gmSet('sox_min', root.classList.contains('min')); };
    root.querySelector('#soxset').onclick = showSettings;
    body.addEventListener('change', (e) => { const k = e.target.dataset && e.target.dataset.k; if (!k) return; S[k] = k === 'bookScale' ? e.target.value : Number(e.target.value); gmSet('sox_settings', S); renderBook(); });
    body.addEventListener('click', (e) => { const tr = e.target.closest('tr.row'); if (tr) { st.selH = Number(tr.dataset.h); render(); } });
  }
  function cls(label) { return label === 'YUKARI' ? 'up' : label === 'AŞAĞI' ? 'dn' : 'fl'; }
  function arrow(label) { return label === 'YUKARI' ? '▲' : label === 'AŞAĞI' ? '▼' : '◆'; }
  function probBar(x) {
    return `<div class="bar" title="aşağı ${pct(x.p_down)} · yatay ${pct(x.p_flat)} · yukarı ${pct(x.p_up)}"><div style="width:${x.p_down * 100}%;background:#f6465d"></div><div style="width:${x.p_flat * 100}%;background:#474d57"></div><div style="width:${x.p_up * 100}%;background:#0ecb81"></div></div>`;
  }
  function render() {
    if (!body) return;
    const r = st.lastPred, m = st.model;
    const age = st.lastRestOk ? Math.round((now() - st.lastRestOk) / 1000) : null;
    const wsAge = st.wsLast ? Math.round((now() - st.wsLast) / 1000) : null;
    const stale = !st.lastRestOk || now() - st.lastRestOk > 150000 || (r && now() - r.made > 150000);
    root.querySelector('#soxdot').style.background = stale ? '#f6465d' : (st.lastErr ? '#f0b90b' : '#0ecb81');
    root.querySelector('#soxtitle').textContent = S.symbol.replace('USDT', '') + ' Tahmin';
    const si = C.sessionInfo(now(), (m && m.calendar) || { holidays: [], early_closes: [] });
    root.querySelector('#soxsess').textContent = `· ABD: ${si.name}${si.dst ? ' (yaz saati)' : ''}`;
    let h = '';
    h += `<div class="st">veri: ${age === null ? '–' : age + ' sn önce'} · vadeli: ${st.futOK ? '✓' : '✗ ' + (st.futErr || '')} · akış: ${st.wsState}${wsAge !== null ? ' (' + wsAge + ' sn)' : ''} · ${st.modelInfo || 'model yok'}${r ? ' · varyant: ' + (r.variant === 'full' ? 'tam' : 'sadece spot') : ''}</div>`;
    if (!m) h += `<div class="bad">SİNYAL YOK — ${st.modelInfo || 'model yükleniyor'}</div>`;
    if (stale) h += `<div class="bad">SİNYAL YOK — veri gecikmesi / bağlantı kopuk. Eski veriyle sinyal verilmez.</div>`;
    if (st.lastErr) h += `<div class="warn">Uyarı: ${st.lastErr}</div>`;
    if (r && !stale) {
      h += `<div class="st">Son kapanış ${fmt(r.c)} · tahmin anı ${new Date(r.ot + MIN).toLocaleTimeString()} · anlık ${fmt(st.lastPrice)}</div>`;
      h += '<table>';
      for (const hs of Object.keys(r.horizons)) {
        const x = r.horizons[hs];
        const sig = x.signal ? `<span class="${cls(x.label)}">${arrow(x.label)} ${x.label} ${pct(Math.max(x.p_up, x.p_down, x.p_flat))}</span>` : `<span class="mut" title="${x.why}">SİNYAL YOK</span>`;
        h += `<tr class="row ${Number(hs) === st.selH ? 'sel' : ''}" data-h="${hs}"><td><b>${hs}dk</b></td><td>${sig}</td><td style="width:70px">${probBar(x)}</td>
          <td>${fmt(x.low.likely)}–${fmt(x.high.likely)}</td><td class="mut">güven ${x.conf}</td></tr>`;
      }
      h += '</table>';
      const x = r.horizons[st.selH] || r.horizons[Object.keys(r.horizons)[0]];
      if (x) {
        h += `<div class="box"><h4>${x.h} dakika detay ${x.signal ? '' : '· SİNYAL YOK (' + x.why + ')'}</h4><div class="grid">
          <div>Olasılık: <span class="up">↑${pct(x.p_up)}</span> <span class="fl">→${pct(x.p_flat)}</span> <span class="dn">↓${pct(x.p_down)}</span></div><div>Güven: ${x.conf}/100</div>
          <div>Ufuk sonu: <b>${fmt(x.end.likely)}</b></div><div class="mut">aralık ${fmt(x.end.pess)} – ${fmt(x.end.opt)}</div>
          <div>En düşük: ${fmt(x.low.likely)}</div><div class="mut">kötümser ${fmt(x.low.pess)}</div>
          <div>En yüksek: ${fmt(x.high.likely)}</div><div class="mut">iyimser ${fmt(x.high.opt)}</div>
          <div>Önce ▲${fmt(x.first_touch.up)}: ${pct(x.first_touch.p_up_first)}</div><div>Önce ▼${fmt(x.first_touch.dn)}: ${pct(x.first_touch.p_dn_first)}</div>
        </div></div>`;
        h += `<div class="box"><h4>Yatay bant (son 30 dk)</h4>Alt <b>${fmt(x.band.lo)}</b> · Üst <b>${fmt(x.band.hi)}</b> · ${x.h} dk içinde bantta kalma: <b>${pct(x.band.p_stay)}</b></div>`;
      }
      const b = r.breakout;
      if (b) {
        h += `<div class="box"><h4>Kırılım (${b.horizon} dk) ${b.edge ? '' : '· SİNYAL YOK (avantaj yok)'}</h4><div class="grid">
          <div>Olasılık: <b class="${b.dir === 'YUKARI' ? 'up' : 'dn'}">${pct(b.p)}</b> (${b.dir} ${pct(b.p_dir)})</div><div>Tetik: <b>${fmt(b.trigger)}</b></div>
          <div>Zaman penceresi: ${fmt(b.window[0], 0)}–${fmt(b.window[1], 0)} dk</div><div>Sahte kırılım: ${pct(b.fake)}</div>
          <div>Hedef 1: <b>${fmt(b.t1)}</b></div><div>Hedef 2: <b>${fmt(b.t2)}</b></div>
          <div>Geçersiz kılan: ${fmt(b.invalid)}</div><div class="mut">önce H1 ${pct(b.p_t1_first)} / geçersiz ${pct(b.p_inval_first)}*</div>
        </div><div class="mut" style="font-size:10px">* kırılım olursa, geçmiş verideki oranlar</div></div>`;
      }
    }
    const bs = bookStats();
    const wl = (arr) => arr.map(([p, q]) => `${fmt(p)} ($${kfmt(p * q)})`).join(', ') || '–';
    h += `<div class="box"><h4>Emir defteri (canlı) — her fiyat seviyesi bir çubuk</h4>
      <div class="bkctl">seviye <select data-k="bookLevels">${[10, 15, 20, 30].map((v) => `<option ${S.bookLevels === v ? 'selected' : ''}>${v}</option>`).join('')}</select>
      adım <select data-k="bookStep">${[0.01, 0.05, 0.1, 0.5].map((v) => `<option ${S.bookStep === v ? 'selected' : ''}>${v}</option>`).join('')}</select>
      ölçek <select data-k="bookScale"><option value="lin" ${S.bookScale === 'lin' ? 'selected' : ''}>doğrusal</option><option value="sqrt" ${S.bookScale === 'sqrt' ? 'selected' : ''}>karekök</option></select></div>
      <div id="soxbook"></div>
      ${bs ? `<div class="grid" style="margin-top:4px"><div>Büyük alış: ${wl(bs.wallsB)}</div><div>Büyük satış: ${wl(bs.wallsA)}</div>
        <div>10 sn eklenen: <span class="up">$${kfmt(bs.addB)}</span> / <span class="dn">$${kfmt(bs.addA)}</span></div>
        <div>10 sn iptal~: <span class="up">$${kfmt(bs.canB)}</span> / <span class="dn">$${kfmt(bs.canA)}</span></div></div>` : ''}
      <div class="mut" style="font-size:10px">Yeşil = alış emirleri / piyasa alımları, kırmızı = satış. ◆ büyük emir (tipik seviyenin ≥2 katı, ≥$5k); büyük çubuk daha parlak, ★ büyük işlem. Çubuk boyu = USDT tutarı; açık zemin = kümülatif derinlik. Binance tek tek emirleri değil, fiyat seviyesindeki toplamı yayınlar.</div></div>`;
    h += '<canvas id="soxcv" width="840" height="240"></canvas>';
    const sc = scorecard();
    h += `<div class="box"><h4>Canlı karne (son 100 tahmin)</h4><table>${[1, 5, 10, 20].map((k) => `<tr><td>${k}dk</td><td>yön isabeti ${pct(sc[k].hit)} <span class="mut">(n=${sc[k].n})</span></td><td>aralık kapsama ${pct(sc[k].cov)} <span class="mut">(n=${sc[k].nall})</span></td><td class="mut">hata ${fmt(sc[k].err, 0)} bps</td></tr>`).join('')}</table>
      <div class="mut" style="font-size:10px">Yön isabeti yalnız sinyal verilen (yatay olmayan) tahminlerde; aralık = kötümser–iyimser bitiş fiyatı (hedef ~%80).</div></div>`;
    h += `<div class="mut" style="font-size:10px;margin-top:4px">Yatırım tavsiyesi değildir. Bu eklenti emir göndermez ve hesabınıza erişmez.</div>`;
    body.innerHTML = h;
    renderBook();
    drawChart();
  }
  function drawChart() {
    const cv = document.getElementById('soxcv'); if (!cv) return;
    const g = cv.getContext('2d'); const W = cv.width, H = cv.height;
    g.clearRect(0, 0, W, H);
    const ks = [...st.bars.keys()].sort((a, b) => a - b).slice(-90);
    if (ks.length < 5) return;
    const bars = ks.map((k) => st.bars.get(k));
    const r = st.lastPred; const x = r && (r.horizons[st.selH] || null);
    const lv = [];
    if (x) lv.push([x.band.lo, '#474d57'], [x.band.hi, '#474d57'], [x.low.pess, '#f6465d55'], [x.high.opt, '#0ecb8155']);
    if (r && r.breakout) lv.push([r.breakout.trigger, '#f0b90b'], [r.breakout.t1, '#0ecb81'], [r.breakout.t2, '#0ecb81'], [r.breakout.invalid, '#f6465d']);
    let lo = Math.min(...bars.map((b) => b.l), ...lv.map((v) => v[0]).filter(Number.isFinite));
    let hi = Math.max(...bars.map((b) => b.h), ...lv.map((v) => v[0]).filter(Number.isFinite));
    const pad = (hi - lo) * 0.05 || 0.01; lo -= pad; hi += pad;
    const plotW = W * 0.8, y = (p) => H - (p - lo) / (hi - lo) * H, xw = plotW / bars.length;
    g.font = '18px sans-serif';
    for (const [p, col] of lv) { if (!Number.isFinite(p)) continue; g.strokeStyle = col; g.setLineDash([6, 4]); g.beginPath(); g.moveTo(0, y(p)); g.lineTo(W, y(p)); g.stroke(); g.setLineDash([]); g.fillStyle = col; g.fillText(p.toFixed(2), W - 70, Math.min(H - 4, Math.max(16, y(p) - 2))); }
    bars.forEach((b, i) => { g.strokeStyle = b.c >= b.o ? '#0ecb81' : '#f6465d'; g.fillStyle = g.strokeStyle; const cx = i * xw + xw / 2;
      g.beginPath(); g.moveTo(cx, y(b.h)); g.lineTo(cx, y(b.l)); g.stroke(); g.fillRect(cx - xw * 0.35, y(Math.max(b.o, b.c)), xw * 0.7, Math.max(1, Math.abs(y(b.o) - y(b.c)))); });
    if (x) { // tahmin konisi
      const x0 = plotW, x1 = plotW + W * 0.18 * Math.min(1, x.h / 20);
      g.fillStyle = 'rgba(240,185,11,0.15)'; g.beginPath(); g.moveTo(x0, y(r.c)); g.lineTo(x1, y(x.end.opt)); g.lineTo(x1, y(x.end.pess)); g.closePath(); g.fill();
      g.strokeStyle = '#f0b90b'; g.beginPath(); g.moveTo(x0, y(r.c)); g.lineTo(x1, y(x.end.likely)); g.stroke();
    }
  }
  function showSettings() {
    const html = `<div class="set">
      <label>Spot sembol (ör. SOXLBUSDT)</label><input id="s_sym" value="${S.symbol}">
      <label>Vadeli sembol (boş = kullanma)</label><input id="s_fut" value="${S.futSymbol || ''}">
      <label>Model adresi ({SYMBOL} yer tutucu)</label><input id="s_url" value="${S.modelUrl}">
      <label>Kırılım uyarı eşiği (0-1)</label><input id="s_alert" value="${S.alertProb}">
      <label><input type="checkbox" id="s_sound" ${S.sound ? 'checked' : ''} style="width:auto"> Sesli uyarı</label>
      <label><input type="checkbox" id="s_desk" ${S.desktop ? 'checked' : ''} style="width:auto"> Masaüstü bildirimi</label>
      <label><input type="checkbox" id="s_ws" ${S.useWs ? 'checked' : ''} style="width:auto"> WebSocket kullan (kapalıysa REST yoklama)</label>
      <div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap"><button class="btn" id="s_save">Kaydet</button><button class="btn" id="s_page">Sayfadaki sembol</button>
      <button class="btn" id="s_reload">Modeli yeniden indir</button><button class="btn" id="s_clear">Karneyi sıfırla</button><button class="btn" id="s_close">Kapat</button></div></div>`;
    body.innerHTML = html;
    body.querySelector('#s_page').onclick = () => { const mm = location.pathname.match(/trade\/([A-Z0-9]+)_([A-Z0-9]+)/i); if (mm) body.querySelector('#s_sym').value = (mm[1] + mm[2]).toUpperCase(); };
    body.querySelector('#s_close').onclick = render;
    body.querySelector('#s_clear').onclick = () => { gmSet(LOGKEY(), []); render(); };
    body.querySelector('#s_reload').onclick = async () => { await loadModel(true); cycle(true); };
    body.querySelector('#s_save').onclick = () => {
      const old = S.symbol;
      S = Object.assign({}, S, { symbol: body.querySelector('#s_sym').value.trim().toUpperCase(), futSymbol: body.querySelector('#s_fut').value.trim().toUpperCase(),
        modelUrl: body.querySelector('#s_url').value.trim(), alertProb: Number(body.querySelector('#s_alert').value) || 0.6,
        sound: body.querySelector('#s_sound').checked, desktop: body.querySelector('#s_desk').checked, useWs: body.querySelector('#s_ws').checked });
      gmSet('sox_settings', S);
      if (old !== S.symbol) location.reload(); else render();
    };
  }

  // ---------------------------------------------------------------- başlat
  function scheduleMinute() {
    const t = now(); const next = Math.floor(t / MIN) * MIN + MIN + 3000;   // kapanıştan 3 sn sonra
    setTimeout(async () => { await cycle(false); scheduleMinute(); }, next - t);
  }
  async function start() {
    mount();
    await loadModel(false);
    render();
    await cycle(true);
    try { (await xhr(`${REST}/aggTrades?symbol=${S.symbol}&limit=60`)).forEach(pushTape); } catch (e) { /* */ }
    scheduleMinute();
    connectWs();
    setInterval(render, 5000);
    setInterval(renderBook, 500);
    setInterval(() => loadModel(false).then(() => { /* 6 saatte bir yeni model */ }), 30 * MIN);
    setInterval(() => { if (st.ws && st.wsState === 'bağlı' && now() - st.wsLast > 30000) { try { st.ws.close(); } catch (e) { /* */ } } }, 10000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) cycle(false); });
  }
  if (typeof window !== 'undefined' && !window.__SOXP_NO_AUTOSTART) start();
  if (typeof window !== 'undefined') window.__soxp = { st, cycle, render, bookStats, scorecard };
})();
