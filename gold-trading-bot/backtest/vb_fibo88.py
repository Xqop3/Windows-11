"""Regla del grupo: "el 88% manda; ruptura solo si una vela de 15/30 min CIERRA CON CUERPO más allá del 88%;
tras romperlo el precio va al 127%".
Interpretación testeada (corto; largo = espejo):
  - Tramo alcista L->H (pivotes fractales confirmados). Retroceso Fibonacci medido desde H hacia L:
    nivel88 = H - 0.88*(H-L).
  - Señal: una vela cierra por debajo de nivel88 con cuerpo >= body_min del rango de la vela (y la
    vela previa cerraba por encima), sin haber superado H antes, dentro de `valid` velas.
  - Entrada: apertura de la vela siguiente (bid; corto sin spread extra, largo paga spread).
  - Objetivo: extensión 127% (o 161.8%) del tramo más allá de L: L - (ext-1)*rng.
  - Stop: nivel88 + sl_f*rng (sl_f en 0.10, 0.25, 0.5 del tramo).
Resultados en R, spread descontado, fills realistas (gap -> apertura; stop antes que objetivo en la misma vela).
Walk-forward: IS 2021-23 / OOS 2024-26."""
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v
from vb_fibo import pivots


@njit(cache=True)
def legs(h, l, ph, pl, k):
    """Tramos: (t_conf, dir, H, L, idx_extremo_final). dir=1 tramo alcista (L antes de H)."""
    n = len(h)
    T = []; D = []; HH = []; LL = []
    last_type = 0; last_i = -1
    for t in range(2 * k, n):
        i = t - k
        if ph[i] and (last_type != 1):
            if last_type == -1:
                T.append(t); D.append(1); HH.append(h[i]); LL.append(l[last_i])
            last_type = 1; last_i = i
        elif pl[i] and (last_type != -1):
            if last_type == 1:
                T.append(t); D.append(-1); HH.append(h[last_i]); LL.append(l[i])
            last_type = -1; last_i = i
    return np.array(T), np.array(D), np.array(HH), np.array(LL)


@njit(cache=True)
def run(o, h, l, c, T, D, HH, LL, f_lvl, sl_f, ext, body_min, valid, spread, max_hold, minrng):
    n = len(o)
    idx = []; rs = []
    free_from = 0
    for q in range(len(T)):
        t = T[q]
        if t + 1 < free_from:
            continue
        d = D[q]; H = HH[q]; L = LL[q]; rng = H - L
        if rng < minrng:
            continue
        # tramo alcista -> corto al romper el retroceso f_lvl hacia abajo; tramo bajista -> largo (espejo)
        if d == 1:
            lvl = H - f_lvl * rng; sl = lvl + sl_f * rng; tp = L - (ext - 1.0) * rng
        else:
            lvl = L + f_lvl * rng; sl = lvl - sl_f * rng; tp = H + (ext - 1.0) * rng
        sig = -1
        for j in range(t + 1, min(n - 1, t + 1 + valid)):
            body = abs(c[j] - o[j]); full = h[j] - l[j]
            if full <= 0:
                continue
            if d == 1:
                if h[j] > H or c[j] < L:
                    break
                if c[j] < lvl and c[j - 1] >= lvl and body >= body_min * full and c[j] < o[j]:
                    sig = j; break
            else:
                if l[j] < L or c[j] > H:
                    break
                if c[j] > lvl and c[j - 1] <= lvl and body >= body_min * full and c[j] > o[j]:
                    sig = j; break
        if sig < 0:
            continue
        e = sig + 1
        direction = -1 if d == 1 else 1
        px = o[e] if direction == -1 else o[e] + spread
        risk = abs(sl - px)
        if risk < 3 * spread or (direction == -1 and px >= sl) or (direction == 1 and px <= sl):
            continue
        if (direction == -1 and tp >= px) or (direction == 1 and tp <= px):
            continue
        r = 0.0; done = False; j = e
        while j < n and j - e <= max_hold:
            if direction == -1:
                if j > e and o[j] >= sl:
                    r = (px - o[j]) / risk; done = True
                elif h[j] >= sl:
                    r = -1.0; done = True
                elif j > e and l[j] <= tp:
                    r = (px - tp) / risk; done = True
            else:
                if j > e and o[j] <= sl:
                    r = (o[j] - px) / risk; done = True
                elif l[j] <= sl:
                    r = -1.0; done = True
                elif j > e and h[j] >= tp:
                    r = (tp - px) / risk; done = True
            if done:
                break
            j += 1
        if not done:
            j = min(j, n - 1)
            r = direction * (o[j] - px) / risk
        r -= spread / risk
        idx.append(e); rs.append(r)
        free_from = j + 1
    return np.array(idx), np.array(rs)


def main(tfs=(15, 30)):
    rows = []
    for tf in tfs:
        valid = 48; max_hold = int(5 * 24 * 60 / tf)
        for name in v.SPREAD:
            df = v.load(name, tf)
            split = pd.Timestamp("2024-01-01", tz=df.index.tz)
            o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
            atr = v.atr_wilder(h, l, c)
            for k in (3, 5, 8, 12):
                ph, pl = pivots(h, l, k)
                T, D, HH, LL = legs(h, l, ph, pl, k)
                if len(T) == 0:
                    continue
                minrng = float(np.nanmedian(atr)) * 3.0
                for f_lvl, slf, ext, bm in itertools.product([0.88, 0.786], [0.10, 0.25, 0.5], [1.272, 1.618], [0.5, 0.7]):
                    idx, rs = run(o, h, l, c, T, D, HH, LL, f_lvl, slf, ext, bm, valid, v.SPREAD[name], max_hold, minrng)
                    r = pd.Series(rs, index=df.index[idx]) if len(idx) else pd.Series([], index=df.index[:0], dtype=float)
                    a, b = v.stats_of(r[r.index < split]), v.stats_of(r[r.index >= split])
                    rows.append(dict(tf=tf, name=name, k=k, lvl=f_lvl, sl=slf, ext=ext, body=bm,
                                     n_is=a["n"], exp_is=a["exp"], t_is=a["t"], n_oos=b["n"], exp_oos=b["exp"], t_oos=b["t"]))
            print("tf", tf, name, "ok", flush=True)
    res = pd.DataFrame(rows); res.to_csv(v.DATA / "vb_fibo88.csv", index=False)
    pd.set_option("display.width", 220)
    for (tf, name), g in res.groupby(["tf", "name"]):
        top = g[g.n_is >= 60].sort_values("exp_is", ascending=False).head(3)
        print(f"\nM{tf} {name}: combos {len(g)} | IS>0 {(g.exp_is>0).mean():.0%} | OOS>0 {(g.exp_oos>0).mean():.0%} | mediana OOS {g.exp_oos.median():+.3f}R | mediana n_oos {g.n_oos.median():.0f}")
        print(top[["k", "lvl", "sl", "ext", "body", "n_is", "exp_is", "n_oos", "exp_oos", "t_oos"]].round(3).to_string(index=False))
    sel = res[(res.lvl == 0.88) & (res.n_oos >= 30)]
    print("\nTODAS las combos con nivel 88% y n_oos>=30: OOS>0 =", f"{(sel.exp_oos>0).mean():.0%}", "| mediana", f"{sel.exp_oos.median():+.3f}R")


if __name__ == "__main__":
    main()
