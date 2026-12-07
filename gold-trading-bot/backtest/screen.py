"""Barrido sistemático: corre estrategias sobre muchos activos con parámetros derivados de MT5
(tamaño de contrato, lote mínimo, tamaño de punto, spread típico medido del historial) y
puntúa cada resultado con criterios de robustez (retorno, drawdown, ambas mitades, concentración).

Los resultados quedan en data/screen/results.csv (reanudable: salta trabajos ya hechos).

Uso:
    python backtest/screen.py --workers 10 --days 300 --balance 5000
    python backtest/screen.py --symbols SP500,NAS100 --jobs trend_ema_adx,box0700
"""

import argparse
import csv
import sqlite3
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import MetaTrader5 as mt5

# solo activos cotizados en USD: el backtest asume P&L en la moneda de cotización = USD
DEFAULT_SYMBOLS = [
    "SP500", "NAS100", "DJ30", "US2000", "CHINA50",
    "XAUUSD", "XAGUSD", "CL-OIL", "UKOUSD", "COPPER-C", "NG-C",
    "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD",
    "BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD", "LTCUSD", "DOGEUSD",
    "TSLA.24H", "NVIDIA.24H", "AAPL.24H", "AMZN.24H", "META.24H", "MSFT.24H", "GOOG.24H", "COIN.24H",
]

# nombre del trabajo -> (estrategia, args extra)
JOBS = {
    "trend_ema_adx": ("trend_ema_adx", []),
    "mean_reversion_ob_fvg": ("mean_reversion_ob_fvg", []),
    "liquidity_session": ("liquidity_session", []),
    "box0500": ("ny_range_breakout", ["--session-tz", "America/New_York", "--session-open-local", "05:00",
                                      "--tp1-risk-pct", "0.3", "--runner-risk-pct", "0.7", "--retest-window-minutes", "45"]),
    "box0700": ("ny_range_breakout", ["--session-tz", "America/New_York", "--session-open-local", "07:00",
                                      "--tp1-risk-pct", "0.3", "--runner-risk-pct", "0.7", "--retest-window-minutes", "45"]),
    "box0930": ("ny_range_breakout", ["--session-tz", "America/New_York", "--session-open-local", "09:30",
                                      "--tp1-risk-pct", "0.3", "--runner-risk-pct", "0.7", "--retest-window-minutes", "45"]),
    # estrategias genéricas (src/strategies/generic.py) en dos temporalidades
    "donchian_m5": ("donchian_breakout", []),
    "donchian_m15": ("donchian_breakout", ["--timeframe", "M15"]),
    "rsipull_m5": ("rsi_pullback", []),
    "rsipull_m15": ("rsi_pullback", ["--timeframe", "M15"]),
    "squeeze_m5": ("bb_squeeze_breakout", []),
    "squeeze_m15": ("bb_squeeze_breakout", ["--timeframe", "M15"]),
}

OUT_DIR = ROOT / "data" / "screen"
FIELDS = ["symbol", "job", "status", "trades", "ret_pct", "max_dd_pct", "h1_pct", "h2_pct", "win_pct",
          "top3_share_pct", "spread_pts", "contract", "vmin", "last_trade", "passes"]


def symbol_params(symbol: str, days: int) -> dict | None:
    info = mt5.symbol_info(symbol)
    if info is None:
        return None
    mt5.symbol_select(symbol, True)
    to = datetime.now(timezone.utc)
    rates = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M5, to - timedelta(days=days), to)
    if rates is None or len(rates) < 5000:
        return None
    spreads = [int(r["spread"]) for r in rates if r["spread"] > 0]
    return {
        "contract": info.trade_contract_size, "vmin": info.volume_min, "point": info.point,
        "spread": max(1, int(statistics.median(spreads))) if spreads else max(1, info.spread),
        "bars": len(rates),
    }


def score(journal: Path, balance: float) -> dict:
    c = sqlite3.connect(journal)
    t = c.execute("select entry_time, exit_time, pnl_usd from trades where exit_time is not null order by exit_time").fetchall()
    c.close()
    if not t:
        return {"trades": 0}
    eq = pk = balance
    dd = 0.0
    for _, _, p in t:
        eq += p
        pk = max(pk, eq)
        dd = max(dd, (pk - eq) / pk)
    a, z = datetime.fromisoformat(t[0][0]), datetime.fromisoformat(t[-1][1])
    mid = (a + (z - a) / 2).isoformat()
    h1 = sum(p for e, _, p in t if e < mid)
    h2 = sum(p for e, _, p in t if e >= mid)
    pnls = [p for *_, p in t]
    total = sum(pnls)
    top3 = sum(sorted(pnls)[-3:])
    return {
        "trades": len(t), "ret_pct": round(total / balance * 100, 1), "max_dd_pct": round(dd * 100, 1),
        "h1_pct": round(h1 / balance * 100, 1), "h2_pct": round(h2 / balance * 100, 1),
        "win_pct": round(100 * sum(p > 0 for p in pnls) / len(pnls)),
        "top3_share_pct": round(top3 / total * 100) if total > 0 else None,
        "last_trade": t[-1][1][:10],
    }


