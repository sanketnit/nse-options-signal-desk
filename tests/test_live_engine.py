from datetime import date
import pandas as pd
from app.pipeline import evaluate_spot_to_option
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


def test_pipeline_final_alert_with_injected_loaders(monkeypatch):
    spot = _candles()
    # Force a known contract selection
    contract = OptionContract(
        symbol="RELIANCE12NOV26C100CE",
        token="555",
        underlying="RELIANCE",
        expiry=date(2026, 11, 12),
        option_type="CE",
        strike=100.0,
        lot_size=250,
    )

    def fake_select(*args, **kwargs):
        return contract

    monkeypatch.setattr("app.pipeline.select_itm_contract", fake_select)

    option = _candles(start=10.0, up=True)

    def option_candles_loader(exchange, token):
        assert token == "555"
        return option

    def option_quote_loader(exchange, token):
        return {
            "best_bid_price": 11.0,
            "best_ask_price": 11.1,
            "best_bid_qty": 10,
            "best_ask_qty": 12,
            "opnInterest": 100,
        }

    # Use latest_signal path: may or may not fire depending on synthetic series.
    # Call evaluate with a spot series that already has a signal by mocking latest_signal.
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
        } if len(candles) == len(spot) else {
            "signal": "BUY",
            "entry_price": float(candles.iloc[-1]["close"]),
            "stop_price": float(candles.iloc[-1]["low"]),
            "target_price": float(candles.iloc[-1]["close"]) + 1,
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
        option_candles_loader=option_candles_loader,
        option_quote_loader=option_quote_loader,
        as_of=date(2026, 11, 12),
    )
    assert result["final_alert"] is True
    assert result["status"] == "FINAL_ALERT"
    assert result["trade"]["instrument"] == contract.symbol
