# Resumen final — Bot de trading multi-estrategia XAUUSD

> Estado del proyecto al cierre de esta fase de desarrollo. Complementa [spec-inicial.md](spec-inicial.md) (el plan original) con lo que efectivamente se construyó, se probó y se decidió.

## Qué se construyó

Sistema completo de las 6 capas del spec original, todas con contratos/interfaces propios y testeables por separado:

```
gold-trading-bot/
├── config/config.yaml          # todos los parámetros, nada hardcodeado
├── src/
│   ├── data/mt5_feed.py         # feed real de Vantage MT5 (velas + ticks + spread)
│   ├── regime/classifier.py     # ADX(14)/ATR(14)/Bollinger(20,2) + sesión horaria, calculados a mano
│   ├── strategies/
│   │   ├── trend_ema_adx.py           # Triple EMA 20/50/190 + ADX, pullback a EMA20
│   │   ├── mean_reversion_ob_fvg.py   # Order Blocks + FVG, filtro de mitigación, confluencia Bollinger
│   │   └── liquidity_session.py       # barridas de liquidez (ICT) en sesión Londres/NY
│   ├── risk/manager.py          # sizing por %riesgo, circuit breaker escalonado, resolución de conflictos
│   ├── execution/paper_executor.py    # cuenta virtual, SL/TP, marcado a mercado
│   ├── journal/journal.py       # SQLite, reportes por estrategia
│   └── orchestrator.py          # cablea todo, usado igual en backtest y en vivo
├── backtest/
│   ├── run_strategy_backtest.py   # una estrategia aislada
│   └── run_combined_backtest.py   # las 3 juntas, con flags de experimentación
├── scripts/run_paper.py          # paper trading en vivo contra MT5 real
└── tests/                        # 43 tests unitarios
```

## Las tres estrategias

| Estrategia | Se activa cuando | Lógica de entrada |
|---|---|---|
| Tendencial (EMA+ADX) | ADX > 25, EMAs alineadas | Pullback a EMA20 en la dirección de la tendencia |
| Mean-reversion (OB+FVG) | ADX < 20 | Rebote en zona Order Block/FVG **sin mitigar**, con toque de banda de Bollinger y R:R mínimo de 1.2 |
| Liquidez de sesión (ICT) | Sesión Londres (08-11 GMT) o NY (13:20-16 GMT) | Barrida de máximo/mínimo de referencia que revierte (stop hunt + reclamo) |

Las tres comparten cuenta, journal y risk manager, pero son módulos 100% independientes (se puede activar/desactivar cada una por config sin tocar las otras).

## Bugs reales encontrados y corregidos en el camino

1. **Circuit breaker de pérdida diaria se congelaba para siempre** — sin posiciones abiertas, el "día de referencia" nunca avanzaba, dejando el bot bloqueado indefinidamente tras un mal día. Corregido en `PaperExecutor`, con test de regresión.
2. **`HistoricalReplayFeed.advance()`** dejaba el puntero fuera de rango al terminar el histórico, rompiendo el backtest al pedir el estado final de cuenta.
3. **Lotaje mínimo del broker sobre-arriesgando en cuentas chicas** — con $250 y XAUUSD, 0.01 lotes ya implica arriesgar 3-8% en vez del 1% objetivo. El risk manager ahora rechaza el trade si el sobre-riesgo supera 1.5x el objetivo, en vez de ejecutar en silencio.
4. **Encoding de logs** — Windows usaba cp1252 y corrompía tildes/eñes; forzado UTF-8 en stdout y stderr (logging escribe a stderr por defecto).
5. **`resolve_conflicts` identificaba al "ganador" contando señales long/short en vez de mirar `signal.strategy_id`** — podía descartar la señal de la estrategia correcta en un empate. Corregido para identificar explícitamente por estrategia (`strong_trend_winner` / `strong_range_winner` en config).

## Resultados de backtest (180 días, XAUUSD M5, datos reales de Vantage)

**Aisladas** (cada estrategia sola, filtro de riesgo estricto):

| Estrategia | Trades | Win rate | PnL |
|---|---|---|---|
| Tendencial | 7 | 43% | +$5.30 |
| Mean-reversion | 73 | 33% | +$79.57 |
| Liquidez de sesión | 123 | 38% | +$52.84 |

**Combinadas** (las 3 juntas, comparten cuenta y risk manager — el sistema real):

| Capital inicial | Trades | PnL | Balance final | Drawdown máx. | ¿Se apagó? |
|---|---|---|---|---|---|
| $250 | 131 | +$53.18 | $303.18 | 15.25% | Sí, a los ~2 meses |
| **$500** | **1005** | **+$1,192.11** | **$1,692.11** | **12.10%** | **No** |

