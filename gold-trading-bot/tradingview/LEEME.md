# Indicador "Gold Reaction Zones" (GRZ) para TradingView

| Archivo | Para qué |
|---|---|
| `GRZ_v4.1_original.pine` | El indicador tal como llegó (referencia). |
| `GRZ_v4.5_indicador.pine` | **Versión actual** (v4.5), para operar a mano con alertas. |
| `GRZ_v4.5_estrategia.pine` | El mismo código más órdenes, para el **Probador de estrategias**. |
| `src/GRZ_template.pine` + `src/build.py` | Fuente común: se edita la plantilla y `python tradingview/src/build.py` genera los dos archivos. |

El backtest en Python está en `backtest/vb_grz.py` (réplica del indicador, 5 años de oro M5 y M15
de Dukascopy, walk-forward 2021-23 / 2024-26, ejecución realista).

## v4.5: análisis desde la tendencia diaria, para ganar más de la mitad (9-dic-2026)

**Objetivo pedido:** al menos 50% de aciertos, aunque haya que sacrificar cosas.

**Cómo se eligió** (`python backtest/grz_daily.py`): 8 medidas de tendencia de mayor temporalidad
(pendiente de la EMA diaria, EMA 20 contra EMA 50 diarias, cierre contra EMA 50 diaria, momento de
10 días, vela diaria anterior, posición en el rango de 10 días, EMA 20 semanal, precio contra la
apertura del día y H4), combinadas de a 1 y 2. Cada combinación se probó con 11 salidas, 506 en total.
**Regla fijada antes de correrlo:** aciertos ≥ 50% en 2021-23 **y** en 2024-25, ganancia positiva en
ambos y al menos 40 operaciones en cada uno. Entre las que cumplen, se elige la de mejor resultado en
su peor periodo, quitando sus 2 mejores operaciones. 197 de las 506 combinaciones cumplieron la regla,
así que el efecto no depende de una sola combinación.

**Reglas por defecto de la v4.5** (las de la v4.3 más):
- **Semanal a favor:** el cierre de ayer está sobre la EMA 20 semanal (largos) o bajo ella (cortos).
- **Día a favor:** el precio está sobre la apertura del día (largos) o bajo ella (cortos).
- **Stop fijo de $30, objetivo 1.5R ($45)**, cierre por tiempo a los 3 días.

| | v4.3 (estructural + TP3) | v4.4 maestros ($30 / 2R) | **v4.5 ($30 / 1.5R + semanal + día)** |
|---|---|---|---|
| Aciertos | 29% | 51% | **59%** |
| Aciertos 2021-23 / 2024-25 / 2026 | 30 / 28 / 28% | 63 / 45 / 45% | **67 / 60 / 48%** |
| Racha perdedora más larga | 11 | 7 | **4** |
| Operaciones por año | ~50 | ~40 | **~25 (unas 2 al mes)** |
| Total 5 años con 0.01 lote | ≈ +$990 | +$1,061 | +$904 |
| Peor caída con 0.01 lote | −$193 | −$250 | −$282 |

Por año con 0.01 lote (v4.5): 2022 +$229 (83% de aciertos) · 2023 +$60 (54%) · 2024 +$142 (62%) ·
2025 +$371 (59%) · 2026 +$103 (48%).

**Lo que se sacrificó:** la mitad de las operaciones y las ganancias grandes (el máximo es $45 por
operación con 0.01 lote). La ganancia total en dólares queda parecida.

**Advertencias:**
- En 2026, el año de prueba, los aciertos bajaron al 48%. Sigue ganando dinero, pero no llegó al
  50%. Lo realista es esperar **entre 50% y 60%**, no los 67% de 2021-23.
- La peor caída (−$282 con 0.01 lote) no es menor que la de la v4.4 aunque las rachas sean más
  cortas. Pasa porque un tercio de las operaciones se cierra por tiempo, con pérdidas o ganancias
  pequeñas que se van acumulando. **Con $500 sigue siendo 0.01 lote como máximo.**
