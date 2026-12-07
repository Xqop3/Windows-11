from datetime import datetime, timedelta, timezone

import pytest

from src.regime.interfaces import MarketRegime
from src.strategies.generic import BollingerSqueezeStrategy, DonchianBreakoutStrategy, RSIPullbackStrategy
from tests.helpers import FakeFeed, make_candle

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

CONFIG = {
    "regime": {"atr_period": 14},
    "strategies": {
        "donchian_breakout": {"channel_period": 20, "trend_ema": 50, "stop_atr_mult": 2.0, "reward_risk_ratio": 2.0},
        "rsi_pullback": {"rsi_period": 5, "oversold": 25, "overbought": 75, "trend_ema": 50,
                         "stop_atr_mult": 1.5, "reward_risk_ratio": 1.0},
        "bb_squeeze_breakout": {"bb_period": 20, "bb_std": 2.0, "squeeze_lookback": 60, "squeeze_percentile": 30,
                                "squeeze_recent_bars": 6, "stop_atr_mult": 1.5, "reward_risk_ratio": 2.0},
    },
}


def regime():
    return MarketRegime(tendencia=False, direccion=None, adx=15.0, atr=1.0, volatilidad="media",
                        bb_width=0.01, sesion="ny", timestamp=T0)


def candle(i, o, h, l, c):
    return make_candle(T0 + timedelta(minutes=5 * i), o, h, l, c)


def rising(n, start=100.0, step=0.1):
    out, p = [], start
    for i in range(n):
        out.append(candle(i, p, p + step * 1.1, p - step * 0.1, p + step))
        p += step
    return out


def chop(n, first_index, level, half=0.3):
    """Tramo lateral: oscila dentro de [level-half, level+half]."""
    return [candle(first_index + k, level, level + half, level - half, level + (0.2 if k % 2 else -0.2))
            for k in range(n)]


def test_donchian_fires_on_breakout_candle_only():
    base = rising(40, step=0.2)                      # sube hasta ~108
    top = base[-1].close
    base += chop(50, 40, top)                        # lateral: la EMA larga se acerca por debajo
    p = top
    breakout = candle(90, p, p + 2.2, p - 0.1, p + 2.0)          # cierra por encima del canal
    forming = candle(91, p + 2.0, p + 2.1, p + 1.9, p + 2.0)      # vela en curso (se ignora)
    strat = DonchianBreakoutStrategy(CONFIG, "X", "M5")
    sig = strat.generate_signal(FakeFeed(candles=base + [breakout, forming]), regime())
    assert sig is not None and sig.direction == "long"
    assert sig.entry_price == forming.open
    assert sig.stop_loss < sig.entry_price < sig.take_profit
    assert (sig.take_profit - sig.entry_price) == pytest.approx(2.0 * (sig.entry_price - sig.stop_loss))

    # mientras el precio SIGUE fuera del canal, no vuelve a disparar
    second = candle(91, p + 2.0, p + 2.6, p + 1.9, p + 2.5)
    forming2 = candle(92, p + 2.5, p + 2.6, p + 2.4, p + 2.5)
    assert strat.generate_signal(FakeFeed(candles=base + [breakout, second, forming2]), regime()) is None


def test_donchian_ignores_breakout_against_trend():
    base = rising(80, step=0.5)                      # sube fuerte: la EMA queda muy por debajo
    top = base[-1].close
    base += chop(30, 80, top)
    drop = candle(110, top, top + 0.05, top - 1.8, top - 1.6)    # rompe el mínimo del canal...
    forming = candle(111, top - 1.6, top - 1.5, top - 1.7, top - 1.6)
    strat = DonchianBreakoutStrategy(CONFIG, "X", "M5")
    # ...pero el precio sigue por encima de la EMA larga: no se opera short contra la tendencia
    assert strat.generate_signal(FakeFeed(candles=base + [drop, forming]), regime()) is None


def test_rsi_pullback_buys_dip_in_uptrend():
    base = rising(100, step=0.5)
    p = base[-1].close
    dips = []
    for k in range(4):
        dips.append(candle(100 + k, p, p + 0.02, p - 1.5, p - 1.4))
        p -= 1.4
    forming = candle(104, p, p + 0.1, p - 0.1, p)
    strat = RSIPullbackStrategy(CONFIG, "X", "M5")
    fired = []
    for cut in range(1, 5):
        feed = FakeFeed(candles=base + dips[:cut] + [candle(100 + cut, dips[cut - 1].close, dips[cut - 1].close + 0.1,
                                                          dips[cut - 1].close - 0.1, dips[cut - 1].close)])
        s = strat.generate_signal(feed, regime())
        if s:
            fired.append(s)
    assert len(fired) == 1 and fired[0].direction == "long"   # dispara una vez, al entrar en sobreventa


def test_bb_squeeze_requires_prior_compression():
    # ruido amplio y luego compresión extrema, luego ruptura
    candles = []
    for i in range(80):
        a = 2.0 if i % 2 else -2.0
        candles.append(candle(i, 100, 100 + abs(a) + 0.5, 100 - abs(a) - 0.5, 100 + a * 0.5))
    for i in range(80, 110):
        candles.append(candle(i, 100, 100.05, 99.95, 100.0))
    candles.append(candle(110, 100.0, 101.5, 99.98, 101.4))      # ruptura alcista tras compresión
    candles.append(candle(111, 101.4, 101.5, 101.3, 101.4))      # vela en curso
    strat = BollingerSqueezeStrategy(CONFIG, "X", "M5")
    sig = strat.generate_signal(FakeFeed(candles=candles), regime())
    assert sig is not None and sig.direction == "long"

    # la compresión terminó hace más de `squeeze_recent_bars` velas (volatilidad ya expandida): no dispara
    stale = candles[:110]
    for i in range(110, 122):
        a = 2.0 if i % 2 else -2.0
        stale.append(candle(i, 100, 100 + abs(a) + 0.5, 100 - abs(a) - 0.5, 100 + a * 0.5))
    stale.append(candle(122, 100.0, 108, 99, 107.5))
    stale.append(candle(123, 107.5, 107.6, 107.4, 107.5))
    assert strat.generate_signal(FakeFeed(candles=stale), regime()) is None


def test_not_enough_candles_returns_none():
    for cls in (DonchianBreakoutStrategy, RSIPullbackStrategy, BollingerSqueezeStrategy):
        assert cls(CONFIG, "X", "M5").generate_signal(FakeFeed(candles=rising(10)), regime()) is None
