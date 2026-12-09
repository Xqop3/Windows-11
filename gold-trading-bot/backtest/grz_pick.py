"""Selección pre-registrada sobre los barridos de grz_study.py.
Regla: A_n>=40 y B_n>=40, A_exp>0 y B_exp>0; ordenar por min(A_trim, B_trim) (media sin las 2
mejores operaciones de cada periodo). C (2026), otras temporalidades y plata solo se miran después."""
import sys
from pathlib import Path

import pandas as pd

D = Path(__file__).resolve().parent.parent / "data" / "grz"
KEY = ["filt", "fe", "fs", "buf", "tp", "mode"]
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 40)


def load(name, tf):
    return pd.read_csv(D / f"study_{name}_{tf}.csv")


def pick(res, top=12):
    ok = res[(res.A_n >= 40) & (res.B_n >= 40) & (res.A_exp > 0) & (res.B_exp > 0)].copy()
    ok["score"] = ok[["A_trim", "B_trim"]].min(axis=1)
    return ok.sort_values("score", ascending=False).head(top)


if __name__ == "__main__":
    base = load("XAUUSD", 15)
    print(f"Oro M15: {len(base)} combinaciones; pasan el filtro: "
          f"{((base.A_n>=40)&(base.B_n>=40)&(base.A_exp>0)&(base.B_exp>0)).sum()}")
    cols = KEY + ["n", "A_n", "A_exp", "A_trim", "B_n", "B_exp", "B_trim", "C_n", "C_exp", "C_trim", "dd", "top3"]
    top = pick(base)
    print(top[cols].round(3).to_string(index=False))
    others = {(n, t): load(n, t) for n, t in (("XAUUSD", 5), ("XAUUSD", 30), ("XAGUSD", 15))}
    print("\nMismas reglas en otras temporalidades / plata (exp total y por periodo):")
    for _, r in top.iterrows():
        line = " ".join(f"{k}={r[k]}" for k in KEY)
        parts = []
        for (n, t), df in others.items():
            m = df
            for k in KEY:
                m = m[m[k] == r[k]]
            if len(m):
                x = m.iloc[0]
                parts.append(f"{n[:3]}M{t}: {x.n:.0f}tr {x.exp:+.2f} (A {x.A_exp:+.2f} B {x.B_exp:+.2f} C {x.C_exp:+.2f})")
        print(line, "|", " | ".join(parts))
