"""Gestión de riesgo transversal: sizing, límite diario, circuit breaker de drawdown,
resolución de conflictos entre estrategias. Tiene veto sobre toda señal."""

import logging

from src.risk.interfaces import AccountState, RiskDecision, RiskManager
from src.strategies.base import Signal

logger = logging.getLogger(__name__)


class SimpleRiskManager(RiskManager):
    def __init__(self, config: dict):
        self._risk_cfg = config["risk"]
        self._strategies_cfg = config["strategies"]
        self._contract_size = config["execution"]["contract_size"]
        self._volume_min = config["execution"]["volume_min"]
        self._max_risk_overshoot_mult = self._risk_cfg["max_risk_overshoot_mult"]
        self._leverage = config["execution"].get("leverage")

    def _risk_pct_for(self, strategy_id: str) -> float:
        strat_cfg = self._strategies_cfg.get(strategy_id, {})
        return strat_cfg.get("risk_pct", self._risk_cfg["risk_per_trade_pct"])

    def _size_multiplier_for_drawdown(self, drawdown_pct: float) -> float | None:
        """None significa: detener todo (nivel 3)."""
        dd_cfg = self._risk_cfg["drawdown_circuit_breaker"]
        if drawdown_pct >= dd_cfg["level_3_dd_pct"]:
            return None
        if drawdown_pct >= dd_cfg["level_2_dd_pct"]:
            return dd_cfg["level_2_size_multiplier"]
        if drawdown_pct >= dd_cfg["level_1_dd_pct"]:
            return dd_cfg["level_1_size_multiplier"]
        return 1.0

    def evaluate(self, signal: Signal, account: AccountState) -> RiskDecision:
        if account.daily_pnl_pct <= -self._risk_cfg["daily_loss_limit_pct"]:
            return RiskDecision(False, 0.0, f"límite de pérdida diaria alcanzado ({account.daily_pnl_pct:.2f}%)")

        size_mult = self._size_multiplier_for_drawdown(account.drawdown_pct)
        if size_mult is None:
            return RiskDecision(False, 0.0, f"circuit breaker nivel 3: drawdown {account.drawdown_pct:.2f}% >= "
                                             f"{self._risk_cfg['drawdown_circuit_breaker']['level_3_dd_pct']}%, bot detenido")

        max_runners = self._strategies_cfg.get(signal.strategy_id, {}).get("max_runners")
        if max_runners is not None and signal.take_profit is None:
            # señal "corredora" (sin TP fijo): el techo es por dirección, no por estrategia
            # entera — el lado opuesto se cierra aparte cuando llega la señal contraria
            # (ver Orchestrator._close_opposite_positions), así que nunca compiten entre sí
            runners_same_direction = sum(
                1 for p in account.open_positions
                if p.strategy_id == signal.strategy_id and p.direction == signal.direction and p.take_profit is None
            )
            if runners_same_direction >= max_runners:
                return RiskDecision(False, 0.0, f"máximo de corredoras ({max_runners}) alcanzado para "
                                                 f"{signal.strategy_id} en {signal.direction}")
        elif max_runners is None:
            trades_this_strategy = sum(1 for p in account.open_positions if p.strategy_id == signal.strategy_id)
            if trades_this_strategy >= self._risk_cfg["max_concurrent_trades_per_strategy"]:
                return RiskDecision(False, 0.0, f"máximo de trades simultáneos para {signal.strategy_id} alcanzado")
        # si max_runners está definido y la señal SÍ tiene TP fijo (la mitad "1:1"), no se le
        # aplica techo de concurrencia propio — se autolimita por su propio TP/SL normalmente

        if len(account.open_positions) >= self._risk_cfg["max_concurrent_trades_total"]:
            return RiskDecision(False, 0.0, "máximo de trades simultáneos totales alcanzado")

        stop_distance = abs(signal.entry_price - signal.stop_loss)
        if stop_distance <= 0:
            return RiskDecision(False, 0.0, "distancia de stop inválida")

        risk_pct = signal.risk_pct_override if signal.risk_pct_override is not None \
            else self._risk_pct_for(signal.strategy_id)
        target_risk_usd = account.balance * (risk_pct / 100.0) * size_mult
        ideal_lots = target_risk_usd / (stop_distance * self._contract_size)
        size_lots = max(self._volume_min, round(ideal_lots, 2))

        actual_risk_usd = size_lots * self._contract_size * stop_distance
        actual_risk_pct = (actual_risk_usd / account.balance * 100) if account.balance else float("inf")

        # el lotaje mínimo del broker puede forzar a arriesgar más de lo pedido en cuentas chicas
        # (ver docs: con $250 y XAUUSD, 0.01 lotes ya implica ~$1/punto). Probado en backtest: un
        # techo más permisivo (2% absoluto) empeoró las 3 estrategias, no solo aumentó el riesgo —
        # los setups con stop muy amplio resultaron ser de peor calidad, no solo más riesgosos. Por
        # eso el filtro es relativo al objetivo de cada estrategia y estricto (1.5x), no un techo
        # absoluto generoso: si el sobre-riesgo es demasiado grande, mejor rechazar el trade.
        if size_lots > ideal_lots and actual_risk_pct > risk_pct * self._max_risk_overshoot_mult:
            return RiskDecision(
                False, 0.0,
                f"lotaje mínimo del broker ({self._volume_min}) fuerza a arriesgar ${actual_risk_usd:.2f} "
                f"({actual_risk_pct:.1f}%) contra el {risk_pct}% objetivo — cuenta demasiado chica para "
                f"este stop de {stop_distance:.2f}, se rechaza en vez de sobre-arriesgar",
            )

        # el riesgo en dólares no depende del apalancamiento (eso solo afecta cuánto margen
        # bloquea el broker, no cuánto se gana/pierde por el movimiento de precio) — pero el
        # margen sí puede quedar corto en cuentas chicas con posiciones grandes, y eso el broker
        # lo rechaza igual sin importar cuán bien calculado esté el riesgo. Chequeo aproximado
        # acá (sirve para paper y como filtro temprano); MT5OrderExecutor hace el cálculo exacto
        # del broker justo antes de mandar la orden real.
        if account.margin_free is not None and self._leverage:
            required_margin = signal.entry_price * size_lots * self._contract_size / self._leverage
            if required_margin > account.margin_free:
                return RiskDecision(
                    False, 0.0,
                    f"margen insuficiente: se necesitan ${required_margin:.2f} y hay "
                    f"${account.margin_free:.2f} libres (apalancamiento 1:{self._leverage:.0f})",
                )

        reason = f"riesgo {risk_pct}% * mult.DD {size_mult} = ${target_risk_usd:.2f}, stop={stop_distance:.2f} -> " \
                 f"{size_lots} lotes (riesgo real ${actual_risk_usd:.2f}, {actual_risk_pct:.1f}%)"
        return RiskDecision(True, size_lots, reason)

    def resolve_conflicts(self, signals: list[Signal]) -> list[Signal]:
        longs = [s for s in signals if s.direction == "long"]
        shorts = [s for s in signals if s.direction == "short"]
        if not longs or not shorts:
            return signals  # sin direcciones opuestas, no hay nada que resolver

        conflict_cfg = self._risk_cfg["conflict_resolution"]
        adx = signals[0].regime_snapshot.adx  # todas comparten el mismo snapshot de régimen en un ciclo

        def signals_from(strategy_id: str) -> list[Signal]:
            return [s for s in signals if s.strategy_id == strategy_id]

        if adx >= conflict_cfg["strong_trend_adx"]:
            winner = conflict_cfg["strong_trend_winner"]
            winning_signals = signals_from(winner)
            if winning_signals:
                logger.info("Conflicto de señales: ADX %.1f fuerte, gana %s", adx, winner)
                return winning_signals
            logger.info("Conflicto de señales: ADX %.1f fuerte pero %s no participó, se bloquean", adx, winner)
            return []

        if adx <= conflict_cfg["strong_range_adx"]:
            winner = conflict_cfg["strong_range_winner"]
            winning_signals = signals_from(winner)
            if winning_signals:
                logger.info("Conflicto de señales: ADX %.1f rango fuerte, gana %s", adx, winner)
                return winning_signals
            logger.info("Conflicto de señales: ADX %.1f rango fuerte pero %s no participó, se bloquean", adx, winner)
            return []

        logger.info("Conflicto de señales en zona intermedia (ADX %.1f): se bloquean mutuamente", adx)
        return []
