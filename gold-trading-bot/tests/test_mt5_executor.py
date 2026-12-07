import MetaTrader5 as mt5

from src.execution.mt5_executor import _filling_type


class _FakeSymbolInfo:
    def __init__(self, filling_mode: int):
        self.filling_mode = filling_mode


def test_filling_type_prefers_ioc_when_supported():
    assert _filling_type(_FakeSymbolInfo(filling_mode=2)) == mt5.ORDER_FILLING_IOC


def test_filling_type_falls_back_to_fok_when_ioc_not_supported():
    assert _filling_type(_FakeSymbolInfo(filling_mode=1)) == mt5.ORDER_FILLING_FOK


def test_filling_type_falls_back_to_return_when_neither_supported():
    assert _filling_type(_FakeSymbolInfo(filling_mode=0)) == mt5.ORDER_FILLING_RETURN


def test_filling_type_prefers_ioc_even_when_fok_also_supported():
    # bitmask con ambos bits prendidos (FOK=1 | IOC=2 = 3): IOC es la preferencia
    assert _filling_type(_FakeSymbolInfo(filling_mode=3)) == mt5.ORDER_FILLING_IOC
