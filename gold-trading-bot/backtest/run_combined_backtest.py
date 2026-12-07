"""Backtest de las TRES estrategias corriendo juntas (no aisladas), sobre el mismo
Orchestrator/PaperExecutor que el modo live. A diferencia de run_strategy_backtest.py, acá
entra en juego la resolución de conflictos entre señales opuestas y el límite de trades
simultáneos totales del risk manager — el comportamiento real del sistema completo."""

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

for _stream in (sys.stdout, sys.stderr):  # logging.basicConfig() escribe a stderr por defecto
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")  # la consola de Windows por defecto usa cp1252 y rompe los acentos

from backtest.replay_feed import HistoricalReplayFeed
from src.config import load_config
from src.data.mt5_feed import MT5DataFeed
from src.execution.paper_executor import PaperExecutor
from src.journal.journal import SQLiteJournal
from src.orchestrator import Orchestrator
from src.regime.classifier import MT5RegimeClassifier
from src.risk.manager import SimpleRiskManager
from src.strategies.liquidity_session import LiquiditySessionStrategy
from src.strategies.mean_reversion_ob_fvg import MeanReversionOBFVGStrategy
from src.strategies.ny_range_breakout import NYRangeBreakoutStrategy
from src.strategies.trend_ema_adx import TrendEMAADXStrategy
from src.strategies.trend_zone_confluence import TrendZoneConfluenceStrategy

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

ALL_STRATEGIES = {
    "trend_ema_adx": TrendEMAADXStrategy,
    "mean_reversion_ob_fvg": MeanReversionOBFVGStrategy,
    "liquidity_session": LiquiditySessionStrategy,
    "trend_zone_confluence": TrendZoneConfluenceStrategy,
    "ny_range_breakout": NYRangeBreakoutStrategy,
}


