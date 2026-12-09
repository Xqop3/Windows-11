"""Dos preguntas sobre el GRZ v4.3 (oro):
1) Regla de los maestros: stop fijo de $30 en lugar del stop estructural. (`fixed`)
2) Multitemporalidad: zona Fibonacci en M15/M30/H1 y entrada con la vela de reacción en M5. (`mtf`)
Misma regla de selección pre-registrada que grz_pick.py: n>=40 en 2021-23 (A) y 2024-25 (B), ambos
positivos, ordenar por el peor de los dos quitando sus 2 mejores operaciones. 2026 (C) y plata se miran
después. Uso: python backtest/grz_mtf.py fixed|mtf|check"""
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grz_study as s  # noqa: E402
import vb_grz2 as g  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "data" / "grz"
TPS = {"TP2": (0.0, 1.0, 0.0), "TP3": (0.0, 0.0, 1.0)}
STRUCT = {"M15": (15, 10), "M30": (30, 5), "H1k3": (60, 3), "H1k5": (60, 5)}
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 40)


def stats(r, Q=None):
    out = {"n": len(r), "exp": r.mean() if len(r) else np.nan}
    for p, (a, b) in {"A": (2021, 2023), "B": (2024, 2025), "C": (2026, 2026)}.items():
        x = r[(r.index.year >= a) & (r.index.year <= b)]
        out[f"{p}_n"] = len(x)
        out[f"{p}_exp"] = x.mean() if len(x) else np.nan
        out[f"{p}_trim"] = x.sort_values().iloc[:-2].mean() if len(x) > 2 else np.nan
    eq = r.cumsum()
    out["dd"] = (eq.cummax() - eq).max() if len(r) else np.nan
    out["win"] = (r > 0).mean() if len(r) else np.nan
    if Q is not None and len(Q):
        rk = pd.Series(Q[:, 5], index=r.index)
        out["risk26"] = rk[rk.index.year == 2026].median()
    return out


def pick(res, top=10):
    ok = res[(res.A_n >= 40) & (res.B_n >= 40) & (res.A_exp > 0) & (res.B_exp > 0)].copy()
    ok["score"] = ok[["A_trim", "B_trim"]].min(axis=1)
    return ok.sort_values("score", ascending=False).head(top)


def masks(S):
    return {"none": s.accept_mask(S), "d1": s.accept_mask(S, d1=True), "d1h4": s.accept_mask(S, d1=True, h4=True)}


def run_fixed():
    P = g.prepare("XAUUSD", 15)
    S = g.setups_frame(P, k=10)
    rows = []
    for (fn, acc), sl, tpk in itertools.product(masks(S).items(), (0.0, 20.0, 30.0, 40.0),
                                                ("TP2", "TP3", "1R", "2R", "3R")):
        rr = {"1R": 1.0, "2R": 2.0, "3R": 3.0}.get(tpk, 0.0)
        tp = TPS.get(tpk, (0.0, 0.0, 1.0))
        r, Q = g.mtf_frame(P, S, P, acc, fe=0.618, fs=0.70, buf=0.5, mode=3, tp=tp, fixed_sl=sl, fixed_rr=rr,
                           tf_set=15, tf_ex=15)
        rows.append(dict(filt=fn, sl=sl or "estruct", tp=tpk, **stats(r, Q)))
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "fixed_sl.csv", index=False)
    print(res.round(3).to_string(index=False))


def run_mtf(name="XAUUSD", save=True):
    P5 = g.prepare(name, 5)
    rows = []
    for sn, (tf, k) in STRUCT.items():
        Ps = g.prepare(name, tf)
        S = g.setups_frame(Ps, k=k, name=name)
        for (fn, acc), fe, fs, buf, mode, tpk in itertools.product(
                masks(S).items(), (0.5, 0.618), (0.70, 0.786, 1.0), (0.5, 1.0, 2.0), (1, 3), ("TP2", "TP3")):
            r, Q = g.mtf_frame(Ps, S, P5, acc, fe=fe, fs=fs, buf=buf, mode=mode, tp=TPS[tpk], name=name,
                               tf_set=tf, tf_ex=5)
            rows.append(dict(struct=sn, filt=fn, fe=fe, fs=fs, buf=buf, mode=mode, tp=tpk, **stats(r, Q)))
        print(sn, "listo", flush=True)
    res = pd.DataFrame(rows)
    if save:
        res.to_csv(OUT / f"mtf_{name}.csv", index=False)
    return res


if __name__ == "__main__":
    what = sys.argv[1]
    if what == "fixed":
        run_fixed()
    elif what == "mtf":
        res = run_mtf()
        print(f"{len(res)} combinaciones; pasan: {((res.A_n>=40)&(res.B_n>=40)&(res.A_exp>0)&(res.B_exp>0)).sum()}")
        print(pick(res, 15).round(3).to_string(index=False))
        print("\nPor estructura (mejor de cada una):")
        for sn in STRUCT:
            print(pick(res[res.struct == sn], 3).round(3).to_string(index=False))
