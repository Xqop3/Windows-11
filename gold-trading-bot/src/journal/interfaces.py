"""Contrato de la capa de journaling/análisis."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from src.execution.interfaces import ExecutionResult
from src.regime.interfaces import MarketRegime
from src.risk.interfaces import RiskDecision
from src.strategies.base import Signal


@dataclass(frozen=True)
class TradeRecord:
    trade_id: str
    strategy_id: str
    symbol: str
    direction: str
    regime_at_entry: MarketRegime
    entry_time: datetime
    entry_price: float
    size_lots: float
    exit_time: datetime | None = None
    exit_price: float | None = None
    pips: float | None = None
    pnl_usd: float | None = None


class Journal(ABC):
    @abstractmethod
    def record_open(self, signal: Signal, decision: RiskDecision, result: ExecutionResult) -> str:
        """Registra apertura, devuelve trade_id."""

    @abstractmethod
    def record_close(self, trade_id: str, exit_price: float, exit_time: datetime, pnl_usd: float) -> None: ...

    @abstractmethod
    def report(self, strategy_id: str | None = None) -> dict:
        """Métricas agregadas (win rate, pips totales, pnl, nº trades), filtrable por estrategia."""
