from datetime import datetime, timedelta, timezone

from src.regime.indicators import candles_to_df
from src.regime.interfaces import MarketRegime
from src.strategies.trend_zone_confluence import TrendZoneConfluenceStrategy
from tests.helpers import FakeFeed, make_candle

CONFIG = {
    "strategies": {"trend_zone_confluence": {
        "ema_fast": 20, "ema_mid": 50, "lookback_candles": 40,
        "impulse_atr_mult": 1.2, "zone_buffer_atr_mult": 0.15, "reward_risk_ratio": 2.5,
    }},
    "regime": {"atr_period": 14},
}


def make_regime(tendencia=True, direccion="alcista", adx=30.0) -> MarketRegime:
    return MarketRegime(
        tendencia=tendencia, direccion=direccion, adx=adx, atr=5.0, volatilidad="media",
        bb_width=0.01, sesion="londres", timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_is_active_requires_trend_regime():
    strat = TrendZoneConfluenceStrategy(CONFIG, "XAUUSD", "M5")
    assert strat.is_active(make_regime(tendencia=True, direccion="alcista"))
    assert not strat.is_active(make_regime(tendencia=False, direccion=None))


def test_no_signal_without_enough_candles():
    strat = TrendZoneConfluenceStrategy(CONFIG, "XAUUSD", "M5")
    feed = FakeFeed(candles=[make_candle(datetime(2026, 1, 1, tzinfo=timezone.utc), 100, 100.1, 99.9, 100)] * 5)
    assert strat.generate_signal(feed, make_regime()) is None


def _uptrend_with_ob_pullback_candles():
    """220 velas en tendencia alcista sostenida (EMA20>EMA50 garantizado), con un Order Block
    alcista formado a mitad de camino y un retroceso final que rebota justo en esa zona."""
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    price = 100.0
    for i in range(150):
        c = make_candle(start, price, price + 0.05, price - 0.05, price + 0.3)
        candles.append(c)
        price += 0.3

    # vela bajista, luego impulso alcista fuerte -> OB alcista = cuerpo de la vela bajista
    candles.append(make_candle(start, price, price + 0.1, price - 0.3, price - 0.25))
    ob_low, ob_high = price - 0.25, price
    price = price - 0.25
    candles.append(make_candle(start, price, price + 3.0, price - 0.1, price + 2.8))
    price += 2.8

    # sigue subiendo un poco más, alejándose de la zona
    for i in range(20):
        c = make_candle(start, price, price + 0.15, price - 0.05, price + 0.2)
        candles.append(c)
        price += 0.2

    # retroceso: la última vela vuelve a tocar el OB y cierra reclamándolo
    candles.append(make_candle(start, price, price + 0.1, ob_low - 0.1, ob_high - 0.02))
    return candles


def test_generates_long_signal_on_full_confluence():
    strat = TrendZoneConfluenceStrategy(CONFIG, "XAUUSD", "M5")
    feed = FakeFeed(candles=_uptrend_with_ob_pullback_candles())
    signal = strat.generate_signal(feed, make_regime(tendencia=True, direccion="alcista", adx=30))
    assert signal is not None
    assert signal.direction == "long"
    assert signal.stop_loss < signal.entry_price < signal.take_profit


def test_no_signal_when_regime_direction_disagrees_with_ema_alignment():
    strat = TrendZoneConfluenceStrategy(CONFIG, "XAUUSD", "M5")
    feed = FakeFeed(candles=_uptrend_with_ob_pullback_candles())
    signal = strat.generate_signal(feed, make_regime(tendencia=True, direccion="bajista", adx=30))
    assert signal is None


def test_no_signal_without_zone_even_if_trend_and_ema_align():
    """Tendencia limpia y EMAs alineadas, pero con velas que se solapan (sin gaps ni impulsos
    fuertes) -> no se forma ninguna zona OB/FVG, así que falta la 3ra confirmación."""
    strat = TrendZoneConfluenceStrategy(CONFIG, "XAUUSD", "M5")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    price = 100.0
    for i in range(200):
        # cada vela se solapa bastante con la anterior (rango 1.0, avance 0.1): sin gaps de 3 velas
        candles.append(make_candle(start, price, price + 1.0, price - 0.9, price + 0.1))
        price += 0.1
    feed = FakeFeed(candles=candles)
    signal = strat.generate_signal(feed, make_regime(tendencia=True, direccion="alcista", adx=30))
    assert signal is None
