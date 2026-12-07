from datetime import datetime, timezone

import pytest

from src.regime.interfaces import MarketRegime
from src.risk.interfaces import AccountState, OpenPosition
from src.risk.manager import SimpleRiskManager
from src.strategies.base import Signal

CONFIG = {
    "risk": {
        "risk_per_trade_pct": 1.0,
        "daily_loss_limit_pct": 3.0,
        "drawdown_circuit_breaker": {
            "level_1_dd_pct": 5.0, "level_1_size_multiplier": 0.75,
            "level_2_dd_pct": 10.0, "level_2_size_multiplier": 0.50,
            "level_3_dd_pct": 15.0, "level_3_action": "stop_all",
        },
        "max_concurrent_trades_per_strategy": 1,
        "max_concurrent_trades_total": 3,
        "max_risk_overshoot_mult": 1.5,
        "conflict_resolution": {
            "strong_trend_adx": 30, "strong_trend_winner": "trend_ema_adx",
            "strong_range_adx": 15, "strong_range_winner": "mean_reversion_ob_fvg",
        },
    },
    "strategies": {"trend_ema_adx": {"risk_pct": 1.0}},
    "execution": {"contract_size": 100, "volume_min": 0.01, "leverage": 500},
}


def make_regime(adx: float = 27.0) -> MarketRegime:
    return MarketRegime(
        tendencia=adx > 25, direccion="alcista" if adx > 25 else None, adx=adx, atr=5.0,
        volatilidad="media", bb_width=0.01, sesion="londres",
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def make_signal(direction="long", entry=100.0, stop=95.0, strategy_id="trend_ema_adx", adx=27.0) -> Signal:
    tp = entry + 2 * (entry - stop) if direction == "long" else entry - 2 * (stop - entry)
    return Signal(
        strategy_id=strategy_id, symbol="XAUUSD", direction=direction, entry_price=entry,
        stop_loss=stop, take_profit=tp, reason="test", regime_snapshot=make_regime(adx),
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def make_account(balance=250.0, equity=None, positions=None, daily_pnl_pct=0.0, drawdown_pct=0.0,
                  margin_free=None) -> AccountState:
    return AccountState(
        balance=balance, equity=equity if equity is not None else balance,
        open_positions=positions or [], daily_pnl_pct=daily_pnl_pct, drawdown_pct=drawdown_pct,
        margin_free=margin_free,
    )


def test_sizes_by_risk_pct_and_stop_distance():
    rm = SimpleRiskManager(CONFIG)
    signal = make_signal(entry=100.0, stop=99.0)  # stop distance = 1, chico -> no dispara el piso de lotaje
    decision = rm.evaluate(signal, make_account(balance=10_000.0))
    # riesgo = 10000 * 1% = $100; size = 100 / (1 * 100) = 1.0 lote
    assert decision.approved
    assert decision.size_lots == pytest.approx(1.0)


def test_rejects_when_margin_free_is_insufficient():
    rm = SimpleRiskManager(CONFIG)
    # 1.0 lote a 100 de entrada, contrato 100, apalancamiento 500 -> margen requerido = $20
    signal = make_signal(entry=100.0, stop=99.0)
    decision = rm.evaluate(signal, make_account(balance=10_000.0, margin_free=10.0))
    assert not decision.approved
    assert "margen insuficiente" in decision.reason


def test_approves_when_margin_free_is_sufficient():
    rm = SimpleRiskManager(CONFIG)
    signal = make_signal(entry=100.0, stop=99.0)
    decision = rm.evaluate(signal, make_account(balance=10_000.0, margin_free=100.0))
    assert decision.approved


def test_margin_check_skipped_when_margin_free_not_tracked():
    """margin_free=None (el default) significa 'no se pudo calcular' — no debe bloquear nada."""
    rm = SimpleRiskManager(CONFIG)
    signal = make_signal(entry=100.0, stop=99.0)
    decision = rm.evaluate(signal, make_account(balance=10_000.0, margin_free=None))
    assert decision.approved


def test_rejects_when_broker_min_lot_forces_too_much_risk_on_small_account():
    rm = SimpleRiskManager(CONFIG)
    # balance chico + stop amplio: el lotaje mínimo (0.01) implicaría arriesgar bastante más del 1%
    signal = make_signal(entry=100.0, stop=85.0)  # stop distance = 15
    decision = rm.evaluate(signal, make_account(balance=250.0))
    # riesgo ideal = 250*1% = $2.5 -> lotes ideales 0.0017, pero el mínimo 0.01 arriesga $15 (6%)
    assert not decision.approved
    assert "lotaje mínimo" in decision.reason


def test_approves_min_lot_when_overshoot_is_within_tolerance():
    rm = SimpleRiskManager(CONFIG)
    # stop chico: el redondeo al step de 0.01 no se dispara muy por encima del 1% objetivo
    signal = make_signal(entry=100.0, stop=98.7)  # stop distance = 1.3
    decision = rm.evaluate(signal, make_account(balance=250.0))
    # lotes ideales = 2.5/(1.3*100) = 0.0192 -> redondeado a 0.02, riesgo real $2.60 (1.04%),
    # dentro de la tolerancia (1.5x el 1% objetivo), se aprueba
    assert decision.approved
    assert decision.size_lots == 0.02


def test_rejects_moderate_overshoot_above_relative_threshold():
    rm = SimpleRiskManager(CONFIG)
    # stop_distance=4.5 -> lotaje mínimo arriesga $4.50 (1.8%): supera el umbral relativo
    # (1.5x el 1% objetivo = 1.5%), aunque en términos absolutos no parezca mucho -> se rechaza.
    # Probado en backtest: dejar pasar estos casos con un techo absoluto más laxo empeoró las
    # 3 estrategias, así que el filtro se mantiene relativo y estricto, no un techo absoluto.
    signal = make_signal(entry=100.0, stop=95.5)
    decision = rm.evaluate(signal, make_account(balance=250.0))
    assert not decision.approved


def test_larger_stop_distance_reduces_size():
    rm = SimpleRiskManager(CONFIG)
    tight = rm.evaluate(make_signal(entry=100.0, stop=99.5), make_account(balance=10_000.0))
    wide = rm.evaluate(make_signal(entry=100.0, stop=90.0), make_account(balance=10_000.0))
    assert tight.size_lots > wide.size_lots


def test_daily_loss_limit_rejects_new_trades():
    rm = SimpleRiskManager(CONFIG)
    decision = rm.evaluate(make_signal(), make_account(daily_pnl_pct=-3.5))
    assert not decision.approved
    assert "diaria" in decision.reason


def test_drawdown_circuit_breaker_level_1_reduces_size():
    rm = SimpleRiskManager(CONFIG)
    normal = rm.evaluate(make_signal(entry=100.0, stop=95.0), make_account(balance=10_000.0, drawdown_pct=0.0))
    reduced = rm.evaluate(make_signal(entry=100.0, stop=95.0), make_account(balance=10_000.0, drawdown_pct=6.0))
    assert reduced.size_lots == pytest.approx(normal.size_lots * 0.75, rel=0.05)


def test_drawdown_circuit_breaker_level_3_stops_everything():
    rm = SimpleRiskManager(CONFIG)
    decision = rm.evaluate(make_signal(), make_account(drawdown_pct=16.0))
    assert not decision.approved
    assert "nivel 3" in decision.reason


def test_max_concurrent_trades_per_strategy_rejects():
    rm = SimpleRiskManager(CONFIG)
    positions = [OpenPosition("trend_ema_adx", "XAUUSD", "long", 0.01, 100.0)]
    decision = rm.evaluate(make_signal(strategy_id="trend_ema_adx"), make_account(positions=positions))
    assert not decision.approved
    assert "simultáneos" in decision.reason


def test_max_concurrent_trades_total_rejects():
    rm = SimpleRiskManager(CONFIG)
    positions = [
        OpenPosition("strat_a", "XAUUSD", "long", 0.01, 100.0),
        OpenPosition("strat_b", "XAUUSD", "long", 0.01, 100.0),
        OpenPosition("strat_c", "XAUUSD", "short", 0.01, 100.0),
    ]
    decision = rm.evaluate(make_signal(strategy_id="strat_d"), make_account(positions=positions))
    assert not decision.approved


def test_resolve_conflicts_strong_trend_favors_trend_strategy_by_id():
    """Antes: el desempate contaba longs vs shorts y podía descartar la señal de la estrategia
    tendencial en un empate 1-a-1, sin mirar de dónde venía cada señal. Ahora identifica al
    ganador por strategy_id, tal como dice la config (strong_trend_winner)."""
    rm = SimpleRiskManager(CONFIG)
    trend_signal = make_signal(direction="short", strategy_id="trend_ema_adx", adx=35)
    other_signal = make_signal(direction="long", strategy_id="liquidity_session", adx=35)
    resolved = rm.resolve_conflicts([trend_signal, other_signal])
    assert resolved == [trend_signal]


def test_resolve_conflicts_strong_range_favors_mean_reversion_by_id():
    rm = SimpleRiskManager(CONFIG)
    mr_signal = make_signal(direction="long", strategy_id="mean_reversion_ob_fvg", adx=10)
    other_signal = make_signal(direction="short", strategy_id="liquidity_session", adx=10)
    resolved = rm.resolve_conflicts([mr_signal, other_signal])
    assert resolved == [mr_signal]


def test_resolve_conflicts_blocks_all_when_winner_strategy_not_involved():
    rm = SimpleRiskManager(CONFIG)
    # ADX de tendencia fuerte, pero la señal en conflicto no es de trend_ema_adx -> no hay
    # ganador claro definido para esta combinación, se bloquean ambas
    signals = [make_signal(direction="long", strategy_id="liquidity_session", adx=35),
               make_signal(direction="short", strategy_id="mean_reversion_ob_fvg", adx=35)]
    resolved = rm.resolve_conflicts(signals)
    assert resolved == []


def test_resolve_conflicts_intermediate_adx_blocks_both_sides():
    rm = SimpleRiskManager(CONFIG)
    signals = [make_signal(direction="long", strategy_id="trend_ema_adx", adx=22),
               make_signal(direction="short", strategy_id="mean_reversion_ob_fvg", adx=22)]
    resolved = rm.resolve_conflicts(signals)
    assert resolved == []


def test_resolve_conflicts_no_conflict_passes_through():
    rm = SimpleRiskManager(CONFIG)
    signals = [make_signal(direction="long", adx=27)]
    resolved = rm.resolve_conflicts(signals)
    assert resolved == signals
