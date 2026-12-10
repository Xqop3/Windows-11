# Historial de sesiones y estado actual (compilado el 7-dic-2026)

Este documento junta en un solo lugar todo lo trabajado en el bot, para poder retomarlo en un
entorno nuevo. Complementa:

- [spec-inicial.md](spec-inicial.md): el plan original.
- [resumen-final.md](resumen-final.md): el detalle técnico y los resultados hasta el 23-oct-2026.
- [despliegue-vps.md](despliegue-vps.md): cómo correrlo en un VPS.

Fuentes: el código de `D:\Escrritorio\ClaudeCode\gold-trading-bot` (subido como `ClaudeCode.rar`)
y las transcripciones de las 5 sesiones "Bot trading multi-estrategia XAUUSD"
(22-ago a 10-nov-2026).

## Línea de tiempo

| Fecha | Qué se hizo |
|---|---|
| 22-ago | Spec y arquitectura de 6 capas: datos MT5, régimen, estrategias, riesgo, ejecución, journal. Las 3 estrategias de oro (tendencial EMA/ADX, mean-reversion OB/FVG, liquidez de sesión). Backtest de 180 días. |
| 25 a 27-ago | Capital mínimo de $500, experimentos "más agresivos" (todos peores), dashboard web, ejecutor real MT5 con reconciliación de cierres. Arranca `run_live.py` en la demo de Vantage: 9 trades el primer día, +$39.62. |
| 27-ago a 8-sep | Estrategia `ny_range_breakout` ("la caja", rompe y apoya) para índices SP500, NAS100 y US2000. Paper trading desde el 1-sep. Fix de la hora del bróker y del retest de 30 min. |
| 8 a 14-sep | Validación de margen, EUR/USD descartado, backtests 10 veces más rápidos (numpy), barrido de `retest_window_minutes`, salida por divergencia RSI (descartada). |
| 21 a 23-oct | Se descubre que la caja del backtest estaba en hora equivocada. Nueva demo (cuenta 26318325, $1,000). Barrido de 27 activos (`backtest/screen.py`). **Hallazgo crítico: el simulador era optimista con los stops.** Con fills realistas, ningún candidato sobrevive. |
| 23-oct | Se pausa todo hasta "el lunes". |
| 5 y 6-nov | Barrido de las estrategias genéricas (Donchian, RSI pullback, Bollinger squeeze) con fills realistas: 109 de 119 pierden. Único candidato a 300 días: oro Donchian M15 (+22%). |
| 7-nov | Se instalan vectorbt, quantstats, statsmodels, scipy, skfolio y yfinance. Se bajan **5 años de M5 de Dukascopy** (XAUUSD, XAGUSD, SP500, NAS100, DJ30, Brent) con `scripts/download_dukascopy.py`. Walk-forward (elegir en 2021-23, probar en 2024-26): **el Donchian de oro no tiene ventaja**. **NAS100 Donchian M15 es el único con señal consistente.** |
| 8-nov | Fibonacci "de los profes" (estructura, cambio de carácter, entradas 38.2/50/61.8%) en H1/H4: sobreajuste, negativo fuera de muestra. Las 3 estrategias originales en 5 años de oro pierden casi todo el capital. |
| 9-nov | Arranca el paper de **NAS100 Donchian M15** y después el de **SP500 Donchian M15** para comparar. Regla del 88/88.6% de Fibonacci con cierre de cuerpo, probada en ambas lecturas: sin ventaja. Estrategias originales en índices (5 años): pierden, salvo trend_ema_adx en NAS100 (+$1,944), que no se repite en SP500. |
| 10-nov | Libros "Trading en la zona" (psicología, sin reglas) y "Acción del precio" (patrones de velas): de 1,364 combinaciones, solo el 14% da positivo fuera de muestra. Se relanza el oro en vivo (demo, balance $1,006.51). |

