from datetime import datetime, timezone

import pytest

from backtest.replay_feed import HistoricalReplayFeed
from tests.helpers import make_candle


def _m5_candles(n: int, start: datetime) -> list:
    from datetime import timedelta
    out = []
    price = 100.0
    for i in range(n):
        t = start + timedelta(minutes=5 * i)
        out.append(make_candle(t, price, price + 1, price - 1, price + 0.5))
        price += 0.1
    return out


def test_get_candles_same_timeframe_returns_raw_slice():
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    candles = _m5_candles(20, start)
    feed = HistoricalReplayFeed(candles, "XAUUSD", "M5", assumed_spread_points=10, point_size=0.01, start_index=19)
    result = feed.get_candles("XAUUSD", "M5", 5)
    assert len(result) == 5
    assert result[-1].time == candles[19].time


def test_get_candles_resamples_m5_into_h1():
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    candles = _m5_candles(24, start)  # 24 velas de 5min = 2 horas exactas
    feed = HistoricalReplayFeed(candles, "XAUUSD", "M5", assumed_spread_points=10, point_size=0.01, start_index=23)
    h1 = feed.get_candles("XAUUSD", "H1", 5)
    assert len(h1) == 2  # 2 horas completas
    assert h1[0].time == start
    assert h1[1].time == start.replace(hour=1)
    # la primera hora agrupa las 12 velas M5 [0:00,1:00) -> high/low/open/close correctos
    first_hour_candles = candles[:12]
    assert h1[0].open == first_hour_candles[0].open
    assert h1[0].close == first_hour_candles[-1].close
    assert h1[0].high == max(c.high for c in first_hour_candles)
    assert h1[0].low == min(c.low for c in first_hour_candles)


def test_get_candles_resample_never_sees_future_candles():
    """El puntero está a mitad de la segunda hora: la vela H1 en curso solo debe reflejar las
    velas M5 vistas hasta ahora, nunca las de después (no hay look-ahead)."""
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    candles = _m5_candles(24, start)
    feed = HistoricalReplayFeed(candles, "XAUUSD", "M5", assumed_spread_points=10, point_size=0.01, start_index=14)  # 01:10
    h1 = feed.get_candles("XAUUSD", "H1", 5)
    assert len(h1) == 2
    in_progress = h1[-1]
    # la hora en curso (01:00-02:00) solo vio las velas 12..14 (01:00, 01:05, 01:10)
    seen = candles[12:15]
    assert in_progress.close == seen[-1].close
    assert in_progress.high == max(c.high for c in seen)


def test_get_candles_different_symbol_raises():
    feed = HistoricalReplayFeed(_m5_candles(5, datetime(2026, 1, 1, tzinfo=timezone.utc)), "XAUUSD", "M5",
                                 assumed_spread_points=10, point_size=0.01, start_index=4)
    with pytest.raises(ValueError):
        feed.get_candles("EURUSD", "M5", 3)
