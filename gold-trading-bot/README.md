# gold-trading-bot

Bot de trading algorítmico multi-estrategia en Python sobre MetaTrader 5 (bróker Vantage, solo
cuenta demo). Empezó con oro (XAUUSD) y después se extendió a índices.

- **Empieza por aquí:** [docs/historial-sesiones.md](docs/historial-sesiones.md), con la línea de
  tiempo completa, las conclusiones, lo que estaba corriendo y los pendientes.
- Detalle técnico y resultados hasta el 23-oct-2026: [docs/resumen-final.md](docs/resumen-final.md).
- Plan original: [docs/spec-inicial.md](docs/spec-inicial.md).
- Despliegue en VPS: [docs/despliegue-vps.md](docs/despliegue-vps.md).

```bash
pip install -r requirements.txt
python -m pytest tests/ -q
```