| 7-dic | Se recupera el proyecto en un entorno nuevo. Se revisa el indicador de TradingView "Gold Reaction Zones v4.1" del usuario: réplica en Python (`backtest/vb_grz.py`, 5 años, 1,280 combinaciones). El original pierde (−0.20 R/trade en M5 fuera de muestra). La entrada por confirmación en M15 da +0.13 R, pero depende de pocas operaciones grandes. Versión 4.2 (indicador + estrategia) en `tradingview/`; ver [tradingview/LEEME.md](../tradingview/LEEME.md). |
| 9-dic | Se pule el indicador a v4.3 con selección pre-registrada (1,080 combinaciones, elegir con 2021-25 y examinar 2026, M5/M30 y plata). Reglas nuevas: tendencia diaria a favor, invalidación en el 70%, confirmación con cierre sobre el nivel, todo en TP3. Oro M15: +0.43 R/trade, ~50 trades/año, 5 de 5 años positivos, DD 14 R. No funciona en plata ni en M5. Scripts: `backtest/vb_grz2.py`, `grz_study.py`, `grz_pick.py`, `grz_final.py`. |
| 9-dic (2) | v4.4: calculadora de lotaje (saldo, lote fijo o %, aviso en rojo), stop fijo en $ y objetivo en R fijo (regla de los maestros: $30 + 2R → 51% de aciertos, todos los años positivos en $, pero peor caída −$250 con 0.01 lote, inviable en $200 o con 0.02 en $500), panel de tendencia D1/H4/H1. Entrar en M5 con la zona de M15/M30/H1 (864 combinaciones) dio más R pero frágil (19% de aciertos, 2026 negativo sin las 2 mejores); M15 sigue siendo lo más sólido. Script: `backtest/grz_mtf.py`. |
| 9-dic (3) | v4.5 para ganar ≥ 50%: filtros de mayor temporalidad (EMA 20 semanal + precio sobre la apertura del día) con stop fijo de $30 y objetivo 1.5R. Elegido con regla pre-registrada entre 506 combinaciones (197 cumplían): 59% de aciertos (67/60/48% en A/B/C), racha máx. 4, ~25 trades/año, +$904 en 5 años con 0.01 lote, peor caída −$282. Script: `backtest/grz_daily.py`. |
| 10-dic | TradingView reproduce la v4.5 (31 ago–9 dic 2026: 12 trades, 50%, +$86 con 0.01 lote; Python: 11 trades, 55%). Scalping M5 con un trade al día (`backtest/scalp_m5.py`, 372 combinaciones: barrido asiático, ruptura del rango de apertura, retroceso a EMA20): lo único con ≥150 trades/año que pasa la regla es el retroceso a EMA20 en NY, marginal (+0.07 R, negativo con spread $0.50, 2023 negativo). Lo sólido es la ruptura del rango de apertura de NY (09:30, 30–60 min) a favor del sesgo D1+semanal+día: ~80–100 trades/año, todos los años positivos, aguanta spread $0.50. |

## Conclusión principal

Con **ejecución realista** (stops ejecutados contra máximo/mínimo y saltos de apertura) y
**5 años de datos con validación walk-forward**, ninguna estrategia de oro demostró ventaja:

| Estrategia | Oro | NAS100 | SP500 |
|---|---|---|---|
| Tendencial EMA/ADX (original) | pierde casi todo | +$1,944 (no se repite) | pierde |
| Mean-reversion OB/FVG (original) | pierde casi todo | pierde | pierde |
| Liquidez de sesión (original) | pierde casi todo | pierde | pierde |
| La caja (ny_range_breakout) | n/a | negativa con fills realistas | negativa |
| Donchian M15 | cero | **positiva modesta (+0.08 a +0.12 R/trade)** | en paper para comparar |
| RSI pullback | pista débil (+0.32 R, 93 trades) | pista débil | pista débil |
| Bollinger squeeze | cero | cero | pierde |
| Fibonacci (varias lecturas) | débil, sobreajuste | débil en H4 | ~0 |
| Patrones de velas | 14% de combinaciones positivas fuera de muestra, mediana negativa | | |

**Único candidato con respaldo moderado:** NAS100 Donchian M15, canal 96, EMA 400, stop 2 ATR y
objetivo 3R. Gana en ambos periodos y en 5 de 6 años, y ganan tanto los largos como los cortos.
Magnitud aproximada: unos 129 R en 5 años, con drawdown de unos 32 R y t≈1.3 a 1.7. Hay que
juzgarlo con al menos 50 operaciones en paper (4 a 6 semanas).

