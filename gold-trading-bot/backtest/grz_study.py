"""Estudio para pulir GRZ: barrido de reglas con simulación secuencial (igual al Pine v4.3).
Elige con A (2021-23) y B (2024-25); C (2026) queda como examen final.
Uso: python backtest/grz_study.py XAUUSD 15"""
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_grz2 as g  # noqa: E402

TPS = {"TP2": (0, 1, 0), "TP3": (0, 0, 1), "TP2/TP3": (0, .5, .5)}


def stats(r):
    if len(r) < 10:
        return dict(n=len(r), exp=np.nan, trim=np.nan, win=np.nan)
    s = r.sort_values()
    return dict(n=len(r), exp=r.mean(), trim=s.iloc[:-2].mean(), win=(r > 0).mean())


def periods(r):
    y = r.index.year
    return {p: stats(r[m]) for p, m in (("A", y <= 2023), ("B", (y >= 2024) & (y <= 2025)), ("C", y >= 2026))}


def accept_mask(S, d1=False, h4=False, ema_min=None, liq=False):
    df = pd.DataFrame(S, columns=g.S_COLS)
    m = np.ones(len(df), bool)
    if d1:
        m &= df.d1_side.to_numpy() > 0
    if h4:
        m &= df.h4_side.to_numpy() > 0
    if ema_min is not None:
        m &= df.ema_dist.to_numpy() > ema_min
    if liq:
        m &= df.liq.to_numpy() > 0
    return m


def run(name, tf, out_csv=None):
    P = g.prepare(name, tf)
    rows = []
    for k in (10,):
        S = g.setups_frame(P, k=k, name=name)
        filters = {"ninguno": {}, "D1": dict(d1=True), "D1+H4": dict(d1=True, h4=True), "D1+EMA0.5": dict(d1=True, ema_min=0.5),
                   "EMA0.5": dict(ema_min=0.5), "D1+liq": dict(d1=True, liq=True)}
        for (fname, fk), fe, fs, buf, tpn, mode in itertools.product(
                filters.items(), [0.5, 0.618], [0.70, 0.75, 0.786, 0.886, 1.0], [0.2, 0.5, 1.0], TPS, [1, 3]):
            if fs <= fe + 0.05:
                continue
            acc = accept_mask(S, **fk)
            r, Q = g.seq_frame(P, S, acc, fe=fe, fs=fs, buf=buf, mode=mode, tp=TPS[tpn], name=name, tf=tf)
            ps = periods(r)
            eq = r.cumsum()
            rows.append(dict(name=name, tf=tf, k=k, filt=fname, fe=fe, fs=fs, buf=buf, tp=tpn, mode=mode,
                             n=len(r), exp=r.mean(), dd=(eq.cummax() - eq).max() if len(r) else np.nan,
                             top3=r.nlargest(3).sum() / r.sum() if len(r) and r.sum() > 0 else np.nan,
                             **{f"{p}_{kk}": vv for p, d in ps.items() for kk, vv in d.items()}))
    res = pd.DataFrame(rows)
    if out_csv:
        res.to_csv(out_csv, index=False)
    return res


if __name__ == "__main__":
    name, tf = sys.argv[1], int(sys.argv[2])
    out = Path(__file__).resolve().parent.parent / "data" / "grz"
    out.mkdir(exist_ok=True)
    res = run(name, tf, out / f"study_{name}_{tf}.csv")
    print(len(res), "combinaciones")
