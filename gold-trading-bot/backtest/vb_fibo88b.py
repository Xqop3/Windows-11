"""Lectura correcta de la regla del grupo (gráfico 9-nov): Fibonacci del mínimo L (0%) al máximo H (100%)
del último tramo alcista. Si una vela cierra CON CUERPO por encima del 88.6% del tramo -> largo hacia la
extensión 127% (L+1.27*rng) / 161.8%. Espejo para tramos bajistas (corto). Stop en el nivel sl_f del tramo
(0.5/0.618/0.75 desde L) o debajo del 88.6 por una fracción. Fills realistas, spread descontado, R-múltiplos.
Walk-forward IS 2021-23 / OOS 2024-26."""
import itertools, sys
from pathlib import Path
import numpy as np, pandas as pd
from numba import njit
sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v
from vb_fibo import pivots
from vb_fibo88 import legs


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
        if d == 1:   # tramo alcista -> largo al romper arriba del f_lvl
            lvl = L + f_lvl * rng; sl = L + sl_f * rng; tp = L + ext * rng
        else:        # tramo bajista -> corto al romper abajo del f_lvl
            lvl = H - f_lvl * rng; sl = H - sl_f * rng; tp = H - ext * rng
        sig = -1
        for j in range(t + 1, min(n - 1, t + 1 + valid)):
            full = h[j] - l[j]
            if full <= 0:
                continue
            body = abs(c[j] - o[j])
            if d == 1:
                if c[j] < sl:
                    break
                if c[j] > lvl and c[j - 1] <= lvl and c[j] > o[j] and body >= body_min * full:
                    sig = j; break
            else:
                if c[j] > sl:
                    break
                if c[j] < lvl and c[j - 1] >= lvl and c[j] < o[j] and body >= body_min * full:
                    sig = j; break
        if sig < 0:
            continue
        e = sig + 1
        px = o[e] + spread if d == 1 else o[e]
        risk = abs(px - sl)
        if risk < 3 * spread or (d == 1 and (px <= sl or tp <= px)) or (d == -1 and (px >= sl or tp >= px)):
            continue
        r = 0.0; done = False; j = e
        while j < n and j - e <= max_hold:
            if d == 1:
                if j > e and o[j] <= sl:
                    r = (o[j] - px) / risk; done = True
                elif l[j] <= sl:
                    r = -1.0; done = True
                elif j > e and h[j] >= tp:
                    r = (tp - px) / risk; done = True
            else:
                if j > e and o[j] >= sl:
                    r = (px - o[j]) / risk; done = True
                elif h[j] >= sl:
                    r = -1.0; done = True
                elif j > e and l[j] <= tp:
                    r = (px - tp) / risk; done = True
            if done:
                break
            j += 1
        if not done:
            j = min(j, n - 1)
            r = d * (o[j] - px) / risk
        r -= spread / risk
        idx.append(e); rs.append(r)
        free_from = j + 1
    return np.array(idx), np.array(rs)


def main(tfs=(15, 30, 60)):
    rows = []
    for tf in tfs:
        valid = int(3 * 24 * 60 / tf); max_hold = int(5 * 24 * 60 / tf)
        for name in v.SPREAD:
            df = v.load(name, tf)
            split = pd.Timestamp("2024-01-01", tz=df.index.tz)
            o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
            atr = v.atr_wilder(h, l, c)
            minrng = float(np.nanmedian(atr)) * 3.0
            for k in (3, 5, 8, 12):
                ph, pl = pivots(h, l, k)
                T, D, HH, LL = legs(h, l, ph, pl, k)
                if len(T) == 0:
                    continue
                for f_lvl, slf, ext, bm in itertools.product([0.886, 0.786], [0.5, 0.618, 0.75], [1.27, 1.618], [0.0, 0.5, 0.7]):
                    idx, rs = run(o, h, l, c, T, D, HH, LL, f_lvl, slf, ext, bm, valid, v.SPREAD[name], max_hold, minrng)
                    r = pd.Series(rs, index=df.index[idx]) if len(idx) else pd.Series([], index=df.index[:0], dtype=float)
                    a, b = v.stats_of(r[r.index < split]), v.stats_of(r[r.index >= split])
                    rows.append(dict(tf=tf, name=name, k=k, lvl=f_lvl, sl=slf, ext=ext, body=bm,
                                     n_is=a["n"], exp_is=a["exp"], t_is=a["t"], n_oos=b["n"], exp_oos=b["exp"], t_oos=b["t"]))
            print("tf", tf, name, "ok", flush=True)
    res = pd.DataFrame(rows); res.to_csv(v.DATA / "vb_fibo88b.csv", index=False)
    pd.set_option("display.width", 220)
    for (tf, name), g in res.groupby(["tf", "name"]):
        top = g[g.n_is >= 50].sort_values("exp_is", ascending=False).head(3)
        print(f"\nM{tf} {name}: combos {len(g)} | IS>0 {(g.exp_is>0).mean():.0%} | OOS>0 {(g.exp_oos>0).mean():.0%} | mediana OOS {g.exp_oos.median():+.3f}R | n_oos med {g.n_oos.median():.0f}")
        print(top[["k", "lvl", "sl", "ext", "body", "n_is", "exp_is", "n_oos", "exp_oos", "t_oos"]].round(3).to_string(index=False))
    sel = res[(res.lvl == 0.886) & (res.n_oos >= 30)]
    print("\nCombos 88.6% con n_oos>=30: OOS>0 =", f"{(sel.exp_oos>0).mean():.0%}", "| mediana", f"{sel.exp_oos.median():+.3f}R", "| combos", len(sel))


if __name__ == "__main__":
    main()
