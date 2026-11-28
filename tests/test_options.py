from datetime import date
import pandas as pd
from app.options import (
    OptionContract,
    select_itm_contract,
    near_atm_contracts,
    assess_option_liquidity,
    evaluate_positive_oi_filter,
    assess_oi_from_nse_chain,
    assess_oi_from_angel_deltas,
)


def master_rows():
    rows = []
    for expiry in ["26NOV2026", "03DEC2026"]:
        for strike in [900, 950, 1000, 1050, 1100]:
            for typ in ["CE", "PE"]:
                rows.append({
                    "exch_seg": "NFO",
                    "instrumenttype": "OPTSTK",
                    "name": "ABC",
                    "symbol": f"ABC{expiry}{strike}{typ}",
                    "token": f"{expiry}-{strike}-{typ}",
                    "expiry": expiry,
                    "strike": str(strike * 100),
                    "lotsize": "100",
                })
    return pd.DataFrame(rows)


def test_spot_buy_maps_to_itm_call_below_candle_high():
    # Candle close=995, high=1005 -> strictly below 1005 is 1000 CE
    c = select_itm_contract(master_rows(), "ABC", 1005.0, "BUY", as_of=date(2026, 11, 13), roll_if_sessions_le=0)
    assert c.option_type == "CE"
    assert c.strike == 1000.0


def test_spot_sell_maps_to_itm_put_above_candle_low():
    # Candle close=1005, low=995 -> strictly above 995 is 1000 PE
    c = select_itm_contract(master_rows(), "ABC", 995.0, "SELL", as_of=date(2026, 11, 13), roll_if_sessions_le=0)
    assert c.option_type == "PE"
    assert c.strike == 1000.0


def test_liquidity_fails_closed_if_oi_missing():
    result = assess_option_liquidity({"bid": 10, "ask": 10.1, "bidQty": 10, "askQty": 12})
    assert result["passed"] is False
    assert result["checks"]["open_interest_available"] is False


def test_liquidity_passes_with_spread_depth_and_oi():
    result = assess_option_liquidity({"bid": 10, "ask": 10.1, "bidQty": 10, "askQty": 12, "oi": 50000})
    assert result["passed"] is True


def test_positive_oi_filter_requires_both_contract_buildup_and_chain_bias():
    # BUY passes when CE contract OI change > 0 AND near-ATM PE OI change > CE OI change
    ok = evaluate_positive_oi_filter(
        spot_signal="BUY",
        contract_oi=12000,
        contract_change_in_oi=1500,
        near_atm_ce_oi_change=2000,
        near_atm_pe_oi_change=6000,
        source="test",
    )
    assert ok["passed"] is True

    # Fails if contract OI change <= 0
    bad_contract = evaluate_positive_oi_filter(
        spot_signal="BUY",
        contract_oi=12000,
        contract_change_in_oi=-100,
        near_atm_ce_oi_change=2000,
        near_atm_pe_oi_change=6000,
        source="test",
    )
    assert bad_contract["passed"] is False
    assert bad_contract["checks"]["contract_oi_positive_buildup"] is False

    # Fails if near-ATM chain bias is bearish on a BUY
    bad_bias = evaluate_positive_oi_filter(
        spot_signal="BUY",
        contract_oi=12000,
        contract_change_in_oi=1500,
        near_atm_ce_oi_change=9000,
        near_atm_pe_oi_change=2000,
        source="test",
    )
    assert bad_bias["passed"] is False
    assert bad_bias["checks"]["chain_oi_bias_aligned"] is False

    # Fails closed when OI change data is missing
    missing = evaluate_positive_oi_filter(
        spot_signal="SELL",
        contract_oi=5000,
        contract_change_in_oi=None,
        near_atm_ce_oi_change=3000,
        near_atm_pe_oi_change=1000,
        source="test",
    )
    assert missing["passed"] is False
    assert missing["available"] is False


def test_oi_from_nse_chain_and_angel_deltas():
    chain = {
        "source": "nse_v3",
        "underlying_value": 1000,
        "rows": [
            {"strike": 950, "CE": {"oi": 5000, "change_in_oi": 400}, "PE": {"oi": 8000, "change_in_oi": 1500}},
            {"strike": 1000, "CE": {"oi": 7000, "change_in_oi": 600}, "PE": {"oi": 9000, "change_in_oi": 2200}},
            {"strike": 1050, "CE": {"oi": 6000, "change_in_oi": 200}, "PE": {"oi": 4000, "change_in_oi": 800}},
        ],
    }
    res = assess_oi_from_nse_chain(chain, strike=950, spot_signal="BUY", spot_price=1000, radius=3)
    assert res["passed"] is True
    assert res["contract_change_in_oi"] == 400

    # Angel delta fallback for SELL (PE buildup + CE chain > PE chain)
    m = master_rows()
    near = near_atm_contracts(m, "ABC", 1000.0, date(2026, 11, 26), radius=1, as_of=date(2026, 11, 13))
    sel = [c for c in near if c.strike == 1050 and c.option_type == "PE"][0]
    base = {c.token: 1000.0 for c in near}
    live = {
        c.token: {"opnInterest": 1800.0 if c.option_type == "CE" else 1200.0}
        for c in near
    }
    fb = assess_oi_from_angel_deltas(
        selected_contract=sel,
        near_contracts=near,
        spot_signal="SELL",
        live_quotes_by_token=live,
        baseline_oi_by_token=base,
    )
    assert fb["passed"] is True
