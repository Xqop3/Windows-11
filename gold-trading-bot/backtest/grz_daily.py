"""¿Analizar desde la tendencia diaria sube el porcentaje de aciertos a >= 50% sin perder dinero?
Filtros diarios (todos con datos del día anterior cerrado, sin mirar el futuro) combinados de a 1 y 2,
por varias salidas (stop fijo en $ con objetivo en R, y stop estructural).
Regla fijada antes de correrlo: aciertos >= 50% en 2021-23 (A) y en 2024-25 (B), esperanza > 0 en
ambos, n >= 40 en cada uno; ordenar por el peor de A y B quitando sus 2 mejores operaciones. 2026 (C)
se mira después. Uso: python backtest/grz_daily.py"""
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_grz2 as g  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "data" / "grz"
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 40)


def daily_features(P):
    """Lado (+1/-1) de cada vela M15 respecto a varias medidas de tendencia diaria del día anterior."""
    df = P["df"]
    ny = df.index.tz_convert("America/New_York")
    key = (ny + pd.Timedelta(hours=7)).normalize()
    d = pd.DataFrame({"o": df["open"].to_numpy(), "h": df["high"].to_numpy(), "l": df["low"].to_numpy(),
                      "c": df["close"].to_numpy(), "k": key}).groupby("k").agg(
        o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"))
    e20 = d.c.ewm(span=20, adjust=False).mean()
    e50 = d.c.ewm(span=50, adjust=False).mean()
    wk = d.c.resample("W-FRI").last()
    w20 = wk.ewm(span=20, adjust=False).mean().shift(1).reindex(d.index, method="ffill")
    hh = d.h.rolling(10).max()
    ll = d.l.rolling(10).min()
    f = pd.DataFrame(index=d.index)
    f["slope20"] = np.sign(e20 - e20.shift(5))                       # EMA20 diaria subiendo/bajando
    f["e20_50"] = np.sign(e20 - e50)                                 # EMA20 sobre/bajo EMA50
    f["c_e50"] = np.sign(d.c - e50)                                  # cierre sobre/bajo EMA50
    f["mom10"] = np.sign(d.c - d.c.shift(10))                        # momento de 10 días
    f["prev_day"] = np.sign(d.c - d.o)                               # vela diaria anterior a favor
    f["rng_pos"] = np.where((d.c - ll) / (hh - ll) > 0.5, 1, -1)     # cierre en la mitad alta del rango de 10 días
    f["week"] = np.sign(d.c - w20)                                   # sobre/bajo la EMA20 semanal
    f = f.shift(1)                                                   # solo días cerrados
    feats = {c: f[c].reindex(key).to_numpy() for c in f.columns}
    # intradía: precio sobre/bajo la apertura del día (dato del momento, sin futuro)
    day_open = d.o.reindex(key).to_numpy()
    feats["today"] = np.sign(P["c"] - day_open)
    return feats


EXITS = {
    "fijo30_1R": dict(fixed_sl=30, fixed_rr=1.0), "fijo30_1.5R": dict(fixed_sl=30, fixed_rr=1.5),
    "fijo30_2R": dict(fixed_sl=30, fixed_rr=2.0), "fijo20_1.5R": dict(fixed_sl=20, fixed_rr=1.5),
    "fijo40_1R": dict(fixed_sl=40, fixed_rr=1.0), "fijo40_1.5R": dict(fixed_sl=40, fixed_rr=1.5),
    "estr_1R": dict(fixed_rr=1.0), "estr_1.5R": dict(fixed_rr=1.5), "estr_TP1": dict(tp=(1.0, 0.0, 0.0)),
    "estr_TP2": dict(tp=(0.0, 1.0, 0.0)), "estr_TP3": dict(),
}


def stats(r):
    o = {"n": len(r), "win": (r > 0).mean(), "exp": r.mean()}
    for p, (a, b) in {"A": (2021, 2023), "B": (2024, 2025), "C": (2026, 2026)}.items():
        x = r[(r.index.year >= a) & (r.index.year <= b)]
        o[f"{p}_n"] = len(x)
        o[f"{p}_win"] = (x > 0).mean() if len(x) else np.nan
        o[f"{p}_exp"] = x.mean() if len(x) else np.nan
        o[f"{p}_trim"] = x.sort_values().iloc[:-2].mean() if len(x) > 2 else np.nan
    los = (r <= 0).astype(int)
    o["streak"] = los.groupby((los != los.shift()).cumsum()).cumsum().max() if len(r) else 0
    return o


def main():
    P = g.prepare("XAUUSD", 15)
    S = g.setups_frame(P, k=10)
    F = daily_features(P)
    t = S[:, 0].astype(int)
    d = S[:, 1]
    base = S[:, 16] > 0                                 # EMA20 diaria a favor (v4.3)
    fl = {k: (F[k][t] * d) > 0 for k in F}
    fl["h4"] = S[:, 15] > 0
    combos = [("d1",)] + [("d1", k) for k in fl] + [("d1", a, b) for a, b in itertools.combinations(fl, 2)]
    rows = []
    for cb in combos:
        acc = base.copy()
        for k in cb[1:]:
            acc &= fl[k]
        for en, kw in EXITS.items():
            r, _ = g.mtf_frame(P, S, P, acc, fe=0.618, fs=0.70, buf=0.5, mode=3,
                               **({"tp": (0.0, 0.0, 1.0)} | kw), tf_set=15, tf_ex=15)
            if len(r) < 20:
                continue
            rows.append(dict(filt="+".join(cb), exit=en, **stats(r)))
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "daily.csv", index=False)
    ok = res[(res.A_win >= 0.5) & (res.B_win >= 0.5) & (res.A_exp > 0) & (res.B_exp > 0) & (res.A_n >= 40) & (res.B_n >= 40)].copy()
    ok["score"] = ok[["A_trim", "B_trim"]].min(axis=1)
    print(f"{len(res)} combinaciones; cumplen la regla: {len(ok)}")
    cols = ["filt", "exit", "n", "win", "exp", "A_n", "A_win", "A_exp", "B_n", "B_win", "B_exp", "C_n", "C_win", "C_exp", "streak", "score"]
    print(ok.sort_values("score", ascending=False)[cols].head(20).round(3).to_string(index=False))
    print("\nReferencia (solo filtro diario v4.3):")
    print(res[res.filt == "d1"][cols[:-1]].round(3).to_string(index=False))
    print("\nEfecto de cada filtro solo (con fijo30_2R):")
    print(res[(res.exit == "fijo30_2R") & (res.filt.str.count(r"\+") <= 1)][cols[:-1]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()
