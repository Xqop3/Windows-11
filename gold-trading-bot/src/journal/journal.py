"""Journal en SQLite: cada trade queda registrado con estrategia, régimen y resultado."""

import json
import sqlite3
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from src.execution.interfaces import ExecutionResult
from src.risk.interfaces import RiskDecision
from src.strategies.base import Signal

_SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    trade_id TEXT PRIMARY KEY,
    strategy_id TEXT,
    symbol TEXT,
    direction TEXT,
    entry_time TEXT,
    entry_price REAL,
    stop_loss REAL,
    take_profit REAL,
    size_lots REAL,
    reason TEXT,
    regime_json TEXT,
    exit_time TEXT,
    exit_price REAL,
    pnl_usd REAL,
    pips REAL
);
"""


class SQLiteJournal:
    def __init__(self, db_path: str):
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute(_SCHEMA)
        self._migrate_add_group_id()
        self._conn.commit()

    def _migrate_add_group_id(self) -> None:
        """group_id se agregó después de que ya hubiera bases de datos reales en uso (journal
        de paper/live corriendo) — CREATE TABLE IF NOT EXISTS no toca tablas existentes, así
        que hace falta ALTER TABLE para las que ya existían sin esta columna."""
        cols = {row[1] for row in self._conn.execute("PRAGMA table_info(trades)").fetchall()}
        if "group_id" not in cols:
            self._conn.execute("ALTER TABLE trades ADD COLUMN group_id TEXT")

    def record_open(self, signal: Signal, decision: RiskDecision, result: ExecutionResult) -> str:
        trade_id = result.order_id or str(uuid.uuid4())
        regime_json = json.dumps({k: str(v) for k, v in asdict(signal.regime_snapshot).items()})
        self._conn.execute(
            """INSERT INTO trades (trade_id, strategy_id, symbol, direction, entry_time, entry_price,
               stop_loss, take_profit, size_lots, reason, regime_json, group_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                trade_id, signal.strategy_id, signal.symbol, signal.direction,
                signal.timestamp.isoformat(), signal.entry_price, signal.stop_loss,
                signal.take_profit, decision.size_lots, signal.reason, regime_json, signal.group_id,
            ),
        )
        self._conn.commit()
        return trade_id

    def get_group_id(self, trade_id: str) -> str | None:
        row = self._conn.execute("SELECT group_id FROM trades WHERE trade_id = ?", (trade_id,)).fetchone()
        return row[0] if row else None

    def find_open_runner_in_group(self, group_id: str, exclude_trade_id: str) -> str | None:
        """trade_id de UNA corredora (sin TP) todavía abierta del mismo grupo, si existe. Usar
        find_open_runners_in_group si puede haber más de una (ej. exit_mode='divergence_3way',
        que tiene dos corredoras por evento en vez de una)."""
        row = self._conn.execute(
            """SELECT trade_id FROM trades WHERE group_id = ? AND trade_id != ?
               AND exit_time IS NULL AND take_profit IS NULL""",
            (group_id, exclude_trade_id),
        ).fetchone()
        return row[0] if row else None

    def find_open_runners_in_group(self, group_id: str, exclude_trade_id: str) -> list[str]:
        """trade_id de TODAS las corredoras (sin TP) todavía abiertas del mismo grupo — con
        exit_mode='divergence_3way' hay dos (M5 y H1), no una sola."""
        rows = self._conn.execute(
            """SELECT trade_id FROM trades WHERE group_id = ? AND trade_id != ?
               AND exit_time IS NULL AND take_profit IS NULL""",
            (group_id, exclude_trade_id),
        ).fetchall()
        return [r[0] for r in rows]

    def record_close(self, trade_id: str, exit_price: float, exit_time: datetime, pnl_usd: float) -> None:
        row = self._conn.execute(
            "SELECT direction, entry_price FROM trades WHERE trade_id = ?", (trade_id,)
        ).fetchone()
        pips = None
        if row:
            direction, entry_price = row
            pips = (exit_price - entry_price) if direction == "long" else (entry_price - exit_price)
        self._conn.execute(
            "UPDATE trades SET exit_time = ?, exit_price = ?, pnl_usd = ?, pips = ? WHERE trade_id = ?",
            (exit_time.isoformat(), exit_price, pnl_usd, pips, trade_id),
        )
        self._conn.commit()

    def list_open_trade_ids(self) -> list[str]:
        """trade_id de los trades sin exit_time registrado — para reconciliar tras un reinicio
        (corte de luz, crash, etc.) contra lo que realmente pasó en el broker mientras el
        proceso estuvo caído."""
        rows = self._conn.execute("SELECT trade_id FROM trades WHERE exit_time IS NULL").fetchall()
        return [r[0] for r in rows]

    def list_recent(self, limit: int = 20) -> list[dict]:
        """Últimos trades (abiertos o cerrados), más reciente primero. Para el dashboard."""
        rows = self._conn.execute(
            """SELECT trade_id, strategy_id, direction, entry_time, entry_price, exit_time,
               exit_price, pnl_usd, size_lots FROM trades ORDER BY entry_time DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        cols = ["trade_id", "strategy_id", "direction", "entry_time", "entry_price",
                "exit_time", "exit_price", "pnl_usd", "size_lots"]
        return [dict(zip(cols, row)) for row in rows]

    def report(self, strategy_id: str | None = None) -> dict:
        query = "SELECT pnl_usd, pips FROM trades WHERE exit_time IS NOT NULL"
        params: tuple = ()
        if strategy_id:
            query += " AND strategy_id = ?"
            params = (strategy_id,)
        rows = self._conn.execute(query, params).fetchall()
        n = len(rows)
        if n == 0:
            return {"n_trades": 0}
        pnl_values = [r[0] for r in rows]
        wins = [p for p in pnl_values if p > 0]
        return {
            "n_trades": n,
            "win_rate": len(wins) / n,
            "total_pnl_usd": sum(pnl_values),
            "avg_pnl_usd": sum(pnl_values) / n,
            "total_pips": sum(r[1] for r in rows),
            "best_trade_usd": max(pnl_values),
            "worst_trade_usd": min(pnl_values),
        }
