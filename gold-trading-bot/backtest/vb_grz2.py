"""Investigación para pulir el indicador GRZ: setups con características + simulación.

Paso 1 (find_setups): recorre las velas igual que el indicador (pivotes, BOS, filtro EMA H1, OB,
FVG, rango asiático, PDH/PDL) y guarda cada setup con sus características en el momento en que
se confirma (sin mirar el futuro).
Paso 2a (sim_each): simula cada setup por separado (para explorar filtros con pandas).
Paso 2b (sim_seq): simulación secuencial idéntica al Pine v4.3: una posición a la vez, un setup
aceptado reemplaza a la orden pendiente, y los setups no aceptados se ignoran.

Ejecución realista: el precio debe pasar el nivel por el spread, gaps al precio de apertura, stop
primero si en la misma vela se tocan stop y objetivo, y en la vela de entrada solo cuenta el stop.
Resultados en R con el spread descontado."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v  # noqa: E402
from vb_grz import pivots  # noqa: E402

FVG_MAX = 20
FVG_ATR = 0.20
PSY = {"XAUUSD": 10.0, "XAGUSD": 0.25}

# columnas de la matriz de setups
S_COLS = ["t", "dir", "il", "ih", "il_b", "ih_b", "imp_pct", "imp_atr", "imp_bars", "ob", "fvg", "psy",
          "liq", "disp", "ema_dist", "h4_side", "d1_side", "atr_pct", "sweep_pd"]


def prepare(name, tf):
    df = v.load(name, tf)
    idx = df.index
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    atr = v.atr_wilder(h, l, c)
    ny = idx.tz_convert("America/New_York")
    hm = ny.hour * 100 + ny.minute
    in_asia = np.asarray((hm >= 1900) | (hm < 300))
    key = (ny + pd.Timedelta(hours=7)).normalize()
    daily = pd.DataFrame({"h": h, "l": l, "c": c, "k": key}).groupby("k").agg(h=("h", "max"), l=("l", "min"), c=("c", "last"))
    prev = daily.shift(1)
    pdh = prev["h"].reindex(key).to_numpy()
    pdl = prev["l"].reindex(key).to_numpy()
    # EMA50 H1 de la vela anterior cerrada
    cl = df["close"]
    h1 = cl.resample("60min").last().dropna()
    ema = h1.ewm(span=50, adjust=False).mean().shift(1).reindex(idx.floor("60min")).to_numpy()
    # EMA50 H4 y EMA20 diaria, también de la vela anterior cerrada
    h4 = cl.resample("240min").last().dropna()
    ema_h4 = h4.ewm(span=50, adjust=False).mean().shift(1).reindex(idx.floor("240min")).to_numpy()
    d1 = daily["c"].ewm(span=20, adjust=False).mean().shift(1)
    ema_d1 = d1.reindex(key).to_numpy()
    # percentil del ATR en las últimas 500 velas
    atr_pct = pd.Series(atr).rolling(500, min_periods=100).rank(pct=True).to_numpy()
    hour = np.asarray(ny.hour)
    dow = np.asarray(ny.dayofweek)
    return dict(df=df, o=o, h=h, l=l, c=c, atr=atr, ema=ema, ema_h4=ema_h4, ema_d1=ema_d1, in_asia=in_asia,
                pdh=pdh, pdl=pdl, atr_pct=atr_pct, hour=hour, dow=dow)


@njit(cache=True)
def find_setups(o, h, l, c, atr, ema, ema_h4, ema_d1, in_asia, pdh, pdl, atr_pct, ph, pl, k, min_move, psy_step,
                use_ema):
    n = len(o)
    rows = []
    last_ph = np.nan
    prev_ph = np.nan
    last_pl = np.nan
    prev_pl = np.nan
    p1_p = np.nan
    p1_b = -1
    p1_h = -1
    p2_p = np.nan
    p2_b = -1
    p2_h = -1
    f_top = np.zeros(FVG_MAX)
    f_bot = np.zeros(FVG_MAX)
    f_bull = np.zeros(FVG_MAX, np.bool_)
    f_done = np.ones(FVG_MAX, np.bool_)
    f_bar = np.zeros(FVG_MAX, np.int64)
    f_cnt = 0
    a_hi = np.nan
    a_lo = np.nan
    asia_hi = np.nan
    asia_lo = np.nan
    for t in range(3, n):
        if l[t] > h[t - 2] and not (l[t - 1] > h[t - 3]) and (l[t] - h[t - 2]) >= atr[t] * FVG_ATR:
            s = f_cnt % FVG_MAX
            f_top[s] = l[t]
            f_bot[s] = h[t - 2]
            f_bull[s] = True
            f_done[s] = False
            f_bar[s] = t
            f_cnt += 1
        if h[t] < l[t - 2] and not (h[t - 1] < l[t - 3]) and (l[t - 2] - h[t]) >= atr[t] * FVG_ATR:
            s = f_cnt % FVG_MAX
            f_top[s] = l[t - 2]
            f_bot[s] = h[t]
            f_bull[s] = False
            f_done[s] = False
            f_bar[s] = t
            f_cnt += 1
        for s in range(FVG_MAX):
            if not f_done[s]:
                if (f_bull[s] and l[t] <= f_bot[s]) or ((not f_bull[s]) and h[t] >= f_top[s]):
                    f_done[s] = True
        if in_asia[t] and not in_asia[t - 1]:
            a_hi = h[t]
            a_lo = l[t]
        elif in_asia[t] and not np.isnan(a_hi):
            a_hi = max(a_hi, h[t])
            a_lo = min(a_lo, l[t])
        if (not in_asia[t]) and in_asia[t - 1] and not np.isnan(a_hi):
            asia_hi = a_hi
            asia_lo = a_lo
        i = t - k
        if i < 0:
            continue
        is_ph = ph[i]
        is_pl = pl[i]
        if is_ph:
            prev_ph = last_ph
            last_ph = h[i]
        if is_pl:
            prev_pl = last_pl
            last_pl = l[i]
        if not (is_ph or is_pl):
            continue
        p1_p = p2_p
        p1_b = p2_b
        p1_h = p2_h
        if is_ph:
            p2_p = h[i]
            p2_b = i
            p2_h = 1
        else:
            p2_p = l[i]
            p2_b = i
            p2_h = 0
        if np.isnan(p1_p) or p1_h == p2_h:
            continue
        imp = abs(p2_p - p1_p) / p1_p * 100.0
        if imp < min_move:
            continue
        ema_ok_b = (not use_ema) or np.isnan(ema[t]) or c[t] > ema[t]
        ema_ok_s = (not use_ema) or np.isnan(ema[t]) or c[t] < ema[t]
        bull = (p1_h == 0) and (p2_h == 1) and (not np.isnan(prev_ph)) and p2_p > prev_ph and ema_ok_b
        bear = (p1_h == 1) and (p2_h == 0) and (not np.isnan(prev_pl)) and p2_p < prev_pl and ema_ok_s
        if not (bull or bear):
            continue
        if bull:
            il = p1_p
            il_b = p1_b
            ih = p2_p
            ih_b = p2_b
            d = 1
        else:
            ih = p1_p
            ih_b = p1_b
            il = p2_p
            il_b = p2_b
            d = -1
        rng = ih - il
        o_b = il_b if d == 1 else ih_b
        e_b = ih_b if d == 1 else il_b
        frm = max(o_b - 2, 0)
        span = min(e_b - frm, 300)
        bi = -1
        ob_t = 0.0
        ob_b = 0.0
        for q in range(span + 1):
            x = frm + q
            opp = (c[x] < o[x]) if d == 1 else (c[x] > o[x])
            if opp:
                ob_t = h[x]
                ob_b = l[x]
                bi = x
            elif bi >= 0 and ((d == 1 and c[x] > ob_t) or (d == -1 and c[x] < ob_b)):
                break
        if bi < 0:
            ob_t = max(o[o_b], c[o_b])
            ob_b = min(o[o_b], c[o_b])
        f618 = ih - 0.618 * rng if d == 1 else il + 0.618 * rng
        f786 = ih - 0.786 * rng if d == 1 else il + 0.786 * rng
        gz_top = max(f618, f786)
        gz_bot = min(f618, f786)
        conf_ob = ob_t >= gz_bot and ob_b <= gz_top
        conf_fvg = False
        disp = False
        for s in range(FVG_MAX):
            if f_cnt > 0 and f_bull[s] == (d == 1):
                if not f_done[s] and f_top[s] >= gz_bot and f_bot[s] <= gz_top:
                    conf_fvg = True
                # desplazamiento: el impulso dejó un FVG a favor
                if f_bar[s] > o_b and f_bar[s] <= e_b + 1 and (f_top[s] != 0.0 or f_bot[s] != 0.0):
                    disp = True
        conf_psy = np.floor(gz_top / psy_step) * psy_step >= gz_bot
        if d == 1:
            liq_a = not np.isnan(asia_lo) and il < asia_lo
            liq_p = not np.isnan(pdl[t]) and il < pdl[t]
        else:
            liq_a = not np.isnan(asia_hi) and ih > asia_hi
            liq_p = not np.isnan(pdh[t]) and ih > pdh[t]
        h4s = 0.0 if np.isnan(ema_h4[t]) else (1.0 if c[t] > ema_h4[t] else -1.0)
        d1s = 0.0 if np.isnan(ema_d1[t]) else (1.0 if c[t] > ema_d1[t] else -1.0)
        ed = 0.0 if np.isnan(ema[t]) else (c[t] - ema[t]) / atr[t]
        rows.append((float(t), float(d), il, ih, float(il_b), float(ih_b), imp, rng / atr[t], float(abs(ih_b - il_b)),
                     1.0 if conf_ob else 0.0, 1.0 if conf_fvg else 0.0, 1.0 if conf_psy else 0.0,
                     1.0 if (liq_a or liq_p) else 0.0, 1.0 if disp else 0.0,
                     ed * d, h4s * d, d1s * d, atr_pct[t], 1.0 if liq_p else 0.0))
    out = np.empty((len(rows), 19))
    for r in range(len(rows)):
        for j in range(19):
            out[r, j] = rows[r][j]
    return out


@njit(cache=True)
def _simulate_one(o, h, l, c, atr, t0, d, il, ih, end_pend, fe, fs, buf, mode, w1, w2, w3, be_after_tp1,
                  max_wait, spread, max_hold, min_risk_atr, fixed_sl=0.0, fixed_rr=0.0):
    """Simula un setup. fixed_sl>0: stop a esa distancia en dólares desde la entrada; fixed_rr>0: un único
    objetivo a fixed_rr veces el riesgo (en lugar de los niveles Fibonacci). Devuelve (estado, barra_entrada, barra_salida, R, profundidad, espera, riesgo_atr, cuerpo_atr).
    estado: 0 no entró, 1 stop, 2 objetivo, 3 break-even, 4 tiempo."""
    n = len(o)
    rng = ih - il
    if d == 1:
        lvl = ih - fe * rng
        inv = ih - fs * rng - buf * atr[t0]
        tp1 = ih
        tp2 = il + 1.272 * rng
        tp3 = il + 1.618 * rng
    else:
        lvl = il + fe * rng
        inv = il + fs * rng + buf * atr[t0]
        tp1 = il
        tp2 = ih - 1.272 * rng
        tp3 = ih - 1.618 * rng
    touched = False
    ext = 0.0
    deep = 0.0
    fill = -1
    px = 0.0
    sl = 0.0
    body = 0.0
    lim = min(n - 1, end_pend, t0 + max_wait)
    t = t0 + 1
    while t <= lim:
        dd = (ih - l[t]) / rng if d == 1 else (h[t] - il) / rng
        if dd > deep:
            deep = dd
        if mode == 0:
            if d == 1:
                if o[t] <= inv:
                    return 0, -1, -1, 0.0, deep, t - t0, 0.0, 0.0
                if l[t] <= lvl - spread:
                    fill = t
                    px = lvl if o[t] > lvl else o[t]
                    sl = inv
                    break
                if h[t] >= tp1:
                    return 0, -1, -1, 0.0, deep, t - t0, 0.0, 0.0
            else:
                if o[t] >= inv:
                    return 0, -1, -1, 0.0, deep, t - t0, 0.0, 0.0
                if h[t] >= lvl + spread:
                    fill = t
                    px = lvl if o[t] < lvl else o[t]
                    sl = inv
                    break
                if l[t] <= tp1:
                    return 0, -1, -1, 0.0, deep, t - t0, 0.0, 0.0
        else:
            if (d == 1 and l[t] <= inv) or (d == -1 and h[t] >= inv):
                return 0, -1, -1, 0.0, deep, t - t0, 0.0, 0.0
            if not touched and ((d == 1 and h[t] >= tp1) or (d == -1 and l[t] <= tp1)):
                return 0, -1, -1, 0.0, deep, t - t0, 0.0, 0.0
            if (d == 1 and l[t] <= lvl) or (d == -1 and h[t] >= lvl):
                if not touched:
                    touched = True
                    ext = l[t] if d == 1 else h[t]
                ext = min(ext, l[t]) if d == 1 else max(ext, h[t])
            if touched:
                ok = False
                if mode == 1:      # vela de reacción: cierra a favor y supera el extremo de la anterior
                    ok = (c[t] > o[t] and c[t] > h[t - 1]) if d == 1 else (c[t] < o[t] and c[t] < l[t - 1])
                elif mode == 2:    # envolvente a favor
                    ok = (c[t] > o[t] and c[t - 1] < o[t - 1] and c[t] >= o[t - 1] and o[t] <= c[t - 1]) if d == 1 else \
                         (c[t] < o[t] and c[t - 1] > o[t - 1] and c[t] <= o[t - 1] and o[t] >= c[t - 1])
                elif mode == 3:    # vela de reacción que además cierra de vuelta del otro lado del nivel
                    ok = (c[t] > o[t] and c[t] > h[t - 1] and c[t] > lvl) if d == 1 else \
                         (c[t] < o[t] and c[t] < l[t - 1] and c[t] < lvl)
                if ok and t + 1 < n:
                    body = abs(c[t] - o[t]) / atr[t]
                    fill = t + 1
                    px = o[t + 1]
                    sl = ext - max(buf, 0.2) * atr[t] if d == 1 else ext + max(buf, 0.2) * atr[t]
                    break
        t += 1
    if fill < 0:
        return 0, -1, -1, 0.0, deep, lim - t0, 0.0, 0.0
    if fixed_sl > 0:
        sl = px - d * fixed_sl
    risk = (px - sl) * d
    if risk < 3 * spread or risk < min_risk_atr * atr[t0] or (tp1 - px) * d <= 0:
        return 0, -1, -1, 0.0, deep, fill - t0, 0.0, 0.0
    if fixed_rr > 0:
        tp3 = px + d * fixed_rr * risk
        w1 = 0.0
        w2 = 0.0
        w3 = 1.0
    tps = (tp1, tp2, tp3)
    ws = (w1, w2, w3)
    done = np.zeros(3, np.bool_)
    real = 0.0
    be = False
    j = fill
    state = 4
    exit_px = 0.0
    while j < n:
        stop_hit = False
        if d == 1:
            if j > fill and o[j] <= sl:
                stop_hit = True
                exit_px = o[j]
            elif l[j] <= sl:
                stop_hit = True
                exit_px = sl
        else:
            if j > fill and o[j] >= sl:
                stop_hit = True
                exit_px = o[j]
            elif h[j] >= sl:
                stop_hit = True
                exit_px = sl
        if stop_hit:
            state = 3 if be else 1
            break
        if j > fill:
            for q in range(3):
                if ws[q] > 0 and not done[q] and ((d == 1 and h[j] >= tps[q]) or (d == -1 and l[j] <= tps[q])):
                    done[q] = True
                    real += ws[q] * (tps[q] - px) * d / risk
            if be_after_tp1 and done[0] and not be:
                be = True
                sl = px
            left = 0.0
            for q in range(3):
                if ws[q] > 0 and not done[q]:
                    left += ws[q]
            if left <= 1e-9:
                state = 2
                exit_px = px
                break
            if j - fill >= max_hold:
                state = 4
                exit_px = c[j]
                break
        j += 1
    if j >= n:
        j = n - 1
        exit_px = c[j]
    left = 0.0
    for q in range(3):
        if ws[q] > 0 and not done[q]:
            left += ws[q]
    r = real + left * (exit_px - px) * d / risk - spread / risk
    return state, fill, j, r, deep, fill - t0, risk / atr[t0], body


@njit(cache=True)
def sim_each(o, h, l, c, atr, S, fe, fs, buf, mode, w1, w2, w3, be_after_tp1, max_wait, spread, max_hold,
             min_risk_atr, cancel_on_next):
    m = S.shape[0]
    out = np.zeros((m, 8))
    for q in range(m):
        t0 = int(S[q, 0])
        end_pend = int(S[q + 1, 0]) if (cancel_on_next and q + 1 < m) else len(o) - 1
        st, fi, xj, r, deep, wait, risk_atr, body = _simulate_one(
            o, h, l, c, atr, t0, int(S[q, 1]), S[q, 2], S[q, 3], end_pend, fe, fs, buf, mode, w1, w2, w3,
            be_after_tp1, max_wait, spread, max_hold, min_risk_atr)
        out[q, 0] = st
        out[q, 1] = fi
        out[q, 2] = xj
        out[q, 3] = r
        out[q, 4] = deep
        out[q, 5] = wait
        out[q, 6] = risk_atr
        out[q, 7] = body
    return out


@njit(cache=True)
def sim_seq(o, h, l, c, atr, S, accept, fe, fs, buf, mode, w1, w2, w3, be_after_tp1, max_wait, spread, max_hold,
            min_risk_atr):
    t0s = np.empty(S.shape[0], np.int64)
    for q in range(S.shape[0]):
        t0s[q] = int(S[q, 0])
    return sim_seq_t0(o, h, l, c, atr, S, t0s, accept, fe, fs, buf, mode, w1, w2, w3, be_after_tp1, max_wait, spread,
                      max_hold, min_risk_atr, 0.0, 0.0)


@njit(cache=True)
def sim_seq_t0(o, h, l, c, atr, S, t0s, accept, fe, fs, buf, mode, w1, w2, w3, be_after_tp1, max_wait, spread,
               max_hold, min_risk_atr, fixed_sl, fixed_rr):
    """Como el Pine: setup aceptado mientras no hay posición -> reemplaza al pendiente; con posición abierta
    se ignora. Devuelve filas (índice_setup, barra_entrada, barra_salida, R, estado)."""
    m = S.shape[0]
    res = []
    busy_until = -1    # barra de salida de la posición abierta
    q = 0
    while q < m:
        if not accept[q] or t0s[q] < 0 or t0s[q] < busy_until:
            q += 1
            continue
        # el pendiente vive hasta el siguiente setup aceptado que llegue sin posición abierta
        nxt = q + 1
        while nxt < m and not accept[nxt]:
            nxt += 1
        end_pend = t0s[nxt] if nxt < m and t0s[nxt] >= 0 else len(o) - 1
        st, fi, xj, r, deep, wait, risk_atr, body = _simulate_one(
            o, h, l, c, atr, t0s[q], int(S[q, 1]), S[q, 2], S[q, 3], end_pend, fe, fs, buf, mode, w1, w2, w3,
            be_after_tp1, max_wait, spread, max_hold, min_risk_atr, fixed_sl, fixed_rr)
        if st > 0:
            res.append((float(q), float(fi), float(xj), r, float(st), risk_atr * atr[t0s[q]]))
            busy_until = xj + 1
        q += 1
    out = np.empty((len(res), 6))
    for i in range(len(res)):
        for j in range(6):
            out[i, j] = res[i][j]
    return out


def setups_frame(P, k=10, min_move=0.30, name="XAUUSD", use_ema=True):
    ph, pl = pivots(P["h"], P["l"], k)
    S = find_setups(P["o"], P["h"], P["l"], P["c"], P["atr"], P["ema"], P["ema_h4"], P["ema_d1"], P["in_asia"],
                    P["pdh"], P["pdl"], P["atr_pct"], ph, pl, k, min_move, PSY[name], use_ema)
    return S


def each_frame(P, S, fe=0.618, fs=1.0, buf=0.5, mode=1, tp=(0, 0, 1), be=False, max_wait=60, max_hold_days=3,
               min_risk_atr=0.0, cancel_on_next=True, name="XAUUSD", tf=15):
    E = sim_each(P["o"], P["h"], P["l"], P["c"], P["atr"], S, fe, fs, buf, mode, float(tp[0]), float(tp[1]), float(tp[2]), be, max_wait,
                 v.SPREAD[name], int(max_hold_days * 1440 / tf), min_risk_atr, cancel_on_next)
    df = pd.DataFrame(S, columns=S_COLS)
    for j, col in enumerate(["state", "fill", "exit", "R", "deep", "wait", "risk_atr", "body_atr"]):
        df[col] = E[:, j]
    idx = P["df"].index
    df["time"] = idx[df["t"].astype(int)]
    fi = df["fill"].clip(lower=0).astype(int)
    df["entry_hour"] = np.where(df["fill"] >= 0, P["hour"][fi], -1)
    df["dow"] = np.where(df["fill"] >= 0, P["dow"][fi], -1)
    df["setup_hour"] = P["hour"][df["t"].astype(int)]
    return df


def seq_frame(P, S, accept, fe=0.618, fs=1.0, buf=0.5, mode=1, tp=(0, 0, 1), be=False, max_wait=60,
              max_hold_days=3, min_risk_atr=0.0, name="XAUUSD", tf=15):
    Q = sim_seq(P["o"], P["h"], P["l"], P["c"], P["atr"], S, np.asarray(accept, np.bool_), fe, fs, buf, mode,
                float(tp[0]), float(tp[1]), float(tp[2]), be, max_wait, v.SPREAD[name], int(max_hold_days * 1440 / tf), min_risk_atr)
    idx = P["df"].index
    r = pd.Series(Q[:, 3], index=idx[Q[:, 1].astype(int)]) if len(Q) else pd.Series([], dtype=float)
    return r, Q


def mtf_frame(P_set, S, P_ex, accept, fe=0.618, fs=0.70, buf=0.5, mode=3, tp=(0, 0, 1), max_wait_min=900,
              max_hold_days=3, fixed_sl=0.0, fixed_rr=0.0, name="XAUUSD", tf_set=15, tf_ex=5):
    """Zona detectada en la temporalidad de P_set (setups S), entrada y gestión en la de P_ex.
    El setup se confirma al cierre de su vela; la búsqueda de entrada empieza en la primera vela de
    ejecución que abre después. Devuelve (Series de R indexada por la entrada, Q con columna 5 = riesgo $)."""
    conf = P_set["df"].index[S[:, 0].astype(int)] + pd.Timedelta(minutes=tf_set)
    j = P_ex["df"].index.searchsorted(conf)
    t0s = np.where(j < len(P_ex["o"]), j - 1, -1).astype(np.int64)
    Q = sim_seq_t0(P_ex["o"], P_ex["h"], P_ex["l"], P_ex["c"], P_ex["atr"], S, t0s, np.asarray(accept, np.bool_),
                   fe, fs, buf, mode, float(tp[0]), float(tp[1]), float(tp[2]), False, int(max_wait_min / tf_ex),
                   v.SPREAD[name], int(max_hold_days * 1440 / tf_ex), 0.0, float(fixed_sl), float(fixed_rr))
    idx = P_ex["df"].index
    r = pd.Series(Q[:, 3], index=idx[Q[:, 1].astype(int)]) if len(Q) else pd.Series([], dtype=float)
    return r, Q
