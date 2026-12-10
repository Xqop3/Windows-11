"""Scalping en oro M5 con como máximo UNA operación al día (cierre obligado a las 16:00 NY).
Familias probadas (todas con sesgo opcional de mayor temporalidad: EMA20 D1, EMA20 semanal, apertura del día):
  sweep: barrido del rango asiático en Londres/NY y cierre de vuelta dentro -> operar la reversión.
  orb:   ruptura del rango de apertura (Londres 03:00 o NY 09:30, primeros 15/30/60 min) a favor del sesgo.
  pull:  retroceso a la EMA 20 de M5 a favor del sesgo durante Londres+NY, con vela de reacción.
  grz:   el GRZ (zona Fibonacci + confirmación) en M5, primer trade del día.
Ejecución: entrada en la apertura de la vela siguiente, spread descontado, stop primero si se tocan
ambos en la misma vela, gaps al precio de apertura.
Regla fijada antes de correrlo: >= 150 trades/año en promedio, esperanza > 0 en 2021-23 (A) y en
2024-25 (B); ordenar por el peor de A y B quitando sus 5 mejores operaciones. 2026 (C) se mira después.
Uso: python backtest/scalp_m5.py"""
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v  # noqa: E402
import vb_grz2 as g  # noqa: E402
import grz_daily as gd  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "data" / "grz"
SPREAD = 0.30
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 40)


def prep():
    P = g.prepare("XAUUSD", 5)
    df = P["df"]
    ny = df.index.tz_convert("America/New_York")
    P["hm"] = np.asarray(ny.hour * 60 + ny.minute)
    key = (ny + pd.Timedelta(hours=7)).normalize()
    P["day"] = pd.factorize(key)[0].astype(np.int64)
    F = gd.daily_features(P)
    P["bias_week"] = F["week"]
    P["bias_today"] = F["today"]
    P["bias_d1"] = np.sign(P["c"] - P["ema_d1"])
    P["ema20"] = pd.Series(P["c"]).ewm(span=20, adjust=False).mean().to_numpy()
    return P


@njit(cache=True)
def run_day1(o, h, l, c, day, hm, sig, stp, tgt, spread, exit_hm):
    """sig[t] = +1/-1 al cierre de t; entra en o[t+1]; stp/tgt precios. Un trade por día como máximo."""
    n = len(o)
    res = []
    last_day = -1
    t = 0
    while t < n - 1:
        if sig[t] == 0 or day[t] == last_day:
            t += 1
            continue
        d = sig[t]
        px = o[t + 1]
        sl = stp[t]
        tp = tgt[t]
        risk = (px - sl) * d
        if risk <= 3 * spread or (tp - px) * d <= 0:
            t += 1
            continue
        last_day = day[t]
        j = t + 1
        ex = c[n - 1]
        while j < n:
            if j > t + 1 and ((d == 1 and o[j] <= sl) or (d == -1 and o[j] >= sl)):
                ex = o[j]
                break
            if (d == 1 and l[j] <= sl) or (d == -1 and h[j] >= sl):
                ex = sl
                break
            if (d == 1 and h[j] >= tp) or (d == -1 and l[j] <= tp):
                ex = tp
                break
            if day[j] != day[t] or hm[j] >= exit_hm and hm[t] < exit_hm:
                ex = o[j]
                break
            j += 1
        res.append((float(t + 1), (ex - px) * d / risk - spread / risk, risk))
        t = j
    out = np.empty((len(res), 3))
    for i in range(len(res)):
        for k in range(3):
            out[i, k] = res[i][k]
    return out


def bias_mask(P, kind):
    if kind == "none":
        return np.ones(len(P["o"]))
    s = P["bias_d1"].copy()
    if kind in ("d1w", "d1wt"):
        s = np.where(np.sign(P["bias_week"]) == s, s, 0)
    if kind in ("d1t", "d1wt"):
        s = np.where(np.sign(P["bias_today"]) == s, s, 0)
    return np.nan_to_num(s)


