"""Estrategias genéricas, independientes del activo: todo se escala por ATR y no depende de
sesiones ni de precios fijos, para poder probarlas en cualquier símbolo sin reescribirlas.

Todas deciden con la ÚLTIMA VELA CERRADA (se descarta la última barra de la ventana: en vivo es la
vela que recién empezó; en backtest es la barra del puntero) y toman como precio de entrada la
apertura de esa barra en curso. Así el backtest y el vivo ven lo mismo."""

import numpy as np
import pandas as pd

from src.data.interfaces import MarketDataFeed
from src.regime.indicators import candles_to_df, compute_atr, compute_bollinger, compute_rsi
from src.regime.interfaces import MarketRegime
from src.strategies.base import Signal, Strategy


class _GenericBase(Strategy):
    def __init__(self, config: dict, symbol: str, timeframe: str):
        self._cfg = config["strategies"][self.id]
        self._atr_period = config["regime"]["atr_period"]
        self._stop_atr_mult = self._cfg["stop_atr_mult"]
        self._reward_risk_ratio = self._cfg["reward_risk_ratio"]
        self._symbol = symbol
        self._timeframe = timeframe

    def is_active(self, regime: MarketRegime) -> bool:
        return True  # cada estrategia aplica sus propios filtros

    def _closed_df(self, feed: MarketDataFeed):
        candles = feed.get_candles(self._symbol, self._timeframe, self.min_candles + 1)
        if len(candles) < self.min_candles + 1:
            return None, None
        df = candles_to_df(candles)
        return df.iloc[:-1].reset_index(drop=True), df.iloc[-1]

    def _build(self, direction: str, entry: float, atr: float, regime: MarketRegime, ts, reason: str) -> Signal | None:
        stop_distance = self._stop_atr_mult * atr
        if not np.isfinite(stop_distance) or stop_distance <= 0:
            return None
        sign = 1 if direction == "long" else -1
        return Signal(
            strategy_id=self.id, symbol=self._symbol, direction=direction, entry_price=entry,
            stop_loss=entry - sign * stop_distance,
            take_profit=entry + sign * self._reward_risk_ratio * stop_distance,
            reason=reason, regime_snapshot=regime, timestamp=ts.to_pydatetime(),
        )


class DonchianBreakoutStrategy(_GenericBase):
    """Ruptura del canal de N velas a favor de la tendencia (EMA larga). Solo dispara en la vela
    donde ocurre la ruptura, no mientras el precio sigue fuera del canal."""
    id = "donchian_breakout"

    def __init__(self, config: dict, symbol: str, timeframe: str):
        super().__init__(config, symbol, timeframe)
        self._channel = self._cfg["channel_period"]
        self._trend_ema = self._cfg["trend_ema"]
        self.min_candles = max(self._channel, self._trend_ema) + self._atr_period + 10

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | None:
        df, cur = self._closed_df(feed)
        if df is None:
            return None
        close = df["close"]
        hh = df["high"].rolling(self._channel).max().shift(1)
        ll = df["low"].rolling(self._channel).min().shift(1)
        ema = close.ewm(span=self._trend_ema, adjust=False).mean()
        atr = float(compute_atr(df, self._atr_period).iloc[-1])

        up_now, up_prev = close.iloc[-1] > hh.iloc[-1], close.iloc[-2] > hh.iloc[-2]
        dn_now, dn_prev = close.iloc[-1] < ll.iloc[-1], close.iloc[-2] < ll.iloc[-2]
        direction = None
        if up_now and not up_prev and close.iloc[-1] > ema.iloc[-1]:
            direction = "long"
        elif dn_now and not dn_prev and close.iloc[-1] < ema.iloc[-1]:
            direction = "short"
        if direction is None:
            return None
        reason = (f"ruptura del canal de {self._channel} velas ({'máx' if direction == 'long' else 'mín'} "
                  f"{(hh if direction == 'long' else ll).iloc[-1]:.5g}) a favor de EMA{self._trend_ema}")
        return self._build(direction, float(cur["open"]), atr, regime, cur["time"], reason)


class RSIPullbackStrategy(_GenericBase):
    """Compra caídas dentro de una tendencia alcista (y vende rebotes en bajista): RSI corto en
    sobreventa/sobrecompra con el precio del lado correcto de la EMA larga. Dispara al entrar a la zona."""
    id = "rsi_pullback"

    def __init__(self, config: dict, symbol: str, timeframe: str):
        super().__init__(config, symbol, timeframe)
        self._rsi_period = self._cfg["rsi_period"]
        self._oversold = self._cfg["oversold"]
        self._overbought = self._cfg["overbought"]
        self._trend_ema = self._cfg["trend_ema"]
        self.min_candles = self._trend_ema + self._atr_period + 10

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | None:
        df, cur = self._closed_df(feed)
        if df is None:
            return None
        close = df["close"]
        ema = close.ewm(span=self._trend_ema, adjust=False).mean()
        rsi = compute_rsi(df, self._rsi_period)
        atr = float(compute_atr(df, self._atr_period).iloc[-1])
        r_now, r_prev = float(rsi.iloc[-1]), float(rsi.iloc[-2])

        direction = None
        if close.iloc[-1] > ema.iloc[-1] and r_now < self._oversold <= r_prev:
            direction = "long"
        elif close.iloc[-1] < ema.iloc[-1] and r_now > self._overbought >= r_prev:
            direction = "short"
        if direction is None:
            return None
        reason = (f"RSI({self._rsi_period})={r_now:.1f} entró a {'sobreventa' if direction == 'long' else 'sobrecompra'} "
                  f"con precio {'sobre' if direction == 'long' else 'bajo'} EMA{self._trend_ema}")
        return self._build(direction, float(cur["open"]), atr, regime, cur["time"], reason)


class BollingerSqueezeStrategy(_GenericBase):
    """Compresión de volatilidad (ancho de Bollinger en su percentil bajo) seguida de ruptura de
    banda: entra en la dirección de la ruptura."""
    id = "bb_squeeze_breakout"

    def __init__(self, config: dict, symbol: str, timeframe: str):
        super().__init__(config, symbol, timeframe)
        self._bb_period = self._cfg["bb_period"]
        self._bb_std = self._cfg["bb_std"]
        self._lookback = self._cfg["squeeze_lookback"]
        self._pctl = self._cfg["squeeze_percentile"]
        self._recent = self._cfg["squeeze_recent_bars"]
        self.min_candles = self._lookback + self._bb_period + self._atr_period + 10

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | None:
        df, cur = self._closed_df(feed)
        if df is None:
            return None
        bb = compute_bollinger(df, self._bb_period, self._bb_std)
        close = df["close"]
        threshold = bb["width"].rolling(self._lookback).quantile(self._pctl / 100.0)
        squeezed = (bb["width"] <= threshold).iloc[-1 - self._recent:-1].any()
        if not squeezed:
            return None
        atr = float(compute_atr(df, self._atr_period).iloc[-1])
        direction = None
        if close.iloc[-1] > bb["upper"].iloc[-1] and close.iloc[-2] <= bb["upper"].iloc[-2]:
            direction = "long"
        elif close.iloc[-1] < bb["lower"].iloc[-1] and close.iloc[-2] >= bb["lower"].iloc[-2]:
            direction = "short"
        if direction is None:
            return None
        reason = (f"ruptura de banda de Bollinger tras compresión (ancho en percentil <={self._pctl} "
                  f"de las últimas {self._lookback} velas)")
        return self._build(direction, float(cur["open"]), atr, regime, cur["time"], reason)
