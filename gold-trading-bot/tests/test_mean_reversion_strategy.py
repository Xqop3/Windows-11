from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.regime.indicators import candles_to_df, compute_atr
from src.regime.interfaces import MarketRegime
from src.strategies.mean_reversion_ob_fvg import (
    MeanReversionOBFVGStrategy, Zone, find_fvg_zones, find_ob_zones, is_mitigated,
)
from tests.helpers import FakeFeed, make_candle

CONFIG = {
    "strategies": {"mean_reversion_ob_fvg": {
        "adx_max": 20, "lookback_candles": 20, "impulse_atr_mult": 1.2,
        "zone_buffer_atr_mult": 0.15, "min_reward_risk_ratio": 1.2,
        "bollinger_period": 10, "bollinger_std": 2.0,
    }},
    "regime": {"atr_period": 5},
}


def make_regime(tendencia=False, adx=15.0) -> MarketRegime:
    return MarketRegime(
        tendencia=tendencia, direccion=None, adx=adx, atr=1.0, volatilidad="baja",
        bb_width=0.01, sesion="fuera_sesion", timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_is_active_requires_range_regime():
    strat = MeanReversionOBFVGStrategy(CONFIG, "XAUUSD", "M5")
    assert strat.is_active(make_regime(tendencia=False, adx=15.0))
    assert not strat.is_active(make_regime(tendencia=False, adx=22.0))  # zona de transición
    assert not strat.is_active(make_regime(tendencia=True, adx=30.0))


def test_find_fvg_zones_detects_bullish_gap():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    df = candles_to_df([
        make_candle(start, 100, 101, 99, 100.5),          # c0: high=101
        make_candle(start, 100.5, 103, 100.4, 102.8),      # c1: impulso, no importa para el gap
        make_candle(start, 102.8, 104, 102.2, 103.5),      # c2: low=102.2 > c0.high=101 -> gap
    ])
    zones = find_fvg_zones(df)
    assert any(z.direction == "bullish" and z.low == 101 and z.high == 102.2 for z in zones)


def test_find_fvg_zones_detects_bearish_gap():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    df = candles_to_df([
        make_candle(start, 100, 101, 99, 99.5),
        make_candle(start, 99.5, 99.6, 97, 97.5),
        make_candle(start, 97.5, 98, 96, 96.5),            # c2: high=98 < c0.low=99 -> gap bajista
    ])
    zones = find_fvg_zones(df)
    assert any(z.direction == "bearish" and z.low == 98 and z.high == 99 for z in zones)


def test_find_ob_zones_detects_bullish_order_block():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [make_candle(start, 100, 100.2, 99.8, 100 - 0.02 * (i % 2)) for i in range(6)]
    candles.append(make_candle(start, 100, 100.1, 99.7, 99.7))    # vela bajista (prev de la impulsiva)
    candles.append(make_candle(start, 99.7, 102, 99.6, 101.8))    # impulso alcista fuerte
    df = candles_to_df(candles)
    atr = compute_atr(df, period=5)
    zones = find_ob_zones(df, atr, impulse_atr_mult=1.2)
    assert any(z.direction == "bullish" and z.low == pytest.approx(99.7) and z.high == pytest.approx(100.0) for z in zones)


def test_is_mitigated_true_once_price_returns_into_zone():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    df = candles_to_df([
        make_candle(start, 100, 100.1, 99.9, 100.0),   # 0: formación (no importa el precio exacto acá)
        make_candle(start, 101, 101.2, 100.8, 101.1),  # 1: se aleja de la zona
        make_candle(start, 100.5, 100.6, 99.5, 99.8),  # 2: retest, low=99.5 entra en la zona
        make_candle(start, 99.9, 100.0, 99.8, 99.9),   # 3: vela disparadora (trigger)
    ])
    zone = Zone("bullish", low=99.0, high=99.7, kind="ob", formed_at=0)
    assert is_mitigated(zone, df, trigger_index=3)


def test_is_mitigated_false_on_first_touch():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    df = candles_to_df([
        make_candle(start, 100, 100.1, 99.9, 100.0),
        make_candle(start, 101, 101.2, 100.8, 101.1),
        make_candle(start, 99.9, 100.0, 99.8, 99.9),   # trigger: primer regreso a la zona
    ])
    zone = Zone("bullish", low=99.0, high=99.7, kind="ob", formed_at=0)
    assert not is_mitigated(zone, df, trigger_index=2)


def _flat_noisy_candles(n, start, base=100.0):
    candles = []
    for i in range(n):
        wobble = 0.1 if i % 2 == 0 else -0.1
        c = base + wobble
        candles.append(make_candle(start + timedelta(minutes=5 * i), base, base + 0.15, base - 0.15, c))
    return candles


def test_generates_long_signal_on_bullish_zone_bounce_with_bollinger_confluence():
    strat = MeanReversionOBFVGStrategy(CONFIG, "XAUUSD", "M5")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)

    candles = _flat_noisy_candles(20, start, base=100.0)
    t = start + timedelta(minutes=5 * len(candles))
    candles.append(make_candle(t, 100.0, 100.1, 99.7, 99.7))       # vela bajista previa
    t += timedelta(minutes=5)
    candles.append(make_candle(t, 99.7, 102.0, 99.6, 101.8))       # impulso alcista -> OB alcista [99.7, 100.0]
    t += timedelta(minutes=5)
    for i in range(3):
        candles.append(make_candle(t, 101.8 - i * 0.3, 101.9 - i * 0.3, 101.5 - i * 0.3, 101.5 - i * 0.3))
        t += timedelta(minutes=5)
    # última vela: barre por debajo de la zona y cierra reclamándola (mecha + reclaim)
    candles.append(make_candle(t, 99.9, 100.0, 98.6, 99.85))

    feed = FakeFeed(candles=candles)
    signal = strat.generate_signal(feed, make_regime(tendencia=False, adx=15.0))
    assert signal is not None, "esperaba señal long en el rebote de la zona OB con confluencia de Bollinger"
    assert signal.direction == "long"
    assert signal.stop_loss < signal.entry_price < signal.take_profit