## Por qué $500 y no $250

Con $250, el lotaje mínimo del broker (0.01, ~$1/punto en XAUUSD) implica un riesgo en dólares casi fijo por trade que resulta ser 3-6% de la cuenta en vez del 1% objetivo — el sizing por % de riesgo deja de funcionar correctamente por debajo de cierto capital. Con $500 ese mismo riesgo en dólares es la mitad en términos porcentuales, mucho más cerca del 1% real, lo que se tradujo en una curva de equity notablemente más estable.

## Experimentos de "más agresivo" — todos fallaron

Se probó subir el riesgo por trade a 1.5%, sacar la estrategia más floja (tendencial) y permitir más trades simultáneos por estrategia, tanto combinados como aislados. **Ninguno mejoró el baseline**; los tres, solos o juntos, activaron el circuit breaker de -15% antes de tiempo:

| Cambio probado | PnL resultante | vs. baseline (+$1,192.11) |
|---|---|---|
| Solo riesgo 1.5% | -$74.53 | Peor |
| Solo sacar la tendencial | +$1,039.84 | Levemente peor |
| Solo más cupo simultáneo | -$78.33 | Peor |
| Los tres juntos | -$55.37 | Peor |

**Conclusión validada empíricamente:** la diversificación entre las tres estrategias independientes es lo que sostiene el resultado, no el tamaño de cada apuesta. Permitir que una misma estrategia abra varias posiciones a la vez concentra riesgo en vez de diversificarlo (mismo instrumento, misma lógica, condiciones de mercado casi idénticas).

También se probó correr sin el circuit breaker de drawdown: en esta ventana histórica específica el resultado fue mejor (+$412.66 con $250) porque el drawdown de mayo se recuperó después — pero esto **no es evidencia de que sea seguro quitar la protección**, solo muestra que este camino puntual se recuperó. El circuit breaker existe para los caminos que no se recuperan, que ningún backtest sobre historia ya conocida puede demostrar que no van a ocurrir en vivo. Se mantiene activado.

## Configuración final recomendada (ya aplicada en `config.yaml`)

- Las tres estrategias activas, sin modificaciones a su lógica de entrada/salida.
- `risk_per_trade_pct: 1.0`, sin subir.
- `max_concurrent_trades_per_strategy: 1`, sin subir.
- `max_risk_overshoot_mult: 1.5` (filtro estricto de calidad, no solo de tamaño de cuenta).
- Circuit breaker de drawdown en 5/10/15%, activado, detención manual en nivel 3.
- `paper.starting_balance: 500.0` — capital mínimo recomendado antes de operar en real.

## Cómo correr el sistema

```bash
# Tests unitarios
python -m pytest tests/ -v

# Backtest de una estrategia aislada
python backtest/run_strategy_backtest.py --strategy trend_ema_adx --days 180

# Backtest de las 3 juntas (el sistema real)
python backtest/run_combined_backtest.py --days 180 --starting-balance 500

# Paper trading en vivo contra MT5 (Ctrl+C para detener limpio)
python scripts/run_paper.py

# Dashboard web (correr en OTRA terminal, junto con run_paper.py, no en su lugar)
python scripts/dashboard_server.py
```

## Estrategia adicional descartada: `trend_zone_confluence`

Se construyó una cuarta estrategia ("confluencia tendencia + zona": exige régimen de tendencia
por ADX + alineación de EMAs + rebote en zona OB/FVG sin mitigar a favor de la tendencia, las
tres a la vez) buscando más selectividad y mejor win rate. En backtest de 180 días:

- Aislada: 127 trades, 32.3% win rate, +$52.79 — no resultó ni más selectiva ni de mejor win
  rate que las tres existentes (quedó empatada con mean-reversion, la más floja).
- Sumada a las otras 3 ($500, parámetros normales): el sistema combinado empeoró de 1005 a 191
  trades y de +$1,192.11 a +$48.52, activando el circuit breaker — mismo patrón de "capital
  compartido castiga cualquier adición" que ya se había visto con más riesgo o más cupo
  simultáneo.

**Se dejó descartada del sistema en vivo** (no está en `scripts/run_paper.py`), pero el módulo,
sus tests y su backtest aislado siguen en el repo (`src/strategies/trend_zone_confluence.py`,
`tests/test_trend_zone_confluence_strategy.py`) por si se retoma más adelante con un filtro de
zona más estricto (por ejemplo exigir OB y FVG coincidentes en el mismo lugar, en vez de
cualquiera de los dos).

