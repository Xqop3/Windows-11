"""Backtest de UNA estrategia aislada, de punta a punta: datos históricos -> régimen ->
estrategia -> riesgo -> ejecución (paper) -> journal. Reusa el mismo Orchestrator que
correría en vivo, solo cambia la fuente de datos (HistoricalReplayFeed en vez de MT5)."""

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
from src.strategies.generic import BollingerSqueezeStrategy, DonchianBreakoutStrategy, RSIPullbackStrategy
from src.strategies.liquidity_session import LiquiditySessionStrategy
from src.strategies.mean_reversion_ob_fvg import MeanReversionOBFVGStrategy
from src.strategies.ny_range_breakout import NYRangeBreakoutStrategy
from src.strategies.trend_ema_adx import TrendEMAADXStrategy
from src.strategies.trend_zone_confluence import TrendZoneConfluenceStrategy

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

STRATEGIES = {
    "trend_ema_adx": TrendEMAADXStrategy,
    "mean_reversion_ob_fvg": MeanReversionOBFVGStrategy,
    "liquidity_session": LiquiditySessionStrategy,
    "trend_zone_confluence": TrendZoneConfluenceStrategy,
    "ny_range_breakout": NYRangeBreakoutStrategy,
    "donchian_breakout": DonchianBreakoutStrategy,
    "rsi_pullback": RSIPullbackStrategy,
    "bb_squeeze_breakout": BollingerSqueezeStrategy,
}


def load_csv_candles(path: str, timeframe: str, days: int):
    """Velas desde un CSV de Dukascopy (UTC real, M5). Se convierten al reloj del broker
    (hora de Nueva York + 7h, etiquetada UTC) para que las estrategias con sesiones vean lo mismo
    que en vivo. `days` recorta a los últimos N días (0 = todo)."""
    import pandas as pd
    from src.data.interfaces import Candle
    df = pd.read_csv(path, index_col=0, parse_dates=True)[["open", "high", "low", "close"]]
    if timeframe != "M5":
        rule = {"M15": "15min", "M30": "30min", "H1": "1h", "H4": "4h"}[timeframe]
        df = df.resample(rule).agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    if days:
        df = df[df.index >= df.index.max() - pd.Timedelta(days=days)]
    wall = df.index.tz_convert("America/New_York").tz_localize(None) + pd.Timedelta(hours=7)
    wall = wall.tz_localize("UTC")
    return [Candle(time=t.to_pydatetime(), open=float(o), high=float(h), low=float(l), close=float(c), volume=0)
            for t, o, h, l, c in zip(wall, df["open"], df["high"], df["low"], df["close"])]


