"""Contrato de la capa de estrategias. Cada estrategia es un módulo aislado."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from src.data.interfaces import MarketDataFeed
from src.regime.interfaces import MarketRegime


@dataclass(frozen=True)
class Signal:
    strategy_id: str
    symbol: str
    direction: Literal["long", "short"]
    entry_price: float
    stop_loss: float
    take_profit: float | None
    reason: str                    # explicación legible de por qué se generó
    regime_snapshot: MarketRegime
    timestamp: datetime
    group_id: str | None = None    # liga la mitad TP1 con su corredora del mismo evento
                                    # (ver "mueve el SL a break-even" en los executors)
    risk_pct_override: float | None = None  # si se define, el risk manager usa este % en vez
                                             # del risk_pct configurado para la estrategia entera
                                             # (para repartir riesgo distinto entre dos mitades
                                             # de un mismo evento — ver ny_range_breakout)
    divergence_timeframe: str | None = None  # si se define (ej. "M5", "H1"), esta porción no
                                              # tiene TP fijo y se cierra cuando aparece una
                                              # divergencia de RSI en esa temporalidad, en vez de
                                              # esperar una señal contraria — ver modo
                                              # exit_mode="divergence_3way" de ny_range_breakout


class Strategy(ABC):
    id: str

    @abstractmethod
    def is_active(self, regime: MarketRegime) -> bool:
        """True si el régimen actual habilita a esta estrategia a operar."""

    @abstractmethod
    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | list[Signal] | None:
        """None si no hay entrada válida en este momento, aunque is_active() sea True.
        Puede devolver una lista cuando un mismo evento se divide en varias órdenes (ej.
        estrategias que parten el tamaño entre una mitad con take-profit fijo y una mitad
        "corredora" sin TP — ver ny_range_breakout)."""
