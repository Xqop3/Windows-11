from datetime import datetime, timedelta, timezone

import pytest

from src.execution.paper_executor import PaperExecutor
from src.journal.journal import SQLiteJournal
from src.regime.interfaces import MarketRegime
from src.risk.interfaces import RiskDecision
from src.strategies.base import Signal
from tests.helpers import FakeFeed, make_candle

CONFIG = {
    "execution": {"contract_size": 100, "max_spread_points": 350, "point_size": 0.01, "leverage": 500},
    "paper": {"starting_balance": 250.0},
    "symbols": {"primary": "XAUUSD"},
}


def make_signal(direction="long", entry=100.0, stop=95.0, tp=110.0, group_id=None,
                 strategy_id="trend_ema_adx", divergence_timeframe=None) -> Signal:
    regime = MarketRegime(True, "alcista", 27.0, 5.0, "media", 0.01, "londres",
                           datetime(2026, 1, 1, tzinfo=timezone.utc))
    return Signal(strategy_id, "XAUUSD", direction, entry, stop, tp, "test", regime,
                  datetime(2026, 1, 1, tzinfo=timezone.utc), group_id=group_id,
                  divergence_timeframe=divergence_timeframe)


def make_journal(tmp_path) -> SQLiteJournal:
    return SQLiteJournal(str(tmp_path / "journal.sqlite"))


def test_execute_opens_position_and_fills_at_ask_for_long(tmp_path):
    feed = FakeFeed(bid=99.9, ask=100.1)
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    result = executor.execute(make_signal(direction="long"), RiskDecision(True, 0.10, "ok"))
    assert result.success
    assert result.filled_price == 100.1  # long entra al ask
    assert len(executor.open_order_ids()) == 1


def test_execute_rejects_when_spread_too_wide(tmp_path):
    feed = FakeFeed(spread_points=1000.0)
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    result = executor.execute(make_signal(), RiskDecision(True, 0.10, "ok"))
    assert not result.success
    assert "spread" in result.error


def test_execute_rejects_when_decision_not_approved(tmp_path):
    feed = FakeFeed()
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    result = executor.execute(make_signal(), RiskDecision(False, 0.0, "riesgo rechazó"))
    assert not result.success
    assert result.error == "riesgo rechazó"


