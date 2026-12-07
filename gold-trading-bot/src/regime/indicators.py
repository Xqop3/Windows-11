"""Indicadores calculados a mano (sin caja negra): ADX de Wilder, ATR, Bollinger Bands."""

import numpy as np
import pandas as pd

from src.data.interfaces import Candle


def candles_to_df(candles: list[Candle]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": [c.time for c in candles],
            "open": [c.open for c in candles],
            "high": [c.high for c in candles],
            "low": [c.low for c in candles],
            "close": [c.close for c in candles],
            "volume": [c.volume for c in candles],
        }
    )


def _wilder_smooth(series: pd.Series, period: int) -> pd.Series:
    """Suavizado de Wilder: primer valor = SMA(period), luego prev - prev/period + actual.

    El loop corre sobre un array de numpy, no sobre la Serie de pandas: `Series.iloc[i]` de
    lectura/escritura escalar tiene un overhead enorme y esta función se llama ~5 veces por vela
    en el backtest (cientos de millones de accesos). Con numpy el resultado es idéntico y el
    backtest de 180 días pasa de decenas de minutos a un par."""
    values = series.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    if len(values) >= period:
        # nansum, no sum: el pandas .sum() original ignoraba NaN por default (skipna=True) —
        # importa para series como el gain/loss de RSI, cuyo primer valor es NaN (viene de
        # .diff()). Con ADX/ATR nunca se notó porque el primer valor de true_range no es NaN.
        out[period - 1] = np.nansum(values[:period])
        for i in range(period, len(values)):
            out[i] = out[i - 1] - (out[i - 1] / period) + values[i]
    return pd.Series(out, index=series.index)


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    tr = true_range(df)
    atr = _wilder_smooth(tr, period) / period
    return atr


def compute_adx(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Devuelve DataFrame con columnas plus_di, minus_di, adx (metodología Wilder original)."""
    up_move = df["high"].diff()
    down_move = -df["low"].diff()

    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    tr = true_range(df)

    tr_smooth = _wilder_smooth(tr, period)
    plus_dm_smooth = _wilder_smooth(pd.Series(plus_dm, index=df.index), period)
    minus_dm_smooth = _wilder_smooth(pd.Series(minus_dm, index=df.index), period)

    plus_di = 100 * (plus_dm_smooth / tr_smooth)
    minus_di = 100 * (minus_dm_smooth / tr_smooth)

    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di)
    adx = _wilder_smooth(dx.fillna(0), period) / period

    return pd.DataFrame({"plus_di": plus_di, "minus_di": minus_di, "adx": adx})


def compute_bollinger(df: pd.DataFrame, period: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    sma = df["close"].rolling(period).mean()
    std = df["close"].rolling(period).std()
    upper = sma + num_std * std
    lower = sma - num_std * std
    width = (upper - lower) / sma
    return pd.DataFrame({"sma": sma, "upper": upper, "lower": lower, "width": width})


def compute_rsi(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """RSI de Wilder (el mismo suavizado que ADX/ATR, no el promedio simple)."""
    delta = df["close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = _wilder_smooth(gain, period) / period
    avg_loss = _wilder_smooth(loss, period) / period
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    rsi = rsi.where(avg_loss != 0, 100.0)          # sin pérdidas en el período -> RSI=100
    rsi = rsi.where((avg_gain != 0) | (avg_loss != 0), 50.0)  # precio plano -> RSI=50 (0/0)
    return rsi


def _confirmed_pivot_indices(series: pd.Series, window: int, kind: str, start: int) -> list[int]:
    """Índices >= start donde `series` es el máximo/mínimo dentro de una ventana centrada de
    `window` velas a cada lado. Un pivote en la vela i solo queda "confirmado" (visible sin
    mirar al futuro) `window` velas después — por eso esto nunca repinta ni hace trampa en
    backtest: el pivote más reciente posible es siempre `len(series)-1-window`."""
    roll = series.rolling(window * 2 + 1, center=True)
    is_pivot = (series == (roll.max() if kind == "high" else roll.min())).fillna(False)
    return [i for i in range(start, len(series)) if is_pivot.iloc[i]]


def detect_rsi_divergence(df: pd.DataFrame, rsi: pd.Series, direction: str,
                           pivot_window: int = 3, lookback: int = 60) -> bool:
    """True si el pivote de precio que ACABA de confirmarse en esta vela forma una divergencia
    de RSI contraria a `direction` (la dirección de la posición que se quiere cerrar):

    - direction="long" -> busca divergencia BAJISTA: precio hace un máximo más alto que el
      pivote de máximo previo, pero el RSI hace un máximo más bajo (momentum agotándose en la
      subida).
    - direction="short" -> busca divergencia ALCISTA: simétrico con mínimos.

    Solo dispara en el instante exacto en que el pivote más reciente se confirma (no seguirá
    disparando velas después) — pensado para llamarse una vez por vela, igual que el resto del
    sistema."""
    n = len(df)
    confirm_idx = n - 1 - pivot_window
    if confirm_idx < pivot_window:
        return False
    kind = "high" if direction == "long" else "low"
    price_col = kind
    window_start = max(0, n - lookback)
    pivots = _confirmed_pivot_indices(df[price_col], pivot_window, kind, window_start)
    if not pivots or pivots[-1] != confirm_idx or len(pivots) < 2:
        return False  # el pivote recién confirmado tiene que ser el de esta vela, y necesita uno anterior para comparar
    i2, i1 = pivots[-1], pivots[-2]
    price2, price1 = df[price_col].iloc[i2], df[price_col].iloc[i1]
    rsi2, rsi1 = rsi.iloc[i2], rsi.iloc[i1]
    if pd.isna(rsi1) or pd.isna(rsi2):
        return False
    if direction == "long":
        return bool(price2 > price1 and rsi2 < rsi1)
    return bool(price2 < price1 and rsi2 > rsi1)
