"""Paper trading en vivo para UN índice con ny_range_breakout — pensado para correr varias
instancias en simultáneo (una por índice), cada una 100% independiente: su propia conexión a
MT5, su propio journal, su propio archivo de estado para el dashboard. No comparten nada entre
sí ni con el sistema de oro (scripts/run_paper.py / run_live.py).

Uso (una terminal por índice):
    python scripts/run_paper_index.py --symbol SP500 --contract-size 1.0 --volume-min 0.1 \
        --tp1-risk-pct 0.3 --runner-risk-pct 0.7 --starting-balance 500

    python scripts/run_paper_index.py --symbol US2000 --contract-size 1.0 --volume-min 0.1 \
        --tp1-risk-pct 0.15 --runner-risk-pct 0.85 --starting-balance 500
"""

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

for _stream in (sys.stdout, sys.stderr):  # logging.basicConfig() escribe a stderr por defecto
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")  # la consola de Windows por defecto usa cp1252 y rompe los acentos

from src.config import load_config
from src.data.mt5_feed import MT5DataFeed
from src.execution.paper_executor import PaperExecutor
from src.journal.journal import SQLiteJournal
from src.orchestrator import Orchestrator
from src.regime.classifier import MT5RegimeClassifier
from src.risk.manager import SimpleRiskManager
from src.status_snapshot import write_status_snapshot
from src.strategies.ny_range_breakout import NYRangeBreakoutStrategy

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def main(symbol: str, contract_size: float, volume_min: float, tp1_risk_pct: float,
         runner_risk_pct: float, starting_balance: float, poll_seconds: int = 15,
         max_iterations: int | None = None, retest_window_minutes: float | None = None,
         exit_mode: str | None = None, tp2_risk_pct: float | None = None, tp3_risk_pct: float | None = None,
         session_tz: str | None = None, session_open_local: str | None = None, tag: str | None = None):
    config = load_config()
    config["execution"]["contract_size"] = contract_size
    config["execution"]["volume_min"] = volume_min
    config["paper"]["starting_balance"] = starting_balance
    config["strategies"].setdefault("ny_range_breakout", {})["tp1_risk_pct"] = tp1_risk_pct
    config["strategies"]["ny_range_breakout"]["runner_risk_pct"] = runner_risk_pct
    if retest_window_minutes is not None:
        config["strategies"]["ny_range_breakout"]["retest_window_minutes"] = retest_window_minutes
    if exit_mode is not None:
        config["strategies"]["ny_range_breakout"]["exit_mode"] = exit_mode
    if tp2_risk_pct is not None:
        config["strategies"]["ny_range_breakout"]["tp2_risk_pct"] = tp2_risk_pct
    if tp3_risk_pct is not None:
        config["strategies"]["ny_range_breakout"]["tp3_risk_pct"] = tp3_risk_pct
    if session_tz is not None:
        config["strategies"]["ny_range_breakout"]["session_tz"] = session_tz
    if session_open_local is not None:
        config["strategies"]["ny_range_breakout"]["session_open_local"] = session_open_local
    suffix = f"_{tag}" if tag else ""
    entry_tf = config["timeframes"]["entry"]
    confirm_tf = config["timeframes"]["confirm"]

    feed = MT5DataFeed()
    regime_classifier = MT5RegimeClassifier(feed, config, timeframe=confirm_tf, lookback=300)
    strategy = NYRangeBreakoutStrategy(config, symbol, entry_tf)
    risk_manager = SimpleRiskManager(config)

    data_dir = Path(config["journal"]["db_path"]).parent
    journal = SQLiteJournal(str(data_dir / f"journal_paper_{symbol}{suffix}.sqlite"))
    status_path = str(data_dir / f"live_status_{symbol}{suffix}.json")
    executor = PaperExecutor(feed, config, journal, symbol=symbol)
    orchestrator = Orchestrator(feed, regime_classifier, [strategy], risk_manager, executor, journal, symbol, config)

    logger.info("Paper trading iniciado [%s]: ny_range_breakout (tp1=%.2f%%/runner=%.2f%%), "
                "balance=$%.2f, poll=%ds", symbol, tp1_risk_pct, runner_risk_pct, starting_balance, poll_seconds)

    last_candle_time = None
    iteration = 0
    try:
        while max_iterations is None or iteration < max_iterations:
            executor.check_and_close_positions()

            latest = feed.get_candles(symbol, entry_tf, 1)[0]
            if latest.time != last_candle_time:
                last_candle_time = latest.time
                orchestrator.run_once()
                account = executor.get_account_state()
                logger.info(
                    "[%s] vela %s | balance=$%.2f equity=$%.2f dd=%.2f%% pnl_diario=%.2f%% posiciones=%d",
                    symbol, latest.time, account.balance, account.equity,
                    account.drawdown_pct, account.daily_pnl_pct, len(account.open_positions),
                )

            write_status_snapshot(status_path, symbol, [strategy.id], executor.get_account_state(), latest.time)

            iteration += 1
            time.sleep(poll_seconds)
    except KeyboardInterrupt:
        logger.info("[%s] Detenido por el usuario (Ctrl+C).", symbol)
    finally:
        feed.shutdown()
        report = journal.report()
        logger.info("[%s] Resumen de la sesión de paper trading: %s", symbol, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--contract-size", type=float, required=True)
    parser.add_argument("--volume-min", type=float, required=True)
    parser.add_argument("--tp1-risk-pct", type=float, required=True)
    parser.add_argument("--runner-risk-pct", type=float, required=True)
    parser.add_argument("--starting-balance", type=float, default=500.0)
    parser.add_argument("--poll-seconds", type=int, default=15)
    parser.add_argument("--max-iterations", type=int, default=None,
                         help="límite de iteraciones, útil para pruebas cortas")
    parser.add_argument("--retest-window-minutes", type=float, default=None,
                         help="sobreescribe strategies.ny_range_breakout.retest_window_minutes (calibrado por barrido, ver resumen-final.md)")
    parser.add_argument("--exit-mode", default=None, choices=["runner", "divergence_3way"])
    parser.add_argument("--tp2-risk-pct", type=float, default=None)
    parser.add_argument("--tp3-risk-pct", type=float, default=None)
    parser.add_argument("--session-tz", default=None, help="zona horaria de la apertura de la caja (ej. America/New_York)")
    parser.add_argument("--session-open-local", default=None, help="hora local HH:MM de apertura de la caja (ej. 06:20)")
    parser.add_argument("--tag", default=None, help="sufijo de journal/estado para correr una variante en paralelo")
    args = parser.parse_args()
    main(args.symbol, args.contract_size, args.volume_min, args.tp1_risk_pct,
         args.runner_risk_pct, args.starting_balance, args.poll_seconds, args.max_iterations,
         args.retest_window_minutes, args.exit_mode, args.tp2_risk_pct, args.tp3_risk_pct,
         args.session_tz, args.session_open_local, args.tag)
