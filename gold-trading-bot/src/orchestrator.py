"""Cablea las capas: datos -> régimen -> estrategias -> riesgo -> ejecución -> journal.
No contiene lógica de trading en sí, solo orquesta las interfaces de cada capa."""

import logging

from src.data.interfaces import MarketDataFeed
from src.execution.paper_executor import PaperExecutor
from src.journal.journal import SQLiteJournal
from src.regime.interfaces import RegimeClassifier
from src.risk.manager import SimpleRiskManager
from src.strategies.base import Signal, Strategy

logger = logging.getLogger(__name__)


class Orchestrator:
    def __init__(
        self,
        feed: MarketDataFeed,
        regime_classifier: RegimeClassifier,
        strategies: list[Strategy],
        risk_manager: SimpleRiskManager,
        executor: PaperExecutor,
        journal: SQLiteJournal,
        symbol: str,
        config: dict,
    ):
        self.feed = feed
        self.regime_classifier = regime_classifier
        self.strategies = strategies
        self.risk_manager = risk_manager
        self.executor = executor
        self.journal = journal
        self.symbol = symbol
        self.config = config
        # estrategias que definen max_runners "cierran su lado opuesto" cuando llega una señal
        # nueva en la dirección contraria, en vez de depender solo de SL/TP — ver ny_range_breakout
        self._runner_strategy_ids = {
            sid for sid, cfg in config.get("strategies", {}).items() if cfg.get("max_runners") is not None
        }

    def run_once(self) -> None:
        self.executor.check_and_close_positions()

        regime = self.regime_classifier.get_regime(self.symbol)

        signals: list[Signal] = []
        for strategy in self.strategies:
            if not strategy.is_active(regime):
                continue
            result = strategy.generate_signal(self.feed, regime)
            if result is None:
                continue
            signals.extend(result if isinstance(result, list) else [result])

        signals = self.risk_manager.resolve_conflicts(signals)

        for signal in signals:
            if signal.strategy_id in self._runner_strategy_ids:
                self._close_opposite_positions(signal)

            account = self.executor.get_account_state()
            decision = self.risk_manager.evaluate(signal, account)
            if not decision.approved:
                logger.info("Señal rechazada [%s] %s: %s", signal.strategy_id, signal.direction, decision.reason)
                continue
            result = self.executor.execute(signal, decision)
            if result.success:
                self.journal.record_open(signal, decision, result)
            else:
                logger.info("Ejecución fallida [%s]: %s", signal.strategy_id, result.error)

    def _close_opposite_positions(self, signal: Signal) -> None:
        """Para estrategias con max_runners: una señal nueva invalida y cierra al 100% todas las
        posiciones abiertas de la misma estrategia en la dirección contraria (no espera a que
        el precio toque un SL/TP — el cierre lo dispara la señal, no el precio)."""
        opposite = "short" if signal.direction == "long" else "long"
        account = self.executor.get_account_state()
        to_close = [
            p for p in account.open_positions
            if p.strategy_id == signal.strategy_id and p.direction == opposite and p.order_id
        ]
        for pos in to_close:
            logger.info("Cerrando posición opuesta [%s] %s por nueva señal %s (ticket=%s)",
                        pos.strategy_id, pos.direction, signal.direction, pos.order_id)
            result = self.executor.close_position(pos.order_id)
            if not result.success:
                logger.warning("No se pudo cerrar la posición opuesta ticket=%s: %s", pos.order_id, result.error)