- La alternativa "cierre de ayer contra la EMA 50 diaria" en lugar de la semanal quedó en segundo
  lugar, prácticamente empatada (59%, peor caída −$178). Está como opción en el indicador.
- Variante más conservadora: objetivo 1R ($30) → 64% de aciertos (61% en 2026), peor caída −$186,
  pero 2023 salió en −$10.
- TradingView calcula el día de forma un poco distinta según el símbolo. En XAUUSD el día empieza
  a las 17:00 de Nueva York, igual que en el backtest.

## v4.4: calculadora de lotaje, stop fijo y panel multitemporal (9-dic-2026)

### Calculadora de lotaje (grupo "💰 Gestión de riesgo")
Pones el **saldo** y eliges **lote fijo** (por ejemplo 0.01) o **% de riesgo**. En cada setup la tabla
muestra:
- **Lote**
- **Pérdida si toca el stop**, en $ y en % del saldo
- **Ganancia si toca el objetivo**

La etiqueta "▲ ENTRA" y la alerta también llevan el lote y el riesgo. Todo se pone en **rojo con
"DEMASIADO GRANDE: saltar"** si la operación arriesga más del máximo que elijas (5% por defecto).
Antes de entrar, con el stop estructural, la pérdida se muestra como "hasta $X" (el peor caso). Al
confirmar, pasa al valor exacto. Comprueba en tu bróker cuántas onzas tiene 1 lote (casi siempre
100: 0.01 lote = $1 por cada $1 de movimiento).

### Stop fijo en dólares (la regla de tus maestros)
"Tipo de stop" → **Fijo en dólares** ($30), con "Gestión de salida" → **R fijo** (2 = objetivo de $60).
La entrada y los filtros son los de la v4.3. Probado en 5 años de oro M15 con 0.01 lote
(`python backtest/grz_mtf.py fixed`):

| Año | Estructural + TP3 (v4.3) | Stop fijo $30 + 2R |
|---|---|---|
| 2022 | +$63 | +$221 |
| 2023 | +$66 | +$96 |
| 2024 | +$48 | +$92 |
| 2025 | +$125 | +$208 |
| 2026 | +$688 (una sola operación dio $449) | +$428 |
| Aciertos | 29% | **51%** |
| Racha perdedora más larga | 11 | **7** |
| 2024-26 sin las 3 mejores operaciones | +$82 | **+$549** |
| Peor caída (2025-26) | −$193 | **−$250** |

- **Stop fijo $30 + 2R:** gana la mitad de las veces y no depende de una operación de suerte. Es más
  fácil de aguantar psicológicamente. También funciona con $20 o $40 y con 3R, así que no es una
  casualidad de un solo número. Un 36% de las operaciones termina por el cierre de 3 días (ni stop ni
  objetivo).
- **Estructural + TP3:** más R por operación (+0.43 frente a +0.18) y stops más chicos cuando el
  oro está tranquilo. Sus resultados en dólares dependen mucho de pocas operaciones grandes.

**El riesgo de la regla de los maestros con este sistema:**

| Cuenta | Lote | Pérdida por stop | Peor caída histórica | Veredicto |
|---|---|---|---|---|
| $200 | 0.01 | $30 (15%) | −$250 | **Se habría quemado la cuenta** |
| $500 | 0.01 | $30 (6%) | −$250 (50%) | Sobrevive, pero es muy duro |
| $500 | 0.02 | $60 (12%) | −$500 | **Se habría quemado la cuenta** |
| $1,000 | 0.02 | $60 (6%) | −$500 (50%) | Muy agresivo |
| $1,500+ | 0.02 | $60 (≤4%) | −$500 (≤33%) | Aceptable |