def passes(r: dict, days: int) -> bool:
    # el último trade debe estar cerca del final: si el freno de -15% paró el bot a mitad de la
    # ventana, el retorno parcial no es comparable con el de los que corrieron completo
    last_ok = r.get("last_trade", "") >= (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%d")
    return bool(r.get("trades", 0) >= 80 and r.get("ret_pct", 0) > 10 and r.get("h1_pct", 0) > 0
                and r.get("h2_pct", 0) > 0 and r.get("max_dd_pct", 100) < 20
                and (r.get("top3_share_pct") is None or r["top3_share_pct"] < 70) and last_ok)


def run_job(symbol: str, job: str, p: dict, days: int, balance: float) -> dict:
    strat, extra = JOBS[job]
    tag = f"scr_{job}"
    cmd = [sys.executable, str(ROOT / "backtest" / "run_strategy_backtest.py"), "--strategy", strat,
           "--symbol", symbol, "--days", str(days), "--contract-size", str(p["contract"]),
           "--volume-min", str(p["vmin"]), "--point-size", str(p["point"]),
           "--assumed-spread-points", str(p["spread"]), "--starting-balance", str(balance), "--tag", tag] + extra
    log = OUT_DIR / "logs" / f"{symbol}_{job}.log"
    with open(log, "w", encoding="utf-8") as fh:
        rc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=ROOT).returncode
    row = {"symbol": symbol, "job": job, "spread_pts": p["spread"], "contract": p["contract"], "vmin": p["vmin"]}
    journal = ROOT / "data" / f"journal_backtest_{strat}_{symbol}_{tag}.sqlite"
    if rc != 0 or not journal.exists():
        row["status"] = "error"
        return row
    row.update(score(journal, balance))
    row["status"] = "ok"
    row["passes"] = passes(row, days)
    return row


def main(symbols, job_names, days, balance, workers, out_name="results.csv"):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "logs").mkdir(exist_ok=True)
    out = OUT_DIR / out_name
    done = set()
    if out.exists():
        with open(out, encoding="utf-8") as fh:
            done = {(r["symbol"], r["job"]) for r in csv.DictReader(fh) if r["status"] in ("ok", "skip")}
    if not mt5.initialize():
        raise SystemExit(f"MT5 no inicializó: {mt5.last_error()}")

    params, rows = {}, []
    for s in symbols:
        params[s] = symbol_params(s, days)
        print(f"{s}: {'sin datos suficientes' if params[s] is None else params[s]}", flush=True)
    mt5.shutdown()

    pending = []
    for s in symbols:
        for j in job_names:
            if (s, j) in done:
                continue
            if params[s] is None:
                rows.append({"symbol": s, "job": j, "status": "skip"})
            else:
                pending.append((s, j))
    print(f"{len(pending)} trabajos pendientes, {workers} en paralelo", flush=True)

    new_file = not out.exists()
    with open(out, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        for r in rows:
            w.writerow(r)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(run_job, s, j, params[s], days, balance): (s, j) for s, j in pending}
            for f in as_completed(futs):
                r = f.result()
                w.writerow(r)
                fh.flush()
                print(f"{r['symbol']:11}{r['job']:22}{r.get('status'):6} trades={r.get('trades')} ret={r.get('ret_pct')}% "
                      f"dd={r.get('max_dd_pct')}% h1={r.get('h1_pct')} h2={r.get('h2_pct')} pasa={r.get('passes')}", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default=None, help="lista separada por comas (default: universo completo)")
    ap.add_argument("--jobs", default=",".join(JOBS), help=f"de: {list(JOBS)}")
    ap.add_argument("--days", type=int, default=300)
    ap.add_argument("--balance", type=float, default=5000.0)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--out", default="results.csv", help="archivo de resultados dentro de data/screen/")
    a = ap.parse_args()
    main(a.symbols.split(",") if a.symbols else DEFAULT_SYMBOLS, a.jobs.split(","), a.days, a.balance, a.workers, a.out)
