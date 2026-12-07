"""Backtest del indicador de TradingView "Gold Reaction Zones v4.1" (GRZ) con 5 años de Dukascopy.

Réplica de la lógica del Pine (pivotes, BOS, filtro EMA50 de H1, Order Block, FVG, rango asiático,
PDH/PDL, números psicológicos, puntuación de confluencias y la máquina de estados entrada/SL/TP),
más variantes que apuntan a dos quejas concretas al usarlo:
  * "toca el SL y después se da el movimiento": stop más lejos (100% del impulso, colchón ATR) o
    entrada con confirmación (esperar una vela de reacción en la zona en vez de una orden límite).
  * "el precio no llegó a la entrada pero sí reaccionó": entradas más altas (38.2% / 50%).

Diferencias deliberadas con el Pine (correcciones, ver docs/grz-indicador.md):
  * Un trade activo no se abandona cuando aparece otro setup (el Pine lo sobrescribe).
  * Ejecución realista: hace falta que el precio pase el nivel por el spread, gaps al precio de
    apertura, stop primero si en la misma vela se tocan stop y objetivo, y en la vela de entrada solo
    cuenta el stop.

Resultados en múltiplos de R por operación, con spread descontado. Walk-forward: se elige con
2021-2023 (IS) y se mide en 2024-2026 (OOS), que no se usó para elegir.
Uso: python backtest/vb_grz.py [--tf 5 15]"""
import argparse
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vb_donchian as v  # noqa: E402  (load, atr_wilder, stats_of, SPREAD, DATA)

NAME = "XAUUSD"
PSY_STEP = 10.0
FVG_MAX = 20
FVG_ATR = 0.20
TP_NAMES = {0: "TP1", 1: "TP2", 2: "TP3", 3: "1/3 cada TP + BE", 4: "1/2 TP1 + 1/2 TP2 + BE"}


@njit(cache=True)
def pivots(h, l, k):
    """Como ta.pivothigh/ta.pivotlow(k, k): extremo estricto, se confirma k velas después."""
    n = len(h)
    ph = np.zeros(n, np.bool_)
    pl = np.zeros(n, np.bool_)
    for i in range(k, n - k):
        okh = True
        okl = True
        for j in range(1, k + 1):
            if h[i - j] >= h[i] or h[i + j] >= h[i]:
                okh = False
            if l[i - j] <= l[i] or l[i + j] <= l[i]:
                okl = False
        ph[i] = okh
        pl[i] = okl
    return ph, pl


