# Indicador "Gold Reaction Zones" (GRZ) para TradingView

| Archivo | Para qué |
|---|---|
| `GRZ_v4.1_original.pine` | El indicador tal como llegó (referencia). |
| `GRZ_v4.2_indicador.pine` | Versión corregida y mejorada, para operar a mano con alertas. |
| `GRZ_v4.2_estrategia.pine` | El mismo código más órdenes, para el **Probador de estrategias**. |
| `src/GRZ_v4.2_template.pine` + `src/build.py` | Fuente común: se edita la plantilla y `python tradingview/src/build.py` genera los dos archivos. |

El backtest en Python está en `backtest/vb_grz.py` (réplica del indicador, 5 años de oro M5 y M15
de Dukascopy, walk-forward 2021-23 / 2024-26, ejecución realista).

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
1. Editor de Pine → pegar `GRZ_v4.2_indicador.pine` → Guardar → Añadir al gráfico.
2. Usarlo en **XAUUSD 15 minutos**, que es donde mejor aguantó.
3. Crear alerta → condición "GRZ v4.2" → "Cualquier llamada a la función alert()". Avisa cuando
   hay setup, cuando el precio entra a la zona, cuando confirma ("ENTRA"), y en SL/TP/BE.

**Estrategia (Probador de estrategias):**
1. Pegar `GRZ_v4.2_estrategia.pine` como script nuevo y añadirlo al gráfico de XAUUSD 15m.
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