def test_stop_loss_closes_long_and_updates_balance(tmp_path):
    feed = FakeFeed(bid=100.0, ask=100.2)
    journal = make_journal(tmp_path)
    executor = PaperExecutor(feed, CONFIG, journal)
    executor.execute(make_signal(direction="long", entry=100.0, stop=95.0, tp=110.0),
                      RiskDecision(True, 1.0, "ok"))

    feed.set_tick(bid=94.0, ask=94.2, time=datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()

    assert executor.open_order_ids() == []
    # entró a 100.2 (ask); el precio saltó a 94, más allá del stop 95: un stop se ejecuta a
    # mercado, así que sale a 94 y no a 95 -> pérdida = (94-100.2)*1 lote*100 = -620
    account = executor.get_account_state()
    assert account.balance == pytest.approx(250.0 - 620.0)


def test_take_profit_closes_short_and_updates_balance(tmp_path):
    feed = FakeFeed(bid=99.8, ask=100.0)
    journal = make_journal(tmp_path)
    executor = PaperExecutor(feed, CONFIG, journal)
    executor.execute(make_signal(direction="short", entry=100.0, stop=105.0, tp=90.0),
                      RiskDecision(True, 1.0, "ok"))

    feed.set_tick(bid=89.8, ask=90.0, time=datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()

    assert executor.open_order_ids() == []
    account = executor.get_account_state()
    assert account.balance > 250.0  # short ganador


def test_account_state_marks_open_position_to_market():
    feed = FakeFeed(bid=100.0, ask=100.2)
    executor = PaperExecutor(feed, CONFIG, None)  # journal no se usa antes de cerrar
    executor.execute(make_signal(direction="long", entry=100.0, stop=95.0, tp=110.0),
                      RiskDecision(True, 1.0, "ok"))
    account = executor.get_account_state()
    # entró a 100.2 (ask), precio actual bid=100.0 -> pérdida flotante de -0.2*100 = -20
    assert account.equity == pytest.approx(250.0 - 20.0)
    assert account.balance == 250.0  # no realizado, balance no cambia hasta cerrar


def test_daily_loss_pct_resets_on_new_day_even_without_open_positions(tmp_path):
    """Regresión: antes de este fix, si no había posiciones abiertas (por ejemplo porque el
    circuit breaker ya bloqueó todos los trades del día), el día de referencia nunca avanzaba
    y el % de pérdida diaria quedaba congelado para siempre, bloqueando el bot indefinidamente."""
    feed = FakeFeed(bid=100.0, ask=100.2, tick_time=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc))
    journal = make_journal(tmp_path)
    executor = PaperExecutor(feed, CONFIG, journal)

    executor.execute(make_signal(direction="long", entry=100.0, stop=95.0, tp=110.0),
                      RiskDecision(True, 1.0, "ok"))
    feed.set_tick(bid=94.0, ask=94.2, time=datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()  # cierra por stop, pérdida grande el mismo día

    account_same_day = executor.get_account_state()
    assert account_same_day.daily_pnl_pct < 0

    # al día siguiente, sin posiciones abiertas, el ciclo normal (check_and_close_positions
    # en cada iteración) debe hacer avanzar el día igual
    feed.set_tick(bid=100.0, ask=100.2, time=datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()

    account_next_day = executor.get_account_state()
    assert account_next_day.daily_pnl_pct == pytest.approx(0.0)


def test_tp_hit_moves_sibling_runner_to_breakeven(tmp_path):
    feed = FakeFeed(bid=99.9, ask=100.1)
    journal = make_journal(tmp_path)
    executor = PaperExecutor(feed, CONFIG, journal)

    # mismo grupo: mitad con TP fijo + corredora sin TP, mismo entry/stop. record_open() se
    # llama a mano acá porque normalmente lo hace el Orchestrator, no el executor.
    sig_tp1 = make_signal(direction="long", entry=100.0, stop=95.0, tp=105.0,
                           group_id="evt1", strategy_id="ny_range_breakout")
    result_tp1 = executor.execute(sig_tp1, RiskDecision(True, 0.5, "ok"))
    journal.record_open(sig_tp1, RiskDecision(True, 0.5, "ok"), result_tp1)

    sig_runner = make_signal(direction="long", entry=100.0, stop=95.0, tp=None,
                              group_id="evt1", strategy_id="ny_range_breakout")
    result_runner = executor.execute(sig_runner, RiskDecision(True, 0.5, "ok"))
    journal.record_open(sig_runner, RiskDecision(True, 0.5, "ok"), result_runner)
    assert len(executor.open_order_ids()) == 2

    # el precio sube y toca el TP de la mitad fija
    feed.set_tick(bid=105.0, ask=105.2, time=datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()

    remaining = executor.open_order_ids()
    assert len(remaining) == 1  # la mitad TP se cerró, queda la corredora
    account = executor.get_account_state()
    runner = account.open_positions[0]
    assert runner.take_profit is None

    # la corredora ahora debería tener el stop en 100.1 (su propia entrada al ask), no en 95.0
    feed.set_tick(bid=100.1, ask=100.3, time=datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()
    assert executor.open_order_ids() == [], "debería haberse cerrado en break-even, no seguir corriendo hasta 95"

    report = journal.report(strategy_id="ny_range_breakout")
    assert report["n_trades"] == 2
    # la corredora cerró en 100.0 (break-even) = pnl ~0, no la pérdida grande que hubiera dado el stop original
    trades = journal.list_recent(limit=2)
    runner_trade = next(t for t in trades if t["exit_price"] is not None and t["exit_price"] != 105.0)
    assert runner_trade["pnl_usd"] == pytest.approx(0.0, abs=0.5)


def test_tp_hit_moves_both_sibling_runners_to_breakeven_in_3way_mode(tmp_path):
    """Regresión: con exit_mode='divergence_3way' hay DOS corredoras sin TP en el mismo grupo
    (tramo M5 y tramo H1) — antes de este fix solo se movía la primera que encontraba `next()`,
    dejando la otra con el stop original sin que nadie se diera cuenta."""
    feed = FakeFeed(bid=99.9, ask=100.1)
    journal = make_journal(tmp_path)
    executor = PaperExecutor(feed, CONFIG, journal)

    sig_tp1 = make_signal(direction="long", entry=100.0, stop=95.0, tp=105.0,
                           group_id="evt1", strategy_id="ny_range_breakout")
    r1 = executor.execute(sig_tp1, RiskDecision(True, 0.5, "ok"))
    journal.record_open(sig_tp1, RiskDecision(True, 0.5, "ok"), r1)

    sig_m5 = make_signal(direction="long", entry=100.0, stop=95.0, tp=None,
                          group_id="evt1", strategy_id="ny_range_breakout", divergence_timeframe="M5")
    r2 = executor.execute(sig_m5, RiskDecision(True, 0.25, "ok"))
    journal.record_open(sig_m5, RiskDecision(True, 0.25, "ok"), r2)

    sig_h1 = make_signal(direction="long", entry=100.0, stop=95.0, tp=None,
                          group_id="evt1", strategy_id="ny_range_breakout", divergence_timeframe="H1")
    r3 = executor.execute(sig_h1, RiskDecision(True, 0.25, "ok"))
    journal.record_open(sig_h1, RiskDecision(True, 0.25, "ok"), r3)
    assert len(executor.open_order_ids()) == 3

    feed.set_tick(bid=105.0, ask=105.2, time=datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()
    remaining = {p.order_id for p in executor.get_account_state().open_positions}
    assert remaining == {r2.order_id, r3.order_id}

    # las DOS corredoras deben haber quedado con stop en 100.0 (entrada) — si el precio cae por
    # debajo de 100 ambas se cierran en break-even, ninguna sigue corriendo hasta 95
    feed.set_tick(bid=99.5, ask=99.7, time=datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()
    assert executor.open_order_ids() == [], "las dos corredoras deberían haber cerrado en break-even"


def test_sl_hit_does_not_move_sibling_runner(tmp_path):
    """Si la mitad TP se cierra por SU PROPIO stop (no por TP), la corredora no se toca."""
    feed = FakeFeed(bid=99.9, ask=100.1)
    journal = make_journal(tmp_path)
    executor = PaperExecutor(feed, CONFIG, journal)

    # stops distintos a propósito: en la estrategia real ambas mitades comparten el mismo SL
    # (así que en la práctica caerían juntas), pero para aislar el mecanismo acá se necesita
    # que solo la mitad TP toque SU stop mientras la corredora queda con el suyo intacto
    sig_tp1 = make_signal(direction="long", entry=100.0, stop=95.0, tp=105.0,
                           group_id="evt2", strategy_id="ny_range_breakout")
    result_tp1 = executor.execute(sig_tp1, RiskDecision(True, 0.5, "ok"))
    journal.record_open(sig_tp1, RiskDecision(True, 0.5, "ok"), result_tp1)

    sig_runner = make_signal(direction="long", entry=100.0, stop=90.0, tp=None,
                              group_id="evt2", strategy_id="ny_range_breakout")
    result_runner = executor.execute(sig_runner, RiskDecision(True, 0.5, "ok"))
    journal.record_open(sig_runner, RiskDecision(True, 0.5, "ok"), result_runner)

    feed.set_tick(bid=95.0, ask=95.2, time=datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()

    account = executor.get_account_state()
    assert len(account.open_positions) == 1  # la mitad TP tocó su SL (95) y se cerró; la corredora sigue
    runner = account.open_positions[0]
    # el stop de la corredora sigue siendo el original (90.0), no se movió a break-even (100.0)
    feed.set_tick(bid=91.0, ask=91.2, time=datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc))
    executor.check_and_close_positions()
    assert len(executor.get_account_state().open_positions) == 1, \
        "la corredora no debería haberse cerrado todavía (su stop sigue en 90, no se movió a 100)"


def test_margin_free_reflects_open_positions(tmp_path):
    feed = FakeFeed(bid=100.0, ask=100.0)  # sin spread, para que entry == tick y el cálculo sea exacto
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    executor.execute(make_signal(direction="long", entry=100.0, stop=95.0, tp=110.0),
                      RiskDecision(True, 1.0, "ok"))
    # margen = precio_entrada * lotes * contrato / apalancamiento = 100 * 1.0 * 100 / 500 = 20
    account = executor.get_account_state()
    assert account.margin_free == pytest.approx(account.equity - 20.0)


def _divergence_candles():
    """52 velas: 20 planas (warmup del RSI) + impulso alcista fuerte + retroceso + segundo
    impulso alcista MÁS ALTO en precio pero más débil (RSI más bajo) -> divergencia bajista
    confirmada exactamente en la vela 49 (mismo patrón validado en test_indicators.py)."""
    close = [100.0] * 20
    price = 100.0
    for _ in range(10):
        price += 1.0
        close.append(price)
    for _ in range(5):
        price -= 0.6
        close.append(price)
    for _ in range(12):
        price += 0.3
        close.append(price)
    for _ in range(5):
        price -= 0.1
        close.append(price)
    close = close[:50]  # corta justo en la vela de confirmación (índice 49)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [make_candle(t0 + timedelta(minutes=5 * i), c, c + 0.05, c - 0.05, c) for i, c in enumerate(close)]


def test_divergence_exit_closes_long_position_without_fixed_tp(tmp_path):
    candles = _divergence_candles()
    feed = FakeFeed(candles=candles, bid=candles[-1].close - 0.02, ask=candles[-1].close + 0.02)
    journal = make_journal(tmp_path)
    executor = PaperExecutor(feed, CONFIG, journal)
    result = executor.execute(
        make_signal(direction="long", entry=candles[-1].close, stop=1.0, tp=None,
                    divergence_timeframe="M5"),
        RiskDecision(True, 0.1, "ok"),
    )
    journal.record_open(make_signal(direction="long", entry=candles[-1].close, stop=1.0, tp=None,
                                     divergence_timeframe="M5"), RiskDecision(True, 0.1, "ok"), result)
    assert executor.open_order_ids() == [result.order_id]

    executor.check_and_close_positions()

    assert executor.open_order_ids() == [], "debería cerrarse por divergencia de RSI, no seguir abierta"


def test_no_divergence_timeframe_never_closes_via_divergence_check(tmp_path):
    """Sanity: una posición sin divergence_timeframe (modo 'runner' normal) no debe verse
    afectada por este chequeo nuevo aunque el precio dibuje el mismo patrón de divergencia."""
    candles = _divergence_candles()
    feed = FakeFeed(candles=candles, bid=candles[-1].close - 0.02, ask=candles[-1].close + 0.02)
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    executor.execute(make_signal(direction="long", entry=candles[-1].close, stop=1.0, tp=None),
                      RiskDecision(True, 0.1, "ok"))

    executor.check_and_close_positions()

    assert len(executor.open_order_ids()) == 1


class _BarFeed(FakeFeed):
    """Feed de backtest: además del tick (cierre) expone la vela completa vía get_bar."""

    def __init__(self, bar, half=0.0):
        super().__init__(bid=bar.close - half, ask=bar.close + half, tick_time=bar.time)
        self.bar, self.half = bar, half

    def get_bar(self, symbol):
        return self.bar, self.half


def _open_long(executor, feed, stop=95.0, tp=110.0):
    feed.set_tick(100.0, 100.0)
    executor.execute(make_signal(direction="long", stop=stop, tp=tp), RiskDecision(True, 0.10, "ok"))


def test_backtest_gap_through_stop_fills_at_open_not_at_stop(tmp_path):
    t = datetime(2026, 1, 5, tzinfo=timezone.utc)
    feed = _BarFeed(make_candle(t, 100, 100, 100, 100))
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    _open_long(executor, feed)
    # el lunes abre en 90, muy por debajo del stop 95, y cierra en 92
    feed.bar = make_candle(t + timedelta(days=1), 90, 93, 89, 92)
    feed.set_tick(92, 92)
    executor.check_and_close_positions()
    assert executor.open_order_ids() == []
    assert executor.get_account_state().balance == pytest.approx(250 + (90 - 100) * 0.10 * 100)


def test_backtest_wick_touching_stop_closes_even_if_bar_closes_above(tmp_path):
    t = datetime(2026, 1, 5, tzinfo=timezone.utc)
    feed = _BarFeed(make_candle(t, 100, 100, 100, 100))
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    _open_long(executor, feed)
    feed.bar = make_candle(t + timedelta(minutes=5), 99, 101, 94, 100)   # mecha hasta 94, cierra en 100
    feed.set_tick(100, 100)
    executor.check_and_close_positions()
    assert executor.open_order_ids() == []
    assert executor.get_account_state().balance == pytest.approx(250 + (95 - 100) * 0.10 * 100)


def test_backtest_stop_and_target_in_same_bar_assumes_stop_first(tmp_path):
    t = datetime(2026, 1, 5, tzinfo=timezone.utc)
    feed = _BarFeed(make_candle(t, 100, 100, 100, 100))
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    _open_long(executor, feed)
    feed.bar = make_candle(t + timedelta(minutes=5), 100, 111, 94, 105)
    feed.set_tick(105, 105)
    executor.check_and_close_positions()
    assert executor.get_account_state().balance == pytest.approx(250 - 50)


def test_backtest_favorable_gap_through_target_fills_at_open(tmp_path):
    t = datetime(2026, 1, 5, tzinfo=timezone.utc)
    feed = _BarFeed(make_candle(t, 100, 100, 100, 100))
    executor = PaperExecutor(feed, CONFIG, make_journal(tmp_path))
    _open_long(executor, feed)
    feed.bar = make_candle(t + timedelta(days=1), 113, 114, 112, 113)
    feed.set_tick(113, 113)
    executor.check_and_close_positions()
    assert executor.get_account_state().balance == pytest.approx(250 + 13 * 0.10 * 100)
