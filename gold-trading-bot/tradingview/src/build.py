"""Genera el indicador y la estrategia v4.2 desde la plantilla común.
Uso: python tradingview/src/build.py"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
tpl = (HERE / "GRZ_v4.2_template.pine").read_text(encoding="utf-8")

IND = '''indicator("Gold Reaction Zones v4.2 – SMC + Liquidez + Trade Levels",
     shorttitle       = "GRZ v4.2 [XAUUSD]",
     overlay          = true,
     max_boxes_count  = 200,
     max_lines_count  = 500,
     max_labels_count = 300,
     max_bars_back    = 1000)'''

STR = '''strategy("Gold Reaction Zones v4.2 – Estrategia (Probador)",
     shorttitle       = "GRZ v4.2 [Estrategia]",
     overlay          = true,
     initial_capital  = 10000,
     currency         = currency.USD,
     commission_type  = strategy.commission.cash_per_contract,
     commission_value = 0.15,
     slippage         = 0,
     pyramiding       = 0,
     max_boxes_count  = 200,
     max_lines_count  = 500,
     max_labels_count = 300,
     max_bars_back    = 1000)'''

a = tpl.index("//@@ORDERS_BEGIN@@")
b = tpl.index("//@@ORDERS_END@@")
indicator = tpl[:a].replace("//@@HEADER@@", IND).rstrip() + "\n"
strategy = (tpl[:a] + tpl[a + len("//@@ORDERS_BEGIN@@\n"):b]).replace("//@@HEADER@@", STR).rstrip() + "\n"
(OUT / "GRZ_v4.2_indicador.pine").write_text(indicator, encoding="utf-8")
(OUT / "GRZ_v4.2_estrategia.pine").write_text(strategy, encoding="utf-8")
print("ok", len(indicator.splitlines()), len(strategy.splitlines()))
