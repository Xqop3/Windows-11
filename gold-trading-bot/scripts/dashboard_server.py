"""Dashboard web local para ver el estado de TODOS los sistemas de paper trading corriendo
(oro con las 3 estrategias + cada índice con ny_range_breakout) desde cualquier dispositivo en
la misma red (celular incluido). No depende de servicios externos ni cuentas de terceros: es un
servidor HTTP simple que lee los snapshots que escribe cada script run_paper*.py y sus journals
SQLite, y arma una página con una sección por sistema en cada request.

Uso:
    python scripts/dashboard_server.py
    python scripts/dashboard_server.py --port 8000

Requiere un token en la URL (?token=...) para que no cualquiera que encuentre la IP/puerto vea
el balance y los trades. Se genera solo la primera vez y queda guardado en
data/dashboard_token.txt; la URL completa (con token incluido) se imprime al arrancar.
"""

import argparse
import html
import json
import secrets
import socket
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_config
from src.journal.journal import SQLiteJournal


@dataclass
class Portfolio:
    title: str              # encabezado de la sección, ej. "🪙 XAUUSD — 3 estrategias"
    status_path: Path
    journal: SQLiteJournal
    strategy_ids: list[str]


def _local_lan_ip() -> str:
    """Trick estándar: abre un socket UDP hacia una IP externa (no envía nada) para que el
    SO elija la interfaz de red real de la PC, y de ahí se lee la IP local."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _fmt_money(x: float | None) -> str:
    if x is None:
        return "—"
    sign = "+" if x > 0 else ""
    return f"{sign}${x:,.2f}"


def _fmt_pct(x: float | None) -> str:
    return "—" if x is None else f"{x:.2f}%"


def _fmt_time(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m %H:%M")
    except ValueError:
        return iso


def render_portfolio_section(portfolio: Portfolio) -> str:
    status = None
    if portfolio.status_path.exists():
        try:
            status = json.loads(portfolio.status_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            status = None

    if status is None:
        return f"""
        <section class="portfolio">
          <h2>{html.escape(portfolio.title)}</h2>
          <p class="muted">Esperando datos… ¿está corriendo el script correspondiente?</p>
        </section>"""

    balance = status.get("balance", 0.0)
    equity = status.get("equity", 0.0)
    dd = status.get("drawdown_pct", 0.0)
    daily = status.get("daily_pnl_pct", 0.0)
    updated_at = _fmt_time(status.get("updated_at"))
    last_candle = _fmt_time(status.get("last_candle_time"))
    open_positions = status.get("open_positions", [])

    overall = portfolio.journal.report()
    recent = portfolio.journal.list_recent(limit=10)

    dd_color = "#22c55e" if dd < 5 else "#f59e0b" if dd < 10 else "#ef4444"
    pnl_color = "#22c55e" if (equity - balance) >= 0 else "#ef4444"

    positions_rows = "".join(
        f"<tr><td>{html.escape(p['strategy_id'])}</td><td>{html.escape(p['direction'])}</td>"
        f"<td>{p['size_lots']}</td><td>{p['entry_price']:.2f}</td></tr>"
        for p in open_positions
    ) or "<tr><td colspan='4' class='muted'>Sin posiciones abiertas</td></tr>"

    trade_rows = ""
    for t in recent:
        pnl = t["pnl_usd"]
        pnl_cell = _fmt_money(pnl) if pnl is not None else "<span class='muted'>abierto</span>"
        pnl_style = "color:#22c55e" if (pnl or 0) > 0 else "color:#ef4444" if (pnl or 0) < 0 else ""
        trade_rows += (
            f"<tr><td>{html.escape(t['strategy_id'])}</td><td>{html.escape(t['direction'])}</td>"
            f"<td>{_fmt_time(t['entry_time'])}</td><td style='{pnl_style}'>{pnl_cell}</td></tr>"
        )
    trade_rows = trade_rows or "<tr><td colspan='4' class='muted'>Todavía sin trades</td></tr>"

    strategy_cards = ""
    for sid in portfolio.strategy_ids:
        r = portfolio.journal.report(strategy_id=sid)
        n = r.get("n_trades", 0)
        wr = r.get("win_rate")
        pnl = r.get("total_pnl_usd")
        strategy_cards += f"""
        <div class="card">
          <div class="card-title">{html.escape(sid)}</div>
          <div class="card-body">
            <div>{n} trades</div>
            <div>{_fmt_pct(wr * 100) if wr is not None else "—"} win rate</div>
            <div style="color:{'#22c55e' if (pnl or 0) >= 0 else '#ef4444'}">{_fmt_money(pnl)}</div>
          </div>
        </div>"""

    return f"""
    <section class="portfolio">
      <h2>{html.escape(portfolio.title)}</h2>
      <div class="muted">Última actualización: {updated_at} · Última vela: {last_candle}</div>

      <div class="stats">
        <div class="stat"><div class="label">Balance</div><div class="value">${balance:,.2f}</div></div>
        <div class="stat"><div class="label">Equity</div><div class="value" style="color:{pnl_color}">${equity:,.2f}</div></div>
        <div class="stat"><div class="label">Drawdown</div><div class="value" style="color:{dd_color}">{_fmt_pct(dd)}</div></div>
        <div class="stat"><div class="label">PnL diario</div><div class="value">{_fmt_pct(daily)}</div></div>
      </div>

      <div class="subsection">
        <h3>Resumen — {overall.get("n_trades", 0)} trades cerrados</h3>
        <div class="cards">
          <div class="card"><div class="card-title">Win rate</div><div class="card-body">
            <div>{_fmt_pct(overall["win_rate"] * 100) if overall.get("win_rate") is not None else "—"}</div></div></div>
          <div class="card"><div class="card-title">PnL total</div><div class="card-body">
            <div style="color:{'#22c55e' if (overall.get('total_pnl_usd') or 0) >= 0 else '#ef4444'}">
              {_fmt_money(overall.get("total_pnl_usd"))}</div></div></div>
        </div>
      </div>

      <div class="subsection">
        <h3>Por estrategia</h3>
        <div class="cards">{strategy_cards}</div>
      </div>

      <div class="subsection">
        <h3>Posiciones abiertas</h3>
        <table>
          <tr><th>Estrategia</th><th>Dirección</th><th>Lotes</th><th>Entrada</th></tr>
          {positions_rows}
        </table>
      </div>

      <div class="subsection">
        <h3>Últimos trades</h3>
        <table>
          <tr><th>Estrategia</th><th>Dirección</th><th>Entrada</th><th>PnL</th></tr>
          {trade_rows}
        </table>
      </div>
    </section>"""


def render_dashboard(portfolios: list[Portfolio]) -> str:
    sections = "".join(render_portfolio_section(p) for p in portfolios)
    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="15">
<title>Bot de trading — panel</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ font-family: -apple-system, system-ui, sans-serif; background:#0b0f14; color:#e6edf3;
          margin:0; padding:1rem; }}
  h1 {{ font-size:1.4rem; margin:0 0 1rem; }}
  h2 {{ font-size:1.2rem; margin:0 0 0.25rem; }}
  h3 {{ font-size:0.95rem; color:#8b949e; margin:0 0 0.5rem; }}
  .muted {{ color:#8b949e; font-size:0.85rem; }}
  .stats {{ display:grid; grid-template-columns:repeat(2,1fr); gap:0.75rem; margin:1rem 0; }}
  @media (min-width:600px) {{ .stats {{ grid-template-columns:repeat(4,1fr); }} }}
  .stat {{ background:#161b22; border-radius:10px; padding:0.9rem; }}
  .stat .label {{ font-size:0.75rem; color:#8b949e; text-transform:uppercase; }}
  .stat .value {{ font-size:1.4rem; font-weight:600; margin-top:0.2rem; }}
  .cards {{ display:flex; gap:0.75rem; flex-wrap:wrap; margin:0.5rem 0; }}
  .card {{ background:#161b22; border-radius:10px; padding:0.8rem 1rem; min-width:140px; flex:1; }}
  .card-title {{ font-weight:600; margin-bottom:0.4rem; }}
  .card-body div {{ font-size:0.85rem; margin:0.15rem 0; }}
  table {{ width:100%; border-collapse:collapse; margin-top:0.5rem; font-size:0.85rem; }}
  th, td {{ text-align:left; padding:0.5rem; border-bottom:1px solid #21262d; }}
  th {{ color:#8b949e; font-weight:500; font-size:0.75rem; text-transform:uppercase; }}
  .subsection {{ margin:1rem 0; }}
  .portfolio {{ margin:0 0 2rem; padding-bottom:1.5rem; border-bottom:1px solid #21262d; }}
  .portfolio:last-child {{ border-bottom:none; }}
</style>
</head>
<body>
  <h1>📊 Panel de trading — se refresca solo cada 15s</h1>
  {sections}
</body>
</html>"""


