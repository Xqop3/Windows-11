"""MarketDataFeed que reproduce velas históricas una a una, para que estrategias y
régimen corran exactamente el mismo código que en vivo, sin saber que están en backtest."""

from datetime import datetime

from src.data.interfaces import Candle, MarketDataFeed, Tick

_TIMEFRAME_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}


def _resample(candles: list[Candle], target_minutes: int) -> list[Candle]:
    """Agrupa velas finas en velas de una temporalidad mayor (ej. M5 -> H1) sumando/agregando
    OHLCV por bucket. La última vela puede quedar "a medio formar" (igual que en vivo, donde
    MT5 devuelve la vela H1 en curso con los datos que hay hasta el momento)."""
    if not candles:
        return []
    buckets: dict[int, list[Candle]] = {}
    for c in candles:
        bucket_start_epoch_min = (int(c.time.timestamp() // 60) // target_minutes) * target_minutes
        buckets.setdefault(bucket_start_epoch_min, []).append(c)
    out = []
    for bucket_start_min in sorted(buckets):
        group = buckets[bucket_start_min]
        out.append(Candle(
            time=datetime.fromtimestamp(bucket_start_min * 60, tz=group[0].time.tzinfo),
            open=group[0].open, high=max(g.high for g in group), low=min(g.low for g in group),
            close=group[-1].close, volume=sum(g.volume for g in group),
        ))
    return out


class HistoricalReplayFeed(MarketDataFeed):
    def __init__(self, candles: list[Candle], symbol: str, timeframe: str,
                 assumed_spread_points: float, point_size: float, start_index: int = 0):
        self._candles = candles
        self._symbol = symbol
        self._timeframe = timeframe
        self._base_minutes = _TIMEFRAME_MINUTES.get(timeframe)
        self._assumed_spread_points = assumed_spread_points
        self._spread_price = assumed_spread_points * point_size
        self._pointer = start_index

    @property
    def pointer(self) -> int:
        return self._pointer

    @property
    def current_time(self):
        return self._candles[self._pointer].time

    def has_data(self) -> bool:
        return 0 <= self._pointer < len(self._candles)

    def advance(self) -> bool:
        """Avanza al siguiente candle. No mueve el puntero más allá del último válido:
        si no hay siguiente, devuelve False y deja el feed apuntando al último candle."""
        if self._pointer + 1 >= len(self._candles):
            return False
        self._pointer += 1
        return True

    def get_candles(self, symbol: str, timeframe: str, n: int) -> list[Candle]:
        if symbol != self._symbol:
            raise ValueError(f"HistoricalReplayFeed solo sirve el símbolo {self._symbol}")
        end = self._pointer + 1
        if timeframe == self._timeframe:
            start = max(0, end - n)
            return self._candles[start:end]
        # temporalidad distinta a la base (ej. estrategia entra en M5 pero pide H1 para
        # divergencia de RSI): resamplea sobre la marcha desde las velas base hasta el puntero
        # actual — nunca mira velas futuras, así que no hay look-ahead.
        target_minutes = _TIMEFRAME_MINUTES.get(timeframe)
        if target_minutes is None or self._base_minutes is None or target_minutes < self._base_minutes:
            raise ValueError(f"HistoricalReplayFeed no puede resamplear {self._timeframe} -> {timeframe}")
        # margen extra de velas base para asegurar suficientes velas agregadas
        lookback_base = min(end, n * (target_minutes // self._base_minutes) + target_minutes // self._base_minutes + 5)
        resampled = _resample(self._candles[end - lookback_base:end], target_minutes)
        return resampled[-n:]

    def get_tick(self, symbol: str) -> Tick:
        c = self._candles[self._pointer]
        half = self._spread_price / 2
        return Tick(time=c.time, bid=c.close - half, ask=c.close + half)

    def get_bar(self, symbol: str) -> tuple[Candle, float]:
        """Vela completa del puntero y medio spread en precio: el PaperExecutor la usa en backtest
        para ejecutar SL/TP contra máximo/mínimo y saltos de apertura, no solo contra el cierre."""
        return self._candles[self._pointer], self._spread_price / 2

    def get_spread_points(self, symbol: str) -> float:
        return self._assumed_spread_points