@njit(cache=True)
def run_grz(o, h, l, c, atr, ema, in_asia, pdh, pdl, ph, pl, k, min_move, fe, fs, sl_buf,
            conf_mode, min_score, tp_mode, max_wait, spread, max_hold, min_risk_atr=0.0):
    n = len(o)
    out_i = []
    out_r = []
    out_why = []      # 1 stop, 2 objetivo final, 3 break-even, 4 tiempo
    out_score = []
    # diagnósticos
    d_sl_then_tp1 = 0  # trades que tocaron el stop y luego el precio llegó al TP1 (en <=100 velas)
    d_n_sl = 0
    d_missed = 0       # setups que llegaron al TP1 sin tocar la entrada (perdidos)
    d_missed_382 = 0   # ... de esos, cuántos sí retrocedieron al 38.2%
    d_missed_500 = 0
    d_setups = 0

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
    f_cnt = 0

    a_hi = np.nan
    a_lo = np.nan
    asia_hi = np.nan
    asia_lo = np.nan

    # orden pendiente
    pend = False
    pd_dir = 0
    pd_entry = 0.0
    pd_sl = 0.0
    pd_tp1 = 0.0
    pd_tp2 = 0.0
    pd_tp3 = 0.0
    pd_bar = 0
    pd_H = 0.0
    pd_L = 0.0
    pd_touch = False
    pd_ext = 0.0      # extremo desde que tocó la zona (modo confirmación)
    pd_deep = 0.0     # retroceso máximo alcanzado (para diagnóstico)
    pd_score = 0
    go_next = False   # modo confirmación: entrar en la apertura de la vela siguiente

    # posición
    pos = False
    ps_dir = 0
    ps_px = 0.0
    ps_sl = 0.0
    ps_risk = 0.0
    ps_fill = 0
    ps_t = np.zeros(3)
    ps_w = np.zeros(3)
    ps_done = np.zeros(3, np.bool_)
    ps_real = 0.0
    ps_be = False
    ps_score = 0

    for t in range(2, n):
        # ---------------- 1) gestionar orden pendiente / posición con la vela t ----------------
        if go_next and pend:
            go_next = False
            d = pd_dir
            px = o[t] + d * spread * 0.0
            sl = pd_ext - d * max(sl_buf, 0.2) * atr[t - 1]
            risk = (px - sl) * d
            tp_first = pd_tp1
            if risk >= 3 * spread and risk >= min_risk_atr * atr[t - 1] and (tp_first - px) * d > 0:
                pos = True
                ps_dir = d
                ps_px = px
                ps_sl = sl
                ps_risk = risk
                ps_fill = t
                ps_real = 0.0
                ps_be = False
                ps_score = pd_score
                ps_t[0] = pd_tp1
                ps_t[1] = pd_tp2
                ps_t[2] = pd_tp3
                ps_done[:] = False
            pend = False

        if pend and not pos:
            d = pd_dir
            rng = pd_H - pd_L
            # profundidad del retroceso alcanzada (diagnóstico)
            if d == 1:
                deep = (pd_H - l[t]) / rng
            else:
                deep = (h[t] - pd_L) / rng
            if deep > pd_deep:
                pd_deep = deep
            filled = False
            if conf_mode == 0:
                if d == 1:
                    if o[t] <= pd_sl:
                        pend = False
                    elif l[t] <= pd_entry - spread:
                        filled = True
                        px = pd_entry if o[t] > pd_entry else o[t]
                    elif h[t] >= pd_tp1:
                        pend = False
                        d_missed += 1
                        if pd_deep >= 0.382:
                            d_missed_382 += 1
                        if pd_deep >= 0.5:
                            d_missed_500 += 1
                else:
                    if o[t] >= pd_sl:
                        pend = False
                    elif h[t] >= pd_entry + spread:
                        filled = True
                        px = pd_entry if o[t] < pd_entry else o[t]
                    elif l[t] <= pd_tp1:
                        pend = False
                        d_missed += 1
                        if pd_deep >= 0.382:
                            d_missed_382 += 1
                        if pd_deep >= 0.5:
                            d_missed_500 += 1
                if filled:
                    risk = (px - pd_sl) * d
                    if risk >= 3 * spread and risk >= min_risk_atr * atr[t - 1]:
                        pos = True
                        ps_dir = d
                        ps_px = px
                        ps_sl = pd_sl
                        ps_risk = risk
                        ps_fill = t
                        ps_real = 0.0
                        ps_be = False
                        ps_score = pd_score
                        ps_t[0] = pd_tp1
                        ps_t[1] = pd_tp2
                        ps_t[2] = pd_tp3
                        ps_done[:] = False
                    pend = False
            else:
                # modo confirmación: tocar la zona y esperar una vela de reacción
                if d == 1:
                    if l[t] <= pd_sl:
                        pend = False
                    elif not pd_touch and h[t] >= pd_tp1:
                        pend = False
                        d_missed += 1
                    else:
                        if l[t] <= pd_entry:
                            if not pd_touch:
                                pd_touch = True
                                pd_ext = l[t]
                            pd_ext = min(pd_ext, l[t])
                        if pd_touch and c[t] > o[t] and c[t] > h[t - 1]:
                            go_next = True
                else:
                    if h[t] >= pd_sl:
                        pend = False
                    elif not pd_touch and l[t] <= pd_tp1:
                        pend = False
                        d_missed += 1
                    else:
                        if h[t] >= pd_entry:
                            if not pd_touch:
                                pd_touch = True
                                pd_ext = h[t]
                            pd_ext = max(pd_ext, h[t])
                        if pd_touch and c[t] < o[t] and c[t] < l[t - 1]:
                            go_next = True
            if pend and not go_next and max_wait > 0 and t - pd_bar >= max_wait:
                pend = False

        if pos:
            d = ps_dir
            exit_all = False
            why = 0
            px_exit = 0.0
            if d == 1:
                if t > ps_fill and o[t] <= ps_sl:
                    exit_all = True
                    px_exit = o[t]
                elif l[t] <= ps_sl:
                    exit_all = True
                    px_exit = ps_sl
            else:
                if t > ps_fill and o[t] >= ps_sl:
                    exit_all = True
                    px_exit = o[t]
                elif h[t] >= ps_sl:
                    exit_all = True
                    px_exit = ps_sl
            if exit_all:
                why = 3 if ps_be else 1
            elif t > ps_fill:
                hit_any = False
                for q in range(3):
                    if ps_w[q] > 0 and not ps_done[q]:
                        if (d == 1 and h[t] >= ps_t[q]) or (d == -1 and l[t] <= ps_t[q]):
                            ps_done[q] = True
                            ps_real += ps_w[q] * (ps_t[q] - ps_px) * d / ps_risk
                            hit_any = True
                if hit_any and ps_done[0] and tp_mode >= 3 and not ps_be:
                    ps_be = True
                    ps_sl = ps_px
                left = 0.0
                for q in range(3):
                    if ps_w[q] > 0 and not ps_done[q]:
                        left += ps_w[q]
                if left <= 1e-9:
                    exit_all = True
                    why = 2
                    px_exit = ps_px  # nada pendiente
                elif t - ps_fill >= max_hold:
                    exit_all = True
                    why = 4
                    px_exit = c[t]
            if exit_all:
                left = 0.0
                for q in range(3):
                    if ps_w[q] > 0 and not ps_done[q]:
                        left += ps_w[q]
                r = ps_real + left * (px_exit - ps_px) * d / ps_risk - spread / ps_risk
                out_i.append(ps_fill)
                out_r.append(r)
                out_why.append(why)
                out_score.append(ps_score)
                if why == 1:
                    d_n_sl += 1
                    for j in range(t + 1, min(n, t + 101)):
                        if (d == 1 and h[j] >= ps_t[0]) or (d == -1 and l[j] <= ps_t[0]):
                            d_sl_then_tp1 += 1
                            break
                pos = False

        # ---------------- 2) cierre de la vela t: actualizar estado del indicador ----------------
        # FVG nuevos
        bull_fvg = l[t] > h[t - 2]
        bear_fvg = h[t] < l[t - 2]
        bull_prev = t >= 3 and l[t - 1] > h[t - 3]
        bear_prev = t >= 3 and h[t - 1] < l[t - 3]
        if bull_fvg and not bull_prev and (l[t] - h[t - 2]) >= atr[t] * FVG_ATR:
            s = f_cnt % FVG_MAX
            f_top[s] = l[t]
            f_bot[s] = h[t - 2]
            f_bull[s] = True
            f_done[s] = False
            f_cnt += 1
        if bear_fvg and not bear_prev and (l[t - 2] - h[t]) >= atr[t] * FVG_ATR:
            s = f_cnt % FVG_MAX
            f_top[s] = l[t - 2]
            f_bot[s] = h[t]
            f_bull[s] = False
            f_done[s] = False
            f_cnt += 1
        for s in range(FVG_MAX):
            if not f_done[s]:
                if (f_bull[s] and l[t] <= f_bot[s]) or ((not f_bull[s]) and h[t] >= f_top[s]):
                    f_done[s] = True

        # rango asiático
        if in_asia[t] and not in_asia[t - 1]:
            a_hi = h[t]
            a_lo = l[t]
        elif in_asia[t] and not np.isnan(a_hi):
            a_hi = max(a_hi, h[t])
            a_lo = min(a_lo, l[t])
        if (not in_asia[t]) and in_asia[t - 1] and not np.isnan(a_hi):
            asia_hi = a_hi
            asia_lo = a_lo

        # pivotes confirmados en t (ocurrieron en t-k)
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
        bull = (p1_h == 0) and (p2_h == 1) and (not np.isnan(prev_ph)) and p2_p > prev_ph \
            and (np.isnan(ema[t]) or c[t] > ema[t])
        bear = (p1_h == 1) and (p2_h == 0) and (not np.isnan(prev_pl)) and p2_p < prev_pl \
            and (np.isnan(ema[t]) or c[t] < ema[t])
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
        # Order Block: última vela contraria antes del desplazamiento (modo "Mechas")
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
        if d == 1:
            f618 = ih - 0.618 * rng
            f786 = ih - 0.786 * rng
        else:
            f618 = il + 0.618 * rng
            f786 = il + 0.786 * rng
        gz_top = max(f618, f786)
        gz_bot = min(f618, f786)
        conf_ob = ob_t >= gz_bot and ob_b <= gz_top
        conf_fvg = False
        for s in range(FVG_MAX):
            if not f_done[s] and f_bull[s] == (d == 1) and f_top[s] >= gz_bot and f_bot[s] <= gz_top:
                conf_fvg = True
        conf_psy = np.floor(gz_top / PSY_STEP) * PSY_STEP >= gz_bot
        if d == 1:
            liq = (not np.isnan(asia_lo) and il < asia_lo) or (not np.isnan(pdl[t]) and il < pdl[t])
            trend_al = (not np.isnan(ema[t])) and c[t] > ema[t]
        else:
            liq = (not np.isnan(asia_hi) and ih > asia_hi) or (not np.isnan(pdh[t]) and ih > pdh[t])
            trend_al = (not np.isnan(ema[t])) and c[t] < ema[t]
        score = int(conf_ob) + int(conf_fvg) + int(conf_psy) + int(liq) + int(trend_al)
        d_setups += 1
        if score < min_score or pos:
            continue
        # nuevo setup: reemplaza la orden pendiente (como el Pine), nunca un trade abierto
        pend = True
        go_next = False
        pd_dir = d
        pd_H = ih
        pd_L = il
        pd_bar = t
        pd_touch = False
        pd_deep = 0.0
        pd_score = score
        if d == 1:
            pd_entry = ih - fe * rng
            pd_sl = ih - fs * rng - sl_buf * atr[t]
            pd_tp1 = ih
            pd_tp2 = il + 1.272 * rng
            pd_tp3 = il + 1.618 * rng
        else:
            pd_entry = il + fe * rng
            pd_sl = il + fs * rng + sl_buf * atr[t]
            pd_tp1 = il
            pd_tp2 = ih - 1.272 * rng
            pd_tp3 = ih - 1.618 * rng
        # pesos de salida
        ps_w[:] = 0.0
        if tp_mode == 0:
            ps_w[0] = 1.0
        elif tp_mode == 1:
            ps_w[1] = 1.0
        elif tp_mode == 2:
            ps_w[2] = 1.0
        elif tp_mode == 3:
            ps_w[0] = 1.0 / 3
            ps_w[1] = 1.0 / 3
            ps_w[2] = 1.0 / 3
        else:
            ps_w[0] = 0.5
            ps_w[1] = 0.5

    diag = np.array([d_setups, d_n_sl, d_sl_then_tp1, d_missed, d_missed_382, d_missed_500], np.int64)
    return (np.array(out_i, np.int64), np.array(out_r), np.array(out_why, np.int64),
            np.array(out_score, np.int64), diag)


