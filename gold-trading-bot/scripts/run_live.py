"""Trading real (o demo) contra MT5: mismo Orchestrator que paper trading, pero con
MT5OrderExecutor — manda órdenes de verdad. Ctrl+C para detener limpio.

Salvaguardas antes de arrancar:
  - Se niega a correr si la cuenta activa en el terminal es una cuenta REAL, salvo que se pase
    --confirmo-cuenta-real explícitamente. El objetivo es que sea imposible operar en real "por
    accidente" con un typo o un terminal que quedó logueado en la cuenta que no correspondía.
  - Se niega a correr si el AlgoTrading del terminal está apagado (no tiene sentido arrancar
    para que después cada orden falle).

Uso:
    python scripts/run_live.py                              (cuenta demo)
    python scripts/run_live.py --confirmo-cuenta-real        (cuenta real, a propósito)
    python scripts/run_live.py --poll-seconds 15 --max-iterations 20   (pruebas cortas)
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

import MetaTrader5 as mt5

from src.config import load_config
from src.data.mt5_feed import MT5DataFeed
from src.execution.mt5_executor import MT5OrderExecutor
from src.journal.journal import SQLiteJournal
from src.orchestrator import Orchestrator
from src.regime.classifier import MT5RegimeClassifier
from src.risk.manager import SimpleRiskManager
from src.status_snapshot import write_status_snapshot
from src.strategies.liquidity_session import LiquiditySessionStrategy
from src.strategies.mean_reversion_ob_fvg import MeanReversionOBFVGStrategy
from src.strategies.trend_ema_adx import TrendEMAADXStrategy

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

ACCOUNT_TRADE_MODE_REAL = 2


def _check_account_safety(confirmo_cuenta_real: bool) -> None:
    info = mt5.account_info()
    if info is None:
        raise RuntimeError(f"No se pudo leer la cuenta de MT5: {mt5.last_error()}")

    if info.trade_mode == ACCOUNT_TRADE_MODE_REAL and not confirmo_cuenta_real:
        raise RuntimeError(
            f"La cuenta activa ({info.login}@{info.server}) es una cuenta REAL, no demo. "
            "Por seguridad, este script no opera en cuentas reales salvo que se pase "
            "explícitamente --confirmo-cuenta-real. Si esto es un error, cambiá de cuenta en "
            "el terminal MT5 antes de reintentar."
        )

    term = mt5.terminal_info()
    if not term.trade_allowed:
        raise RuntimeError(
            "El AlgoTrading está desactivado en el terminal MT5 (botón en la barra de "
            "herramientas). Actívalo antes de correr este script — si no, cada orden va a fallar."
        )

    tipo = "REAL" if info.trade_mode == ACCOUNT_TRADE_MODE_REAL else "demo"
    logger.warning("Operando en cuenta %s: %s@%s, balance=$%.2f", tipo, info.login, info.server, info.balance)


def main(poll_seconds: int = 15, max_iterations: int | None = None, confirmo_cuenta_real: bool = False):
    config = load_config()
    symbol = config["symbols"]["primary"]
    entry_tf = config["timeframes"]["entry"]
    confirm_tf = config["timeframes"]["confirm"]

    feed = MT5DataFeed()
    _check_account_safety(confirmo_cuenta_real)

    regime_classifier = MT5RegimeClassifier(feed, config, timeframe=confirm_tf, lookback=300)
    strategies = [
        TrendEMAADXStrategy(config, symbol, entry_tf),
        MeanReversionOBFVGStrategy(config, symbol, entry_tf),
        LiquiditySessionStrategy(config, symbol, entry_tf),
    ]
    risk_manager = SimpleRiskManager(config)
    db_path = str(Path(config["journal"]["db_path"]).parent / "journal_live.sqlite")
    journal = SQLiteJournal(db_path)
    status_path = str(Path(config["journal"]["db_path"]).parent / "live_status.json")
    strategy_ids = [s.id for s in strategies]
    executor = MT5OrderExecutor(config, symbol, journal)
    orchestrator = Orchestrator(feed, regime_classifier, strategies, risk_manager, executor, journal, symbol, config)

    logger.info("Trading en vivo iniciado: %s %s, estrategias=%s, poll=%ds",
                symbol, entry_tf, strategy_ids, poll_seconds)

    last_candle_time = None
    iteration = 0
    try:
        while max_iterations is None or iteration < max_iterations:
            # a diferencia del paper trading, acá el broker cierra solo por SL/TP — esto solo
            # reconcilia el journal con lo que ya pasó del lado del servidor
            executor.sync_closed_positions()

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
        logger.info("Detenido por el usuario (Ctrl+C). Las posiciones abiertas siguen activas "
                    "en MT5 con su SL/TP puesto — esto no las cierra.")
    finally:
        feed.shutdown()
        report = journal.report()
        logger.info("Resumen de la sesión: %s", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--poll-seconds", type=int, default=15)
    parser.add_argument("--max-iterations", type=int, default=None,
                         help="límite de iteraciones, útil para pruebas cortas")
    parser.add_argument("--confirmo-cuenta-real", action="store_true",
                         help="requerido para correr contra una cuenta real, a propósito")
    args = parser.parse_args()
    main(args.poll_seconds, args.max_iterations, args.confirmo_cuenta_real)
