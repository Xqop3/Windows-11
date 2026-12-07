from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.data.interfaces import Tick
from src.regime.interfaces import MarketRegime
from src.strategies.ny_range_breakout import NYRangeBreakoutStrategy
from tests.helpers import FakeFeed, make_candle

CONFIG = {
    "strategies": {"ny_range_breakout": {
        "session_open": "10:00", "minutes_before_open": 5, "minutes_after_open": 5,
        "max_lookforward_hours": 1, "reward_risk_ratio": 1.0, "risk_pct": 0.5, "max_runners": 5,
        "align_backtest_to_real_open": False,
    }},
}


def make_regime(adx: float = 15.0) -> MarketRegime:
    return MarketRegime(
        tendencia=False, direccion=None, adx=adx, atr=1.0, volatilidad="media",
        bb_width=0.01, sesion="ny", timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def _base_day_candles(day: datetime, extra: list):
    """Rango [09:55,10:05) con high=100.2/low=99.8, más filler antes y lo que se pase en extra."""
    candles = []
    t = day.replace(hour=7, minute=25)
    while t < day.replace(hour=9, minute=55):
        candles.append(make_candle(t, 100.0, 100.1, 99.9, 100.0))
        t += timedelta(minutes=5)
    candles.append(make_candle(day.replace(hour=9, minute=55), 100.0, 100.2, 99.8, 100.0))
    candles.append(make_candle(day.replace(hour=10, minute=0), 100.0, 100.2, 99.8, 100.0))
    candles.extend(extra)
    return candles


def test_is_active_always_true():
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    assert strat.is_active(make_regime())


def test_no_signal_before_range_closes():
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    candles = _base_day_candles(day, [])  # última vela es 10:00, el rango cierra a las 10:05
    feed = FakeFeed(candles=candles)
    assert strat.generate_signal(feed, make_regime()) is None


def test_no_signal_without_breakout():
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    extra = [make_candle(day.replace(hour=10, minute=5), 100.0, 100.1, 99.9, 100.0)]  # dentro del rango, no rompe
    feed = FakeFeed(candles=_base_day_candles(day, extra))
    assert strat.generate_signal(feed, make_regime()) is None


def test_generates_two_signals_on_downside_breakout_and_retest():
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    extra = [
        make_candle(day.replace(hour=10, minute=5), 100.0, 100.1, 99.5, 99.6),   # ruptura con cuerpo (close<99.8)
        make_candle(day.replace(hour=10, minute=10), 99.6, 99.85, 99.5, 99.7),   # retest: high=99.85 >= 99.8
    ]
    feed = FakeFeed(candles=_base_day_candles(day, extra))
    result = strat.generate_signal(feed, make_regime())

    assert isinstance(result, list) and len(result) == 2
    tp1, runner = result
    assert tp1.direction == runner.direction == "short"
    assert tp1.entry_price == runner.entry_price == 99.8   # el nivel de retest (range_low)
    assert tp1.stop_loss == runner.stop_loss == 100.2       # range_high
    assert tp1.take_profit is not None and tp1.take_profit < tp1.entry_price  # 1:1 a favor del short
    assert runner.take_profit is None


def test_does_not_refire_after_the_retest_candle_has_passed():
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    extra = [
        make_candle(day.replace(hour=10, minute=5), 100.0, 100.1, 99.5, 99.6),
        make_candle(day.replace(hour=10, minute=10), 99.6, 99.85, 99.5, 99.7),   # retest -> ya disparó acá
        make_candle(day.replace(hour=10, minute=15), 99.7, 99.9, 99.6, 99.8),    # una vela más, ya pasó el retest
    ]
    feed = FakeFeed(candles=_base_day_candles(day, extra))
    assert strat.generate_signal(feed, make_regime()) is None


def test_no_signal_when_breakout_never_retests():
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    extra = [
        make_candle(day.replace(hour=10, minute=5), 100.0, 100.1, 99.5, 99.6),   # ruptura
        make_candle(day.replace(hour=10, minute=10), 99.6, 99.7, 99.3, 99.4),    # sigue cayendo, nunca retesta
    ]
    feed = FakeFeed(candles=_base_day_candles(day, extra))
    assert strat.generate_signal(feed, make_regime()) is None


def test_generates_long_signals_on_upside_breakout_and_retest():
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    extra = [
        make_candle(day.replace(hour=10, minute=5), 100.0, 100.5, 99.9, 100.4),  # ruptura arriba (close>100.2)
        make_candle(day.replace(hour=10, minute=10), 100.4, 100.5, 100.15, 100.3),  # retest: low=100.15<=100.2
    ]
    feed = FakeFeed(candles=_base_day_candles(day, extra))
    result = strat.generate_signal(feed, make_regime())

    assert isinstance(result, list) and len(result) == 2
    tp1, runner = result
    assert tp1.direction == runner.direction == "long"
    assert tp1.entry_price == 100.2   # range_high
    assert tp1.stop_loss == 99.8      # range_low
    assert tp1.take_profit > tp1.entry_price
    assert runner.take_profit is None


def test_no_signal_when_retest_arrives_after_the_retest_window():
    """El retest tiene que llegar dentro de retest_window_minutes (30 en la config real) desde
    la ruptura — pasada esa ventana, se descarta el setup en vez de esperar hasta las 24h de
    max_lookforward_hours."""
    config = {"strategies": {"ny_range_breakout": {**CONFIG["strategies"]["ny_range_breakout"],
                                                    "retest_window_minutes": 5}}}
    strat = NYRangeBreakoutStrategy(config, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    extra = [
        make_candle(day.replace(hour=10, minute=5), 100.0, 100.1, 99.5, 99.6),   # ruptura
        make_candle(day.replace(hour=10, minute=10), 99.6, 99.7, 99.6, 99.65),   # dentro de la ventana, no retesta
        make_candle(day.replace(hour=10, minute=15), 99.65, 99.85, 99.6, 99.7),  # retest, pero ya pasaron 10min (>5)
    ]
    feed = FakeFeed(candles=_base_day_candles(day, extra))
    assert strat.generate_signal(feed, make_regime()) is None


def test_generates_signal_when_retest_arrives_within_the_retest_window():
    config = {"strategies": {"ny_range_breakout": {**CONFIG["strategies"]["ny_range_breakout"],
                                                    "retest_window_minutes": 15}}}
    strat = NYRangeBreakoutStrategy(config, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    extra = [
        make_candle(day.replace(hour=10, minute=5), 100.0, 100.1, 99.5, 99.6),
        make_candle(day.replace(hour=10, minute=10), 99.6, 99.7, 99.6, 99.65),
        make_candle(day.replace(hour=10, minute=15), 99.65, 99.85, 99.6, 99.7),  # retest a los 10min (<15)
    ]
    feed = FakeFeed(candles=_base_day_candles(day, extra))
    result = strat.generate_signal(feed, make_regime())
    assert isinstance(result, list) and len(result) == 2


def test_range_window_falls_back_to_config_session_open_in_backtest():
    """Sin un tick 'reciente' de verdad (como en backtest, con velas históricas), el offset
    contra el reloj real de la máquina sale enorme y se usa el session_open fijo de la config."""
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    # fecha bien alejada de "hoy" a propósito, para garantizar un offset gigante sin importar
    # cuándo se corran los tests (como pasaría comparando velas históricas contra el reloj real)
    feed = FakeFeed(candles=[], tick_time=datetime(2000, 3, 2, tzinfo=timezone.utc))
    day = datetime(2026, 3, 2).date()
    start, end = strat._range_window(day, feed)
    assert start == datetime(2026, 3, 2, 9, 55, tzinfo=timezone.utc)   # 10:00 - 5min
    assert end == datetime(2026, 3, 2, 10, 5, tzinfo=timezone.utc)     # 10:00 + 5min


def test_range_window_aligns_to_real_wall_street_open_when_feed_is_live():
    """Con un tick 'reciente' de verdad (como en vivo), la ventana se calcula contra la apertura
    real de Wall Street (9:30am NY con su propio horario de verano) en vez del session_open fijo
    de la config, desplazada por el offset del bróker medido contra el reloj real."""
    strat = NYRangeBreakoutStrategy(CONFIG, "XAUUSD", "M5")
    real_now = datetime.now(timezone.utc)
    broker_offset = timedelta(hours=2)  # simula un bróker 2h adelantado al UTC real
    feed = FakeFeed(candles=[], tick_time=real_now + broker_offset)
    day = real_now.date()

    start, end = strat._range_window(day, feed)

    ny_open = datetime.combine(day, dtime(9, 30), tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
    expected_open = ny_open + broker_offset
    # tolerancia de milisegundos: el offset real se mide contra datetime.now() en dos instantes
    # ligeramente distintos (acá y dentro del código), no contra el mismo reloj congelado
    tolerance = timedelta(milliseconds=50)
    assert abs(start - (expected_open - timedelta(minutes=5))) < tolerance
    assert abs(end - (expected_open + timedelta(minutes=5))) < tolerance


def test_divergence_3way_mode_generates_three_tagged_signals():
    """exit_mode='divergence_3way': TP1 a 1:1 (50% default) + dos tramos sin TP marcados con
    divergence_timeframe (M5 y H1, 25% cada uno por default) en vez de una sola corredora."""
    config = {"strategies": {"ny_range_breakout": {
        **CONFIG["strategies"]["ny_range_breakout"], "exit_mode": "divergence_3way",
    }}}
    strat = NYRangeBreakoutStrategy(config, "XAUUSD", "M5")
    day = datetime(2026, 3, 2, tzinfo=timezone.utc)
    extra = [
        make_candle(day.replace(hour=10, minute=5), 100.0, 100.1, 99.5, 99.6),
        make_candle(day.replace(hour=10, minute=10), 99.6, 99.85, 99.5, 99.7),
    ]
    feed = FakeFeed(candles=_base_day_candles(day, extra))
    result = strat.generate_signal(feed, make_regime())

    assert isinstance(result, list) and len(result) == 3
    tp1, tramo2, tramo3 = result
    assert tp1.take_profit is not None and tp1.divergence_timeframe is None
    assert tp1.risk_pct_override == 0.5
    assert tramo2.take_profit is None and tramo2.divergence_timeframe == "M5"
    assert tramo2.risk_pct_override == 0.25
    assert tramo3.take_profit is None and tramo3.divergence_timeframe == "H1"
    assert tramo3.risk_pct_override == 0.25
    # los tres comparten group_id y el mismo entry/stop del evento
    assert tp1.group_id == tramo2.group_id == tramo3.group_id
    assert tp1.entry_price == tramo2.entry_price == tramo3.entry_price == 99.8
    assert tp1.stop_loss == tramo2.stop_loss == tramo3.stop_loss == 100.2


def test_range_window_backtest_aligns_to_real_open_in_summer_and_winter():
    """El bróker va siempre NY+7h: la apertura 9:30 NY cae a las 16:30 de vela en verano (EDT)
    y también en invierno (EST), aunque en UTC real cambie de 13:30 a 14:30."""
    cfg = {"strategies": {"ny_range_breakout": {**CONFIG["strategies"]["ny_range_breakout"],
                                                 "align_backtest_to_real_open": True}}}
    strat = NYRangeBreakoutStrategy(cfg, "SP500", "M5")
    feed = FakeFeed(candles=[], tick_time=datetime(2000, 3, 2, tzinfo=timezone.utc))
    for day in (datetime(2026, 7, 15).date(), datetime(2026, 1, 15).date()):
        start, end = strat._range_window(day, feed)
        assert end - timedelta(minutes=5) == datetime(day.year, day.month, day.day, 16, 30, tzinfo=timezone.utc)


def test_range_window_uses_configured_session_timezone_for_other_markets():
    cfg = {"strategies": {"ny_range_breakout": {**CONFIG["strategies"]["ny_range_breakout"],
                                                 "align_backtest_to_real_open": True,
                                                 "session_tz": "Europe/Berlin", "session_open_local": "09:00"}}}
    strat = NYRangeBreakoutStrategy(cfg, "GER40", "M5")
    feed = FakeFeed(candles=[], tick_time=datetime(2000, 3, 2, tzinfo=timezone.utc))
    start, end = strat._range_window(datetime(2026, 7, 15).date(), feed)
    # 9:00 CEST = 07:00 UTC = 10:00 hora de vela (UTC+3 en verano)
    assert end - timedelta(minutes=5) == datetime(2026, 7, 15, 10, 0, tzinfo=timezone.utc)
