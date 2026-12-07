""""Rompe y apoya": rango armado con la volatilidad de apertura de NY, se opera el RETEST del
nivel roto (no el impulso inicial de la ruptura). Diseño 100% sin estado propio en memoria —
todo se recalcula desde el historial de velas en cada llamada, mirando la fecha de la última
vela — para que sobreviva reinicios del proceso sin perder de vista un setup a mitad de camino
(algo que en esta sesión ya demostró ser un problema real: cortes de luz).

Cada evento válido (ruptura confirmada por cuerpo + retest del nivel) genera DOS señales de
igual tamaño: una con take-profit fijo a 1:1 que se cierra sola normalmente, y otra "corredora"
sin TP que se acumula día a día hasta que aparece una señal contraria de esta misma estrategia
— ahí se cierran TODAS las corredoras abiertas en el sentido opuesto, al 100% (la lógica de ese
cierre vive en Orchestrator._close_opposite_positions, no acá)."""

from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.data.interfaces import MarketDataFeed
from src.regime.indicators import candles_to_df
from src.regime.interfaces import MarketRegime
from src.strategies.base import Signal, Strategy

_CANDLE_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60}
_NY_TZ = ZoneInfo("America/New_York")
_BROKER_AHEAD_OF_NY = timedelta(hours=7)  # hora del servidor de Vantage = hora de NY + 7h, todo el año


