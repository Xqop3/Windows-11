"""Descarga velas M5 de Dukascopy (años de historia, gratis) a data/dukascopy/<NOMBRE>_M5.csv.
Uso: python scripts/download_dukascopy.py --years 5 [--names XAUUSD,SP500]. Reanudable por trozos mensuales."""
import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import dukascopy_python as dk
import dukascopy_python.instruments as ins
import pandas as pd

OUT = Path(__file__).resolve().parent.parent / "data" / "dukascopy"
MAP = {"XAUUSD": ins.I_XAU_USD, "XAGUSD": ins.I_XAG_USD, "SP500": ins.I_USA500_IDX_USD,
       "NAS100": ins.I_USATECH_IDX_USD, "DJ30": ins.I_USA30_IDX_USD, "BRENT": ins.I_BRENT_CMD_USD}


def fetch_month(inst, start, end):
    df = dk.to_dataframe(dk.fetch_candles(inst, 5, dk.TimeUnit.MINUTE, dk.OfferSide.BID, start, end))
    return df


def main(names, years):
    OUT.mkdir(parents=True, exist_ok=True)
    end = datetime.now(tz=timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=int(365 * years))
    for name in names:
        chunks, cur = [], start
        while cur < end:
            nxt = min(cur + timedelta(days=30), end)
            part = OUT / "parts" / f"{name}_{cur:%Y%m%d}.csv"
            part.parent.mkdir(exist_ok=True)
            if part.exists():
                chunks.append(pd.read_csv(part, index_col=0, parse_dates=True))
            else:
                df = fetch_month(MAP[name], cur, nxt)
                df.to_csv(part)
                chunks.append(df)
                print(name, cur.date(), len(df), flush=True)
            cur = nxt
        full = pd.concat([c for c in chunks if len(c)]).sort_index()
        full = full[~full.index.duplicated()]
        full.to_csv(OUT / f"{name}_M5.csv")
        print("OK", name, len(full), full.index.min(), full.index.max(), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", default=",".join(MAP))
    ap.add_argument("--years", type=float, default=5)
    a = ap.parse_args()
    main(a.names.split(","), a.years)