### Multitemporalidad (como operan tus maestros: H4 → H1 → M15 → M5)
Probé detectar la zona Fibonacci en M15, M30 o H1 y **entrar con la vela de reacción en M5**, en
864 combinaciones (`python backtest/grz_mtf.py mtf`):
- La mejor (zona en H1, entrada en M5) da más R por operación (+0.63 R), con un stop típico de $11.
  Pero gana solo el **19%**, ha tenido rachas de **15 stops seguidos** y, sin sus 2 mejores
  operaciones por periodo, 2026 queda **negativo**. Es una ventaja frágil.
- Con la misma regla de selección, **entrar en M15 (v4.3) sigue siendo lo más sólido.**
- Filtrar también por la tendencia de H4 no mejoró el resultado (queda como opción, apagada).

Por eso el indicador trae un **panel de tendencia D1 · H4 · H1 · gráfico** para que veas la
alineación como tus maestros, pero solo filtran D1 y H1 (lo que sí aportó en las pruebas). Úsalo
en el gráfico de **15 minutos**. Si quieres afinar la entrada mirando M5, hazlo sabiendo que el
backtest no encontró que eso mejore el resultado.

### Configuraciones recomendadas
| Perfil | Tipo de stop | Gestión de salida | Lote |
|---|---|---|---|
| Por defecto (más R por operación) | Estructural | TP3 | 0.01; saltar si sale en rojo |
| Maestros (gana más seguido) | Fijo $30 | R fijo 2 | 0.01 desde $500; 0.02 desde ~$1,500 |

## v4.3: el indicador pulido (9-dic-2026)

Objetivo: pocas operaciones, de más calidad. Método para no engañarnos:
1. Se registraron los 1,808 setups de 5 años de oro M15 con sus características (sesión, barrido
   de liquidez, fuerza del impulso, OB/FVG, tendencia H4 y diaria, profundidad del retroceso,
   tamaño de la vela de reacción...).
2. Se probaron 1,080 combinaciones de reglas (`backtest/grz_study.py`) con una simulación
   secuencial idéntica al Pine (`backtest/vb_grz2.py`).
3. **Regla de selección fijada de antemano** (`backtest/grz_pick.py`): positiva en 2021-23 **y**
   en 2024-25, con al menos 40 operaciones en cada periodo, ordenada por el peor de los dos
   quitando sus 2 mejores operaciones. 2026, M5/M30 y plata se miraron después, sin tocar nada.

**Reglas que quedaron (valores por defecto del Pine):**
- Setup como antes: pivote 10, impulso de al menos 0.30%, BOS y EMA50 de H1 a favor.
- **Nuevo: a favor de la tendencia diaria** (precio sobre la EMA 20 diaria para largos, bajo ella
  para cortos).
- Zona en el 61.8%. **Nuevo: invalidación en el 70%.** Si el retroceso se hunde más antes de
  confirmar, se descarta. Las reacciones poco profundas fueron claramente mejores.
- **Entrada**: vela de reacción que supera el extremo de la anterior **y cierra de vuelta sobre el
  nivel** del 61.8%.
- Stop 0.5 ATR más allá del extremo que hizo en la zona (mínimo $0.90).
- **Toda la posición sale en TP3 (161.8%)**, sin break-even. Cierre por tiempo a los 3 días.

**Resultado (oro M15, 5 años, spread $0.30, `python backtest/grz_final.py`):**

| | v4.1 original | v4.2 | **v4.3** |
|---|---|---|---|
| R por operación | −0.22 | +0.13 | **+0.43** (t = 2.3) |
| Operaciones por año | ~150 | ~123 | **~50** (unas 4 al mes) |
| Aciertos | 24% | 23% | **29%** |
| Drawdown máximo | — | 44 R | **14 R** |
| Racha perdedora más larga | — | 27 | **11** |
| Sin las 5 mejores operaciones | — | negativo | **+0.18 R** |

