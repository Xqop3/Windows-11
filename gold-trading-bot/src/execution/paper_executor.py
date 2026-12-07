"""Ejecución simulada: misma interfaz que un executor real, cuenta virtual en memoria.
Usado tanto en paper trading en vivo como en backtest (con un feed de replay histórico)."""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

from src.data.interfaces import MarketDataFeed
from src.execution.interfaces import ExecutionResult, OrderExecutor
from src.journal.journal import SQLiteJournal
from src.regime.indicators import candles_to_df, compute_rsi, detect_rsi_divergence
from src.risk.interfaces import AccountState, OpenPosition, RiskDecision
from src.strategies.base import Signal

logger = logging.getLogger(__name__)


@dataclass
class _Position:
    order_id: str
    strategy_id: str
    symbol: str
    direction: str
    size_lots: float
    entry_price: float
    stop_loss: float
    take_profit: float | None
    group_id: str | None = None
    divergence_timeframe: str | None = None  # ver Signal.divergence_timeframe


class PaperExecutor(OrderExecutor):
    def __init__(self, feed: MarketDataFeed, config: dict, journal: SQLiteJournal, symbol: str | None = None):
        self._feed = feed
        self._journal = journal
        self._contract_size = config["execution"]["contract_size"]
        self._max_spread_points = config["execution"]["max_spread_points"]
        self._point_size = config["execution"]["point_size"]
        self._leverage = config["execution"].get("leverage")
        self._symbol = symbol or config["symbols"]["primary"]
        div_cfg = config["execution"].get("divergence_exit", {})
        self._divergence_rsi_period = div_cfg.get("rsi_period", 14)
        self._divergence_pivot_window = div_cfg.get("pivot_window", 3)
        self._divergence_lookback = div_cfg.get("lookback", 60)

        self._realistic_fills = config["paper"].get("realistic_fills", True)
        self._legacy_exact_fills = config["paper"].get("legacy_exact_fills", False)
        self._balance = config["paper"]["starting_balance"]
        self._peak_equity = self._balance
        self._day_start_equity = self._balance
        self._current_day: datetime | None = None
        self._positions: dict[str, _Position] = {}

    def _roll_day_if_needed(self, ts: datetime) -> None:
        day = ts.date()
        if self._current_day is None:
            self._current_day = day
        elif day != self._current_day:
            self._current_day = day
            self._day_start_equity = self._mark_to_market_equity()

    def _mark_to_market_equity(self) -> float:
        unrealized = 0.0
        for pos in self._positions.values():
            tick = self._feed.get_tick(pos.symbol)
            price = tick.bid if pos.direction == "long" else tick.ask
            diff = (price - pos.entry_price) if pos.direction == "long" else (pos.entry_price - price)
            unrealized += diff * pos.size_lots * self._contract_size
        return self._balance + unrealized

    def execute(self, signal: Signal, decision: RiskDecision) -> ExecutionResult:
        if not decision.approved:
            return ExecutionResult(False, None, None, 0.0, decision.reason)

        spread = self._feed.get_spread_points(signal.symbol)
        if spread > self._max_spread_points:
            return ExecutionResult(False, None, None, 0.0, f"spread {spread}pts > máximo {self._max_spread_points}pts")

        tick = self._feed.get_tick(signal.symbol)
        fill_price = tick.ask if signal.direction == "long" else tick.bid
        order_id = str(uuid.uuid4())

        self._positions[order_id] = _Position(
            order_id=order_id,
            strategy_id=signal.strategy_id,
            symbol=signal.symbol,
            direction=signal.direction,
            size_lots=decision.size_lots,
            entry_price=fill_price,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            group_id=signal.group_id,
            divergence_timeframe=signal.divergence_timeframe,
        )
        self._roll_day_if_needed(tick.time)
        logger.info("PAPER OPEN [%s] %s %s @ %.2f size=%.2f SL=%.2f TP=%s | %s",
                    signal.strategy_id, signal.direction, signal.symbol, fill_price,
                    decision.size_lots, signal.stop_loss, signal.take_profit, signal.reason)
        return ExecutionResult(True, order_id, fill_price, 0.0, None)

    def close_position(self, order_id: str) -> ExecutionResult:
        pos = self._positions.get(order_id)
        if pos is None:
            return ExecutionResult(False, order_id, None, 0.0, "posición no encontrada")
        tick = self._feed.get_tick(pos.symbol)
        exit_price = tick.bid if pos.direction == "long" else tick.ask
        self._close(pos, exit_price, tick.time)
        return ExecutionResult(True, order_id, exit_price, 0.0, None)

    def _close(self, pos: _Position, exit_price: float, exit_time: datetime, closed_by_tp: bool = False) -> None:
        diff = (exit_price - pos.entry_price) if pos.direction == "long" else (pos.entry_price - exit_price)
        pnl_usd = diff * pos.size_lots * self._contract_size
        self._balance += pnl_usd
        self._peak_equity = max(self._peak_equity, self._balance)
        self._roll_day_if_needed(exit_time)
        self._journal.record_close(pos.order_id, exit_price, exit_time, pnl_usd)
        logger.info("PAPER CLOSE [%s] %s @ %.2f pnl=$%.2f balance=$%.2f",
                     pos.strategy_id, pos.direction, exit_price, pnl_usd, self._balance)
        del self._positions[pos.order_id]

        if closed_by_tp and pos.group_id:
            self._move_sibling_runner_to_breakeven(pos)

    def _move_sibling_runner_to_breakeven(self, closed_tp_pos: "_Position") -> None:
        """Cuando la mitad con TP fijo alcanza su objetivo, TODAS las corredoras hermanas (sin
        TP, mismo group_id) pasan su stop a break-even — así, si el precio se da vuelta, las saca
        en cero en vez de dejarlas correr hasta el stop original (mucho más ancho). Con el modo
        de 2 tramos hay una sola corredora hermana; con exit_mode='divergence_3way' hay DOS (la
        de M5 y la de H1) — antes solo se movía la primera que encontraba `next()`, dejando la
        otra con el stop original sin darse cuenta."""
        siblings = [p for p in self._positions.values()
                    if p.group_id == closed_tp_pos.group_id and p.take_profit is None]
        for sibling in siblings:
            sibling.stop_loss = sibling.entry_price
            logger.info("PAPER BREAK-EVEN [%s] corredora ticket=%s -> SL movido a %.2f (entrada) "
                        "porque su mitad TP alcanzó el objetivo",
                        sibling.strategy_id, sibling.order_id, sibling.entry_price)

    def check_and_close_positions(self) -> None:
        """Revisa SL/TP de todas las posiciones abiertas contra el tick actual. Llamar cada ciclo.
        También hace avanzar el día de referencia del límite de pérdida diaria aunque no haya
        posiciones abiertas: si no se llamara acá, una racha sin trades (o el propio circuit
        breaker bloqueando entradas) dejaría el % de pérdida diaria congelado para siempre."""
        self._roll_day_if_needed(self._feed.get_tick(self._symbol).time)
        if self._realistic_fills and hasattr(self._feed, "get_bar"):
            self._check_with_bar()
            return
        for order_id in list(self._positions.keys()):
            pos = self._positions[order_id]
            tick = self._feed.get_tick(pos.symbol)

            # se sale al precio del tick, no al del SL/TP: un stop es una orden a mercado, así que
            # si el precio saltó más allá (apertura del lunes, noticia) se ejecuta donde está el
            # mercado, que es peor que el stop; el TP, a la inversa, se ejecuta igual o mejor
            # (con legacy_exact_fills se reproduce el modelo viejo de backtest — sale al precio
            # exacto del SL/TP — solo para comparar resultados históricos)
            exact = self._legacy_exact_fills
            if pos.direction == "long":
                if tick.bid <= pos.stop_loss:
                    self._close(pos, pos.stop_loss if exact else tick.bid, tick.time)
                elif pos.take_profit is not None and tick.bid >= pos.take_profit:
                    self._close(pos, pos.take_profit if exact else tick.bid, tick.time, closed_by_tp=True)
                elif pos.divergence_timeframe and self._divergence_exit(pos):
                    self._close(pos, tick.bid, tick.time)
            else:
                if tick.ask >= pos.stop_loss:
                    self._close(pos, pos.stop_loss if exact else tick.ask, tick.time)
                elif pos.take_profit is not None and tick.ask <= pos.take_profit:
                    self._close(pos, pos.take_profit if exact else tick.ask, tick.time, closed_by_tp=True)
                elif pos.divergence_timeframe and self._divergence_exit(pos):
                    self._close(pos, tick.ask, tick.time)

    def _check_with_bar(self) -> None:
        """Backtest: ejecuta SL/TP contra la vela completa. Si la vela ABRE más allá del stop
        (salto de fin de semana o noticia) se sale a esa apertura, no al precio del stop; si solo
        la mecha lo toca, se sale al stop; si en la misma vela se tocan stop y objetivo, se asume
        el stop primero. Antes se miraba solo el cierre y se salía siempre al precio exacto del
        stop, lo que ocultaba saltos y mechas y hacía el backtest optimista."""
        for order_id in list(self._positions.keys()):
            pos = self._positions.get(order_id)
            if pos is None:
                continue
            bar, half = self._feed.get_bar(pos.symbol)
            sign = -1 if pos.direction == "long" else 1      # long sale por bid, short por ask
            o, hi, lo = bar.open + sign * half, bar.high + sign * half, bar.low + sign * half
            if pos.direction == "long":
                if o <= pos.stop_loss:
                    self._close(pos, o, bar.time)
                elif lo <= pos.stop_loss:
                    self._close(pos, pos.stop_loss, bar.time)
                elif pos.take_profit is not None and o >= pos.take_profit:
                    self._close(pos, o, bar.time, closed_by_tp=True)
                elif pos.take_profit is not None and hi >= pos.take_profit:
                    self._close(pos, pos.take_profit, bar.time, closed_by_tp=True)
                elif pos.divergence_timeframe and self._divergence_exit(pos):
                    self._close(pos, bar.close - half, bar.time)
            else:
                if o >= pos.stop_loss:
                    self._close(pos, o, bar.time)
                elif hi >= pos.stop_loss:
                    self._close(pos, pos.stop_loss, bar.time)
                elif pos.take_profit is not None and o <= pos.take_profit:
                    self._close(pos, o, bar.time, closed_by_tp=True)
                elif pos.take_profit is not None and lo <= pos.take_profit:
                    self._close(pos, pos.take_profit, bar.time, closed_by_tp=True)
                elif pos.divergence_timeframe and self._divergence_exit(pos):
                    self._close(pos, bar.close + half, bar.time)

    def _divergence_exit(self, pos: "_Position") -> bool:
        """Para posiciones sin TP fijo marcadas con divergence_timeframe (modo
        exit_mode='divergence_3way' de ny_range_breakout): cierra cuando se confirma una
        divergencia de RSI en esa temporalidad, contraria a la dirección de la posición."""
        n_needed = self._divergence_lookback + self._divergence_pivot_window + self._divergence_rsi_period + 5
        candles = self._feed.get_candles(pos.symbol, pos.divergence_timeframe, n_needed)
        if len(candles) < self._divergence_rsi_period + self._divergence_pivot_window * 2 + 2:
            return False
        df = candles_to_df(candles)
        rsi = compute_rsi(df, period=self._divergence_rsi_period)
        return detect_rsi_divergence(df, rsi, direction=pos.direction,
                                      pivot_window=self._divergence_pivot_window,
                                      lookback=self._divergence_lookback)

    def open_order_ids(self) -> list[str]:
        return list(self._positions.keys())

    def get_account_state(self) -> AccountState:
        self._roll_day_if_needed(self._feed.get_tick(self._symbol).time)
        equity = self._mark_to_market_equity()
        daily_pnl_pct = ((equity - self._day_start_equity) / self._day_start_equity * 100) if self._day_start_equity else 0.0
        drawdown_pct = ((self._peak_equity - equity) / self._peak_equity * 100) if self._peak_equity else 0.0
        open_positions = [
            OpenPosition(p.strategy_id, p.symbol, p.direction, p.size_lots, p.entry_price,
                         order_id=p.order_id, take_profit=p.take_profit)
            for p in self._positions.values()
        ]
        # aproximado (margen = valor nocional / apalancamiento) — no reproduce todas las reglas
        # de un broker real (conversión de divisas, hedging, etc.), pero alcanza para simular en
        # paper que una cuenta chica no puede sostener posiciones infinitas. MT5OrderExecutor usa
        # el cálculo exacto del broker en vez de esta aproximación.
        margin_free = None
        if self._leverage:
            margin_used = sum(p.entry_price * p.size_lots * self._contract_size / self._leverage
                               for p in self._positions.values())
            margin_free = equity - margin_used
        return AccountState(
            balance=self._balance,
            equity=equity,
            open_positions=open_positions,
            daily_pnl_pct=daily_pnl_pct,
            drawdown_pct=max(drawdown_pct, 0.0),
            margin_free=margin_free,
        )