def main(symbol: str = "XAUUSD", timeframe: str = "M5", days: int = 180,
         disable_circuit_breaker: bool = False, starting_balance: float | None = None,
         strategy_ids: list[str] | None = None, risk_per_trade_pct: float | None = None,
         max_concurrent_per_strategy: int | None = None, max_concurrent_total: int | None = None, tag: str | None = None):
    config = load_config()

    if disable_circuit_breaker:
        # SOLO para experimentos de backtest — nunca usar así en paper/live. Umbrales imposibles
        # de alcanzar en la práctica: el multiplicador de tamaño queda siempre en 1.0 y el bot
        # nunca se detiene por drawdown, para ver el desempeño "crudo" de las estrategias.
        dd_cfg = config["risk"]["drawdown_circuit_breaker"]
        dd_cfg["level_1_dd_pct"] = dd_cfg["level_2_dd_pct"] = dd_cfg["level_3_dd_pct"] = 10_000.0
        logger.warning("Circuit breaker de drawdown DESACTIVADO para este experimento")

    if starting_balance is not None:
        config["paper"]["starting_balance"] = starting_balance
    if risk_per_trade_pct is not None:
        config["risk"]["risk_per_trade_pct"] = risk_per_trade_pct
        for strat_cfg in config["strategies"].values():
            strat_cfg["risk_pct"] = risk_per_trade_pct
    if max_concurrent_per_strategy is not None:
        config["risk"]["max_concurrent_trades_per_strategy"] = max_concurrent_per_strategy
    if max_concurrent_total is not None:
        config["risk"]["max_concurrent_trades_total"] = max_concurrent_total

    live_feed = MT5DataFeed()
    date_to = datetime.now(tz=timezone.utc)
    date_from = date_to - timedelta(days=days)
    candles = live_feed.get_candles_range(symbol, timeframe, date_from, date_to)
    live_feed.shutdown()
    logger.info("Velas cargadas para backtest combinado: %d (%s, %s, %dd)", len(candles), symbol, timeframe, days)

    strategy_ids = strategy_ids or list(ALL_STRATEGIES.keys())
    strategies = [ALL_STRATEGIES[sid](config, symbol, timeframe) for sid in strategy_ids]
    logger.info("Estrategias activas: %s", strategy_ids)
    # el lookback de régimen se fija en 300 (igual que scripts/run_paper.py en vivo) y NO se ata
    # al warmup de las estrategias: el ADX de Wilder converge desde una semilla que depende del
    # tamaño de la ventana, así que usar ventanas distintas por corrida haría que el mismo momento
    # de mercado se clasificara distinto según qué backtest se corra — no comparable entre sí.
    regime_lookback = 300
    start_index = max(max(s.min_candles for s in strategies), regime_lookback)
    if len(candles) <= start_index:
        raise RuntimeError(f"No hay suficientes velas ({len(candles)}) para el warmup requerido ({start_index})")

    db_path = str(Path(config["journal"]["db_path"]).parent / f"journal_backtest_combined{'_' + tag if tag else ''}.sqlite")
    Path(db_path).unlink(missing_ok=True)
    journal = SQLiteJournal(db_path)

    feed = HistoricalReplayFeed(
        candles, symbol, timeframe,
        assumed_spread_points=config["paper"]["assumed_spread_points"],
        point_size=config["execution"]["point_size"],
        start_index=start_index,
    )
    regime_classifier = MT5RegimeClassifier(feed, config, timeframe=timeframe, lookback=regime_lookback)
    risk_manager = SimpleRiskManager(config)
    executor = PaperExecutor(feed, config, journal, symbol=symbol)
    orchestrator = Orchestrator(feed, regime_classifier, strategies, risk_manager, executor, journal, symbol, config)

    n_steps = 0
    max_drawdown_seen = 0.0
    min_balance_seen = config["paper"]["starting_balance"]
    while True:
        orchestrator.run_once()
        n_steps += 1
        account = executor.get_account_state()
        max_drawdown_seen = max(max_drawdown_seen, account.drawdown_pct)
        min_balance_seen = min(min_balance_seen, account.balance)
        if not feed.advance():
            break

    for order_id in executor.open_order_ids():
        executor.close_position(order_id)

    logger.info("Backtest combinado terminado: %d ciclos procesados", n_steps)
    account = executor.get_account_state()
    logger.info("Balance final: $%.2f (inicial $%.2f)", account.balance, config["paper"]["starting_balance"])
    logger.info("Drawdown máximo observado: %.2f%% | balance mínimo observado: $%.2f",
                max_drawdown_seen, min_balance_seen)

    print("\n=== Reporte combinado (las 3 estrategias juntas) ===")
    for k, v in journal.report().items():
        print(f"  {k}: {v}")

    for strat in strategies:
        print(f"\n--- Desglose por estrategia: {strat.id} ---")
        for k, v in journal.report(strategy_id=strat.id).items():
            print(f"  {k}: {v}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--timeframe", default="M5")
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--disable-circuit-breaker", action="store_true",
                         help="SOLO para experimentos: desactiva el circuit breaker de drawdown")
    parser.add_argument("--starting-balance", type=float, default=None,
                         help="sobreescribe paper.starting_balance de la config para este run")
    parser.add_argument("--strategies", default=None,
                         help="lista separada por comas de strategy_ids a incluir (default: las 3)")
    parser.add_argument("--risk-per-trade-pct", type=float, default=None,
                         help="sobreescribe risk_per_trade_pct (y el risk_pct de cada estrategia) para este run")
    parser.add_argument("--max-concurrent-per-strategy", type=int, default=None)
    parser.add_argument("--max-concurrent-total", type=int, default=None)
    parser.add_argument("--tag", default=None, help="sufijo del journal para correr variantes en paralelo")
    args = parser.parse_args()
    strategy_ids = args.strategies.split(",") if args.strategies else None
    main(args.symbol, args.timeframe, args.days, args.disable_circuit_breaker, args.starting_balance,
         strategy_ids, args.risk_per_trade_pct, args.max_concurrent_per_strategy, args.max_concurrent_total, args.tag)