Por año: 2022 +0.20 · 2023 +0.55 · 2024 +0.06 · 2025 +0.50 · 2026 +0.69 R por operación.
**Los 5 años completos salen positivos.** Con 1% de riesgo por operación serían unos +106% en
5 años sin componer, con una caída máxima de alrededor del 14%.

Sensibilidad al spread: $0.50 → +0.39 R; $0.80 → +0.27 R. Funciona con spreads normales; con
spreads muy abiertos (noticias) se come buena parte de la ventaja.

**Dónde funciona y dónde no (con las mismas reglas, sin re-optimizar):**

| Mercado | R por operación | Lectura |
|---|---|---|
| Oro M15 | **+0.43** | El objetivo. |
| Oro M30 (pivote 5, misma escala) | +0.14 | Positivo pero débil (depende de pocas operaciones). |
| Oro M5 (pivote 30, misma escala) | −0.03 | No funciona. |
| Plata M15 | −0.16 | No funciona. |

**Úsalo solo en XAUUSD de 15 minutos.**

**Advertencias honestas:**
- Se eligió la mejor de 1,080 combinaciones. Aunque 2024-25 se usó para validar, el hecho de
  que no funcione en plata ni en M5 indica que parte del resultado puede ser específico de estos
  datos. Un t de 2.3 después de probar tantas variantes no es una prueba definitiva.
- El 2026 no está 100% limpio: en la exploración inicial de características ese año se vio de
  forma agregada.
- Gana solo el 29% de las veces. La mediana de una operación es perder 1 R. Toda la ganancia
  viene de los TP3 (R:R típico de 3 a 6). Hay que aguantar rachas de 10 pérdidas seguidas
  sin cambiar nada.
- Los datos son de Dukascopy. TradingView y tu bróker tienen precios y spreads un poco
  distintos. Compruébalo en el Probador de estrategias de TradingView con su historial antes de
  confiar en él.

## Qué cambió en la v4.2

1. **Entrada por confirmación** (nueva, por defecto). En vez de una orden límite en el 61.8%,
   espera que el precio toque ese nivel y cierre una **vela de reacción** a favor. Para un largo:
   vela verde que cierra sobre el máximo de la vela anterior. Entra al cierre de esa vela y pone el
   stop más allá del extremo que hizo dentro de la zona, más un colchón de ATR. Si el precio llega
   al nivel de invalidación antes de confirmar, el setup se descarta sin pérdida. Se puede volver a
   la entrada límite original en "Tipo de entrada".
2. **Stop por defecto en el 100% del impulso con colchón de 0.5 ATR**, en vez del 88.6% exacto.
3. **Un trade activo ya no se abandona** cuando aparece otro setup. En la v4.1 se sobrescribía y
   dejaba de avisar el SL y el TP.
4. **Confluencias honestas.** Con el filtro EMA activo, el punto de "tendencia" se sumaba siempre.
   Ahora se cuenta sobre 4.
5. **Puntuación mínima** opcional para aceptar setups.
6. Si en la misma vela se tocan TP2/TP3 y el break-even, cuenta el break-even.
7. **Marca ⏱** en la vela donde el setup se confirmó de verdad. El pivote se confirma 10 velas
   después del máximo o mínimo, así que todo lo dibujado antes de esa marca **no existía en vivo**.
   Por eso el historial siempre se ve mejor de lo que fue.

## Resultados del backtest (oro, 5 años, Python)

Valores en **R por operación** (1 R = lo que se arriesga), con spread de $0.30 descontado.

**El indicador original pierde en las dos temporalidades y en los dos periodos:**

| | 2021-23 | 2024-26 (no vistos) |
|---|---|---|
| M5, valores por defecto, salida en TP1 | −0.34 R | −0.20 R (t = −4.2, pérdida significativa) |
| M15, valores por defecto, salida en TP1 | −0.26 R | −0.19 R |

De 640 combinaciones probadas por temporalidad, solo el 9% (M5) y el 42% (M15) dieron positivo
en 2024-26.

