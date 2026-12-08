"""Hedef (etiket) tanımları. i. satırın etiketi YALNIZCA i+1..i+h barlarını kullanır.

Her ufuk h (dakika) için:
  ret_h   : log(C[i+h] / C[i])                       ufuk sonu getirisi
  upx_h   : log(max H[i+1..i+h] / C[i])              en yüksek sapma
  dnx_h   : log(min L[i+1..i+h] / C[i])              en düşük sapma
  dir_h   : 0=aşağı, 1=yatay, 2=yukarı;  eşik = max(0.5*sigma*sqrt(h), tick/C)
  tb_h    : önce hangi bariyere değdi: 0=alt, 1=hiçbiri, 2=üst; bariyer = C*exp(±1.0*sigma*sqrt(h))
  bo_h    : 30 dk bandın kırılımı: 0=aşağı, 1=yok, 2=yukarı (ilk kırılan yön)
            tetik: üst = bant_üst + tick, alt = bant_alt - tick
  fake_h  : kırılım olduysa ufuk sonunda fiyat bandın içine geri döndü mü (1=sahte)
  bo_t_h  : kırılımın kaçıncı dakikada olduğu (yoksa NaN)
  bo_ext_h: kırılım yönünde tetikten sonra ulaşılan en uç sapma / (sigma*C)   (hedef seviyeleri için)
  bo_r1_h, bo_r2_h : kırılım sonrası hedef1 (tetik ± 0.5*bant genişliği) / hedef2 (± 1.0*genişlik) ufuk içinde görüldü mü
  bo_t1f_h: kırılım sonrası önce hedef1'e mi (1), geçersiz kılma seviyesine (bant ortası) mı (0) değdi; hiçbiri: NaN
Aynı bar içinde iki bariyer de aşılırsa: barın açılışına daha yakın olan bariyer önce sayılır.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import BAND_WINDOW, HORIZONS

DIR_K = 0.5
TB_K = 1.0


def _future_window(a: np.ndarray, h: int, fn) -> np.ndarray:
    """fn(a[i+1..i+h]) — sondaki h satır NaN."""
    n = len(a)
    out = np.full(n, np.nan)
    if n > h:
        w = np.lib.stride_tricks.sliding_window_view(a[1:], h)  # w[j] = a[j+1..j+h]
        out[: n - h] = fn(w, axis=1)[: n - h]
    return out


def make_labels(df: pd.DataFrame, feats: pd.DataFrame, tick: float, horizons=HORIZONS) -> pd.DataFrame:
    c = df["c"].to_numpy(float)
    o = df["o"].to_numpy(float)
    h_ = df["h"].to_numpy(float)
    l_ = df["l"].to_numpy(float)
    sig = feats["sigma"].to_numpy(float)
    bhi = feats["band_hi"].to_numpy(float)
    blo = feats["band_lo"].to_numpy(float)
    n = len(c)
    out = {"ot": df["ot"].to_numpy(np.int64)}
    for H in horizons:
        ret = np.full(n, np.nan)
        ret[: n - H] = np.log(c[H:] / c[: n - H])
        upx = np.log(_future_window(h_, H, np.max) / c)
        dnx = np.log(_future_window(l_, H, np.min) / c)
        thr = np.maximum(DIR_K * sig * np.sqrt(H), tick / c)
        d = np.where(ret > thr, 2, np.where(ret < -thr, 0, 1)).astype(float)
        d[np.isnan(ret)] = np.nan
        out[f"ret_{H}"], out[f"upx_{H}"], out[f"dnx_{H}"], out[f"dir_{H}"] = ret, upx, dnx, d
        out[f"thr_{H}"] = thr

        bar = np.maximum(TB_K * sig * np.sqrt(H), tick / c)
        up_lvl, dn_lvl = c * np.exp(bar), c * np.exp(-bar)
        tb = _first_touch(o, h_, l_, up_lvl, dn_lvl, H)
        out[f"tb_{H}"] = tb

        trig_up, trig_dn = bhi + tick, blo - tick
        bo, bt = _first_touch(o, h_, l_, trig_up, trig_dn, H, return_time=True)
        out[f"bo_{H}"], out[f"bo_t_{H}"] = bo, bt
        cH = np.full(n, np.nan)
        cH[: n - H] = c[H:]
        fake = np.where(bo == 2, (cH <= bhi).astype(float), np.where(bo == 0, (cH >= blo).astype(float), np.nan))
        fake[np.isnan(bo)] = np.nan
        out[f"fake_{H}"] = fake
        hmax, lmin = _future_window(h_, H, np.max), _future_window(l_, H, np.min)
        ext = np.where(bo == 2, (hmax - trig_up), np.where(bo == 0, (trig_dn - lmin), np.nan)) / (sig * c)
        out[f"bo_ext_{H}"] = ext
        w = bhi - blo
        sgn = np.where(bo == 2, 1.0, np.where(bo == 0, -1.0, np.nan))
        trig = np.where(bo == 2, trig_up, trig_dn)
        t1 = trig + sgn * T1_W * w
        t2 = trig + sgn * T2_W * w
        mid = (bhi + blo) / 2
        far = np.where(bo == 2, hmax, lmin)
        out[f"bo_r1_{H}"] = np.where(np.isnan(sgn), np.nan, (sgn * (far - t1) >= 0).astype(float))
        out[f"bo_r2_{H}"] = np.where(np.isnan(sgn), np.nan, (sgn * (far - t2) >= 0).astype(float))
        out[f"bo_t1f_{H}"] = _after_breakout_first(o, h_, l_, bt, sgn, t1, mid, H)
    return pd.DataFrame(out)


T1_W, T2_W = 0.5, 1.0


def _after_breakout_first(o, h, l, bt, sgn, t1, mid, H):
    """Kırılım barından (dahil) itibaren önce t1 mi (1) yoksa bant ortası mı (0)."""
    n = len(o)
    res = np.full(n, np.nan)
    done = np.isnan(sgn) | np.isnan(bt)
    for j in range(1, H + 1):
        idx = np.arange(n - j)
        act = ~done[idx] & (bt[idx] <= j)
        if not act.any():
            continue
        ii = idx[act]
        hj, lj, oj = h[ii + j], l[ii + j], o[ii + j]
        up = sgn[ii] > 0
        hit_t = np.where(up, hj >= t1[ii], lj <= t1[ii])
        hit_m = np.where(up, lj <= mid[ii], hj >= mid[ii])
        both = hit_t & hit_m
        closer_t = np.abs(t1[ii] - oj) <= np.abs(oj - mid[ii])
        pick_t = (hit_t & ~hit_m) | (both & closer_t)
        pick_m = (hit_m & ~hit_t) | (both & ~closer_t)
        res[ii[pick_t]] = 1.0
        res[ii[pick_m]] = 0.0
        done[ii[pick_t | pick_m]] = True
    res[n - H:] = np.nan
    return res


def _first_touch(o, h, l, up, dn, H, return_time=False):
    """Önce hangi seviyeye dokunuldu: 2=üst, 0=alt, 1=hiçbiri (H bar içinde)."""
    n = len(o)
    res = np.full(n, 1.0)
    tt = np.full(n, np.nan)
    decided = np.zeros(n, dtype=bool)
    for j in range(1, H + 1):
        idx = np.arange(n - j)
        hj, lj, oj = h[idx + j], l[idx + j], o[idx + j]
        u, d = up[idx], dn[idx]
        hit_u = (hj >= u) & ~decided[idx]
        hit_d = (lj <= d) & ~decided[idx]
        both = hit_u & hit_d
        only_u = hit_u & ~hit_d
        only_d = hit_d & ~hit_u
        pick_u = only_u | (both & (np.abs(u - oj) <= np.abs(oj - d)))
        pick_d = only_d | (both & ~(np.abs(u - oj) <= np.abs(oj - d)))
        res[idx[pick_u]] = 2.0
        res[idx[pick_d]] = 0.0
        tt[idx[pick_u | pick_d]] = j
        decided[idx[pick_u | pick_d]] = True
    res[n - H:] = np.nan
    bad = np.isnan(up) | np.isnan(dn)
    res[bad] = np.nan
    if return_time:
        tt[n - H:] = np.nan
        return res, tt
    return res
