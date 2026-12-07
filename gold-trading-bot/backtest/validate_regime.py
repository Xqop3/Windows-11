"""Corre la clasificación de régimen sobre una serie histórica completa y grafica
precio + ADX + volatilidad, para verificar visualmente que el régimen tiene sentido
contra el comportamiento real del mercado (paso 2 del plan: validación antes de
construir estrategias sobre la capa de régimen)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import datetime, timedelta, timezone

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from src.config import load_config
from src.data.mt5_feed import MT5DataFeed
from src.regime.classifier import classify_session
from src.regime.indicators import candles_to_df, compute_adx, compute_atr, compute_bollinger


def classify_volatility_series(atr: pd.Series, lookback: int) -> pd.Series:
    q_low = atr.rolling(lookback, min_periods=10).quantile(0.25)
    q_high = atr.rolling(lookback, min_periods=10).quantile(0.75)
    out = pd.Series("media", index=atr.index)
    out[atr >= q_high] = "alta"
    out[atr <= q_low] = "baja"
    return out


def main(symbol: str = "XAUUSD", timeframe: str = "H1", days: int = 90):
    cfg = load_config()
    regime_cfg = cfg["regime"]
    sessions_cfg = cfg["sessions"]

    feed = MT5DataFeed()
    date_to = datetime.now(tz=timezone.utc)
    date_from = date_to - timedelta(days=days)
    candles = feed.get_candles_range(symbol, timeframe, date_from, date_to)
    feed.shutdown()

    print(f"Velas obtenidas: {len(candles)} ({timeframe}, {days}d)")
    df = candles_to_df(candles)

    adx_df = compute_adx(df, period=regime_cfg["adx_period"])
    atr = compute_atr(df, period=regime_cfg["atr_period"])
    bb = compute_bollinger(df, period=regime_cfg["bollinger_period"], num_std=regime_cfg["bollinger_std"])
    vol = classify_volatility_series(atr, regime_cfg["volatility_lookback"])

    tendencia = adx_df["adx"] > regime_cfg["adx_trend_threshold"]
    rango = adx_df["adx"] < regime_cfg["adx_range_threshold"]
    alcista = tendencia & (adx_df["plus_di"] > adx_df["minus_di"])
    bajista = tendencia & (adx_df["plus_di"] <= adx_df["minus_di"])

    n_alcista, n_bajista, n_rango = alcista.sum(), bajista.sum(), rango.sum()
    n_transicion = len(df) - n_alcista - n_bajista - n_rango
    print(f"Tendencia alcista: {n_alcista} velas ({n_alcista/len(df):.1%})")
    print(f"Tendencia bajista: {n_bajista} velas ({n_bajista/len(df):.1%})")
    print(f"Rango claro:       {n_rango} velas ({n_rango/len(df):.1%})")
    print(f"Transición (20-25):{n_transicion} velas ({n_transicion/len(df):.1%})")
    print(f"Volatilidad -> alta: {(vol=='alta').sum()}, media: {(vol=='media').sum()}, baja: {(vol=='baja').sum()}")

    # gráfico: precio con shading por régimen + ADX debajo
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 9), sharex=True, gridspec_kw={"height_ratios": [3, 1]})

    ax1.plot(df["time"], df["close"], color="black", linewidth=0.8, label="close")
    for mask, color, label in [
        (alcista, "#2ca02c", "tendencia alcista"),
        (bajista, "#d62728", "tendencia bajista"),
        (rango, "#7f7f7f", "rango"),
    ]:
        ax1.fill_between(df["time"], df["close"].min(), df["close"].max(), where=mask, color=color, alpha=0.15, label=label)
    ax1.set_ylabel(f"{symbol} close")
    ax1.legend(loc="upper left", fontsize=8)
    ax1.set_title(f"Validación de régimen — {symbol} {timeframe}, últimos {days} días")

    ax2.plot(df["time"], adx_df["adx"], color="#1f77b4", linewidth=1, label="ADX(14)")
    ax2.axhline(regime_cfg["adx_trend_threshold"], color="green", linestyle="--", linewidth=0.8)
    ax2.axhline(regime_cfg["adx_range_threshold"], color="red", linestyle="--", linewidth=0.8)
    ax2.set_ylabel("ADX")
    ax2.legend(loc="upper left", fontsize=8)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))

    fig.tight_layout()
    out_path = Path(__file__).resolve().parent.parent / "reports" / "regime_validation.png"
    out_path.parent.mkdir(exist_ok=True)
    fig.savefig(out_path, dpi=130)
    print(f"Gráfico guardado en: {out_path}")


if __name__ == "__main__":
    main()
