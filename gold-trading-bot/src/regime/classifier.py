"""Clasificador de régimen: ADX + ATR + Bollinger + sesión horaria."""

from datetime import datetime, time as dtime, timezone

from src.data.interfaces import Candle, MarketDataFeed
from src.regime.indicators import candles_to_df, compute_adx, compute_atr, compute_bollinger
from src.regime.interfaces import MarketRegime, RegimeClassifier


def _parse_hhmm(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


def classify_session(ts: datetime, sessions_cfg: dict) -> str:
    """ts debe estar en UTC (equivalente a GMT para estos fines)."""
    t = ts.astimezone(timezone.utc).time()
    london = sessions_cfg["london"]
    ny = sessions_cfg["new_york"]
    if _parse_hhmm(london["start"]) <= t <= _parse_hhmm(london["end"]):
        return "londres"
    if _parse_hhmm(ny["start"]) <= t <= _parse_hhmm(ny["end"]):
        return "ny"
    if dtime(0, 0) <= t <= dtime(7, 0):
        return "asia"
    return "fuera_sesion"


def classify_volatility(atr_series, current_atr: float, lookback: int) -> str:
    recent = atr_series.dropna().tail(lookback)
    if len(recent) < 10:
        return "media"
    q_low, q_high = recent.quantile(0.25), recent.quantile(0.75)
    if current_atr >= q_high:
        return "alta"
    if current_atr <= q_low:
        return "baja"
    return "media"


class MT5RegimeClassifier(RegimeClassifier):
    def __init__(self, feed: MarketDataFeed, config: dict, timeframe: str | None = None, lookback: int = 300):
        self._feed = feed
        self._cfg = config["regime"]
        self._sessions_cfg = config["sessions"]
        self._timeframe = timeframe or config["timeframes"]["confirm"]
        self._lookback = lookback

    def get_regime(self, symbol: str) -> MarketRegime:
        candles = self._feed.get_candles(symbol, self._timeframe, self._lookback)
        return regime_from_candles(candles, self._cfg, self._sessions_cfg)


def regime_from_candles(candles: list[Candle], regime_cfg: dict, sessions_cfg: dict) -> MarketRegime:
    df = candles_to_df(candles)
    adx_df = compute_adx(df, period=regime_cfg["adx_period"])
    atr_series = compute_atr(df, period=regime_cfg["atr_period"])
    bb_df = compute_bollinger(df, period=regime_cfg["bollinger_period"], num_std=regime_cfg["bollinger_std"])

    last_adx = float(adx_df["adx"].iloc[-1])
    last_plus_di = float(adx_df["plus_di"].iloc[-1])
    last_minus_di = float(adx_df["minus_di"].iloc[-1])
    last_atr = float(atr_series.iloc[-1])
    last_bb_width = float(bb_df["width"].iloc[-1])
    last_time = df["time"].iloc[-1].to_pydatetime()

    tendencia = last_adx > regime_cfg["adx_trend_threshold"]
    direccion = None
    if tendencia:
        direccion = "alcista" if last_plus_di > last_minus_di else "bajista"

    volatilidad = classify_volatility(atr_series, last_atr, regime_cfg["volatility_lookback"])
    sesion = classify_session(last_time, sessions_cfg)

    return MarketRegime(
        tendencia=tendencia,
        direccion=direccion,
        adx=last_adx,
        atr=last_atr,
        volatilidad=volatilidad,
        bb_width=last_bb_width,
        sesion=sesion,
        timestamp=last_time,
    )
