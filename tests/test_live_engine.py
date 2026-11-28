from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
from app.pipeline import (
    evaluate_spot_to_option,
    strike_reference_price,
    build_armed_setup,
    check_setup_invalidation,
)
from app.options import OptionContract


def _candles(n=40, start=100.0, up=True):
    rows = []
    px = start
    for i in range(n):
        drift = 0.8 if up else -0.8
        o = px
        c = px + drift
        h = max(o, c) + 0.5
        l = min(o, c) - 0.5
        rows.append({"open": o, "high": h, "low": l, "close": c, "volume": 2000 + i * 10})
        px = c
    idx = pd.date_range("2026-11-12 09:15", periods=n, freq="5min")
    return pd.DataFrame(rows, index=idx)


def test_strike_reference_uses_high_for_buy_and_low_for_sell():
    assert strike_reference_price({"signal": "BUY", "signal_candle_high": 1458.5, "signal_candle_low": 1449.0}, 1454.0) == 1458.5
    assert strike_reference_price({"signal": "SELL", "signal_candle_high": 1458.5, "signal_candle_low": 1449.0}, 1454.0) == 1449.0


def test_armed_setup_invalidation_on_expiry_trend_and_sl():
    tz = ZoneInfo("Asia/Kolkata")
    armed_at = datetime(2026, 11, 28, 10, 0, tzinfo=tz)
    contract = OptionContract("RELIANCE26NOV261440CE", "555", "RELIANCE", date(2026, 11, 26), "CE", 1440.0, 250)
    setup = build_armed_setup(
        underlying="RELIANCE",
        session_date=date(2026, 11, 28),
        spot_signal={
            "signal": "BUY",
            "timestamp": armed_at.isoformat(),
            "signal_candle_high": 1458.0,
            "signal_candle_low": 1448.0,
            "entry_price": 1455.0,
            "stop_price": 1448.0,
        },
        contract=contract,
        armed_at=armed_at,
        watch_minutes=60,
    )
    # Still valid 10 mins later with bull trend & low above SL
    assert check_setup_invalidation(setup, {"bull_trend": True, "low": 1450.0}, armed_at + timedelta(minutes=10)) is None
    # Trend broken
    assert check_setup_invalidation(setup, {"bull_trend": False, "low": 1450.0}, armed_at + timedelta(minutes=10)) == "INVALIDATED_TREND_BREAK"
    # Spot SL breached
    assert check_setup_invalidation(setup, {"bull_trend": True, "low": 1447.5}, armed_at + timedelta(minutes=10)) == "INVALIDATED_SPOT_SL"
    # Window expired (>60m)
    assert check_setup_invalidation(setup, {"bull_trend": True, "low": 1452.0}, armed_at + timedelta(minutes=61)) == "EXPIRED_WINDOW"


def test_pipeline_final_alert_with_injected_loaders_and_oi(monkeypatch):
    spot = _candles()
    contract = OptionContract(
        symbol="RELIANCE26NOV26100CE",
        token="555",
        underlying="RELIANCE",
        expiry=date(2026, 11, 26),
        option_type="CE",
        strike=100.0,
        lot_size=250,
    )
    seen_ref = {}

    def fake_select(master, underlying, ref_price, direction, **kwargs):
        seen_ref["ref_price"] = ref_price
        return contract

    monkeypatch.setattr("app.pipeline.select_itm_contract", fake_select)
    option = _candles(start=10.0, up=True)

    monkeypatch.setattr(
        "app.pipeline.latest_signal",
        lambda candles, cfg=None: {
            "signal": "BUY",
            "entry_price": float(candles.iloc[-1]["close"]),
            "stop_price": float(candles.iloc[-1]["low"]),
            "target_price": float(candles.iloc[-1]["close"]) + 2,
            "signal_candle_high": float(candles.iloc[-1]["high"]),
            "signal_candle_low": float(candles.iloc[-1]["low"]),
            "ema5": 1, "ema10": 1, "ema31": 1, "volume": 1, "volume_sma": 1,
        },
    )

    result = evaluate_spot_to_option(
        underlying="RELIANCE",
        spot_price=float(spot.iloc[-1]["close"]),
        spot_candles=spot,
        instrument_master=pd.DataFrame(),
        option_candles_loader=lambda ex, tok: option,
        option_quote_loader=lambda ex, tok: {
            "best_bid_price": 11.0,
            "best_ask_price": 11.1,
            "best_bid_qty": 10,
            "best_ask_qty": 12,
            "opnInterest": 100,
        },
        oi_evaluator=lambda c, sig: {"passed": True, "available": True, "reason": "positive OI confirmed"},
        as_of=date(2026, 11, 12),
    )
    assert seen_ref["ref_price"] == float(spot.iloc[-1]["high"])
    assert result["final_alert"] is True
    assert result["status"] == "FINAL_ALERT"
    assert result["trade"]["instrument"] == contract.symbol


def test_fastapi_routes_in_demo_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setattr("app.storage.DB_PATH", tmp_path / "test.sqlite3")
    monkeypatch.setattr("app.config.Settings.latest_scan_path", tmp_path / "latest_scan.json")
    monkeypatch.setattr("app.config.Settings.shortlist_dir", tmp_path / "shortlists")

    from app.main import (
        dashboard,
        health,
        get_breadth_gate,
        update_breadth_gate,
        BreadthGateRequest,
        scan_now,
        shortlist_refresh,
        setups_today,
    )

    assert "NSE Stock Options Signal Terminal" in dashboard()
    h = health()
    assert h["status"] == "ok" and h["orders_enabled"] is False

    # Breadth gate toggle persists in SQLite
    r_off = update_breadth_gate(BreadthGateRequest(enabled=False))
    assert r_off["enabled"] is False
    assert get_breadth_gate()["enabled"] is False
    update_breadth_gate(BreadthGateRequest(enabled=True))
    assert get_breadth_gate()["enabled"] is True

    # 4x3 Scan + shortlist refresh + setups
    scan = scan_now()
    assert len(scan["top_gaining_sectors"]) == 4
    assert len(scan["top_losing_sectors"]) == 4
    sl = shortlist_refresh()
    assert sl["count"] == 24
    assert setups_today()["active_count"] == 0
