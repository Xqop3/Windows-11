"""Snapshot del estado del bot a disco, para que el dashboard local lo lea sin acoplarse
al proceso vivo del bot (son dos procesos separados: el bot escribe, el dashboard lee)."""

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from src.risk.interfaces import AccountState


def write_status_snapshot(path: str, symbol: str, strategy_ids: list[str],
                           account: AccountState, last_candle_time: datetime | None) -> None:
    data = {
        "updated_at": datetime.now(tz=timezone.utc).isoformat(),
        "symbol": symbol,
        "strategies": strategy_ids,
        "last_candle_time": last_candle_time.isoformat() if last_candle_time else None,
        "balance": account.balance,
        "equity": account.equity,
        "drawdown_pct": account.drawdown_pct,
        "daily_pnl_pct": account.daily_pnl_pct,
        "open_positions": [asdict(p) for p in account.open_positions],
    }
    tmp_path = Path(path).with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp_path.replace(path)  # escritura atómica: el dashboard nunca lee un archivo a medio escribir