## Dashboard web (`scripts/dashboard_server.py`)

Página local que muestra balance, equity, drawdown, posiciones abiertas y últimos trades, para
verlo desde el celular sin depender de ningún servicio externo (no requiere cuenta de WhatsApp
Business ni Twilio). Funciona así: `run_paper.py` escribe un snapshot (`data/live_status.json`)
en cada ciclo; `dashboard_server.py` es un servidor HTTP aparte que arma la página leyendo ese
snapshot y el journal SQLite. Se refresca solo cada 15 segundos.

Para verlo desde el celular, tiene que estar en la **misma red WiFi que la PC**. Al arrancar,
`dashboard_server.py` imprime la URL exacta (algo como `http://192.168.1.64:8000`) — esa es la
que se abre desde el navegador del celular (mandártela por WhatsApp a vos mismo es la forma más
simple de tenerla a mano). No persiste fuera de la red local ni expone nada a internet.

## Ejecutor real de MT5 (`src/execution/mt5_executor.py`)

Se construyó `MT5OrderExecutor`, implementando la misma interfaz `OrderExecutor` que
`PaperExecutor` (el resto del sistema — orchestrator, risk manager, journal — no cambió en
nada). Diferencia clave de diseño: acá el SL/TP se manda pegado a la orden y el **broker** cierra
la posición solo; el executor no simula el cierre, sino que **reconcilia** — detecta cuándo una
posición que abrimos ya no está en `positions_get()` y busca en el historial de deals cómo y a
cuánto cerró, para registrarlo en el journal (`sync_closed_positions()`).

Probado manualmente contra la cuenta demo de Vantage (`VantageMarkets-Demo`, $1,000 simulados):
apertura de orden real, lectura de estado de cuenta con mapeo correcto de `magic number` a
estrategia, cierre manual, y reconciliación de un cierre externo (simulando que el broker cerró
por SL/TP sin que el proceso lo supiera) — los tres flujos funcionaron correctamente.

`scripts/run_live.py` es el equivalente de `run_paper.py` pero con este executor. Tiene una
salvaguarda que **se niega a correr contra una cuenta real** salvo que se pase explícitamente
`--confirmo-cuenta-real`, y otra que exige que el AlgoTrading del terminal esté activado.

**Todavía no se corrió en real, ni se recomienda hacerlo pronto.** Falta: (a) validar en demo
durante un período largo (semanas, no minutos) para que aparezcan los problemas que el paper
trading no puede revelar — slippage real, rechazos del broker, reconexiones a mitad de una
operación —, y (b) decidir junto con el usuario cuándo ese período de validación es suficiente
antes de considerar capital real.

## Limitaciones conocidas / qué falta si se retoma

- Todo el backtesting corrió sobre **un único período de 180 días** (feb-ago 2026) con un mercado de oro predominantemente alcista. No se validó contra un régimen bajista sostenido ni contra una crisis de volatilidad extrema — los resultados podrían no generalizar.
- El ejecutor real está construido y probado manualmente en demo, pero no corrió todavía un período largo sin supervisión — es el paso obligatorio antes de pensar en capital real.
- El circuit breaker de nivel 3 requiere reinicio manual del proceso tras revisión — no hay todavía un mecanismo formal de "aprobar y reanudar" más allá de volver a correr el script.
- Compartir el sistema con terceros (amigos, etc.) para que operen con su propio dinero real implica que cada uno pase por su propia validación en demo — no es algo que se pueda empaquetar y entregar sin ese paso, sin importar cuán fácil sea instalarlo.

## Estrategia `ny_range_breakout` ("rompe y apoya") — expansión a índices

Nacida de una estrategia de rango de apertura (ORB) que el usuario identificó como propia de
índices, no de materias primas. Arma un rango con la volatilidad de apertura de NY, opera el
RETEST del nivel roto, y divide cada evento en dos señales: una mitad con TP fijo a 1:1, otra
"corredora" sin TP que se acumula día a día hasta que una señal contraria de la misma estrategia
cierra todas las corredoras opuestas al 100%. Cuando la mitad TP alcanza su objetivo, la
corredora hermana mueve su stop a break-even (implementado en ambos executors, real y paper).

**Validada en backtest de 180 días sobre 5 instrumentos:**

