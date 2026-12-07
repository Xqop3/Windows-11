"""Ejecución real contra MT5: misma interfaz que PaperExecutor, pero manda órdenes de verdad.

Diferencia clave con el paper trading: acá el SL/TP se manda pegado a la orden y el propio
broker cierra la posición cuando corresponde — no hay que simular el cierre nosotros. Lo que sí
hay que hacer es *reconciliar*: notar cuándo una posición que abrimos ya no está en
positions_get() (el broker la cerró) y buscar en el historial de deals cómo y a cuánto cerró,
para poder registrarlo en el journal."""

import logging
from datetime import datetime, timezone

import MetaTrader5 as mt5

from src.execution.interfaces import ExecutionResult, OrderExecutor
from src.journal.journal import SQLiteJournal
from src.risk.interfaces import AccountState, OpenPosition, RiskDecision
from src.strategies.base import Signal

logger = logging.getLogger(__name__)


class MT5ConnectionError(RuntimeError):
    pass


def _filling_type(symbol_info) -> int:
    """El bitmask de symbol_info().filling_mode (SYMBOL_FILLING_FOK=1, IOC=2) es una
    enumeración DISTINTA de type_filling en el request (ORDER_FILLING_FOK=0, IOC=1, RETURN=2).
    Hay que traducir de una a la otra, no usar el valor crudo."""
    modes = symbol_info.filling_mode
    if modes & 2:
        return mt5.ORDER_FILLING_IOC
    if modes & 1:
        return mt5.ORDER_FILLING_FOK
    return mt5.ORDER_FILLING_RETURN


