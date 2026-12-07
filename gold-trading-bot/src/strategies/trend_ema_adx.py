"""Tendencial: Triple EMA (20/50/190) + ADX. Entra en pullback a la EMA20, no en el impulso."""

from datetime import datetime, timezone

import pandas as pd

from src.data.interfaces import MarketDataFeed
from src.regime.indicators import candles_to_df, compute_atr
from src.regime.interfaces import MarketRegime
from src.strategies.base import Signal, Strategy


class TrendEMAADXStrategy(Strategy):
    id = "trend_ema_adx"

    def __init__(self, config: dict, symbol: str, timeframe: str):
        cfg = config["strategies"]["trend_ema_adx"]
        self._ema_fast = cfg["ema_fast"]
        self._ema_mid = cfg["ema_mid"]
        self._ema_slow = cfg["ema_slow"]
        self._pullback_atr_mult = cfg["pullback_atr_mult"]
        self._stop_atr_mult = cfg["stop_atr_mult"]
        self._reward_risk_ratio = cfg["reward_risk_ratio"]
        self._atr_period = config["regime"]["atr_period"]
        self._symbol = symbol
        self._timeframe = timeframe
        self.min_candles = self._ema_slow + self._atr_period + 5

    def is_active(self, regime: MarketRegime) -> bool:
        return regime.tendencia and regime.direccion is not None

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | None:
        candles = feed.get_candles(self._symbol, self._timeframe, self.min_candles)
        if len(candles) < self.min_candles:
            return None

        df = candles_to_df(candles)
        ema_fast = df["close"].ewm(span=self._ema_fast, adjust=False).mean()
        ema_mid = df["close"].ewm(span=self._ema_mid, adjust=False).mean()
        ema_slow = df["close"].ewm(span=self._ema_slow, adjust=False).mean()
        atr = compute_atr(df, period=self._atr_period)

        last_close = float(df["close"].iloc[-1])
        last_fast = float(ema_fast.iloc[-1])
        last_mid = float(ema_mid.iloc[-1])
        last_slow = float(ema_slow.iloc[-1])
        last_atr = float(atr.iloc[-1])
        last_time = df["time"].iloc[-1].to_pydatetime()

        aligned_long = last_fast > last_mid > last_slow
        aligned_short = last_fast < last_mid < last_slow

        if regime.direccion == "alcista" and aligned_long:
            direction = "long"
        elif regime.direccion == "bajista" and aligned_short:
            direction = "short"
        else:
            return None

        pullback_band = self._pullback_atr_mult * last_atr
        distance_to_fast = abs(last_close - last_fast)
        if distance_to_fast > pullback_band:
            return None  # precio no está en zona de pullback a la EMA20

        # confirma que el pullback no rompió la estructura de tendencia
        if direction == "long" and last_close < last_slow:
            return None
        if direction == "short" and last_close > last_slow:
            return None

        stop_distance = self._stop_atr_mult * last_atr
        if direction == "long":
            stop_loss = last_close - stop_distance
            take_profit = last_close + self._reward_risk_ratio * stop_distance
        else:
            stop_loss = last_close + stop_distance
            take_profit = last_close - self._reward_risk_ratio * stop_distance

        reason = (
            f"EMA{self._ema_fast}/{self._ema_mid}/{self._ema_slow} alineadas "
            f"({'alcista' if direction == 'long' else 'bajista'}), ADX={regime.adx:.1f}, "
            f"precio a {distance_to_fast:.2f} de EMA{self._ema_fast} "
            f"(banda pullback {pullback_band:.2f} = {self._pullback_atr_mult}*ATR)"
        )

        return Signal(
            strategy_id=self.id,
            symbol=self._symbol,
            direction=direction,
            entry_price=last_close,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reason=reason,
            regime_snapshot=regime,
            timestamp=last_time,
        )
