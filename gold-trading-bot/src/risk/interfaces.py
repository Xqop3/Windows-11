"""Contrato de la capa de riesgo. Tiene veto sobre toda señal antes de ejecutarse."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from src.strategies.base import Signal


@dataclass(frozen=True)
class OpenPosition:
    strategy_id: str
    symbol: str
    direction: str
    size_lots: float
    entry_price: float
    order_id: str | None = None       # para poder cerrarla puntualmente (ver Orchestrator._close_opposite_positions)
    take_profit: float | None = None  # None = "corredora" sin TP fijo (ver estrategias con max_runners)


@dataclass(frozen=True)
class AccountState:
    balance: float
    equity: float
    open_positions: list[OpenPosition] = field(default_factory=list)
    daily_pnl_pct: float = 0.0     # % del balance del día, negativo si es pérdida
    drawdown_pct: float = 0.0      # % de drawdown respecto del pico de equity
    margin_free: float | None = None  # None = no se pudo calcular (o no aplica), no se valida margen


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    size_lots: float
    reason: str


class RiskManager(ABC):
    @abstractmethod
    def evaluate(self, signal: Signal, account: AccountState) -> RiskDecision:
        """Aprueba/rechaza/ajusta el tamaño de una señal individual."""

    @abstractmethod
    def resolve_conflicts(self, signals: list[Signal]) -> list[Signal]:
        """Filtra señales opuestas simultáneas según la regla de prioridad configurada."""