| Instrumento | Resultado ($500, reparto 30/70) | Veredicto |
|---|---|---|
| SP500 | +$149.86 (225 trades, 31.6% win) | ✅ Usar |
| NAS100 | +$123.79 (52 trades, 19.2% win) | ✅ Usar |
| US2000 | +$152.11 (235 trades, 34.9% win) → **+$217.03 con reparto 15/85** | ✅ Usar (15/85) |
| USDCAD | -$40.85 (162 trades, circuit breaker) | ❌ Descartar |
| USDJPY | -$3,012 con $20,000 de prueba (circuit breaker) | ❌ Descartar |

Los índices funcionan porque el ORB depende de una apertura real de mercado con flujo de
órdenes acumulado; el forex mayor cotiza 24/5 sin ese cierre genuino. El reparto óptimo de
riesgo entre las dos mitades es específico por instrumento (US2000 mejora con más peso en la
corredora, SP500/NAS100 no) — no hay un valor universal.

**Se probó subir el riesgo total de 1% a 5%**: los tres índices tocaron el circuit breaker: dos
dieron resultados muy buenos por un solo trade extremo cada uno (sin ese trade, negativos), uno
dio claramente negativo. Confirma el patrón de toda la sesión: más riesgo no es una mejora de
diseño, es apostar el resultado a si aparece o no una jugada extrema. Se descartó.

**Corriendo en vivo (paper trading, no MT5 real) desde el 1 de septiembre de 2026**, como tres
procesos 100% independientes (`scripts/run_paper_index.py`, uno por índice, cada uno con su
propia conexión/journal/configuración), en paralelo al sistema de oro. Dashboard extendido
(`scripts/dashboard_server.py`) para mostrar las 4 líneas en una sola página.

**Validación de margen agregada** (`AccountState.margin_free`, chequeo en `SimpleRiskManager` y
cálculo exacto vía `mt5.order_calc_margin` en `MT5OrderExecutor`) — antes el sistema no
verificaba si había margen suficiente para abrir una posición, solo el riesgo en dólares.

**Dos correcciones de comportamiento en `ny_range_breakout` (2 de septiembre de 2026):**

1. *Alineación real a Wall Street*: las velas de MT5 llegan con el timestamp del reloj del
   SERVIDOR DEL BRÓKER pero el código las etiquetaba como UTC — un desfase fijo de ~3h que hacía
   que la caja se armara 3h antes de la apertura real de NY, no en ella. Se detectó en vivo (la
   caja rompió pero nunca hubo trades) y se corrigió: `NYRangeBreakoutStrategy._range_window`
   ahora mide ese offset contra un tick reciente y recalcula la apertura real de Wall Street
   (9:30am NY, con su propio horario de verano) cada día. En backtest, sin un tick "real" con el
   que comparar, se mantiene el `session_open` fijo de la config (comportamiento legado,
   necesario para que el backtest siga siendo autoconsistente con datos históricos).
2. *Expiración del retest a 30min* (`retest_window_minutes`): si tras la ruptura no aparece un
   retest dentro de esa ventana, el setup se descarta en vez de dejar el límite esperando hasta
   las 24h de `max_lookforward_hours`. Motivado por un caso real: ruptura fuerte sin retest que
   dejaba el sistema "esperando" todo el día sin necesidad.

Backtest de verificación (180 días, mismo período, con el fix aplicado):

| Instrumento | Antes del fix | Después del fix | Cambio |
|---|---|---|---|
| SP500 | +$149.86 (225 trades, 31.6% win) | +$197.46 (191 trades, 30.9% win) | ✅ mejora (+32%) |
| NAS100 | +$123.79 (52 trades, 19.2% win) | +$131.88 (50 trades, 20.0% win) | ✅ leve mejora (+7%) |
| US2000 (15/85) | +$217.03 (235 trades, 34.9% win) | +$183.09 (172 trades, 36.6% win) | ⚠️ empeoró (-16%) |

Resultado mixto pero neto positivo: SP500 y NAS100 mejoran (el filtro de 30min descarta
retests tardíos que en la práctica eran perdedores), US2000 empeora un poco — probablemente
algunos de sus retests tardíos SÍ eran ganadores. Se decidió mantener el fix igual porque (a) es
la corrección de un bug real de reloj, no una optimización cosmética, y (b) el resultado
agregado de los 3 sube (+$512 vs +$490). Desplegado en los 3 procesos de paper trading el mismo
día.

## Exploración de forex mayor: EUR/USD (3 de septiembre de 2026)

El usuario preguntó qué estrategia usar si se quisiera operar divisas, empezando por EUR/USD.
"La caja" (`ny_range_breakout`) ya estaba descartada de entrada para forex mayor (ver más
arriba: USDCAD y USDJPY fallaron por la misma razón — cotiza 24/5 sin apertura real). Se
backtestearon en cambio las 3 estrategias genéricas validadas en oro, 180 días, EUR/USD M5,
$500 inicial, contrato 100000/lote mínimo 0.01/spread asumido 15 puntos:

| Estrategia | Resultado | Circuit breaker |
|---|---|---|
| trend_ema_adx | **-$52.90** (154 trades, ~36% win) | Sí, nivel 3 (-15%) |
| mean_reversion_ob_fvg | **-$53.49** (41 trades, parcial — proceso cortado por lentitud extrema) | No, pero negativo desde el inicio |
| liquidity_session | **-$76.63** (39 trades, parcial — proceso cortado) | Sí, nivel 3 (-15%) |

**Conclusión: ninguna de las 3 funciona en EUR/USD tal como están configuradas.** Las tres
fueron afinadas y validadas específicamente para el comportamiento de XAUUSD (rangos, ADX,
niveles de order block/FVG, sesiones de liquidez) — no hay ninguna razón para esperar que esos
mismos parámetros (stops, umbrales de ADX, ventanas Bollinger) trasladen bien a un instrumento
con volatilidad y estructura de precio distintas. Habría que re-tunear cada estrategia
específicamente para EUR/USD (no simplemente reusar los parámetros de oro) antes de considerar
operarlo en real o en paper — no se hizo en esta sesión.

Nota técnica encontrada durante esta prueba: los backtests de 180 días se vuelven
progresivamente muy lentos con el tiempo de ejecución (algunos tardaron 30-45+ min y hubo que
cortarlos antes de terminar el período completo) — resuelto, ver siguiente sección.

## Optimización de rendimiento de los backtests (10 de septiembre de 2026)

Causa raíz de la lentitud: `_wilder_smooth` (en `src/regime/indicators.py`, usado por ADX/ATR)
hacía el suavizado de Wilder con un loop de Python leyendo/escribiendo `Series.iloc[i]` de
pandas dentro del loop — cada acceso escalar por `.iloc` tiene un overhead grande, y esta
función se llama ~5 veces por vela (regime classifier corriendo cada ciclo). Sobre 180 días de
M5 (~35-37k velas) eso son cientos de millones de accesos lentos. Reescrito para operar sobre un
array de numpy dentro del loop (misma fórmula, mismo resultado — los 71 tests siguen pasando,
incluidos los de ADX/ATR) — **backtest de 180 días pasó de 30-45+ min a ~3-4 min**. Sin este fix
el barrido de calibración que sigue (24 backtests) no hubiera sido viable en una sesión.

## Barrido de calibración de `retest_window_minutes` por instrumento (10 de septiembre de 2026)

El usuario preguntó qué valor de `retest_window_minutes` convendría si se subiera desde los
30min actuales (ver arriba, sección del fix de horario) — la respuesta con los datos que había
en ese momento (solo 30min vs. sin límite) no alcanzaba para recomendar un valor intermedio, así
que se corrió el barrido completo: 8 valores (15/30/45/60/90/120/180/240 min) × 3 índices = 24
backtests, 180 días M5, $500 inicial. **Importante:** esta ventana de 180 días termina el 10 de
septiembre (hoy), no el 2 de septiembre como los números documentados más arriba — los PnL
absolutos no son comparables 1:1 entre secciones, pero la comparación *entre* valores dentro de
este barrido sí es válida (misma ventana para los 24 runs).

| Índice | 15min | 30min | 45min | 60min | 90min | 120min | 180min | 240min |
|---|---|---|---|---|---|---|---|---|
| SP500 | $277 (173) | $317 (191) | **$319 (198)** | $311 (202) | $59 ⚠️CB×66 | $59 ⚠️CB×68 | $264 (224) | $261 (228) |
| NAS100 | $15 (22) | **$131 (51)** | $123 (53) | $123 (53) | $123 (53) | $119 (54) | $119 (54) | $119 (54) |
| US2000 | $229 (172) | $245 (181) | **$292 (190)** | $285 (197) | $237 (208) | $231 (213) | $246 (215) | $227 (216) |

(PnL total, entre paréntesis n_trades; CB = veces que se disparó el circuit breaker de -15%)

Hallazgos:
- **SP500 tiene una zona de peligro real en 90-120min**, no solo subóptima — dispara el circuit
  breaker decenas de veces (algún retest tardío en ese rango específico genera una racha
  perdedora que dispara el freno de -15%). No es "cuanto más tiempo mejor da más chance", hay
  un punto medio genuinamente malo.
- **NAS100 ya estaba en su óptimo** (30min) — subir la ventana no ayuda, hace un plateau y
  después empeora levemente.
