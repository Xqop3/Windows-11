"""Mean-reversion: rebotes desde Order Blocks / Fair Value Gaps con confluencia de Bollinger.
Solo opera en rango claro (ADX < adx_max). Objetivo: reversión a la media (SMA de Bollinger),
filtrando zonas ya mitigadas (tocadas antes) y descartando setups con mala relación riesgo/beneficio."""

from dataclasses import dataclass
from typing import Literal

import pandas as pd

from src.data.interfaces import MarketDataFeed
from src.regime.indicators import candles_to_df, compute_atr, compute_bollinger
from src.regime.interfaces import MarketRegime
from src.strategies.base import Signal, Strategy


@dataclass(frozen=True)
class Zone:
    direction: Literal["bullish", "bearish"]  # bullish = soporte (para longs), bearish = resistencia (para shorts)
    low: float
    high: float
    kind: Literal["ob", "fvg"]
    formed_at: int  # índice de la vela (en la ventana analizada) donde quedó formada la zona


def find_fvg_zones(df: pd.DataFrame) -> list[Zone]:
    """FVG de 3 velas: gap entre el high de la vela 1 y el low de la vela 3 (alcista), o inverso (bajista)."""
    zones = []
    for i in range(2, len(df)):
        c0, c2 = df.iloc[i - 2], df.iloc[i]
        if c0["high"] < c2["low"]:
            zones.append(Zone("bullish", low=c0["high"], high=c2["low"], kind="fvg", formed_at=i))
        elif c0["low"] > c2["high"]:
            zones.append(Zone("bearish", low=c2["high"], high=c0["low"], kind="fvg", formed_at=i))
    return zones


def find_ob_zones(df: pd.DataFrame, atr: pd.Series, impulse_atr_mult: float) -> list[Zone]:
    """Order Block simplificado: la última vela de color opuesto justo antes de una vela de
    impulso fuerte (cuerpo > impulse_atr_mult * ATR). La zona es el cuerpo de esa vela previa."""
    zones = []
    for i in range(1, len(df)):
        body = df["close"].iloc[i] - df["open"].iloc[i]
        a = atr.iloc[i]
        if pd.isna(a) or a == 0:
            continue
        if abs(body) <= impulse_atr_mult * a:
            continue
        prev = df.iloc[i - 1]
        prev_bearish = prev["close"] < prev["open"]
        prev_bullish = prev["close"] > prev["open"]
        if body > 0 and prev_bearish:
            zones.append(Zone("bullish", low=min(prev["open"], prev["close"]), high=max(prev["open"], prev["close"]),
                               kind="ob", formed_at=i))
        elif body < 0 and prev_bullish:
            zones.append(Zone("bearish", low=min(prev["open"], prev["close"]), high=max(prev["open"], prev["close"]),
                               kind="ob", formed_at=i))
    return zones


def is_mitigated(zone: Zone, df: pd.DataFrame, trigger_index: int) -> bool:
    """True si el precio ya volvió a tocar la zona entre su formación y la vela que dispara la
    entrada (sin contarla) — una zona ICT solo es válida en su primer retest."""
    for j in range(zone.formed_at + 1, trigger_index):
        c = df.iloc[j]
        if zone.direction == "bullish" and c["low"] <= zone.high:
            return True
        if zone.direction == "bearish" and c["high"] >= zone.low:
            return True
    return False


def most_recent_unmitigated_zone(zones: list[Zone], direction: str, df: pd.DataFrame, trigger_index: int) -> Zone | None:
    matching = [z for z in zones if z.direction == direction and not is_mitigated(z, df, trigger_index)]
    return matching[-1] if matching else None


