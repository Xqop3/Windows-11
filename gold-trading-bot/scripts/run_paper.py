"""Paper trading en vivo: mismo Orchestrator/PaperExecutor que el backtest, pero alimentado
por el feed real de MT5 en tiempo real, en loop continuo. Ctrl+C para detener limpio.

Uso:
    python scripts/run_paper.py
    python scripts/run_paper.py --poll-seconds 15 --max-iterations 20   (para pruebas cortas)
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
from src.strategies.liquidity_session import LiquiditySessionStrategy
from src.strategies.mean_reversion_ob_fvg import MeanReversionOBFVGStrategy
from src.strategies.trend_ema_adx import TrendEMAADXStrategy
# trend_zone_confluence quedó descartada del sistema en vivo: en backtest de 180 días empeoró
# el resultado combinado de las otras tres (ver docs/resumen-final.md). Sigue disponible como
# módulo aislado (con tests y backtest propio) por si se retoma más adelante.

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def main(poll_seconds: int = 15, max_iterations: int | None = None):
    config = load_config()
    symbol = config["symbols"]["primary"]
    entry_tf = config["timeframes"]["entry"]
    confirm_tf = config["timeframes"]["confirm"]

    feed = MT5DataFeed()
    regime_classifier = MT5RegimeClassifier(feed, config, timeframe=confirm_tf, lookback=300)
    strategies = [
        TrendEMAADXStrategy(config, symbol, entry_tf),
        MeanReversionOBFVGStrategy(config, symbol, entry_tf),
        LiquiditySessionStrategy(config, symbol, entry_tf),
    ]
    risk_manager = SimpleRiskManager(config)
    db_path = str(Path(config["journal"]["db_path"]).parent / "journal_paper.sqlite")
    journal = SQLiteJournal(db_path)
    status_path = str(Path(config["journal"]["db_path"]).parent / "live_status.json")
    strategy_ids = [s.id for s in strategies]
    executor = PaperExecutor(feed, config, journal, symbol=symbol)
    orchestrator = Orchestrator(feed, regime_classifier, strategies, risk_manager, executor, journal, symbol, config)

    logger.info("Paper trading iniciado: %s %s, estrategias=%s, poll=%ds",
                symbol, entry_tf, [s.id for s in strategies], poll_seconds)

    last_candle_time = None
    iteration = 0
    try:
        while max_iterations is None or iteration < max_iterations:
            # revisa SL/TP contra el precio en vivo en cada poll, no solo al cerrar vela
            executor.check_and_close_positions()

            latest = feed.get_candles(symbol, entry_tf, 1)[0]
            if latest.time != last_candle_time:
                last_candle_time = latest.time
                orchestrator.run_once()
                account = executor.get_account_state()
                logger.info(
                    "vela %s | balance=$%.2f equity=$%.2f dd=%.2f%% pnl_diario=%.2f%% posiciones=%d",
                    latest.time, account.balance, account.equity,
                    account.drawdown_pct, account.daily_pnl_pct, len(account.open_positions),
                )

            write_status_snapshot(status_path, symbol, strategy_ids, executor.get_account_state(), latest.time)

            iteration += 1
            time.sleep(poll_seconds)
    except KeyboardInterrupt:
        logger.info("Detenido por el usuario (Ctrl+C).")
    finally:
        feed.shutdown()
        report = journal.report()
        logger.info("Resumen de la sesión de paper trading: %s", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--poll-seconds", type=int, default=15)
    parser.add_argument("--max-iterations", type=int, default=None,
                         help="límite de iteraciones, útil para pruebas cortas")
    args = parser.parse_args()
    main(args.poll_seconds, args.max_iterations)