- **US2000 mejora sensiblemente subiendo a 45min** (+19.5% vs 30min: $292 vs $245).
- Todos los índices muestran el mismo patrón de fondo: más allá de cierto punto (way past el
  pico), el PnL total sigue subiendo un poco solo porque entran más trades, pero el PnL
  *promedio por trade* cae (retests cada vez más tardíos, cada vez peores) — la ganancia
  marginal por operación extra se diluye.

**Valores desplegados** (vía `--retest-window-minutes` en `scripts/run_paper_index.py`,
sobreescribe el default de `config.yaml`):

| Índice | tp1/runner | retest_window_minutes |
|---|---|---|
| SP500 | 30/70 | **45** (antes 30) |
| NAS100 | 30/70 | 30 (sin cambios) |
| US2000 | 15/85 | **45** (antes 30) |

## Experimento descartado: salida por divergencia de RSI (14 de septiembre de 2026)

El usuario compartió un video de referencia ("Estrategia de Aperturas", ZCoinTV) sobre la misma
estrategia de caja, que reparte la toma de ganancias en 3 tramos en vez de 2: TP1 (50%) a 1:1
igual que nosotros, TP2 (25%) cierra cuando aparece divergencia de RSI en M5, TP3 (25%) cuando
aparece divergencia de RSI en H1 — en vez de nuestra única "corredora" que espera una señal
contraria de la misma estrategia.

Se implementó como modo alternativo (`exit_mode: "divergence_3way"`, sin tocar el default
`"runner"` que sigue corriendo en vivo) para poder comparar de forma justa:
- `compute_rsi` (Wilder) y `detect_rsi_divergence` en `src/regime/indicators.py` — detección de
  pivotes de precio confirmados (no repinta, no mira al futuro) comparados contra el RSI en ese
  mismo punto, sin caja negra.
- `HistoricalReplayFeed` extendido para resamplear M5→H1 sobre la marcha (necesario para poder
  backtestear el tramo H1, que antes no existía en el feed de replay).
- Bug real encontrado y corregido de paso: `_wilder_smooth` usaba `np.sum()` en vez de
  `np.nansum()` — no afectaba a ADX/ATR (su primer valor nunca es NaN) pero rompía el RSI por
  completo (todo NaN), ya que el primer valor de `gain`/`loss` sí es NaN (viene de `.diff()`).
- Otro bug real encontrado: `_move_sibling_runner_to_breakeven` (en `PaperExecutor` y
  `MT5OrderExecutor`) solo movía a break-even a UNA corredora hermana (`next()` sobre la lista),
  pero con 3 tramos hay DOS corredoras sin TP por evento — corregido para mover a todas.

Backtest de 180 días, mismos retest_window_minutes ya calibrados por instrumento:

| Índice | `runner` (actual) | `divergence_3way` | Veredicto |
|---|---|---|---|
| SP500 | +$319.29 (198 trades) | +$56.45 (254 trades) | ❌ 82% peor |
| NAS100 | +$131 (51 trades) | -$1.97 (1 trade — reparto 25/25 muy fino para el lotaje mínimo con $500) | ❌ descartado |
| US2000 | +$292.44 (190 trades) | +$75.52 (295 trades) | ❌ 74% peor |

**Conclusión: se descarta, no se despliega.** El modo `divergence_3way` genera más trades pero
con un PnL promedio mucho menor por operación (~$0.22-0.26 vs ~$1.5+ del modo `runner`) — la
divergencia de RSI dispara demasiado seguido y corta movimientos que todavía tenían recorrido.
La corredora que espera una señal contraria genuina de la misma estrategia (evento poco
frecuente pero de alta calidad) sigue siendo la mejor salida encontrada hasta ahora. El código
del modo alternativo queda en el repo (probado, sin bugs, con tests) por si en el futuro vale la
pena retomarlo con otros parámetros de RSI/pivote, pero no está activo en ningún proceso en vivo.

## Hallazgo: los backtests de la caja usaban una hora equivocada (21 de octubre de 2026)

Las velas de MT5 vienen en hora del servidor del bróker (Vantage = hora de NY + 7h, todo el año).
En backtest, `NYRangeBreakoutStrategy` usaba el `session_open: "13:20"` fijo como hora de vela, lo
que arma la caja a las ~5:20-6:50am de NY, NO en la apertura de Wall Street (9:30am NY = 16:30 de
vela). En vivo sí se alineaba a las 9:30 reales. Por eso toda la calibración anterior (reparto
30/70, `retest_window_minutes`, los +$319 de SP500, etc.) se midió con una caja pre-mercado y no
validaba lo que corría en vivo.

