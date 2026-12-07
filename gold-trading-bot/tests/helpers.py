"""Utilidades compartidas para tests: construir velas sintéticas y un feed fake."""

from datetime import datetime, timedelta, timezone

from src.data.interfaces import Candle, MarketDataFeed, Tick


def make_candle(t: datetime, o: float, h: float, l: float, c: float, v: int = 100) -> Candle:
    return Candle(time=t, open=o, high=h, low=l, close=c, volume=v)


def make_flat_candles(n: int, price: float, start: datetime | None = None, step_minutes: int = 5) -> list[Candle]:
    start = start or datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [make_candle(start + timedelta(minutes=i * step_minutes), price, price, price, price) for i in range(n)]


def make_uptrend_candles(n: int, start_price: float, step: float, start: datetime | None = None,
                          step_minutes: int = 5) -> list[Candle]:
    """Velas monótonamente crecientes, sin mechas, para forzar ADX alto y DI+ > DI-."""
    start = start or datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    price = start_price
    for i in range(n):
        o = price
        c = price + step
        h = c + step * 0.1
        low_ = o - step * 0.1
        candles.append(make_candle(start + timedelta(minutes=i * step_minutes), o, h, low_, c))
        price = c
    return candles


class FakeFeed(MarketDataFeed):
    """Feed controlable a mano para tests de risk/executor, sin depender de MT5."""

    def __init__(self, candles: list[Candle] | None = None, bid: float = 100.0, ask: float = 100.2,
                 spread_points: float = 20.0, tick_time: datetime | None = None):
        self._candles = candles or []
        self._bid = bid
        self._ask = ask
        self._spread_points = spread_points
        self._tick_time = tick_time or datetime(2026, 1, 1, tzinfo=timezone.utc)

    def set_tick(self, bid: float, ask: float, time: datetime | None = None) -> None:
        self._bid, self._ask = bid, ask
        if time is not None:
            self._tick_time = time

    def get_candles(self, symbol: str, timeframe: str, n: int) -> list[Candle]:
        return self._candles[-n:]

    def get_tick(self, symbol: str) -> Tick:
        return Tick(time=self._tick_time, bid=self._bid, ask=self._ask)

    def get_spread_points(self, symbol: str) -> float:
        return self._spread_points
