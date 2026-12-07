import pandas as pd

from src.regime.indicators import (
    candles_to_df, compute_adx, compute_atr, compute_bollinger, compute_rsi, detect_rsi_divergence,
)
from tests.helpers import make_flat_candles, make_uptrend_candles


def test_atr_is_zero_on_flat_price():
    df = candles_to_df(make_flat_candles(40, price=100.0))
    atr = compute_atr(df, period=14)
    assert atr.iloc[-1] == 0.0


def test_bollinger_width_is_zero_on_flat_price():
    df = candles_to_df(make_flat_candles(40, price=100.0))
    bb = compute_bollinger(df, period=20, num_std=2.0)
    assert bb["width"].iloc[-1] == 0.0
    assert bb["sma"].iloc[-1] == 100.0


def test_adx_detects_strong_uptrend():
    df = candles_to_df(make_uptrend_candles(60, start_price=100.0, step=1.0))
    adx_df = compute_adx(df, period=14)
    last = adx_df.iloc[-1]
    assert last["adx"] > 25, f"esperaba ADX>25 en tendencia limpia, dio {last['adx']}"
    assert last["plus_di"] > last["minus_di"], "en un uptrend limpio +DI debe superar a -DI"


def test_adx_stays_low_on_flat_price():
    df = candles_to_df(make_flat_candles(60, price=100.0))
    adx_df = compute_adx(df, period=14)
    last_adx = adx_df["adx"].iloc[-1]
    assert last_adx == 0.0 or last_adx != last_adx  # 0 o NaN (0/0), nunca "tendencia" con precio plano


def test_rsi_is_100_on_pure_uptrend_without_losses():
    """Regresión: _wilder_smooth usaba np.sum() (propaga NaN) en vez de nansum — el primer
    valor de gain/loss viene de .diff() y es NaN, así que el RSI entero salía NaN."""
    df = candles_to_df(make_uptrend_candles(30, start_price=100.0, step=1.0))
    rsi = compute_rsi(df, period=14)
    assert not rsi.isna().all(), "RSI no debería ser todo NaN (bug del nansum)"
    assert rsi.iloc[-1] == 100.0  # sin ninguna vela roja, avg_loss=0 -> RSI=100


def test_rsi_is_50_on_flat_price():
    df = candles_to_df(make_flat_candles(30, price=100.0))
    rsi = compute_rsi(df, period=14)
    assert rsi.iloc[-1] == 50.0  # 0/0: sin ganancias ni pérdidas, RSI neutro por convención


def _pivot_df(values: list[float], is_high: bool) -> pd.DataFrame:
    col_main = "high" if is_high else "low"
    col_other = "low" if is_high else "high"
    offset = -1 if is_high else 1
    return pd.DataFrame({col_main: values, col_other: [v + offset for v in values]})


def test_detects_bearish_divergence_when_higher_high_has_lower_rsi():
    # dos picos de precio en los índices 10 y 20 (110 y 115 — el segundo es más alto), cada uno
    # confirmado por 3 velas más bajas a cada lado (pivot_window=3)
    highs = [100 + i for i in range(11)]                      # 0..10: sube hasta el pico de 110
    highs += [109, 108, 107, 106, 105, 104, 105, 107, 110, 115]  # 11..20: baja y vuelve a subir a 115
    highs += [114, 113, 112]                                   # 21..23: confirma el segundo pico
    df = _pivot_df(highs, is_high=True)
    rsi = pd.Series([60.0] * len(highs))
    rsi.iloc[10] = 75.0   # primer pico: RSI alto
    rsi.iloc[20] = 65.0   # segundo pico (precio más alto) pero RSI más bajo -> divergencia bajista

    for cut in range(21, len(df) + 1):  # antes de la confirmación (vela 23) no debe disparar
        fired = detect_rsi_divergence(df.iloc[:cut], rsi.iloc[:cut], direction="long", pivot_window=3)
        if cut - 1 == 23:
            assert fired, "debería disparar justo en la vela donde se confirma el segundo pivote"
        else:
            assert not fired, f"no debería disparar todavía en la vela {cut - 1}"


def test_no_divergence_when_higher_high_also_has_higher_rsi():
    highs = [100 + i for i in range(11)]
    highs += [109, 108, 107, 106, 105, 104, 105, 107, 110, 115]
    highs += [114, 113, 112]
    df = _pivot_df(highs, is_high=True)
    rsi = pd.Series([60.0] * len(highs))
    rsi.iloc[10] = 65.0
    rsi.iloc[20] = 75.0  # RSI también más alto en el segundo pico -> sin divergencia

    fired = detect_rsi_divergence(df, rsi, direction="long", pivot_window=3)
    assert not fired


def test_detects_bullish_divergence_when_lower_low_has_higher_rsi():
    lows = [100 - i for i in range(11)]                       # baja hasta un mínimo de 90
    lows += [91, 92, 93, 94, 95, 96, 95, 93, 90, 85]           # sube y vuelve a bajar a 85 (más bajo)
    lows += [86, 87, 88]                                       # confirma el segundo mínimo
    df = _pivot_df(lows, is_high=False)
    rsi = pd.Series([40.0] * len(lows))
    rsi.iloc[10] = 25.0   # primer mínimo: RSI bajo
    rsi.iloc[20] = 35.0   # segundo mínimo (precio más bajo) pero RSI más alto -> divergencia alcista

    fired = detect_rsi_divergence(df, rsi, direction="short", pivot_window=3)
    assert fired
