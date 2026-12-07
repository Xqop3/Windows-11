from datetime import datetime, timedelta, timezone

from src.regime.interfaces import MarketRegime
from src.strategies.liquidity_session import LiquiditySessionStrategy
from tests.helpers import FakeFeed, make_candle

CONFIG = {
    "strategies": {"liquidity_session": {
        "sessions": ["london", "new_york"], "lookback_candles_for_liquidity": 10,
        "sweep_buffer_atr_mult": 0.15, "reward_risk_ratio": 2.0,
    }},
    "regime": {"atr_period": 5},
}


def make_regime(sesion="londres", adx=18.0) -> MarketRegime:
    return MarketRegime(
        tendencia=False, direccion=None, adx=adx, atr=1.0, volatilidad="media",
        bb_width=0.01, sesion=sesion, timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_is_active_only_in_configured_sessions():
    strat = LiquiditySessionStrategy(CONFIG, "XAUUSD", "M5")
    assert strat.is_active(make_regime(sesion="londres"))
    assert strat.is_active(make_regime(sesion="ny"))
    assert not strat.is_active(make_regime(sesion="asia"))
    assert not strat.is_active(make_regime(sesion="fuera_sesion"))


def _range_candles(n, start, base=100.0, high=100.3, low=99.7):
    return [make_candle(start + timedelta(minutes=5 * i), base, high, low, base) for i in range(n)]


def test_no_signal_without_enough_candles():
    strat = LiquiditySessionStrategy(CONFIG, "XAUUSD", "M5")
    feed = FakeFeed(candles=_range_candles(5, datetime(2026, 1, 1, tzinfo=timezone.utc)))
    assert strat.generate_signal(feed, make_regime()) is None


def test_generates_short_signal_on_liquidity_sweep_above_reference_high():
    strat = LiquiditySessionStrategy(CONFIG, "XAUUSD", "M5")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = _range_candles(20, start, base=100.0, high=100.3, low=99.7)
    t = start + timedelta(minutes=5 * len(candles))
    # barrida: mecha rompe el máximo de referencia (100.3) pero cierra de nuevo por debajo
    candles.append(make_candle(t, 100.2, 100.8, 100.1, 100.15))

    feed = FakeFeed(candles=candles)
    signal = strat.generate_signal(feed, make_regime(sesion="londres"))
    assert signal is not None
    assert signal.direction == "short"
    assert signal.take_profit < signal.entry_price < signal.stop_loss


def test_generates_long_signal_on_liquidity_sweep_below_reference_low():
    strat = LiquiditySessionStrategy(CONFIG, "XAUUSD", "M5")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = _range_candles(20, start, base=100.0, high=100.3, low=99.7)
    t = start + timedelta(minutes=5 * len(candles))
    # barrida: mecha rompe el mínimo de referencia (99.7) pero cierra de nuevo por arriba
    candles.append(make_candle(t, 99.8, 99.9, 99.2, 99.75))

    feed = FakeFeed(candles=candles)
    signal = strat.generate_signal(feed, make_regime(sesion="ny"))
    assert signal is not None
    assert signal.direction == "long"
    assert signal.stop_loss < signal.entry_price < signal.take_profit


def test_no_signal_when_price_stays_inside_reference_range():
    strat = LiquiditySessionStrategy(CONFIG, "XAUUSD", "M5")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = _range_candles(21, start, base=100.0, high=100.3, low=99.7)
    feed = FakeFeed(candles=candles)
    assert strat.generate_signal(feed, make_regime()) is None


def test_no_signal_when_sweep_does_not_reclaim():
    """Rompe el máximo y cierra por ENCIMA de él (podría ser breakout real, no barrida) -> no opera."""
    strat = LiquiditySessionStrategy(CONFIG, "XAUUSD", "M5")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = _range_candles(20, start, base=100.0, high=100.3, low=99.7)
    t = start + timedelta(minutes=5 * len(candles))
    candles.append(make_candle(t, 100.2, 100.8, 100.1, 100.6))  # cierra por encima del máximo de referencia
    feed = FakeFeed(candles=candles)
    assert strat.generate_signal(feed, make_regime()) is None
