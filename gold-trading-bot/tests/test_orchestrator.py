from datetime import datetime, timezone

from src.data.interfaces import MarketDataFeed
from src.execution.paper_executor import PaperExecutor
from src.journal.journal import SQLiteJournal
from src.orchestrator import Orchestrator
from src.regime.interfaces import MarketRegime, RegimeClassifier
from src.risk.manager import SimpleRiskManager
from src.strategies.base import Signal, Strategy
from tests.helpers import FakeFeed

CONFIG = {
    "risk": {
        "risk_per_trade_pct": 1.0, "daily_loss_limit_pct": 3.0,
        "drawdown_circuit_breaker": {
            "level_1_dd_pct": 5.0, "level_1_size_multiplier": 0.75,
            "level_2_dd_pct": 10.0, "level_2_size_multiplier": 0.50,
            "level_3_dd_pct": 15.0, "level_3_action": "stop_all",
        },
        "max_concurrent_trades_per_strategy": 1, "max_concurrent_trades_total": 5,
        "max_risk_overshoot_mult": 1.5,
        "conflict_resolution": {
            "strong_trend_adx": 30, "strong_trend_winner": "trend_ema_adx",
            "strong_range_adx": 15, "strong_range_winner": "mean_reversion_ob_fvg",
        },
    },
    "strategies": {"runner_strat": {"risk_pct": 1.0, "max_runners": 5}},
    "execution": {"contract_size": 100, "volume_min": 0.01, "max_spread_points": 350,
                  "point_size": 0.01},
    "paper": {"starting_balance": 10_000.0},
    "symbols": {"primary": "XAUUSD"},
}


def make_regime() -> MarketRegime:
    return MarketRegime(False, None, 15.0, 5.0, "media", 0.01, "ny",
                         datetime(2026, 1, 1, tzinfo=timezone.utc))


class StubRegimeClassifier(RegimeClassifier):
    def get_regime(self, symbol: str) -> MarketRegime:
        return make_regime()


class ScriptedStrategy(Strategy):
    id = "runner_strat"

    def __init__(self, signals_by_call: list):
        self._signals_by_call = signals_by_call
        self._call_idx = 0

    def is_active(self, regime: MarketRegime) -> bool:
        return True

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime):
        result = self._signals_by_call[self._call_idx] if self._call_idx < len(self._signals_by_call) else None
        self._call_idx += 1
        return result


def make_signal(direction: str, take_profit: float | None) -> Signal:
    entry = 100.0
    stop_loss = 95.0 if direction == "long" else 105.0
    return Signal("runner_strat", "XAUUSD", direction, entry, stop_loss, take_profit,
                  "test", make_regime(), datetime(2026, 1, 1, tzinfo=timezone.utc))


def test_opposite_signal_closes_all_runner_positions_of_that_strategy(tmp_path):
    feed = FakeFeed(bid=99.9, ask=100.1)
    journal = SQLiteJournal(str(tmp_path / "journal.sqlite"))
    executor = PaperExecutor(feed, CONFIG, journal, symbol="XAUUSD")
    risk_manager = SimpleRiskManager(CONFIG)

    strategy = ScriptedStrategy([
        make_signal("short", take_profit=None),   # ciclo 1: abre corredora short
        make_signal("long", take_profit=None),    # ciclo 2: señal opuesta -> debe cerrar la short
    ])
    orchestrator = Orchestrator(feed, StubRegimeClassifier(), [strategy], risk_manager,
                                 executor, journal, "XAUUSD", CONFIG)

    orchestrator.run_once()
    account = executor.get_account_state()
    assert len(account.open_positions) == 1
    assert account.open_positions[0].direction == "short"

    orchestrator.run_once()
    account = executor.get_account_state()
    assert len(account.open_positions) == 1, "la short debería haberse cerrado y quedar solo la long nueva"
    assert account.open_positions[0].direction == "long"

    report = journal.report(strategy_id="runner_strat")
    assert report["n_trades"] == 1  # la short cerrada


def test_max_runners_caps_accumulation_in_same_direction(tmp_path):
    config = {**CONFIG, "strategies": {"runner_strat": {"risk_pct": 1.0, "max_runners": 2}}}
    feed = FakeFeed(bid=99.9, ask=100.1)
    journal = SQLiteJournal(str(tmp_path / "journal.sqlite"))
    executor = PaperExecutor(feed, config, journal, symbol="XAUUSD")
    risk_manager = SimpleRiskManager(config)

    strategy = ScriptedStrategy([make_signal("short", take_profit=None) for _ in range(3)])
    orchestrator = Orchestrator(feed, StubRegimeClassifier(), [strategy], risk_manager,
                                 executor, journal, "XAUUSD", config)

    for _ in range(3):
        orchestrator.run_once()

    account = executor.get_account_state()
    assert len(account.open_positions) == 2, "el techo de 2 corredoras debería haber rechazado la 3ra"
