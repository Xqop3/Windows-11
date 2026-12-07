# Spec inicial — Bot de trading multi-estrategia XAUUSD

> Documento de contexto guardado el 2026-08-22, tal como fue definido por el usuario al iniciar el proyecto. Sirve de referencia cuando se retome el trabajo después de tiempo sin tocarlo.

## Objetivo
Bot de trading algorítmico profesional para XAUUSD (oro/USD) en MT5 (Vantage), con Python. Sistema de múltiples estrategias independientes operando en paralelo, cada una activándose solo cuando las condiciones de mercado le son favorables. Ninguna IA decide en tiempo real qué operar — activación por reglas cuantitativas deterministas.

## Arquitectura (capas, en orden de dependencia)

1. **Capa de datos** — feed en tiempo real de precio, velas en M1/M5/M15 y spread, tras interfaz limpia agnóstica de broker/fuente.
2. **Capa de régimen de mercado** — clasifica el estado del mercado con ADX(14) (umbral 25: <20 rango claro, 20-25 zona de transición sin entradas direccionales, >25 tendencia confirmada), ATR para volatilidad relativa, Bollinger (20,2) para compresión/expansión. Expone `get_regime()` → `{tendencia: bool, adx: float, volatilidad: 'alta'|'media'|'baja', sesion: str}`. No decide qué estrategia operar, solo describe.
3. **Capa de estrategias** — módulos 100% independientes, cada uno con: condición de activación propia, lógica de entrada/salida propia, sizing propio dentro del % de riesgo asignado, añadible/removible sin tocar otras estrategias.
   - **Tendencial** (Triple EMA 20/50/190 + ADX): activa con ADX>25 y EMAs alineadas (20>50>190 largos, invertido cortos). Entra en pullback a EMA20, no en el impulso inicial.
   - **Mean-reversion / Order Blocks + FVG**: activa con ADX<20 (lateral confirmado). Rebotes desde OB/FVG con confluencia de Bollinger (banda inferior/superior).
   - **Liquidez de sesión (ICT-style)**: solo en ventanas Londres 08:00-11:00 GMT y NY 13:20-16:00 GMT (gold fixing incluido). Busca stop hunts sobre máx/mín de sesión previos antes de entrar a favor del movimiento posterior.
4. **Capa de gestión de riesgo** — transversal, veto sobre todas las estrategias:
   - Riesgo por trade: 1% del capital (0.5% opción más conservadora).
   - Límite de pérdida diaria: 2-3% — corta todas las estrategias el resto del día.
   - Circuit breaker de drawdown escalonado: 75% tamaño en -5% DD, 50% en -10% DD, detención total en -15% DD hasta revisión manual (no automática).
   - Resolución de conflicto entre señales opuestas simultáneas (regla a definir: prioridad por timeframe u otra).
   - Máximo de trades simultáneos por estrategia y en total.
5. **Capa de ejecución** — conexión al broker, slippage, spread máximo antes de entrar, reintentos ante fallos de conexión.
6. **Capa de journaling/análisis** — cada trade registrado con: estrategia origen, régimen de mercado, resultado (pips y USD), duración. Reportes por estrategia para comparar rendimiento en vivo vs backtest.

## Reglas de diseño
- Módulos desacoplados: comunicación entre capas por interfaces claras, testeables por separado.
- Configuración externa (.env o .yaml): riesgo %, umbrales ADX, horarios de sesión, etc. — nunca hardcodeado.
- Nada de caja negra: toda decisión (por qué entró, por qué no) queda loggeada de forma legible.
- Backtesting por estrategia individual, aislado del resto del sistema.
- Modo paper trading obligatorio, idéntico en lógica al modo real.

## Contexto de la cuenta
Cuenta real pequeña (~$250 USD). Riesgo conservador por defecto y fácil de ajustar. 1% por trade ≈ $2.50 → lotaje mínimo. Prioridad inicial: validar la lógica del sistema, no el dinero, durante los primeros meses.

## Contexto del usuario
Experiencia previa con MT5 en Python (bot EMA+RSI adaptativo con ADX para elegir entre tendencia/choppy, MAGIC numbers para separar posiciones). Nivel intermedio/avanzado — no requiere explicaciones básicas de trading. Windows.

## Plan de trabajo acordado
1. Proponer estructura de carpetas y contratos/interfaces entre capas antes de escribir lógica de trading. Esperar aprobación.
2. Construir capa de datos + régimen de mercado primero, con datos históricos, y validar clasificación de régimen contra un período de mercado conocido.
3. Una sola estrategia de punta a punta: datos → régimen → estrategia → riesgo → ejecución simulada → journal. Debe funcionar limpio antes de tocar la segunda estrategia.
4. Añadir segunda y tercera estrategia siguiendo el mismo patrón.

## Fuentes / justificación de parámetros
- ADX 25 umbral tendencia/rango: estándar Wilder, confirmado en múltiples fuentes de trading algorítmico. <20 rango claro, >25 tendencia confirmada, 20-25 zona gris.
- Triple EMA 20/50/190: combinación común en oro para separar tendencia corto/medio/largo plazo (adaptable a M15/H1).
- Riesgo 1% por trade, 2-3% pérdida diaria máxima: estándar de prop firms — con 1%, una racha de 5-6 pérdidas cuesta 5-6% DD, recuperable en semanas; con 3-4%, la misma racha deja 20%+ DD.
- Ventanas Londres/NY para estrategia de liquidez: horas de mayor volumen/volatilidad en oro, especialmente el overlap, donde los movimientos de liquidez/ICT son más fiables.
