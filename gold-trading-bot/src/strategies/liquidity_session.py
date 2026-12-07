"""Liquidez de sesión (ICT-style): opera barridas de liquidez (stop hunts) sobre el máximo/mínimo
de referencia pre-sesión, entrando a favor de la reversión posterior. Solo activa en las ventanas
horarias de Londres y NY configuradas (el filtro de sesión lo resuelve la capa de régimen)."""

from src.data.interfaces import MarketDataFeed
from src.regime.indicators import candles_to_df, compute_atr
from src.regime.interfaces import MarketRegime
from src.strategies.base import Signal, Strategy

# la capa de régimen usa "londres"/"ny" (ver MarketRegime.sesion); la config del usuario usa
# nombres legibles ("london"/"new_york") — este mapa traduce entre ambos.
_SESSION_CONFIG_TO_REGIME = {"london": "londres", "new_york": "ny"}


class LiquiditySessionStrategy(Strategy):
    id = "liquidity_session"

    def __init__(self, config: dict, symbol: str, timeframe: str):
        cfg = config["strategies"]["liquidity_session"]
        self._active_sessions = {_SESSION_CONFIG_TO_REGIME[s] for s in cfg["sessions"]}
        self._lookback = cfg["lookback_candles_for_liquidity"]
        self._sweep_buffer_atr_mult = cfg["sweep_buffer_atr_mult"]
        self._reward_risk_ratio = cfg["reward_risk_ratio"]
        self._atr_period = config["regime"]["atr_period"]
        self._symbol = symbol
        self._timeframe = timeframe
        self.min_candles = self._lookback + self._atr_period + 5

    def is_active(self, regime: MarketRegime) -> bool:
        return regime.sesion in self._active_sessions

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | None:
        candles = feed.get_candles(self._symbol, self._timeframe, self.min_candles)
        if len(candles) < self.min_candles:
            return None

        df = candles_to_df(candles)
        atr = compute_atr(df, period=self._atr_period)

        last = df.iloc[-1]
        last_atr = float(atr.iloc[-1])
        last_time = df["time"].iloc[-1].to_pydatetime()

        reference = df.iloc[-(self._lookback + 1):-1]  # ventana previa a la vela actual, sin incluirla
        reference_high = float(reference["high"].max())
        reference_low = float(reference["low"].min())

        # barrida por arriba (stop hunt de compradores) que revierte hacia abajo -> short
        if last["high"] > reference_high and last["close"] < reference_high:
            entry = float(last["close"])
            stop_loss = float(last["high"]) + self._sweep_buffer_atr_mult * last_atr
            risk = stop_loss - entry
            take_profit = entry - self._reward_risk_ratio * risk
            return Signal(
                strategy_id=self.id, symbol=self._symbol, direction="short",
                entry_price=entry, stop_loss=stop_loss, take_profit=take_profit,
                reason=f"barrida de liquidez sobre máximo de referencia ({reference_high:.2f}) en "
                       f"sesión {regime.sesion}, reclamo bajista, ADX={regime.adx:.1f}",
                regime_snapshot=regime, timestamp=last_time,
            )

        # barrida por abajo (stop hunt de vendedores) que revierte hacia arriba -> long
        if last["low"] < reference_low and last["close"] > reference_low:
            entry = float(last["close"])
            stop_loss = float(last["low"]) - self._sweep_buffer_atr_mult * last_atr
            risk = entry - stop_loss
            take_profit = entry + self._reward_risk_ratio * risk
            return Signal(
                strategy_id=self.id, symbol=self._symbol, direction="long",
                entry_price=entry, stop_loss=stop_loss, take_profit=take_profit,
                reason=f"barrida de liquidez bajo mínimo de referencia ({reference_low:.2f}) en "
                       f"sesión {regime.sesion}, reclamo alcista, ADX={regime.adx:.1f}",
                regime_snapshot=regime, timestamp=last_time,
            )

        return None