def sig_sweep(P, start, end, rr, buf_atr, tgt_kind):
    o, h, l, c, atr, hm = P["o"], P["h"], P["l"], P["c"], P["atr"], P["hm"]
    n = len(o)
    asia = P["in_asia"]
    day = P["day"]
    sig = np.zeros(n)
    stp = np.full(n, np.nan)
    tgt = np.full(n, np.nan)
    # rango asiático del día (cerrado al salir de Asia) y extremos desde entonces
    df = pd.DataFrame({"h": h, "l": l, "day": day, "asia": asia})
    ah = df[df.asia].groupby("day").h.max()
    al = df[df.asia].groupby("day").l.min()
    A_h = ah.reindex(day).to_numpy()
    A_l = al.reindex(day).to_numpy()
    win = (hm >= start) & (hm < end) & ~asia
    run_h = df.h.where(win).groupby(df.day).cummax().to_numpy()
    run_l = df.l.where(win).groupby(df.day).cummin().to_numpy()
    sh = win & (run_h > A_h) & (c < A_h) & (c < o)
    sl_ = win & (run_l < A_l) & (c > A_l) & (c > o)
    sig[sl_] = 1
    sig[sh] = -1
    stp = np.where(sig == 1, run_l - buf_atr * atr, np.where(sig == -1, run_h + buf_atr * atr, np.nan))
    risk = np.abs(c - stp)
    if tgt_kind == "rr":
        tgt = c + sig * rr * risk
    else:  # el otro lado del rango asiático
        tgt = np.where(sig == 1, A_h, np.where(sig == -1, A_l, np.nan))
    return sig, stp, tgt


def sig_orb(P, open_hm, mins, end, rr, stop_kind):
    o, h, l, c, hm, day = P["o"], P["h"], P["l"], P["c"], P["hm"], P["day"]
    df = pd.DataFrame({"h": h, "l": l, "day": day})
    inr = (hm >= open_hm) & (hm < open_hm + mins)
    rh = df.h.where(inr).groupby(df.day).transform("max").to_numpy()
    rl = df.l.where(inr).groupby(df.day).transform("min").to_numpy()
    win = (hm >= open_hm + mins) & (hm < end)
    sig = np.zeros(len(o))
    sig[win & (c > rh)] = 1
    sig[win & (c < rl)] = -1
    mid = (rh + rl) / 2
    stp = np.where(sig == 1, rl if stop_kind == "far" else mid, np.where(sig == -1, rh if stop_kind == "far" else mid, np.nan))
    if stop_kind == "far":
        stp = np.where(sig == 1, rl, np.where(sig == -1, rh, np.nan))
    tgt = c + sig * rr * np.abs(c - stp)
    return sig, stp, tgt


def sig_pull(P, start, end, rr, buf_atr):
    o, h, l, c, atr, hm, e = P["o"], P["h"], P["l"], P["c"], P["atr"], P["hm"], P["ema20"]
    win = (hm >= start) & (hm < end)
    h1 = np.roll(h, 1)
    l1 = np.roll(l, 1)
    lo3 = pd.Series(l).rolling(3).min().to_numpy()
    hi3 = pd.Series(h).rolling(3).max().to_numpy()
    sig = np.zeros(len(o))
    sig[win & (lo3 <= e) & (c > e) & (c > o) & (c > h1)] = 1
    sig[win & (hi3 >= e) & (c < e) & (c < o) & (c < l1)] = -1
    stp = np.where(sig == 1, lo3 - buf_atr * atr, np.where(sig == -1, hi3 + buf_atr * atr, np.nan))
    tgt = c + sig * rr * np.abs(c - stp)
    return sig, stp, tgt


