from datetime import datetime, timezone

from src.regime.indicators import candles_to_df
from src.regime.interfaces import MarketRegime
from src.strategies.trend_ema_adx import TrendEMAADXStrategy
from tests.helpers import FakeFeed, make_candle, make_flat_candles

CONFIG = {
    "strategies": {"trend_ema_adx": {
        "ema_fast": 20, "ema_mid": 50, "ema_slow": 190,
        "adx_min": 25, "pullback_atr_mult": 0.5, "stop_atr_mult": 1.5, "reward_risk_ratio": 2.0,
    }},
    "regime": {"atr_period": 14},
}


def make_regime(tendencia=True, direccion="alcista", adx=27.0) -> MarketRegime:
    return MarketRegime(
        tendencia=tendencia, direccion=direccion, adx=adx, atr=5.0, volatilidad="media",
        bb_width=0.01, sesion="londres", timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_is_active_requires_trend_regime():
    strat = TrendEMAADXStrategy(CONFIG, "XAUUSD", "M5")
    assert strat.is_active(make_regime(tendencia=True, direccion="alcista"))
    assert not strat.is_active(make_regime(tendencia=False, direccion=None))


def test_no_signal_without_enough_candles():
    strat = TrendEMAADXStrategy(CONFIG, "XAUUSD", "M5")
    feed = FakeFeed(candles=make_flat_candles(10, price=100.0))
    assert strat.generate_signal(feed, make_regime()) is None


def _uptrend_then_pullback_candles():
    """Sube de forma sostenida 220 velas y agrega una vela final cuyo close cae exactamente
    sobre el valor de EMA20 previo (matemáticamente: si close_nuevo == ema_previo, entonces
    ema_nuevo == ema_previo también, así el "pullback" queda garantizado sin tener que
    adivinar a mano cuántas velas planas hacen falta para que EMA20 alcance al precio)."""
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    price = 100.0
    for i in range(220):
        c = make_candle(start, price, price + 0.05, price - 0.05, price + 0.3)
        candles.append(c)
        price += 0.3

    df = candles_to_df(candles)
    ema20_prev = float(df["close"].ewm(span=20, adjust=False).mean().iloc[-1])
    pullback = make_candle(start, ema20_prev, ema20_prev + 0.05, ema20_prev - 0.05, ema20_prev)
    candles.append(pullback)
    return candles


def test_generates_long_signal_on_pullback_in_uptrend():
    strat = TrendEMAADXStrategy(CONFIG, "XAUUSD", "M5")
    feed = FakeFeed(candles=_uptrend_then_pullback_candles())
    signal = strat.generate_signal(feed, make_regime(tendencia=True, direccion="alcista", adx=30))
    assert signal is not None
    assert signal.direction == "long"
    assert signal.stop_loss < signal.entry_price < signal.take_profit


def test_no_signal_when_regime_direction_disagrees_with_ema_alignment():
    strat = TrendEMAADXStrategy(CONFIG, "XAUUSD", "M5")
    feed = FakeFeed(candles=_uptrend_then_pullback_candles())
    # las EMAs están alineadas al alza, pero el régimen dice bajista -> no debe operar
    signal = strat.generate_signal(feed, make_regime(tendencia=True, direccion="bajista", adx=30))
    assert signal is None