class MT5OrderExecutor(OrderExecutor):
    def __init__(self, config: dict, symbol: str, journal: SQLiteJournal):
        self._symbol = symbol
        self._journal = journal
        self._max_slippage_points = config["execution"]["max_slippage_points"]
        self._max_spread_points = config["execution"]["max_spread_points"]
        self._magic_by_strategy: dict[str, int] = config["execution"]["magic_numbers"]
        self._strategy_by_magic = {v: k for k, v in self._magic_by_strategy.items()}

        self._peak_equity: float | None = None
        self._day_start_equity: float | None = None
        self._current_day = None

        # si el proceso se cayó (corte de luz, crash) con trades abiertos que el broker cerró
        # mientras tanto, acá es donde se entera — sync_closed_positions() solo detecta cierres
        # que pasan MIENTRAS el proceso corre, nunca los que pasaron por completo durante un
        # reinicio, porque nunca llegó a "conocer" esos tickets como abiertos en esta instancia.
        self._reconcile_gap_on_startup()

        # tickets que ya conocíamos como abiertos, para detectar cuándo el broker cierra uno
        self._known_tickets: set[int] = {p.ticket for p in self._our_positions()}

    def _reconcile_gap_on_startup(self) -> None:
        open_in_journal = self._journal.list_open_trade_ids()
        if not open_in_journal:
            return
        still_open_tickets = {p.ticket for p in self._our_positions()}
        for trade_id in open_in_journal:
            try:
                ticket = int(trade_id)
            except ValueError:
                continue
            if ticket in still_open_tickets:
                continue
            deals = mt5.history_deals_get(position=ticket)
            if deals:
                close_deal = next((d for d in deals if d.entry == mt5.DEAL_ENTRY_OUT), deals[-1])
                self._journal.record_close(
                    trade_id, close_deal.price,
                    datetime.fromtimestamp(close_deal.time, tz=timezone.utc), close_deal.profit,
                )
                logger.warning("Reconciliado tras reinicio: ticket=%s cerró mientras el proceso "
                                "estaba caído, pnl=$%.2f", ticket, close_deal.profit)
                if close_deal.reason == mt5.DEAL_REASON_TP:
                    self._move_sibling_runner_to_breakeven(trade_id)
            else:
                logger.warning("Ticket %s quedó abierto en el journal sin exit y sin deals en "
                                "el historial de MT5 — no se pudo reconciliar automáticamente, "
                                "revisar a mano", ticket)

    def _move_sibling_runner_to_breakeven(self, closed_trade_id: str) -> None:
        """Cuando la mitad con TP fijo alcanza su objetivo, TODAS las corredoras hermanas (sin
        TP, mismo group_id, todavía abiertas) pasan su stop a break-even en el broker — así, si
        el precio se da vuelta, las saca en cero en vez de dejarlas correr hasta el stop original
        (mucho más ancho). Con el modo de 2 tramos hay una sola corredora hermana; con
        exit_mode='divergence_3way' hay DOS (M5 y H1) — antes solo se movía una. El grupo se
        guarda en el journal, no en MT5 (el comment de la orden no alcanza para eso), así que
        hace falta consultarlo ahí."""
        group_id = self._journal.get_group_id(closed_trade_id)
        if not group_id:
            return
        sibling_ids = self._journal.find_open_runners_in_group(group_id, closed_trade_id)
        for sibling_id in sibling_ids:
            sibling_ticket = int(sibling_id)
            positions = mt5.positions_get(ticket=sibling_ticket)
            if not positions:
                continue
            sibling = positions[0]
            request = {
                "action": mt5.TRADE_ACTION_SLTP,
                "position": sibling_ticket,
                "symbol": sibling.symbol,
                "sl": sibling.price_open,
                "tp": sibling.tp,
            }
            result = mt5.order_send(request)
            if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
                err = f"order_send devolvió None: {mt5.last_error()}" if result is None \
                    else f"retcode={result.retcode}: {result.comment}"
                logger.warning("No se pudo mover a break-even la corredora ticket=%s: %s", sibling_ticket, err)
                continue
            logger.info("MT5 BREAK-EVEN corredora ticket=%s -> SL movido a %.2f (entrada) porque su "
                        "mitad TP (ticket=%s) alcanzó el objetivo", sibling_ticket, sibling.price_open, closed_trade_id)

    def _our_positions(self):
        positions = mt5.positions_get(symbol=self._symbol) or []
        return [p for p in positions if p.magic in self._strategy_by_magic]

    def _ensure_symbol(self) -> None:
        info = mt5.symbol_info(self._symbol)
        if info is None:
            raise MT5ConnectionError(f"Símbolo no encontrado: {self._symbol}")
        if not info.visible and not mt5.symbol_select(self._symbol, True):
            raise MT5ConnectionError(f"No se pudo activar el símbolo: {self._symbol}")

    def execute(self, signal: Signal, decision: RiskDecision) -> ExecutionResult:
        if not decision.approved:
            return ExecutionResult(False, None, None, 0.0, decision.reason)

        self._ensure_symbol()
        info = mt5.symbol_info(signal.symbol)
        if info.spread > self._max_spread_points:
            return ExecutionResult(False, None, None, 0.0,
                                    f"spread {info.spread}pts > máximo {self._max_spread_points}pts")

        tick = mt5.symbol_info_tick(signal.symbol)
        order_type = mt5.ORDER_TYPE_BUY if signal.direction == "long" else mt5.ORDER_TYPE_SELL
        price = tick.ask if signal.direction == "long" else tick.bid
        magic = self._magic_by_strategy.get(signal.strategy_id, 0)

        # el risk manager ya hizo un chequeo aproximado de margen; acá se usa el cálculo EXACTO
        # del broker (contempla conversión de divisas, modo de cuenta, etc.) justo antes de
        # mandar la orden real — es la última posta antes de que el dinero se comprometa de verdad.
        required_margin = mt5.order_calc_margin(order_type, signal.symbol, decision.size_lots, price)
        account_info = mt5.account_info()
        if required_margin is not None and account_info is not None and required_margin > account_info.margin_free:
            return ExecutionResult(
                False, None, None, 0.0,
                f"margen insuficiente: se necesitan ${required_margin:.2f} y hay "
                f"${account_info.margin_free:.2f} libres",
            )

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": signal.symbol,
            "volume": decision.size_lots,
            "type": order_type,
            "price": price,
            "sl": signal.stop_loss,
            "tp": signal.take_profit if signal.take_profit is not None else 0.0,
            "deviation": self._max_slippage_points,
            "magic": magic,
            "comment": signal.strategy_id[:31],  # MT5 trunca comentarios largos
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": _filling_type(info),
        }
        result = mt5.order_send(request)
        if result is None:
            return ExecutionResult(False, None, None, 0.0, f"order_send devolvió None: {mt5.last_error()}")
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return ExecutionResult(False, None, None, 0.0, f"retcode={result.retcode}: {result.comment}")

        order_id = str(result.order)
        self._known_tickets.add(result.order)
        slippage = abs(result.price - price)
        logger.info("MT5 OPEN [%s] %s %s @ %.2f size=%.2f SL=%.2f TP=%s ticket=%s",
                    signal.strategy_id, signal.direction, signal.symbol, result.price,
                    decision.size_lots, signal.stop_loss, signal.take_profit, order_id)
        return ExecutionResult(True, order_id, result.price, slippage, None)

    def close_position(self, order_id: str) -> ExecutionResult:
        ticket = int(order_id)
        positions = mt5.positions_get(ticket=ticket)
        if not positions:
            return ExecutionResult(False, order_id, None, 0.0, "posición no encontrada en MT5")
        pos = positions[0]

        self._ensure_symbol()
        info = mt5.symbol_info(pos.symbol)
        close_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_BUY
        tick = mt5.symbol_info_tick(pos.symbol)
        price = tick.bid if close_type == mt5.ORDER_TYPE_SELL else tick.ask

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "volume": pos.volume,
            "type": close_type,
            "position": ticket,
            "price": price,
            "deviation": self._max_slippage_points,
            "magic": pos.magic,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": _filling_type(info),
        }
        result = mt5.order_send(request)
        if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
            err = f"order_send devolvió None: {mt5.last_error()}" if result is None \
                else f"retcode={result.retcode}: {result.comment}"
            return ExecutionResult(False, order_id, None, 0.0, err)

        self._known_tickets.discard(ticket)
        # a diferencia de PaperExecutor, acá faltaba registrar el cierre en el journal cuando el
        # cierre lo pide explícitamente el orchestrator (ej. cerrar corredoras por señal opuesta)
        # en vez de detectarlo después vía sync_closed_positions(). Se recalcula con el precio de
        # cierre real (no pos.profit, que puede quedar un tick desactualizado) para que coincida
        # con la misma lógica de PnL que usa PaperExecutor.
        diff = (result.price - pos.price_open) if pos.type == mt5.POSITION_TYPE_BUY else (pos.price_open - result.price)
        pnl = diff * pos.volume * info.trade_contract_size + pos.swap
        self._journal.record_close(order_id, result.price, datetime.now(tz=timezone.utc), pnl)
        logger.info("MT5 CLOSE [%s] %s @ %.2f pnl=$%.2f ticket=%s",
                    self._strategy_by_magic.get(pos.magic, "?"), pos.symbol, result.price, pnl, order_id)
        return ExecutionResult(True, order_id, result.price, 0.0, None)

    def check_and_close_positions(self) -> None:
        """No-op: acá el SL/TP lo maneja el broker directamente en el servidor, no hace falta
        que el proceso cierre nada. Existe solo para que Orchestrator pueda llamar el mismo
        método en cualquier OrderExecutor sin saber si es paper o real — ver sync_closed_positions
        para la reconciliación real que sí hace falta (detectar cierres que ya pasaron)."""
        self.sync_closed_positions()

    def sync_closed_positions(self) -> None:
        """Llamar cada ciclo: detecta posiciones que el broker cerró solo (por SL/TP) y las
        registra en el journal. El paper trading no necesita esto porque cerramos nosotros
        mismos; acá el cierre lo decide el servidor del broker, no nuestro proceso."""
        current_tickets = {p.ticket for p in self._our_positions()}
        closed_tickets = self._known_tickets - current_tickets
        for ticket in closed_tickets:
            deals = mt5.history_deals_get(position=ticket)
            if deals:
                close_deal = next((d for d in deals if d.entry == mt5.DEAL_ENTRY_OUT), deals[-1])
                self._journal.record_close(
                    str(ticket), close_deal.price,
                    datetime.fromtimestamp(close_deal.time, tz=timezone.utc), close_deal.profit,
                )
                logger.info("MT5 CLOSE (detectado) ticket=%s @ %.2f pnl=$%.2f",
                            ticket, close_deal.price, close_deal.profit)
                if close_deal.reason == mt5.DEAL_REASON_TP:
                    self._move_sibling_runner_to_breakeven(str(ticket))
            else:
                logger.warning("Ticket %s desapareció de positions_get() pero no hay deals en el "
                                "historial — no se pudo registrar el cierre en el journal", ticket)
            self._known_tickets.discard(ticket)

    def get_account_state(self) -> AccountState:
        info = mt5.account_info()
        if info is None:
            raise MT5ConnectionError(f"No se pudo leer account_info(): {mt5.last_error()}")
        balance, equity = info.balance, info.equity

        if self._peak_equity is None:
            self._peak_equity = equity
        self._peak_equity = max(self._peak_equity, equity)

        today = datetime.now(tz=timezone.utc).date()
        if self._current_day is None or today != self._current_day:
            self._current_day = today
            self._day_start_equity = equity

        daily_pnl_pct = ((equity - self._day_start_equity) / self._day_start_equity * 100) \
            if self._day_start_equity else 0.0
        drawdown_pct = max(0.0, (self._peak_equity - equity) / self._peak_equity * 100) \
            if self._peak_equity else 0.0

        open_positions = [
            OpenPosition(
                strategy_id=self._strategy_by_magic.get(p.magic, "desconocido"),
                symbol=p.symbol,
                direction="long" if p.type == mt5.POSITION_TYPE_BUY else "short",
                size_lots=p.volume,
                entry_price=p.price_open,
                order_id=str(p.ticket),
                take_profit=p.tp if p.tp else None,  # MT5 usa 0.0 para "sin TP", no None
            )
            for p in self._our_positions()
        ]
        return AccountState(
            balance=balance, equity=equity, open_positions=open_positions,
            daily_pnl_pct=daily_pnl_pct, drawdown_pct=drawdown_pct,
            margin_free=info.margin_free,  # exacto, directo del broker — no una aproximación
        )
