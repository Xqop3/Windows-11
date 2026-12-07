"""Confluencia tendencia + zona: estrategia conservadora de alta convicción. Solo entra cuando
coinciden TRES confirmaciones independientes a la vez:
  1. régimen de tendencia confirmado por ADX (capa de régimen)
  2. alineación de EMAs en la misma dirección
  3. rebote en una zona Order Block / FVG sin mitigar, a favor de la tendencia (no en contra,
     a diferencia de mean_reversion_ob_fvg que las opera como reversión)
Al exigir las tres a la vez, opera con mucha menos frecuencia que las otras estrategias, pero
cada entrada queda respaldada por métodos independientes de análisis que están de acuerdo."""

from src.data.interfaces import MarketDataFeed
from src.regime.indicators import candles_to_df, compute_atr
from src.regime.interfaces import MarketRegime
from src.strategies.base import Signal, Strategy
from src.strategies.mean_reversion_ob_fvg import find_fvg_zones, find_ob_zones, most_recent_unmitigated_zone


class TrendZoneConfluenceStrategy(Strategy):
    id = "trend_zone_confluence"

    def __init__(self, config: dict, symbol: str, timeframe: str):
        cfg = config["strategies"]["trend_zone_confluence"]
        self._ema_fast = cfg["ema_fast"]
        self._ema_mid = cfg["ema_mid"]
        self._lookback = cfg["lookback_candles"]
        self._impulse_atr_mult = cfg["impulse_atr_mult"]
        self._zone_buffer_atr_mult = cfg["zone_buffer_atr_mult"]
        self._reward_risk_ratio = cfg["reward_risk_ratio"]
        self._atr_period = config["regime"]["atr_period"]
        self._symbol = symbol
        self._timeframe = timeframe
        self.min_candles = max(self._lookback, self._ema_mid, self._atr_period) + 5

    def is_active(self, regime: MarketRegime) -> bool:
        return regime.tendencia and regime.direccion is not None

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | None:
        candles = feed.get_candles(self._symbol, self._timeframe, self.min_candles)
        if len(candles) < self.min_candles:
            return None

        df = candles_to_df(candles)
        ema_fast = df["close"].ewm(span=self._ema_fast, adjust=False).mean()
        ema_mid = df["close"].ewm(span=self._ema_mid, adjust=False).mean()
        atr = compute_atr(df, period=self._atr_period)

        last = df.iloc[-1]
        last_atr = float(atr.iloc[-1])
        last_time = df["time"].iloc[-1].to_pydatetime()

        aligned_long = float(ema_fast.iloc[-1]) > float(ema_mid.iloc[-1])
        aligned_short = float(ema_fast.iloc[-1]) < float(ema_mid.iloc[-1])

        if regime.direccion == "alcista" and aligned_long:
            direction = "long"
        elif regime.direccion == "bajista" and aligned_short:
            direction = "short"
        else:
            return None  # confirmación 1 (ADX) y 2 (EMAs) no coinciden

        window = df.iloc[-self._lookback:].reset_index(drop=True)
        atr_window = atr.iloc[-self._lookback:].reset_index(drop=True)
        zones = find_fvg_zones(window) + find_ob_zones(window, atr_window, self._impulse_atr_mult)
        trigger_index = len(window) - 1

        zone_direction = "bullish" if direction == "long" else "bearish"
        zone = most_recent_unmitigated_zone(zones, zone_direction, window, trigger_index)
        if zone is None:
            return None  # confirmación 3 (zona) no está presente

        entry = float(last["close"])
        if direction == "long":
            touched = last["low"] <= zone.high and last["close"] > zone.low
            if not touched:
                return None
            stop_loss = zone.low - self._zone_buffer_atr_mult * last_atr
            take_profit = entry + self._reward_risk_ratio * (entry - stop_loss)
        else:
            touched = last["high"] >= zone.low and last["close"] < zone.high
            if not touched:
                return None
            stop_loss = zone.high + self._zone_buffer_atr_mult * last_atr
            take_profit = entry - self._reward_risk_ratio * (stop_loss - entry)

        reason = (
            f"confluencia triple: tendencia {regime.direccion} (ADX={regime.adx:.1f}) + "
            f"EMA{self._ema_fast}/{self._ema_mid} alineadas + rebote en zona {zone.kind} "
            f"{zone_direction} sin mitigar [{zone.low:.2f},{zone.high:.2f}]"
        )
        return Signal(
            strategy_id=self.id, symbol=self._symbol, direction=direction,
            entry_price=entry, stop_loss=stop_loss, take_profit=take_profit,
            reason=reason, regime_snapshot=regime, timestamp=last_time,
        )
