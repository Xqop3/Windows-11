"""Contrato de la capa de régimen. Describe el mercado, no decide qué operar."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

Volatilidad = Literal["alta", "media", "baja"]
Direccion = Literal["alcista", "bajista"] | None
Sesion = Literal["londres", "ny", "asia", "fuera_sesion"]


@dataclass(frozen=True)
class MarketRegime:
    tendencia: bool          # True si ADX > umbral de tendencia
    direccion: Direccion     # dirección de la tendencia si tendencia=True
    adx: float
    atr: float
    volatilidad: Volatilidad
    bb_width: float          # ancho de banda de Bollinger (banda superior - inferior) / media
    sesion: Sesion
    timestamp: datetime


class RegimeClassifier(ABC):
    @abstractmethod
    def get_regime(self, symbol: str) -> MarketRegime:
        """Snapshot del estado de mercado actual para el símbolo."""