## Qué estaba corriendo al cierre (10-nov-2026, en el PC del usuario)

Todo en la **demo de Vantage**, sin dinero real:

1. **Oro en vivo (demo)**: `scripts/run_live.py`, XAUUSD M5, las 3 estrategias originales, cuenta
   26318325, balance $1,006.51. Se dejó para comparar lo real con el backtest, no porque tenga ventaja.
2. **NAS100 Donchian M15 (paper)**: `run_paper_symbol.py` con `--timeframe M15` y
   `--param donchian_breakout.*`, $3,000, tag `donch`.
3. **SP500 Donchian M15 (paper)**: mismos parámetros, $3,000.
4. **Dashboard**: `scripts/dashboard_server.py`, puerto 8000. El token está en
   `data/dashboard_token.txt` (no se sube al repo).

Avisos operativos:
- Si MT5 se reinicia o cambia de cuenta, el botón **Algo Trading** queda apagado y `run_live.py`
  se niega a arrancar hasta que se active a mano.
- No pasar de unos 5 procesos de MT5 a la vez, o salen errores `IPC timeout`.
- Vantage borra las cuentas demo después de un tiempo; si pasa, hay que crear otra y actualizar `.env`.

## Pendientes que quedaron abiertos

1. Revisar cómo le fue al paper de NAS100 y SP500 Donchian desde el 9-nov (en
   `data/journal_paper_NAS100_donch.sqlite` y su par de SP500, en el PC).
2. Decidir si se apagan las 3 estrategias originales del oro en vivo.
3. Validar la pista débil de RSI pullback con más datos.
4. Aplicar correcciones de sobreajuste (deflated Sharpe, probabilidad de backtest overfitting) a
   los barridos.
5. Seguir probando las ideas del grupo de trading con el mismo método (5 años, walk-forward, fills
   realistas).

## Qué hay en este repositorio y qué no

**Incluido:** todo el código (`src/`, `backtest/`, `scripts/`, `tests/`), la config, la documentación
y `reports/regime_validation.png`.

**No incluido** (está en `.gitignore` y se queda en el PC):
- `data/` (486 MB): históricos de Dukascopy (346 MB), journals SQLite de backtests y paper,
  resultados de barridos (`data/screen/results.csv`), logs y el token del dashboard.
- `.env` con las credenciales de MT5. Se crea copiando `.env.example`.

Para regenerar los datos de Dukascopy: `python scripts/download_dukascopy.py`.

## Cómo correrlo de nuevo

En el PC con Windows y MT5 instalado:

```bash
pip install -r requirements.txt
copy .env.example .env    # y completar MT5_LOGIN, MT5_PASSWORD, MT5_SERVER
python -m pytest tests/ -q
python scripts/run_live.py
python scripts/dashboard_server.py
```

Paper de NAS100 Donchian M15 (comando exacto que se usó; para SP500 se cambia `--symbol SP500`):

```bash
python scripts/run_paper_symbol.py --symbol NAS100 --strategies donchian_breakout --timeframe M15 --param donchian_breakout.channel_period=96 --param donchian_breakout.trend_ema=400 --param donchian_breakout.stop_atr_mult=2.0 --param donchian_breakout.reward_risk_ratio=3.0 --contract-size 1.0 --volume-min 0.1 --point-size 0.01 --starting-balance 3000 --tag donch
```

Las librerías del 7-nov (vectorbt, quantstats, statsmodels, scipy, skfolio, yfinance y
dukascopy-python) no están en `requirements.txt`; se instalan aparte si se van a usar.

En Linux o en la nube, MetaTrader5 no se puede instalar: ahí solo corren los tests (91 de 95, sin
`tests/test_mt5_executor.py`) y los backtests sobre CSV de Dukascopy.

## Otros proyectos dentro de `ClaudeCode.rar` (no incluidos acá)

- `lol-build-advisor/`: asesor de builds de League of Legends con la Live Client API (Python).
  Trae un `.env` con posibles credenciales.
- `ScreenGrabber/`: app de escritorio en C#/WPF.