def _unauthorized_body() -> bytes:
    return (
        "<!doctype html><html><head><meta charset='utf-8'></head>"
        "<body style='font-family:sans-serif;padding:2rem'>"
        "<h1>401 — falta el token</h1><p>Agregá <code>?token=...</code> a la URL.</p>"
        "</body></html>"
    ).encode("utf-8")


def make_handler(portfolios: list[Portfolio], token: str):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            query = parse_qs(urlparse(self.path).query)
            given_token = (query.get("token") or [""])[0]
            if not secrets.compare_digest(given_token, token):
                body = _unauthorized_body()
                self.send_response(401)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            body = render_dashboard(portfolios).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass  # silencia el log default de http.server, ya tenemos el logging del bot

    return Handler


def main(port: int = 8000, token: str | None = None):
    config = load_config()
    data_dir = Path(config["journal"]["db_path"]).parent

    portfolios = [
        Portfolio(
            title="🪙 XAUUSD — 3 estrategias (tendencial, mean-reversion, liquidez)",
            status_path=data_dir / "live_status.json",
            journal=SQLiteJournal(str(data_dir / "journal_paper.sqlite")),
            strategy_ids=["trend_ema_adx", "mean_reversion_ob_fvg", "liquidity_session"],
        ),
    ]
    for symbol, label in [("SP500", "📈 SP500"), ("NAS100", "💻 NAS100"), ("US2000", "🏢 US2000 (Russell 2000)")]:
        portfolios.append(Portfolio(
            title=f"{label} — ny_range_breakout",
            status_path=data_dir / f"live_status_{symbol}.json",
            journal=SQLiteJournal(str(data_dir / f"journal_paper_{symbol}.sqlite")),
            strategy_ids=["ny_range_breakout"],
        ))

    # token obligatorio: sin esto, cualquiera que encuentre la URL vería balance y trades.
    # Inofensivo en una WiFi de casa, pero indispensable en cuanto esto se expone a internet
    # (por ejemplo corriendo en una VPS). Se guarda en data/dashboard_token.txt para no tener
    # que generarlo de nuevo cada vez que se reinicia el servidor.
    token_path = data_dir / "dashboard_token.txt"
    if token is None:
        if token_path.exists():
            token = token_path.read_text(encoding="utf-8").strip()
        else:
            token = secrets.token_urlsafe(16)
            token_path.write_text(token, encoding="utf-8")

    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(portfolios, token))
    lan_ip = _local_lan_ip()
    print(f"Dashboard corriendo con token en: {token_path}")
    print(f"Abrir desde el celular (misma red): http://{lan_ip}:{port}/?token={token}")
    print(f"Desde esta PC: http://localhost:{port}/?token={token}")
    print("Ctrl+C para detener.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Detenido.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--token", default=None, help="fija el token en vez de generar uno nuevo")
    args = parser.parse_args()
    main(args.port, args.token)