def prepare(tf):
    df = v.load(NAME, tf)
    idx = df.index
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    atr = v.atr_wilder(h, l, c)
    ny = idx.tz_convert("America/New_York")
    hm = ny.hour * 100 + ny.minute
    in_asia = np.asarray((hm >= 1900) | (hm < 300))
    # día de trading del oro: empieza a las 17:00 de NY
    key = (ny + pd.Timedelta(hours=7)).normalize()
    daily = pd.DataFrame({"h": h, "l": l, "k": key}).groupby("k").agg(h=("h", "max"), l=("l", "min"))
    prev = daily.shift(1)
    pdh = prev["h"].reindex(key).to_numpy()
    pdl = prev["l"].reindex(key).to_numpy()
    # EMA50 de H1 de la vela de H1 anterior ya cerrada (= ta.ema(close,50)[1] con lookahead_on)
    h1 = df["close"].resample("60min").last().dropna()
    ema_h1 = h1.ewm(span=50, adjust=False).mean().shift(1)
    ema = ema_h1.reindex(idx.floor("60min")).to_numpy()
    return df, o, h, l, c, atr, ema, in_asia, pdh, pdl


def main(tfs):
    rows = []
    diags = []
    spread = v.SPREAD[NAME]
    for tf in tfs:
        df, o, h, l, c, atr, ema, in_asia, pdh, pdl = prepare(tf)
        split = pd.Timestamp("2024-01-01", tz=df.index.tz)
        max_hold = int(3 * 24 * 60 / tf)
        max_wait = 60
        for k in (5, 10):
            ph, pl = pivots(h, l, k)
            grid = itertools.product([0.382, 0.5, 0.618, 0.705], [(0.886, 0.0), (1.0, 0.0), (1.0, 0.5), (0.886, 0.5)],
                                     [0, 1], [0, 3], [0, 1, 2, 3, 4])
            for fe, (fs, buf), conf, msc, tpm in grid:
                if fs <= fe:
                    continue
                ii, rr, why, sc, dg = run_grz(o, h, l, c, atr, ema, in_asia, pdh, pdl, ph, pl, k, 0.30,
                                              fe, fs, buf, conf, msc, tpm, max_wait, spread, max_hold)
                r = pd.Series(rr, index=df.index[ii]) if len(ii) else pd.Series([], index=df.index[:0], dtype=float)
                a, b = v.stats_of(r[r.index < split]), v.stats_of(r[r.index >= split])
                rows.append(dict(tf=tf, k=k, fe=fe, fs=fs, buf=buf, conf=conf, min_score=msc, tp=tpm,
                                 n_is=a["n"], exp_is=a["exp"], t_is=a["t"], win_is=a["win"],
                                 n_oos=b["n"], exp_oos=b["exp"], t_oos=b["t"], win_oos=b["win"],
                                 sl_rate=(why == 1).mean() if len(why) else np.nan))
                diags.append(dict(tf=tf, k=k, fe=fe, fs=fs, buf=buf, conf=conf, min_score=msc, tp=tpm,
                                  setups=dg[0], n_sl=dg[1], sl_then_tp1=dg[2], missed=dg[3],
                                  missed_382=dg[4], missed_500=dg[5]))
            print("tf", tf, "k", k, "ok", flush=True)
    res = pd.DataFrame(rows)
    dia = pd.DataFrame(diags)
    out = v.DATA.parent / "grz"
    out.mkdir(exist_ok=True)
    res.to_csv(out / "grz_grid.csv", index=False)
    dia.to_csv(out / "grz_diag.csv", index=False)
    report(res, dia)