**Sobre tus dos quejas** (M5, valores por defecto):
- *"Toca el SL y después se da el movimiento"*: pasa de verdad. El 35% de los stops (39% en M15)
  llegó después al TP1. Pero alejar el stop al 100% o sumar colchón casi no cambia el resultado
  (mediana −0.069 → −0.060 R): el precio también recorre más hasta el stop nuevo.
- *"No llegó a la entrada pero reaccionó"*: el 40% de los setups llega al TP1 sin tocar el 61.8%.
  De esos, el 38% sí tocó el 38.2% y el 18% el 50%. Pero entrar más arriba tampoco gana
  (mediana −0.055 R con 38.2% y −0.049 R con 50%): se atrapan esas reacciones pero también muchos
  retrocesos que siguen de largo.

**Lo único que cambió el signo fue la entrada por confirmación, en M15:**

| M15, pivote 10, entrada 61.8%, stop 100% + 0.5 ATR, salida TP3 | Límite (original) | Confirmación |
|---|---|---|
| R por operación (5 años) | −0.066 | **+0.129** |
| 2021-23 / 2024-26 | | +0.088 / +0.154 |
| Operaciones por año | 134 | 123 |
| Aciertos | 26% | 23% |
| Drawdown máximo | 77 R | 44 R |
| Racha perdedora más larga | 19 | 27 |

Por año: 2022 −0.10, 2023 +0.27, 2024 −0.11, 2025 +0.23 y 2026 +0.32 R por operación. Ganan
tanto los largos como los cortos.

**Por qué todavía no es una ventaja demostrada:**
- **Toda la ganancia viene de muy pocas operaciones.** Las 3 mejores suman 56 R de los 79 R
  totales. Sin el 1% de operaciones más grandes (unas 6 en 5 años), el resultado es −0.02 R.
  Si te pierdes una de esas por no estar frente a la pantalla, o por deslizamiento, el resultado
  se vuelve negativo.
- Significancia baja (t ≈ 1.1). Con 640 combinaciones probadas, algo así puede salir por azar.
- Arriesgando el 1% por operación, el drawdown de 44 R es una caída de alrededor del 44%, con
  rachas de hasta 27 pérdidas seguidas. Psicológicamente es muy difícil de sostener.
- En M5 la confirmación no ayuda: queda alrededor de 0.

## Cómo usarlo en TradingView

**Indicador (operar a mano):**
1. Editor de Pine → pegar `GRZ_v4.5_indicador.pine` → Guardar → Añadir al gráfico.
2. Usarlo en **XAUUSD 15 minutos**, que es donde mejor aguantó.
3. Crear alerta → condición "GRZ v4.5" → "Cualquier llamada a la función alert()". Avisa cuando
   hay setup, cuando el precio entra a la zona, cuando confirma ("ENTRA"), y en SL/TP/BE.

**Estrategia (Probador de estrategias):**
1. Pegar `GRZ_v4.5_estrategia.pine` como script nuevo y añadirlo al gráfico de XAUUSD 15m.
2. Pestaña "Probador de estrategias". Por defecto: capital $10,000, riesgo 1% por operación,
   salida en TP3 y spread cobrado como comisión de $0.15 por onza en cada lado ($0.30 ida y
   vuelta). Si tu bróker cobra otro spread, cámbialo en Propiedades → Comisión.
3. En la configuración se puede probar Límite contra Confirmación, el stop, el colchón y la salida.
4. Ojo:
   - TradingView simula dentro de la vela con supuestos optimistas. Si tu plan lo permite, activa
     "Bar Magnifier" en Propiedades.
   - La cantidad de historia en 15m depende del plan; con poca historia el resultado dice poco.

**Recomendación:** no lo pongas con dinero real todavía. Lo razonable es seguirlo en demo o en
papel algunas semanas con la entrada por confirmación en M15, y comparar con lo que dice el
backtest: unas 10 operaciones al mes, con aciertos cerca del 23%.