class MeanReversionOBFVGStrategy(Strategy):
    id = "mean_reversion_ob_fvg"

    def __init__(self, config: dict, symbol: str, timeframe: str):
        cfg = config["strategies"]["mean_reversion_ob_fvg"]
        self._adx_max = cfg["adx_max"]
        self._lookback = cfg["lookback_candles"]
        self._impulse_atr_mult = cfg["impulse_atr_mult"]
        self._zone_buffer_atr_mult = cfg["zone_buffer_atr_mult"]
        self._bb_period = cfg["bollinger_period"]
        self._bb_std = cfg["bollinger_std"]
        self._min_reward_risk_ratio = cfg["min_reward_risk_ratio"]
        self._atr_period = config["regime"]["atr_period"]
        self._symbol = symbol
        self._timeframe = timeframe
        self.min_candles = max(self._lookback, self._bb_period, self._atr_period) + 5

    def is_active(self, regime: MarketRegime) -> bool:
        return (not regime.tendencia) and regime.adx < self._adx_max

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | None:
        candles = feed.get_candles(self._symbol, self._timeframe, self.min_candles)
        if len(candles) < self.min_candles:
            return None

        df = candles_to_df(candles)
        atr = compute_atr(df, period=self._atr_period)
        bb = compute_bollinger(df, period=self._bb_period, num_std=self._bb_std)

        window = df.iloc[-self._lookback:].reset_index(drop=True)
        atr_window = atr.iloc[-self._lookback:].reset_index(drop=True)
        zones = find_fvg_zones(window) + find_ob_zones(window, atr_window, self._impulse_atr_mult)
        trigger_index = len(window) - 1  # la última vela de la ventana es la que dispara la entrada

        last = df.iloc[-1]
        last_atr = float(atr.iloc[-1])
        last_bb_lower = float(bb["lower"].iloc[-1])
        last_bb_upper = float(bb["upper"].iloc[-1])
        last_bb_mid = float(bb["sma"].iloc[-1])
        last_time = df["time"].iloc[-1].to_pydatetime()

        long_zone = most_recent_unmitigated_zone(zones, "bullish", window, trigger_index)
        if long_zone is not None and last["low"] <= long_zone.high and last["close"] > long_zone.low \
                and last["low"] <= last_bb_lower and last_bb_mid > last["close"]:
            entry = float(last["close"])
            stop_loss = long_zone.low - self._zone_buffer_atr_mult * last_atr
            risk = entry - stop_loss
            reward = last_bb_mid - entry
            if risk > 0 and reward / risk >= self._min_reward_risk_ratio:
                return Signal(
                    strategy_id=self.id, symbol=self._symbol, direction="long",
                    entry_price=entry, stop_loss=stop_loss, take_profit=last_bb_mid,
                    reason=f"rebote en zona {long_zone.kind} alcista sin mitigar [{long_zone.low:.2f},{long_zone.high:.2f}], "
                           f"toque de banda inferior Bollinger ({last_bb_lower:.2f}), R:R={reward/risk:.2f}, ADX={regime.adx:.1f}",
                    regime_snapshot=regime, timestamp=last_time,
                )

        short_zone = most_recent_unmitigated_zone(zones, "bearish", window, trigger_index)
        if short_zone is not None and last["high"] >= short_zone.low and last["close"] < short_zone.high \
                and last["high"] >= last_bb_upper and last_bb_mid < last["close"]:
            entry = float(last["close"])
            stop_loss = short_zone.high + self._zone_buffer_atr_mult * last_atr
            risk = stop_loss - entry
            reward = entry - last_bb_mid
            if risk > 0 and reward / risk >= self._min_reward_risk_ratio:
                return Signal(
                    strategy_id=self.id, symbol=self._symbol, direction="short",
                    entry_price=entry, stop_loss=stop_loss, take_profit=last_bb_mid,
                    reason=f"rebote en zona {short_zone.kind} bajista sin mitigar [{short_zone.low:.2f},{short_zone.high:.2f}], "
                           f"toque de banda superior Bollinger ({last_bb_upper:.2f}), R:R={reward/risk:.2f}, ADX={regime.adx:.1f}",
                    regime_snapshot=regime, timestamp=last_time,
                )

        return None