**Corrección:** el backtest reconstruye el offset histórico (NY+7h) y alinea la caja a la apertura
real. Nuevos parámetros por instrumento: `session_tz`, `session_open_local`,
`align_backtest_to_real_open` (false reproduce el comportamiento viejo). Flags del backtest:
`--session-tz`, `--session-open-local`, `--legacy-session`, `--tag`. Tests: 86 en verde.

**Resultado con la caja en la apertura real (9:30 NY), 180-300 días:** SP500 y US2000 pierden
(-6% / -11%), NAS100 casi no opera, índices europeos en su apertura local pierden (GER40, FRA40,
EU50, UK100). La caja "de verdad" no tiene ventaja en estos datos.

**Barrido de la hora de apertura de la caja (300 días, M5, 30/70, retest 45, resultado en % del
capital inicial, partido por mitades de calendario):**

| Instrumento | Mejor zona (hora NY) | Retorno | Max DD | Ambas mitades + |
|---|---|---|---|---|
| US2000 | 06:20 a 08:00 (todas) | +35% a +110% | 9-13% | Sí |
| SP500 | 05:00 a 06:20 | +22% a +46% | 10-14% | Sí |
| NAS100 ($3000) | 05:00 y 08:00 | +45% a +48% | 9% | Sí (06:20 no) |
| DJ30 ($3000) | 06:20 | +20% | 13% | Sí, pero vecinos no |
| CL-OIL | 08:00 | +88% | 13% | Sí, pero vecinos negativos (frágil) |
| GER40/FRA40/EU50/UK100 | ninguna | negativo o inconsistente | | No |

Salvedades: un solo año de datos y un solo régimen; la ganancia depende de pocas corredoras
grandes (los 3 mejores trades pesan 40-165% del total); la zona buena parece un rango de horas
(señal más creíble que un pico aislado), pero sigue siendo un barrido sobre los mismos datos.
Pendiente antes de dinero real: paper trading en vivo con la caja pre-mercado y recalibrar
reparto/retest sobre la caja correcta.

## Evaluación completa del sistema (22 de octubre de 2026)

La cuenta demo anterior caducó (Vantage borra las demos); se creó una nueva (26318325, $1,000).
Tras cambiar de cuenta el AlgoTrading del terminal queda APAGADO y hay que activarlo a mano en MT5
(botón "Algo Trading"); `scripts/run_live.py` se niega a arrancar sin eso. El historial M5 de MT5
llega hasta ~300 días.

**Oro (3 estrategias reales, 180 días):** $500 con freno +53% (el freno de -15% lo paró el 13 de
julio); $1000 sin freno +177% pero con drawdown máximo de 35%. Liquidez de sesión y mean-reversion
aportan; la tendencial queda en cero. El freno se mantiene: el resultado sin freno es de un solo
camino ya conocido y no demuestra que sea seguro quitarlo.

**Calibración de la caja pre-mercado (300 días):** mover retest (30/45/60) o reparto (30/70 vs
15/85) casi no cambia el resultado en SP500 (+34% a +51%) ni NAS100 (+34% a +49%): meseta, no hay
mucho que afinar. US2000 mejora con 15/85 (+142% vs +110%), consistente con lo visto antes.

**Estrategias de oro en otros activos:** mean_reversion_ob_fvg en NAS100 es el único candidato
sólido: 300 días, +162%, drawdown 8%, positivo en ambas mitades (+44% / +117%), los 3 mejores
trades pesan 36%. Tendencial en NAS100 y CL-OIL (+30%/+34% a 180d) NO aguanta 300 días (-14%/-12%,
el freno las para en febrero); mean_reversion en CL-OIL +17% marginal; liquidez de sesión y todo en
plata (XAGUSD) negativo.

**En paper desde el 22-oct-2026** (`scripts/run_paper_index.py` y `scripts/run_paper_symbol.py`):
caja en apertura real SP500/NAS100/US2000 ($500, versión anterior) en paralelo con la caja
pre-mercado (`--tag pre`: SP500 06:20, US2000 07:00, NAS100 05:00 NY) y mean_reversion en NAS100
(`--tag mr`, $3000). Gold en vivo queda pendiente de activar AlgoTrading.

## Barrido multi-activo (22 de octubre de 2026)

`backtest/screen.py`: 27 activos cotizados en USD x 6 pruebas (tendencial, mean-reversion, liquidez
de sesión, caja a 05:00/07:00/09:30 NY), 300 días, $5000, spread típico medido del historial. Filtro:
>=80 trades, retorno >10%, ambas mitades positivas, DD <20%, top-3 trades <70% del total, el freno no
paró el bot antes del final. Resultados en `data/screen/results.csv`. No incluye índices en
JPY/EUR/AUD ni cruces de divisas (el backtest asume P&L en USD).

