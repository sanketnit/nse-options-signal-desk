from datetime import date
import pandas as pd
from app.options import select_itm_contract, assess_option_liquidity


def master_rows():
    rows=[]
    for expiry in ["26NOV2026", "03DEC2026"]:
        for strike in [950, 1000, 1050]:
            for typ in ["CE", "PE"]:
                rows.append({"exch_seg":"NFO", "instrumenttype":"OPTSTK", "name":"ABC",
                             "symbol":f"ABC{expiry}{strike//100}{typ}", "token":f"{expiry}-{strike}-{typ}",
                             "expiry":expiry, "strike":str(strike*100), "lotsize":"100"})
    return pd.DataFrame(rows)


def test_spot_buy_maps_to_itm_call():
    c = select_itm_contract(master_rows(), "ABC", 1000, "BUY", as_of=date(2026,11,13), roll_if_sessions_le=0)
    assert c.option_type == "CE"
    assert c.strike == 950


def test_spot_sell_maps_to_itm_put():
    c = select_itm_contract(master_rows(), "ABC", 1000, "SELL", as_of=date(2026,11,13), roll_if_sessions_le=0)
    assert c.option_type == "PE"
    assert c.strike == 1050


def test_liquidity_fails_closed_if_oi_missing():
    result = assess_option_liquidity({"bid": 10, "ask": 10.1, "bidQty": 10, "askQty": 12})
    assert result["passed"] is False
    assert result["checks"]["open_interest_available"] is False


def test_liquidity_passes_with_spread_depth_and_oi():
    result = assess_option_liquidity({"bid": 10, "ask": 10.1, "bidQty": 10, "askQty": 12, "oi": 50000})
    assert result["passed"] is True
