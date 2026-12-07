"""Estrategia "estructura + Fibonacci" (como el gráfico del grupo de trading), convertida a reglas.

Reglas (largo; el corto es el espejo):
  1. Swings = pivotes fractales de k velas a cada lado, confirmados k velas después (sin mirar el futuro).
  2. Setup: aparece un nuevo máximo de swing H más alto que el máximo de swing anterior (ruptura de
     estructura). Con choch_only=1 además la tendencia previa era bajista (máximos decrecientes =
     "cambio de carácter"). El tramo es L->H, con L = mínimo entre los dos máximos.
  3. Orden límite de compra en el retroceso Fibonacci f_entry del tramo; stop en el nivel f_sl;
     objetivo en H (tp_ext=1.0) o en la extensión 1.272.
  4. Realismo: la orden compra al ask (exige que el precio baje un spread extra), se cancela si el
     precio rompe el stop o supera H antes de llenarse, vence en `valid` velas; en la vela de
     entrada solo cuenta el stop (no el objetivo); gaps al precio de apertura.
Resultados en múltiplos de R, con spread descontado. Walk-forward: IS 2021-23, OOS 2024-26."""
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v


@njit(cache=True)
def pivots(h, l, k):
    n = len(h)
    ph = np.zeros(n, np.bool_); pl = np.zeros(n, np.bool_)
    for i in range(k, n - k):
        okh = True; okl = True
        for j in range(1, k + 1):
            if h[i - j] >= h[i] or h[i + j] > h[i]:
                okh = False
            if l[i - j] <= l[i] or l[i + j] < l[i]:
                okl = False
        ph[i] = okh; pl[i] = okl
    return ph, pl


@njit(cache=True)
def find_setups(h, l, ph, pl, atr, k, choch_only, minleg):
    n = len(h)
    T = []; D = []; HH = []; LL = []
    ish = -1; psh = 0.0; ppsh = np.nan   # último y penúltimo máximo de swing
    isl = -1; psl = 0.0; ppsl = np.nan
    for t in range(2 * k, n):
        i = t - k
        if ph[i]:
            if ish >= 0 and h[i] > psh and i > ish:
                trend_ok = (not choch_only) or (not np.isnan(ppsh) and psh < ppsh)
                lo = np.min(l[ish:i + 1])
                if trend_ok and (h[i] - lo) >= minleg * atr[t]:
                    T.append(t); D.append(1); HH.append(h[i]); LL.append(lo)
            ppsh = psh; psh = h[i]; ish = i
        if pl[i]:
            if isl >= 0 and l[i] < psl and i > isl:
                trend_ok = (not choch_only) or (not np.isnan(ppsl) and psl > ppsl)
                hi = np.max(h[isl:i + 1])
                if trend_ok and (hi - l[i]) >= minleg * atr[t]:
                    T.append(t); D.append(-1); HH.append(hi); LL.append(l[i])
            ppsl = psl; psl = l[i]; isl = i
    return np.array(T), np.array(D), np.array(HH), np.array(LL)


@njit(cache=True)
def run_setups(o, h, l, T, D, HH, LL, f_entry, f_sl, tp_ext, valid, spread, max_hold):
    n = len(o)
    idx = []; rs = []
    free_from = 0
    for q in range(len(T)):
        t = T[q]
        if t + 1 < free_from:
            continue
        d = D[q]; H = HH[q]; L = LL[q]; rng = H - L
        if d == 1:
            entry = H - f_entry * rng; sl = H - f_sl * rng; tp = H + (tp_ext - 1.0) * rng
        else:
            entry = L + f_entry * rng; sl = L + f_sl * rng; tp = L - (tp_ext - 1.0) * rng
        if abs(entry - sl) < 3 * spread:
            continue
        fill = -1; px = 0.0
        for j in range(t + 1, min(n, t + 1 + valid)):
            if d == 1:
                if h[j] > H or o[j] <= sl:
                    break
                if l[j] <= entry - spread:
                    fill = j; px = entry if o[j] > entry - spread else o[j] + spread
                    break
            else:
                if l[j] < L or o[j] >= sl:
                    break
                if h[j] >= entry:
                    fill = j; px = entry if o[j] < entry else o[j]
                    break
        if fill < 0:
            continue
        risk = abs(px - sl)
        if risk < 3 * spread:
            continue
        r = 0.0; done = False; j = fill
        while j < n and j - fill <= max_hold:
            if d == 1:
                if j > fill and o[j] <= sl:
                    r = (o[j] - px) / risk; done = True
                elif l[j] <= sl:
                    r = -1.0; done = True
                elif j > fill and h[j] >= tp:
                    r = (tp - px) / risk; done = True
            else:
                if j > fill and o[j] >= sl:
                    r = (px - o[j]) / risk; done = True
                elif h[j] >= sl:
                    r = -1.0; done = True
                elif j > fill and l[j] <= tp:
                    r = (px - tp) / risk; done = True
            if done:
                break
            j += 1
        if not done:
            j = min(j, n - 1)
            r = d * (o[j] - px) / risk
        r -= spread / risk
        idx.append(fill); rs.append(r)
        free_from = j + 1
    return np.array(idx), np.array(rs)


def main(tfs=(60, 240)):
    rows = []
    for tf in tfs:
        valid = 30; max_hold = int(10 * 24 * 60 / tf)
        for name in v.SPREAD:
            df = v.load(name, tf)
            split = pd.Timestamp("2024-01-01", tz=df.index.tz)
            o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
            atr = v.atr_wilder(h, l, c)
            for k, choch, minleg in itertools.product([3, 5, 8], [0, 1], [1.0, 3.0]):
                ph, pl = pivots(h, l, k)
                T, D, HH, LL = find_setups(h, l, ph, pl, atr, k, choch, minleg)
                if len(T) == 0:
                    continue
                for fe, fs, tpx in itertools.product([0.382, 0.5, 0.618], [0.618, 0.786, 1.0], [1.0, 1.272]):
                    if fs <= fe:
                        continue
                    idx, rs = run_setups(o, h, l, T, D, HH, LL, fe, fs, tpx, valid, v.SPREAD[name], max_hold)
                    r = pd.Series(rs, index=df.index[idx]) if len(idx) else pd.Series([], index=df.index[:0], dtype=float)
                    a, b = v.stats_of(r[r.index < split]), v.stats_of(r[r.index >= split])
                    rows.append(dict(tf=tf, name=name, k=k, choch=choch, minleg=minleg, fe=fe, fs=fs, tp=tpx,
                                     n_is=a["n"], exp_is=a["exp"], t_is=a["t"], n_oos=b["n"], exp_oos=b["exp"], t_oos=b["t"]))
            print("tf", tf, name, "ok", flush=True)
    res = pd.DataFrame(rows); res.to_csv(v.DATA / "vb_fibo.csv", index=False)
    pd.set_option("display.width", 220)
    for (tf, name), g in res.groupby(["tf", "name"]):
        top = g[g.n_is >= 60].sort_values("exp_is", ascending=False).head(4)
        print(f"\nM{tf} {name}: combos {len(g)} | IS>0 {(g.exp_is>0).mean():.0%} | OOS>0 {(g.exp_oos>0).mean():.0%} | mediana OOS {g.exp_oos.median():+.3f}R")
        print(top[["k", "choch", "minleg", "fe", "fs", "tp", "n_is", "exp_is", "n_oos", "exp_oos", "t_oos"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()