**Pasan 8 de 162 (5%; con tantas pruebas algunas pasan por azar, por eso se mira la consistencia
con las horas vecinas):**

| Activo | Estrategia | Retorno | DD | Credibilidad |
|---|---|---|---|---|
| XAUUSD | liquidity_session | +360% | 14% | Alta (ya validada antes, en vivo) |
| NAS100 | mean_reversion | +172% | 8% | Alta (300d, ambas mitades, paper) |
| US2000 | caja 07:00 | +116% | 12% | Alta (06:20-08:00 todas positivas) |
| XAUUSD | mean_reversion | +82% | 11% | Alta (ya validada, en vivo) |
| SP500 | caja 05:00 | +45% | 10% | Media (05:00-06:20 positivas, 07:00 no) |
| NAS100 | caja 05:00 | +44% | 11% | Media-alta (07:00 también +43%) |
| EURUSD | caja 09:30 | +44% | 8% | Baja (las otras horas no) |
| UKOUSD | caja 05:00 | +29% | 9% | Baja (07:00 +6%, 09:30 -1%) |

Casi-aprobados y notables: COIN.24H caja (+58%/+77% a 05:00/07:00) y MSFT.24H caja (+19/+32/+18% en
las tres horas) son consistentes entre horas pero concentrados en pocos trades (posible efecto de la
tendencia alcista de las acciones en la ventana). Descartados: SOL/XRP/LTC, NG-C, CHINA50, TSLA,
NVIDIA, divisas menores (GBP/AUD/NZD), todo lo de tendencial salvo oro.

**En paper desde el 22-oct (tag `scr`, $5000, 0.3/0.7, retest 45):** COIN.24H y MSFT.24H a 07:00 NY,
UKOUSD a 05:00, EURUSD, XAGUSD y ETHUSD a 09:30. Los 4 últimos son experimentos de baja credibilidad
para validación hacia adelante; no se les debe dar dinero real sin semanas de paper.

## Hallazgo crítico: el backtest era optimista con los stops (23 de octubre de 2026)

El simulador revisaba SL/TP solo contra el CIERRE de cada vela M5 y salía siempre al precio exacto
del stop. Dos errores: (1) una mecha que tocaba el stop y volvía no cerraba la operación (en real
sí); (2) un salto más allá del stop (apertura del lunes, noticia) se cerraba al precio del stop en
vez de al de apertura (en real, un stop es una orden a mercado y se ejecuta donde está el precio).

**Corrección:** `PaperExecutor._check_with_bar` (backtest) ejecuta contra máximo/mínimo y saltos de
apertura, y si en una misma vela se tocan stop y objetivo asume el stop primero. En paper en vivo se
sale al precio del tick, no al del SL. `--legacy-fills` reproduce el modelo viejo para comparar.

**Re-simulación con el modelo realista (300 días, $5000) — ningún candidato sobrevive:**

| Sistema | Modelo viejo | Realista |
|---|---|---|
| Oro liquidez de sesión | +360% | -5% (freno a los pocos meses) |
| NAS100 mean-reversion | +172% | -13% |
| US2000 caja 07:00 | +116% | -7% |
| Oro mean-reversion | +82% | -5% |
| SP500 caja 05:00 | +45% | -4% |

Causa principal: stops muy ajustados frente al ruido de una vela M5 (en oro liquidez el 27% de las
operaciones cierra en la vela siguiente; en NAS100 mean-reversion el 50%). El oro en vivo (7
operaciones reales, casi plano, una de liquidez cerrada en 90 s) es coherente con el modelo
realista, no con el viejo. Además, toda la ganancia de la caja venía de corredoras mantenidas
durante fines de semana.

**Pendiente (lunes):** (1) confirmar que `--legacy-fills` sobre el código actual reproduce el +360%
(para asegurar que la diferencia es solo el modelo de ejecución); (2) barrido de las estrategias
genéricas (`src/strategies/generic.py`: donchian_breakout, rsi_pullback, bb_squeeze_breakout, M5 y
M15) con el modelo realista — usan stops de 1.5-2 ATR, deberían sufrir menos; correr con <=5 en
paralelo (con 10-12 MT5 da 'IPC timeout'); (3) decidir qué hacer con el oro en vivo y los paper,
cuyas estrategias no tienen ventaja demostrada bajo ejecución realista.