def stats(r, years):
    o = {"n": len(r), "per_yr": len(r) / years, "win": (r > 0).mean(), "exp": r.mean()}
    for p, (a, b) in {"A": (2021, 2023), "B": (2024, 2025), "C": (2026, 2026)}.items():
        x = r[(r.index.year >= a) & (r.index.year <= b)]
        o[f"{p}_n"] = len(x)
        o[f"{p}_win"] = (x > 0).mean() if len(x) else np.nan
        o[f"{p}_exp"] = x.mean() if len(x) else np.nan
        o[f"{p}_trim"] = x.sort_values().iloc[:-5].mean() if len(x) > 5 else np.nan
    eq = r.cumsum()
    o["dd"] = (eq.cummax() - eq).max() if len(r) else np.nan
    return o


def evaluate(P, sig, stp, tgt, bias, exit_hm=16 * 60):
    b = bias_mask(P, bias)
    s = np.where((b != 0) & (np.sign(sig) == np.sign(b)), sig, 0) if bias != "none" else sig
    s = np.nan_to_num(s).astype(np.float64)
    Q = run_day1(P["o"], P["h"], P["l"], P["c"], P["day"], P["hm"], s, np.nan_to_num(stp), np.nan_to_num(tgt), SPREAD, exit_hm)
    idx = P["df"].index
    r = pd.Series(Q[:, 1], index=idx[Q[:, 0].astype(int)]) if len(Q) else pd.Series([], dtype=float)
    return r, Q


def main():
    P = prep()
    years = (P["df"].index[-1] - P["df"].index[0]).days / 365.25
    rows = []
    biases = ("none", "d1", "d1w", "d1t", "d1wt")
    for (st, en), rr, buf, tk, bias in itertools.product(((180, 600), (180, 720), (510, 720)), (1.0, 1.5, 2.0), (0.0, 0.5),
                                                         ("rr", "range"), biases):
        if tk == "range" and rr != 1.0:
            continue
        r, Q = evaluate(P, *sig_sweep(P, st, en, rr, buf, tk), bias)
        rows.append(dict(fam="sweep", cfg=f"{st}-{en} rr{rr if tk=='rr' else 'rango'} buf{buf}", bias=bias, **stats(r, years)))
    for (oh, end), mins, rr, sk, bias in itertools.product(((180, 480), (570, 780)), (15, 30, 60), (1.0, 1.5, 2.0), ("far", "mid"), biases):
        r, Q = evaluate(P, *sig_orb(P, oh, mins, end, rr, sk), bias)
        rows.append(dict(fam="orb", cfg=f"{oh}+{mins} rr{rr} stop{sk}", bias=bias, **stats(r, years)))
    for (st, en), rr, buf, bias in itertools.product(((180, 600), (180, 720), (510, 720)), (1.0, 1.5, 2.0), (0.3, 1.0), biases[1:]):
        r, Q = evaluate(P, *sig_pull(P, st, en, rr, buf), bias)
        rows.append(dict(fam="pull", cfg=f"{st}-{en} rr{rr} buf{buf}", bias=bias, **stats(r, years)))
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "scalp_m5.csv", index=False)
    ok = res[(res.per_yr >= 150) & (res.A_exp > 0) & (res.B_exp > 0)].copy()
    ok["score"] = ok[["A_trim", "B_trim"]].min(axis=1)
    cols = ["fam", "cfg", "bias", "n", "per_yr", "win", "exp", "A_win", "A_exp", "B_win", "B_exp", "C_n", "C_win", "C_exp", "dd", "score"]
    print(f"{len(res)} combinaciones; con >=150 trades/año: {(res.per_yr >= 150).sum()}; cumplen la regla: {len(ok)}")
    print(ok.sort_values("score", ascending=False)[cols].head(15).round(3).to_string(index=False))
    print("\nMejor de cada familia sin exigir la frecuencia (por puntuación):")
    res["score"] = res[["A_trim", "B_trim"]].min(axis=1)
    for fam in ("sweep", "orb", "pull"):
        print(res[res.fam == fam].sort_values("score", ascending=False)[cols].head(4).round(3).to_string(index=False))


if __name__ == "__main__":
    main()