def _parse_hhmm(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


class NYRangeBreakoutStrategy(Strategy):
    id = "ny_range_breakout"

    def __init__(self, config: dict, symbol: str, timeframe: str):
        cfg = config["strategies"]["ny_range_breakout"]
        self._session_open = _parse_hhmm(cfg["session_open"])
        self._open_tz = ZoneInfo(cfg.get("session_tz", "America/New_York"))
        self._open_local = _parse_hhmm(cfg.get("session_open_local", "09:30"))
        self._align_backtest = cfg.get("align_backtest_to_real_open", True)
        self._minutes_before = cfg["minutes_before_open"]
        self._minutes_after = cfg["minutes_after_open"]
        self._max_lookforward_hours = cfg["max_lookforward_hours"]
        self._reward_risk_ratio = cfg["reward_risk_ratio"]
        # reparto de riesgo entre las dos mitades: no tiene por qué ser 50/50. Validado en
        # backtest (SP500, 180 días): la mitad TP 1:1 no aporta casi edge (+$8 en 120 trades,
        # básicamente empate), la corredora sola generó +$109 de los +$117 totales — de ahí
        # que el default ya no sea simétrico.
        self._tp1_risk_pct = cfg.get("tp1_risk_pct", cfg.get("risk_pct", 0.5))
        self._runner_risk_pct = cfg.get("runner_risk_pct", cfg.get("risk_pct", 0.5))
        # exit_mode="divergence_3way": en vez de UNA corredora sin TP que espera una señal
        # contraria, reparte en TRES tramos (TP1 fijo a 1:1 + dos "corredoras" que cierran cada
        # una cuando aparece divergencia de RSI en su propia temporalidad, M5 y H1) — variante
        # inspirada en un video de referencia del "rompe y apoya" (ZCoinTV), calibrada aparte por
        # backtest antes de reemplazar el modo "runner" (ver resumen-final.md).
        self._exit_mode = cfg.get("exit_mode", "runner")
        self._tp2_risk_pct = cfg.get("tp2_risk_pct", 0.25)
        self._tp3_risk_pct = cfg.get("tp3_risk_pct", 0.25)
        # si no aparece un retest dentro de esta ventana desde la ruptura, se descarta el setup
        # y no se llega a colocar el límite — evita quedar esperando horas un retest que ya no
        # tiene sentido operar (precio muy alejado del nivel roto).
        self._retest_window_minutes = cfg.get("retest_window_minutes", 30)
        self._symbol = symbol
        self._timeframe = timeframe

        total_minutes = self._minutes_before + self._minutes_after + self._max_lookforward_hours * 60
        candle_minutes = _CANDLE_MINUTES.get(timeframe, 5)
        self.min_candles = int(total_minutes / candle_minutes) + 20  # margen extra

    def is_active(self, regime: MarketRegime) -> bool:
        return True  # el filtro de horario vive en generate_signal, no depende del régimen

    def _broker_offset(self, feed: MarketDataFeed) -> timedelta:
        """MT5 entrega el tiempo de vela como epoch del RELOJ DEL SERVIDOR DEL BRÓKER, pero el
        código lo etiqueta como UTC (ver MT5DataFeed.get_candles) — así que 'now' en todo este
        archivo en realidad vive en hora del bróker, no en UTC real. Este offset (hora del
        bróker menos hora real) es lo que hace falta sumarle a la apertura real de Wall Street
        (que sí calculamos en UTC real, con su propio horario de verano) para poder compararla
        contra esas velas. En backtest (HistoricalReplayFeed) el tick es de una fecha histórica,
        así que el offset contra el reloj real de la máquina sale enorme (meses/años) — ahí se
        descarta y se cae al comportamiento legado (session_open tal cual, en hora de vela)."""
        try:
            tick_time = feed.get_tick(self._symbol).time
        except Exception:
            return timedelta(0)
        offset = tick_time - datetime.now(timezone.utc)
        if abs(offset) > timedelta(hours=14):
            return timedelta(0)
        return offset

    def _range_window(self, day: date, feed: MarketDataFeed) -> tuple[datetime, datetime]:
        broker_offset = self._broker_offset(feed)
        real_open = datetime.combine(day, self._open_local, tzinfo=self._open_tz).astimezone(timezone.utc)
        if broker_offset != timedelta(0):
            # alinea con la apertura real del mercado (con su propio horario de verano)
            # convertida a la hora del bróker, en vez de depender de un "13:20" fijo que
            # se desalinea con cada cambio de horario (el del bróker, el de EE.UU., o ambos).
            open_dt = real_open + broker_offset
        elif self._align_backtest:
            # backtest: no hay reloj real contra el cual medir el offset, pero el bróker (Vantage)
            # mantiene SIEMPRE NY+7h (cambia de horario junto con EE.UU.), así que se reconstruye
            # el offset histórico de cada fecha y la caja cae en la apertura real, no en un
            # "13:20" fijo que en verano era ~5:20am NY.
            ny_wall = real_open.astimezone(_NY_TZ).replace(tzinfo=timezone.utc)
            open_dt = real_open + (ny_wall + _BROKER_AHEAD_OF_NY - real_open)
        else:
            open_dt = datetime.combine(day, self._session_open, tzinfo=timezone.utc)
        return open_dt - timedelta(minutes=self._minutes_before), open_dt + timedelta(minutes=self._minutes_after)

    def generate_signal(self, feed: MarketDataFeed, regime: MarketRegime) -> Signal | list[Signal] | None:
        candles = feed.get_candles(self._symbol, self._timeframe, self.min_candles)
        if len(candles) < self.min_candles:
            return None

        df = candles_to_df(candles)
        now = df["time"].iloc[-1].to_pydatetime()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        range_start, range_end = self._range_window(now.date(), feed)
        if now < range_end:
            return None  # el rango de hoy todavía se está formando

        range_df = df[(df["time"] >= range_start) & (df["time"] < range_end)]
        if range_df.empty:
            return None
        range_high = float(range_df["high"].max())
        range_low = float(range_df["low"].min())

        lookforward_limit = range_end + timedelta(hours=self._max_lookforward_hours)
        if now > lookforward_limit:
            return None
        post_range = df[(df["time"] >= range_end) & (df["time"] <= now)]
        if post_range.empty:
            return None

        breakout_down = post_range[post_range["close"] < range_low]
        breakout_up = post_range[post_range["close"] > range_high]
        if breakout_down.empty and breakout_up.empty:
            return None  # todavía no rompió para ningún lado

        if not breakout_down.empty and not breakout_up.empty:
            if breakout_down["time"].iloc[0] <= breakout_up["time"].iloc[0]:
                breakout_row, direction = breakout_down.iloc[0], "short"
            else:
                breakout_row, direction = breakout_up.iloc[0], "long"
        elif not breakout_down.empty:
            breakout_row, direction = breakout_down.iloc[0], "short"
        else:
            breakout_row, direction = breakout_up.iloc[0], "long"

        # el limit del retest solo queda "activo" un rato tras la ruptura — pasada esta ventana
        # sin retest, se descarta el setup (no se coloca la orden) en vez de dejarlo esperando
        # hasta el final de max_lookforward_hours
        retest_deadline = breakout_row["time"] + timedelta(minutes=self._retest_window_minutes)
        after_breakout = post_range[(post_range["time"] > breakout_row["time"]) &
                                     (post_range["time"] <= retest_deadline)]
        if after_breakout.empty:
            return None

        retest_level = range_low if direction == "short" else range_high
        retest_hits = (
            after_breakout[after_breakout["high"] >= retest_level] if direction == "short"
            else after_breakout[after_breakout["low"] <= retest_level]
        )
        if retest_hits.empty:
            return None

        # solo dispara exactamente en la vela del PRIMER retest, nunca de nuevo después —
        # se re-deriva de la historia en cada llamada, así que esto es lo que evita repetir la
        # señal en cada ciclo posterior (no hace falta guardar estado propio)
        if retest_hits["time"].iloc[0] != df["time"].iloc[-1]:
            return None

        entry = retest_level
        stop_loss = range_high if direction == "short" else range_low
        risk_distance = abs(entry - stop_loss)
        if risk_distance <= 0:
            return None
        tp1 = entry - self._reward_risk_ratio * risk_distance if direction == "short" \
            else entry + self._reward_risk_ratio * risk_distance

        reason = (
            f"rango NY [{range_low:.2f},{range_high:.2f}] roto {'abajo' if direction == 'short' else 'arriba'} "
            f"con cuerpo (close={breakout_row['close']:.2f}), retest de {retest_level:.2f}"
        )
        group_id = f"{self.id}_{self._symbol}_{direction}_{now.isoformat()}"

        if self._exit_mode == "divergence_3way":
            return [
                Signal(self.id, self._symbol, direction, entry, stop_loss, tp1,
                       reason + " [tramo 1: TP 1:1]", regime, now, group_id=group_id,
                       risk_pct_override=self._tp1_risk_pct),
                Signal(self.id, self._symbol, direction, entry, stop_loss, None,
                       reason + " [tramo 2: cierra en divergencia RSI M5]", regime, now,
                       group_id=group_id, risk_pct_override=self._tp2_risk_pct,
                       divergence_timeframe="M5"),
                Signal(self.id, self._symbol, direction, entry, stop_loss, None,
                       reason + " [tramo 3: cierra en divergencia RSI H1]", regime, now,
                       group_id=group_id, risk_pct_override=self._tp3_risk_pct,
                       divergence_timeframe="H1"),
            ]
        return [
            Signal(self.id, self._symbol, direction, entry, stop_loss, tp1,
                   reason + " [mitad TP 1:1]", regime, now, group_id=group_id,
                   risk_pct_override=self._tp1_risk_pct),
            Signal(self.id, self._symbol, direction, entry, stop_loss, None,
                   reason + " [mitad corredora sin TP]", regime, now, group_id=group_id,
                   risk_pct_override=self._runner_risk_pct),
        ]
