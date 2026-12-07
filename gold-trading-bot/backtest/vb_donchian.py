"""Validación de largo plazo del Donchian con datos Dukascopy (5 años) y walk-forward.

Réplica vectorizada de DonchianBreakoutStrategy + fills realistas (entrada en la apertura de la
vela siguiente, gap en la apertura, mecha toca stop => stop, stop y objetivo en la misma vela =>
stop primero). Resultados en múltiplos de R (riesgo por operación), descontando spread.
Uso: python backtest/vb_donchian.py [--tf 15]"""
import argparse
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit
from scipy import stats

DATA = Path(__file__).resolve().parent.parent / "data" / "dukascopy"
SPREAD = {"XAUUSD": 0.30, "XAGUSD": 0.03, "SP500": 0.6, "NAS100": 2.0, "DJ30": 3.0, "BRENT": 0.05}


def load(name, tf):
    df = pd.read_csv(DATA / f"{name}_M5.csv", index_col=0, parse_dates=True)
    df = df[["open", "high", "low", "close"]]
    if tf != 5:
        df = df.resample(f"{tf}min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    return df


def atr_wilder(h, l, c, n=14):
    pc = np.roll(c, 1); pc[0] = c[0]
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    return pd.Series(tr).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


@njit(cache=True)
def simulate(o, h, l, sig, atr, stop_mult, rr, spread, max_hold):
    """Devuelve (índice_entrada, R) por operación. Una posición a la vez."""
    n = len(o)
    idx = []; rs = []
    i = 0
    while i < n - 2:
        s = sig[i]  # señal con la vela i ya cerrada -> entra en open[i+1]
        if s == 0 or not np.isfinite(atr[i]) or atr[i] <= 0:
            i += 1
            continue
        e = i + 1
        entry = o[e]
        d = stop_mult * atr[i]
        sl = entry - s * d
        tp = entry + s * rr * d
        r = 0.0
        j = e
        done = False
        while j < n and j - e <= max_hold:
            if s == 1:
                if o[j] <= sl:       # gap contra: fill en la apertura
                    r = (o[j] - entry) / d; done = True
                elif l[j] <= sl:     # mecha toca stop (stop primero)
                    r = -1.0; done = True
                elif h[j] >= tp:
                    r = rr; done = True
            else:
                if o[j] >= sl:
                    r = (entry - o[j]) / d; done = True
                elif h[j] >= sl:
                    r = -1.0; done = True
                elif l[j] <= tp:
                    r = rr; done = True
            if done:
                break
            j += 1
        if not done:
            j = min(j, n - 1)
            r = s * (o[j] - entry) / d
        r -= spread / d
        idx.append(e); rs.append(r)
        i = j + 1
    return np.array(idx), np.array(rs)


def signals(df, channel, ema_n):
    c = df["close"]
    hh = df["high"].rolling(channel).max().shift(1)
    ll = df["low"].rolling(channel).min().shift(1)
    ema = c.ewm(span=ema_n, adjust=False).mean()
    up = c > hh; dn = c < ll
    long_ = up & ~up.shift(1, fill_value=False) & (c > ema)
    short = dn & ~dn.shift(1, fill_value=False) & (c < ema)
    return (long_.astype(np.int64) - short.astype(np.int64)).to_numpy()


def run(df, name, channel, ema_n, stop_mult, rr, max_hold):
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    atr = atr_wilder(h, l, c)
    sig = signals(df, channel, ema_n)
    idx, rs = simulate(o, h, l, sig, atr, stop_mult, rr, SPREAD[name], max_hold)
    return pd.Series(rs, index=df.index[idx]) if len(idx) else pd.Series(dtype=float)


def stats_of(r):
    if len(r) < 20:
        return dict(n=len(r), exp=np.nan, tot=np.nan, t=np.nan, win=np.nan)
    return dict(n=len(r), exp=r.mean(), tot=r.sum(), t=r.mean() / (r.std(ddof=1) / np.sqrt(len(r))), win=(r > 0).mean())


def main(tf):
    grid = list(itertools.product([24, 48, 96], [100, 200, 400], [1.5, 2.0, 3.0], [1.5, 2.0, 3.0]))
    max_hold = int(5 * 24 * 60 / tf)  # máx 5 días
    rows = []
    for name in SPREAD:
        df = load(name, tf)
        split = pd.Timestamp("2024-01-01", tz=df.index.tz)
        for (ch, ema_n, sm, rr) in grid:
            r = run(df, name, ch, ema_n, sm, rr, max_hold)
            a, b = stats_of(r[r.index < split]), stats_of(r[r.index >= split])
            rows.append(dict(name=name, ch=ch, ema=ema_n, sm=sm, rr=rr,
                             n_is=a["n"], exp_is=a["exp"], t_is=a["t"], n_oos=b["n"], exp_oos=b["exp"], t_oos=b["t"], tot_oos=b["tot"]))
        print(name, "ok", flush=True)
    res = pd.DataFrame(rows)
    res.to_csv(DATA / f"vb_donchian_M{tf}.csv", index=False)
    pd.set_option("display.width", 200)
    print(f"\n=== TF M{tf}: combos {len(grid)} por activo ===")
    for name, g in res.groupby("name"):
        top = g.sort_values("exp_is", ascending=False).head(5)  # elegir con la muestra 2021-23
        print(f"\n{name}: % combos con expectancy>0 en IS: {(g.exp_is > 0).mean():.0%} | en OOS: {(g.exp_oos > 0).mean():.0%} | mediana exp OOS: {g.exp_oos.median():+.3f}R")
        print("mejores 5 por IS -> resultado OOS (2024-26):")
        print(top[["ch", "ema", "sm", "rr", "n_is", "exp_is", "n_oos", "exp_oos", "t_oos"]].round(3).to_string(index=False))
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", type=int, default=15)
    main(ap.parse_args().tf)