def main(strategy_id: str = "trend_ema_adx", symbol: str = "XAUUSD", timeframe: str = "M5", days: int = 60,
         starting_balance: float | None = None, contract_size: float | None = None,
         volume_min: float | None = None, point_size: float | None = None,
         assumed_spread_points: float | None = None, tp1_risk_pct: float | None = None,
         runner_risk_pct: float | None = None, retest_window_minutes: float | None = None,
         exit_mode: str | None = None, tp2_risk_pct: float | None = None, tp3_risk_pct: float | None = None,
         session_tz: str | None = None, session_open_local: str | None = None, legacy_session: bool = False,
         minutes_before_open: int | None = None, minutes_after_open: int | None = None, tag: str | None = None,
         legacy_fills: bool = False, csv_path: str | None = None,
         no_breaker: bool = False):
    config = load_config()
    if legacy_fills:
        config["paper"]["realistic_fills"] = False
        config["paper"]["legacy_exact_fills"] = True
    if no_breaker:
        # SOLO experimentos de backtest largo (el freno -15% cortaría la prueba a los meses). Nunca en paper/live.
        dd_cfg = config["risk"]["drawdown_circuit_breaker"]
        dd_cfg["level_1_dd_pct"] = dd_cfg["level_2_dd_pct"] = dd_cfg["level_3_dd_pct"] = 10_000.0
    if starting_balance is not None:
        config["paper"]["starting_balance"] = starting_balance
    if contract_size is not None:
        config["execution"]["contract_size"] = contract_size
    if volume_min is not None:
        config["execution"]["volume_min"] = volume_min
    if point_size is not None:
        config["execution"]["point_size"] = point_size
    if assumed_spread_points is not None:
        config["paper"]["assumed_spread_points"] = assumed_spread_points
    if tp1_risk_pct is not None:
        config["strategies"].setdefault(strategy_id, {})["tp1_risk_pct"] = tp1_risk_pct
    if runner_risk_pct is not None:
        config["strategies"].setdefault(strategy_id, {})["runner_risk_pct"] = runner_risk_pct
    if retest_window_minutes is not None:
        config["strategies"].setdefault(strategy_id, {})["retest_window_minutes"] = retest_window_minutes
    if exit_mode is not None:
        config["strategies"].setdefault(strategy_id, {})["exit_mode"] = exit_mode
    if tp2_risk_pct is not None:
        config["strategies"].setdefault(strategy_id, {})["tp2_risk_pct"] = tp2_risk_pct
    if tp3_risk_pct is not None:
        config["strategies"].setdefault(strategy_id, {})["tp3_risk_pct"] = tp3_risk_pct

    if session_tz is not None:
        config["strategies"].setdefault(strategy_id, {})["session_tz"] = session_tz
    if session_open_local is not None:
        config["strategies"].setdefault(strategy_id, {})["session_open_local"] = session_open_local
    if legacy_session:
        config["strategies"].setdefault(strategy_id, {})["align_backtest_to_real_open"] = False
    if minutes_before_open is not None:
        config["strategies"].setdefault(strategy_id, {})["minutes_before_open"] = minutes_before_open
    if minutes_after_open is not None:
        config["strategies"].setdefault(strategy_id, {})["minutes_after_open"] = minutes_after_open

    if csv_path:
        candles = load_csv_candles(csv_path, timeframe, days)
    else:
        live_feed = MT5DataFeed()
        date_to = datetime.now(tz=timezone.utc)
        date_from = date_to - timedelta(days=days)
        candles = live_feed.get_candles_range(symbol, timeframe, date_from, date_to)
        live_feed.shutdown()
    logger.info("Velas cargadas para backtest: %d (%s, %s, %dd)", len(candles), symbol, timeframe, days)

    strategy_cls = STRATEGIES[strategy_id]
    strategy = strategy_cls(config, symbol, timeframe)
    # el lookback de régimen se fija en 300 (igual que scripts/run_paper.py en vivo) y NO se ata
    # al warmup de cada estrategia: el ADX de Wilder converge desde una semilla que depende del
    # tamaño de la ventana, así que usar ventanas distintas por estrategia haría que el mismo
    # momento de mercado se clasificara distinto según qué backtest se corra — no comparable.
    regime_lookback = 300
    start_index = max(strategy.min_candles, regime_lookback)
    if len(candles) <= start_index:
        raise RuntimeError(f"No hay suficientes velas ({len(candles)}) para el warmup requerido ({start_index})")

    db_path = str(Path(config["journal"]["db_path"]).parent / f"journal_backtest_{strategy_id}_{symbol}{'_' + tag if tag else ''}.sqlite")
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
    orchestrator = Orchestrator(feed, regime_classifier, [strategy], risk_manager, executor, journal, symbol, config)

    n_steps = 0
    while True:
        orchestrator.run_once()
        n_steps += 1
        if not feed.advance():
            break

    # cierre forzado de posiciones abiertas al final del backtest, para que el reporte sea limpio
    for order_id in executor.open_order_ids():
        executor.close_position(order_id)

    logger.info("Backtest terminado: %d ciclos procesados", n_steps)
    account = executor.get_account_state()
    logger.info("Balance final: $%.2f (inicial $%.2f)", account.balance, config["paper"]["starting_balance"])

    report = journal.report(strategy_id=strategy.id)
    print("\n--- Reporte estrategia:", strategy.id, "---")
    for k, v in report.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--strategy", default="trend_ema_adx", choices=list(STRATEGIES.keys()))
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--timeframe", default="M5")
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--starting-balance", type=float, default=None,
                         help="sobreescribe paper.starting_balance de la config para este run")
    parser.add_argument("--contract-size", type=float, default=None,
                         help="sobreescribe execution.contract_size (distinto por instrumento, ej. SP500=1.0 vs XAUUSD=100)")
    parser.add_argument("--volume-min", type=float, default=None,
                         help="sobreescribe execution.volume_min (ej. SP500=0.1 vs XAUUSD=0.01)")
    parser.add_argument("--point-size", type=float, default=None,
                         help="sobreescribe execution.point_size (ej. USDJPY=0.001, USDCAD=0.00001)")
    parser.add_argument("--assumed-spread-points", type=float, default=None,
                         help="sobreescribe paper.assumed_spread_points (spread real del símbolo, no el de oro)")
    parser.add_argument("--tp1-risk-pct", type=float, default=None,
                         help="sobreescribe strategies.<id>.tp1_risk_pct (solo aplica a ny_range_breakout)")
    parser.add_argument("--runner-risk-pct", type=float, default=None,
                         help="sobreescribe strategies.<id>.runner_risk_pct (solo aplica a ny_range_breakout)")
    parser.add_argument("--retest-window-minutes", type=float, default=None,
                         help="sobreescribe strategies.<id>.retest_window_minutes (solo aplica a ny_range_breakout)")
    parser.add_argument("--exit-mode", default=None, choices=["runner", "divergence_3way"],
                         help="sobreescribe strategies.<id>.exit_mode (solo aplica a ny_range_breakout)")
    parser.add_argument("--tp2-risk-pct", type=float, default=None,
                         help="sobreescribe strategies.<id>.tp2_risk_pct (solo aplica a exit_mode=divergence_3way)")
    parser.add_argument("--tp3-risk-pct", type=float, default=None,
                         help="sobreescribe strategies.<id>.tp3_risk_pct (solo aplica a exit_mode=divergence_3way)")
    parser.add_argument("--session-tz", default=None, help="zona horaria de la apertura (ej. Europe/Berlin)")
    parser.add_argument("--session-open-local", default=None, help="hora local de apertura HH:MM (ej. 09:00)")
    parser.add_argument("--legacy-session", action="store_true",
                         help="reproduce el backtest viejo (caja en session_open fijo, ~5:20am NY)")
    parser.add_argument("--minutes-before-open", type=int, default=None)
    parser.add_argument("--minutes-after-open", type=int, default=None)
    parser.add_argument("--tag", default=None, help="sufijo del journal para correr variantes en paralelo")
    parser.add_argument("--legacy-fills", action="store_true",
                         help="modelo viejo: SL/TP solo contra el cierre y siempre al precio exacto (optimista)")
    parser.add_argument("--csv", default=None, help="CSV de Dukascopy (data/dukascopy/XAUUSD_M5.csv): backtest sin MT5, con años de historia")
    parser.add_argument("--no-breaker", action="store_true",
                         help="SOLO experimentos: desactiva el circuit breaker de drawdown (backtests de años)")
    args = parser.parse_args()
    main(args.strategy, args.symbol, args.timeframe, args.days, args.starting_balance,
         args.contract_size, args.volume_min, args.point_size, args.assumed_spread_points,
         args.tp1_risk_pct, args.runner_risk_pct, args.retest_window_minutes,
         args.exit_mode, args.tp2_risk_pct, args.tp3_risk_pct,
         args.session_tz, args.session_open_local, args.legacy_session,
         args.minutes_before_open, args.minutes_after_open, args.tag, args.legacy_fills, args.csv, args.no_breaker)