def report(res, dia):
    pd.set_option("display.width", 250)
    cols = ["k", "fe", "fs", "buf", "conf", "min_score", "tp", "n_is", "exp_is", "n_oos", "exp_oos", "t_oos", "win_oos"]
    for tf, g in res.groupby("tf"):
        base = g[(g.k == 10) & (g.fe == 0.618) & (g.fs == 0.886) & (g.buf == 0) & (g.conf == 0) & (g.min_score == 0)]
        print(f"\n===== M{tf} =====")
        print("Indicador con sus valores por defecto (pivote 10, entrada 61.8%, stop 88.6%):")
        print(base[cols].round(3).to_string(index=False))
        ok = g[g.n_is >= 60]
        print(f"Combinaciones con >=60 trades IS: {len(ok)} | IS>0: {(ok.exp_is > 0).mean():.0%} | "
              f"OOS>0: {(ok.exp_oos > 0).mean():.0%} | mediana OOS {ok.exp_oos.median():+.3f}R")
        print("Las 8 mejores en 2021-23 (IS) y cómo les fue en 2024-26 (OOS):")
        print(ok.sort_values("exp_is", ascending=False).head(8)[cols].round(3).to_string(index=False))
        for col in ("fe", "fs", "buf", "conf", "min_score", "tp", "k"):
            m = ok.groupby(col)[["exp_is", "exp_oos"]].median().round(3)
            print(f"  mediana por {col}: " + " | ".join(f"{i}: IS {r.exp_is:+.3f} OOS {r.exp_oos:+.3f}" for i, r in m.iterrows()))
        dg = dia[(dia.tf == tf) & (dia.k == 10) & (dia.fe == 0.618) & (dia.fs == 0.886) & (dia.buf == 0)
                 & (dia.conf == 0) & (dia.min_score == 0) & (dia.tp == 0)].iloc[0]
        print(f"Diagnóstico (defecto): setups {dg.setups}, stops {dg.n_sl}, de esos llegaron al TP1 después "
              f"{dg.sl_then_tp1} ({dg.sl_then_tp1 / max(dg.n_sl, 1):.0%}); setups perdidos (TP1 sin tocar la entrada) "
              f"{dg.missed}, de esos retrocedieron al 50% {dg.missed_500} y al 38.2% {dg.missed_382}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", type=int, nargs="+", default=[5, 15])
    main(ap.parse_args().tf)
