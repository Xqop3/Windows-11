"""Variante 'zona de reacción' (entrada 61.8-88.6%, stop en el inicio del tramo, objetivo extensión 127/161.8%)
en M5/M15/H1, como las operaciones del grupo. Misma validación walk-forward que vb_fibo."""
import itertools, sys
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v
from vb_fibo import pivots, find_setups, run_setups

rows = []
for tf in (5, 15, 60):
    valid = {5: 60, 15: 40, 60: 30}[tf]; max_hold = int(5 * 24 * 60 / tf)
    for name in ("XAUUSD", "NAS100", "SP500", "XAGUSD"):
        df = v.load(name, tf); split = pd.Timestamp("2024-01-01", tz=df.index.tz)
        o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
        atr = v.atr_wilder(h, l, c)
        for k, choch, minleg in itertools.product([3, 5, 8], [0, 1], [2.0, 4.0]):
            ph, pl = pivots(h, l, k)
            T, D, HH, LL = find_setups(h, l, ph, pl, atr, k, choch, minleg)
            if len(T) == 0: continue
            for fe, fs, tpx in itertools.product([0.618, 0.75, 0.886], [1.0, 1.13], [1.272, 1.618]):
                idx, rs = run_setups(o, h, l, T, D, HH, LL, fe, fs, tpx, valid, v.SPREAD[name], max_hold)
                r = pd.Series(rs, index=df.index[idx]) if len(idx) else pd.Series([], index=df.index[:0], dtype=float)
                a, b = v.stats_of(r[r.index < split]), v.stats_of(r[r.index >= split])
                rows.append(dict(tf=tf, name=name, k=k, choch=choch, minleg=minleg, fe=fe, fs=fs, tp=tpx,
                                 n_is=a["n"], exp_is=a["exp"], n_oos=b["n"], exp_oos=b["exp"], t_oos=b["t"]))
        print(tf, name, "ok", flush=True)
res = pd.DataFrame(rows); res.to_csv(v.DATA / "vb_fibo_deep.csv", index=False)
pd.set_option("display.width", 200)
for (tf, name), g in res.groupby(["tf", "name"]):
    top = g[g.n_is >= 60].sort_values("exp_is", ascending=False).head(3)
    print(f"\nM{tf} {name}: combos {len(g)} | IS>0 {(g.exp_is>0).mean():.0%} | OOS>0 {(g.exp_oos>0).mean():.0%} | mediana OOS {g.exp_oos.median():+.3f}R")
    print(top[["k", "choch", "minleg", "fe", "fs", "tp", "n_is", "exp_is", "n_oos", "exp_oos", "t_oos"]].round(3).to_string(index=False))
