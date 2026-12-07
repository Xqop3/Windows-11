"""Walk-forward 5 años (IS 2021-23 / OOS 2024-26) de RSI-pullback y Bollinger-squeeze, con el simulador realista de vb_donchian."""
import itertools, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v


def rsi(c, n):
    d = c.diff(); up = d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean(); dn = (-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def sig_rsi(df, rn, lo, ema_n):
    c = df["close"]; r = rsi(c, rn); ema = c.ewm(span=ema_n, adjust=False).mean()
    long_ = (c > ema) & (r < lo) & (r.shift(1) >= lo)
    short = (c < ema) & (r > 100 - lo) & (r.shift(1) <= 100 - lo)
    return (long_.astype(np.int64) - short.astype(np.int64)).to_numpy()


def sig_sq(df, bbn, pct, ema_n):
    c = df["close"]; m = c.rolling(bbn).mean(); s = c.rolling(bbn).std(); w = (4 * s) / m
    thr = w.rolling(200).quantile(pct / 100)
    sq = (w <= thr).shift(1).rolling(6).max().fillna(0).astype(bool)
    up_b, lo_b = m + 2 * s, m - 2 * s
    long_ = sq & (c > up_b) & (c.shift(1) <= up_b.shift(1))
    short = sq & (c < lo_b) & (c.shift(1) >= lo_b.shift(1))
    return (long_.astype(np.int64) - short.astype(np.int64)).to_numpy()


def evaluate(df, name, sig, sm, rr, mh):
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    atr = v.atr_wilder(h, l, c)
    idx, rs = v.simulate(o, h, l, sig, atr, sm, rr, v.SPREAD[name], mh)
    return pd.Series(rs, index=df.index[idx]) if len(idx) else pd.Series([], index=df.index[:0], dtype=float)


def main(tf=15):
    mh = int(5 * 24 * 60 / tf); out = []
    for name in v.SPREAD:
        df = v.load(name, tf); split = pd.Timestamp("2024-01-01", tz=df.index.tz)
        fam = {"rsi": [(sig_rsi(df, rn, lo, e), (rn, lo, e)) for rn, lo, e in itertools.product([5, 7, 14], [15, 20, 30], [100, 200, 400])],
               "squeeze": [(sig_sq(df, b, p, 0), (b, p, 0)) for b, p in itertools.product([20, 40], [10, 20, 30])]}
        for fname, items in fam.items():
            for sig, prm in items:
                for sm, rr in itertools.product([1.5, 2.0, 3.0], [1.5, 2.0, 3.0]):
                    r = evaluate(df, name, sig, sm, rr, mh)
                    a, b = v.stats_of(r[r.index < split]), v.stats_of(r[r.index >= split])
                    out.append(dict(name=name, fam=fname, prm=str(prm), sm=sm, rr=rr, n_is=a["n"], exp_is=a["exp"], n_oos=b["n"], exp_oos=b["exp"], t_oos=b["t"]))
        print(name, "ok", flush=True)
    res = pd.DataFrame(out); res.to_csv(v.DATA / f"vb_others_M{tf}.csv", index=False)
    pd.set_option("display.width", 200)
    for (name, fam), g in res.groupby(["name", "fam"]):
        top = g.sort_values("exp_is", ascending=False).head(3)
        print(f"\n{name} {fam}: IS>0 {(g.exp_is>0).mean():.0%} | OOS>0 {(g.exp_oos>0).mean():.0%} | med OOS {g.exp_oos.median():+.3f}R")
        print(top[["prm", "sm", "rr", "n_is", "exp_is", "n_oos", "exp_oos", "t_oos"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 15)
