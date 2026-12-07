"""Patrones de velas del PDF 'Acción del precio': martillo/estrella fugaz (pin bar), envolvente, estrella de la
mañana/tarde, tres soldados/cuervos. Variante 'filtro': solo a favor de la tendencia (EMA) o solo en
soporte/resistencia (mínimo/máximo de N velas). Entrada en apertura siguiente, stop k*ATR, objetivo RR*stop.
Walk-forward IS 2021-23 / OOS 2024-26, spread descontado, fills realistas (vb_donchian.simulate)."""
import itertools, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v


def ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()


def patterns(o, h, l, c):
    body = np.abs(c - o); rng = np.maximum(h - l, 1e-12)
    up = h - np.maximum(o, c); lo = np.minimum(o, c) - l
    p = {}
    hammer = (body <= 0.3 * rng) & (lo >= 2 * body) & (lo >= 0.6 * rng) & (up <= 0.15 * rng)   # alcista
    star = (body <= 0.3 * rng) & (up >= 2 * body) & (up >= 0.6 * rng) & (lo <= 0.15 * rng)      # bajista
    p["pin"] = hammer.astype(int) - star.astype(int)
    o1, c1 = np.roll(o, 1), np.roll(c, 1)
    bull_eng = (c1 < o1) & (c > o) & (c >= o1) & (o <= c1) & (body > np.abs(c1 - o1))
    bear_eng = (c1 > o1) & (c < o) & (c <= o1) & (o >= c1) & (body > np.abs(c1 - o1))
    p["engulf"] = bull_eng.astype(int) - bear_eng.astype(int)
    o2, c2 = np.roll(o, 2), np.roll(c, 2)
    morning = (c2 < o2) & (np.abs(c1 - o1) <= 0.3 * np.abs(c2 - o2)) & (c > o) & (c > (o2 + c2) / 2)
    evening = (c2 > o2) & (np.abs(c1 - o1) <= 0.3 * np.abs(c2 - o2)) & (c < o) & (c < (o2 + c2) / 2)
    p["star"] = morning.astype(int) - evening.astype(int)
    big = body >= 0.6 * rng
    sold = (c > o) & (c1 > o1) & (c2 > o2) & (c > c1) & (c1 > c2) & big & np.roll(big, 1) & np.roll(big, 2)
    crow = (c < o) & (c1 < o1) & (c2 < o2) & (c < c1) & (c1 < c2) & big & np.roll(big, 1) & np.roll(big, 2)
    p["three"] = sold.astype(int) - crow.astype(int)   # continuación (a favor del movimiento)
    for k in p:
        p[k][:3] = 0
    return p


def main(tfs=(15, 60)):
    rows = []
    for tf in tfs:
        max_hold = int(2 * 24 * 60 / tf)
        for name in v.SPREAD:
            df = v.load(name, tf)
            split = pd.Timestamp("2024-01-01", tz=df.index.tz)
            o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
            atr = v.atr_wilder(h, l, c)
            pats = patterns(o, h, l, c)
            e200 = ema(c, 200)
            hh = pd.Series(h).rolling(50).max().shift(1).to_numpy(); ll = pd.Series(l).rolling(50).min().shift(1).to_numpy()
            near_sup = (l <= ll + 0.5 * atr); near_res = (h >= hh - 0.5 * atr)
            for pname, base in pats.items():
                for filt in ("none", "trend", "sr", "counter_trend"):
                    sig = base.copy()
                    if filt == "trend":
                        sig = np.where((sig == 1) & (c > e200), 1, np.where((sig == -1) & (c < e200), -1, 0))
                    elif filt == "counter_trend":
                        sig = np.where((sig == 1) & (c < e200), 1, np.where((sig == -1) & (c > e200), -1, 0))
                    elif filt == "sr":
                        sig = np.where((sig == 1) & near_sup, 1, np.where((sig == -1) & near_res, -1, 0))
                    for sm, rr in itertools.product([1.0, 1.5, 2.0], [1.0, 2.0, 3.0]):
                        idx, rs = v.simulate(o, h, l, sig.astype(np.int64), atr, sm, rr, v.SPREAD[name], max_hold)
                        r = pd.Series(rs, index=df.index[idx]) if len(idx) else pd.Series([], index=df.index[:0], dtype=float)
                        a, b = v.stats_of(r[r.index < split]), v.stats_of(r[r.index >= split])
                        rows.append(dict(tf=tf, name=name, pat=pname, filt=filt, stop=sm, rr=rr,
                                         n_is=a["n"], exp_is=a["exp"], n_oos=b["n"], exp_oos=b["exp"], t_oos=b["t"]))
            print("tf", tf, name, "ok", flush=True)
    res = pd.DataFrame(rows); res.to_csv(v.DATA / "vb_candles.csv", index=False)
    pd.set_option("display.width", 200)
    ok = res[(res.n_is >= 100) & (res.n_oos >= 100)]
    print("\nCombos con n suficiente:", len(ok), "| OOS>0:", f"{(ok.exp_oos>0).mean():.0%}", "| mediana OOS", f"{ok.exp_oos.median():+.3f}R")
    print("\nPor patron/filtro (mediana OOS, %>0):")
    print(ok.groupby(["pat", "filt"]).agg(med=("exp_oos", "median"), pos=("exp_oos", lambda x: (x > 0).mean()), n=("exp_oos", "size")).round(3).to_string())
    print("\nMejores por IS que se sostienen OOS (IS>0.05 y OOS>0.05, t_oos>2):")
    best = ok[(ok.exp_is > 0.05) & (ok.exp_oos > 0.05) & (ok.t_oos > 2)].sort_values("t_oos", ascending=False).head(12)
    print(best.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
