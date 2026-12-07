"""Contrato de la capa de ejecución. Paper y live implementan la misma interfaz."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from src.risk.interfaces import AccountState, RiskDecision
from src.strategies.base import Signal


@dataclass(frozen=True)
class ExecutionResult:
    success: bool
    order_id: str | None
    filled_price: float | None
    slippage_points: float
    error: str | None


class OrderExecutor(ABC):
    @abstractmethod
    def execute(self, signal: Signal, decision: RiskDecision) -> ExecutionResult: ...

    @abstractmethod
    def close_position(self, order_id: str) -> ExecutionResult: ...

    @abstractmethod
    def get_account_state(self) -> AccountState: ...
