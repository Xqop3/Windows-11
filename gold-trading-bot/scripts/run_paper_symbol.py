"""Paper trading en vivo para UNA o varias estrategias sobre UN símbolo cualquiera (no solo oro ni
solo la caja). Cada instancia es independiente: su propia conexión a MT5, journal y archivo de
estado. Pensado para probar en vivo candidatos que salieron bien en backtest.

Uso:
    python scripts/run_paper_symbol.py --symbol NAS100 --strategies mean_reversion_ob_fvg \
        --contract-size 1.0 --volume-min 0.1 --point-size 0.01 --starting-balance 3000 --tag mr
"""

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

from src.config import load_config
from src.data.mt5_feed import MT5DataFeed
from src.execution.paper_executor import PaperExecutor
from src.journal.journal import SQLiteJournal
from src.orchestrator import Orchestrator
from src.regime.classifier import MT5RegimeClassifier
from src.risk.manager import SimpleRiskManager
from src.status_snapshot import write_status_snapshot
from src.strategies.generic import BollingerSqueezeStrategy, DonchianBreakoutStrategy, RSIPullbackStrategy
from src.strategies.liquidity_session import LiquiditySessionStrategy
from src.strategies.mean_reversion_ob_fvg import MeanReversionOBFVGStrategy
from src.strategies.ny_range_breakout import NYRangeBreakoutStrategy
from src.strategies.trend_ema_adx import TrendEMAADXStrategy

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

STRATEGIES = {
    "trend_ema_adx": TrendEMAADXStrategy,
    "mean_reversion_ob_fvg": MeanReversionOBFVGStrategy,
    "liquidity_session": LiquiditySessionStrategy,
    "ny_range_breakout": NYRangeBreakoutStrategy,
    "donchian_breakout": DonchianBreakoutStrategy,
    "rsi_pullback": RSIPullbackStrategy,
    "bb_squeeze_breakout": BollingerSqueezeStrategy,
}


def main(symbol: str, strategy_ids: list[str], contract_size: float, volume_min: float, point_size: float,
         starting_balance: float, tag: str, poll_seconds: int = 15, max_iterations: int | None = None,
         timeframe: str | None = None, params: list[str] | None = None):
    config = load_config()
    for item in params or []:  # "estrategia.clave=valor", ej. donchian_breakout.channel_period=96
        key, value = item.split("=", 1)
        sid, name = key.split(".", 1)
        config["strategies"].setdefault(sid, {})[name] = float(value) if "." in value else int(value)
    if timeframe:
        config["timeframes"]["entry"] = timeframe
    config["execution"]["contract_size"] = contract_size
    config["execution"]["volume_min"] = volume_min
    config["execution"]["point_size"] = point_size
    config["paper"]["starting_balance"] = starting_balance
    entry_tf = config["timeframes"]["entry"]
    confirm_tf = config["timeframes"]["confirm"]

    feed = MT5DataFeed()
    regime_classifier = MT5RegimeClassifier(feed, config, timeframe=confirm_tf, lookback=300)
    strategies = [STRATEGIES[sid](config, symbol, entry_tf) for sid in strategy_ids]
    risk_manager = SimpleRiskManager(config)

    data_dir = Path(config["journal"]["db_path"]).parent
    journal = SQLiteJournal(str(data_dir / f"journal_paper_{symbol}_{tag}.sqlite"))
    status_path = str(data_dir / f"live_status_{symbol}_{tag}.json")
    executor = PaperExecutor(feed, config, journal, symbol=symbol)
    orchestrator = Orchestrator(feed, regime_classifier, strategies, risk_manager, executor, journal, symbol, config)

    logger.info("Paper trading iniciado [%s/%s]: %s, balance=$%.2f, poll=%ds",
                symbol, tag, strategy_ids, starting_balance, poll_seconds)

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
                logger.info("[%s/%s] vela %s | balance=$%.2f equity=$%.2f dd=%.2f%% pnl_diario=%.2f%% posiciones=%d",
                            symbol, tag, latest.time, account.balance, account.equity,
                            account.drawdown_pct, account.daily_pnl_pct, len(account.open_positions))
            write_status_snapshot(status_path, symbol, [s.id for s in strategies],
                                  executor.get_account_state(), latest.time)
            iteration += 1
            time.sleep(poll_seconds)
    except KeyboardInterrupt:
        logger.info("[%s/%s] Detenido por el usuario (Ctrl+C).", symbol, tag)
    finally:
        feed.shutdown()
        logger.info("[%s/%s] Resumen: %s", symbol, tag, journal.report())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--strategies", required=True, help="ids separados por coma")
    parser.add_argument("--contract-size", type=float, required=True)
    parser.add_argument("--volume-min", type=float, required=True)
    parser.add_argument("--point-size", type=float, required=True)
    parser.add_argument("--starting-balance", type=float, default=1000.0)
    parser.add_argument("--tag", required=True, help="sufijo de journal/estado, ej. mr")
    parser.add_argument("--poll-seconds", type=int, default=15)
    parser.add_argument("--max-iterations", type=int, default=None)
    parser.add_argument("--timeframe", default=None, help="timeframe de entrada (ej. M15); por defecto el de config")
    parser.add_argument("--param", action="append", default=[],
                        help="override de parámetro de estrategia: id.clave=valor (repetible)")
    args = parser.parse_args()
    unknown = [s for s in args.strategies.split(",") if s not in STRATEGIES]
    if unknown:
        parser.error(f"estrategias desconocidas: {unknown}; válidas: {list(STRATEGIES)}")
    main(args.symbol, args.strategies.split(","), args.contract_size, args.volume_min, args.point_size,
         args.starting_balance, args.tag, args.poll_seconds, args.max_iterations, args.timeframe, args.param)
