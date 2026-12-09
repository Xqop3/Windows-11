"""Resultados de la configuración por defecto del indicador GRZ v4.3 (la que trae el Pine).

Reglas: pivote 10, impulso >= 0.30%, BOS, EMA50 H1 a favor, EMA20 diaria a favor, zona en el
61.8%, invalidación en el 70%, entrada con vela de reacción que cierra de vuelta sobre el nivel,
stop 0.5 ATR más allá del extremo en la zona, todo en TP3 (161.8%), cierre por tiempo a 3 días.
Uso: python backtest/grz_final.py [--spread 0.30]"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grz_study as s  # noqa: E402
import vb_donchian as v  # noqa: E402
import vb_grz2 as g  # noqa: E402

CFG = dict(fe=0.618, fs=0.70, buf=0.5, mode=3, tp=(0.0, 0.0, 1.0), max_wait=60, max_hold_days=3, min_risk_atr=0.0)


def main(spread):
    for name, tf, k in (("XAUUSD", 15, 10), ("XAUUSD", 30, 5), ("XAUUSD", 5, 30), ("XAGUSD", 15, 10)):
        if name == "XAUUSD":
            v.SPREAD[name] = spread
        P = g.prepare(name, tf)
        S = g.setups_frame(P, k=k, name=name)
        r, _ = g.seq_frame(P, S, s.accept_mask(S, d1=True), name=name, tf=tf, **CFG)
        eq = r.cumsum()
        los = (r <= 0).astype(int)
        streak = los.groupby((los != los.shift()).cumsum()).cumsum().max()
        t = r.mean() / (r.std() / np.sqrt(len(r)))
        yr = r.groupby(r.index.year).agg(["count", "mean"])
        rs = r.sort_values()
        print(f"{name} M{tf} (pivote {k}): {len(r)} trades, {r.mean():+.3f} R/trade (t {t:.2f}), aciertos {(r > 0).mean():.0%}, "
              f"total {r.sum():+.0f} R, DD máx {(eq.cummax() - eq).max():.0f} R, racha perdedora {streak}, "
              f"sin las 5 mejores {rs.iloc[:-5].mean():+.3f} R")
        print("   " + " | ".join(f"{y}: {int(a['count'])} trades {a['mean']:+.2f} R" for y, a in yr.iterrows()))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--spread", type=float, default=0.30)
    main(ap.parse_args().spread)
