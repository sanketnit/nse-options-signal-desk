from datetime import datetime
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
from app.pine_strategy import (
    StrategyConfig,
    pine_ema,
    drop_incomplete_candle,
    calculate_indicators,
    evaluate_strategy,
    latest_bar_state,
)


def test_indicator_columns_and_no_vwap_filter():
    n = 36
    closes = list(range(100, 100 + n))
    candles = pd.DataFrame({
        "open": [x - 0.2 for x in closes],
        "high": [x + 1 for x in closes],
        "low": [x - 1 for x in closes],
        "close": closes,
        "volume": [1000] * n,
    })
    out = calculate_indicators(candles)
    assert {"ema5", "ema10", "ema31", "volume_sma"}.issubset(out.columns)
    assert "vwap" not in out.columns


def test_pine_ema_matches_tradingview_sma_seed_and_alpha():
    s = pd.Series([10.0, 12.0, 14.0, 16.0, 18.0, 20.0, 22.0])
    ema5 = pine_ema(s, 5)
    # First 4 bars must be NaN (like Pine ta.ema)
    assert ema5.iloc[:4].isna().all()
    # Bar index 4 (5th bar) must equal exact SMA of first 5 bars = 14.0
    assert np.isclose(ema5.iloc[4], 14.0)
    # Bar index 5: alpha = 2/6 = 1/3 -> (1/3)*20 + (2/3)*14 = 16.0
    assert np.isclose(ema5.iloc[5], 16.0)
    # Bar index 6: (1/3)*22 + (2/3)*16 = 18.0
    assert np.isclose(ema5.iloc[6], 18.0)


def test_drop_incomplete_candle_removes_forming_bar():
    tz = ZoneInfo("Asia/Kolkata")
    idx = pd.date_range("2026-11-28 09:15", periods=3, freq="5min", tz=tz)
    df = pd.DataFrame({"open": [1, 2, 3], "high": [2, 3, 4], "low": [0.5, 1.5, 2.5], "close": [1.5, 2.5, 3.5], "volume": [10, 20, 30]}, index=idx)
    # At 09:25:15, 09:15 and 09:20 are completed; 09:25 is forming and must be dropped
    now = datetime(2026, 11, 28, 9, 25, 15, tzinfo=tz)
    closed = drop_incomplete_candle(df, now)
    assert len(closed) == 2
    assert closed.index[-1] == pd.Timestamp("2026-11-28 09:20:00+05:30")


def test_evaluator_adds_signal_state_columns_and_fires_first_clean_retest():
    # Build an uptrend (>31 bars) that moves away above EMA5/10 then retests cleanly with high volume
    rows = []
    px = 100.0
    for i in range(42):
        o = px
        c = px + 1.0
        rows.append({"open": o, "high": c + 0.3, "low": o - 0.1, "close": c, "volume": 1000})
        px = c
    # Retest bar: dips into EMA5/10 zone, closes bullish, volume > 5-bar SMA
    retest_open = px - 2.0
    retest_low = px - 5.5
    retest_close = px - 0.5
    rows.append({"open": retest_open, "high": px, "low": retest_low, "close": retest_close, "volume": 5000})
    idx = pd.date_range("2026-11-12 09:15", periods=len(rows), freq="5min")
    df = pd.DataFrame(rows, index=idx)

    out = evaluate_strategy(df, StrategyConfig())
    assert {"buy_signal", "sell_signal", "simulated_position", "bull_trend", "in_zone"}.issubset(out.columns)
    assert bool(out.iloc[-1]["buy_signal"]) is True
    assert out.iloc[-1]["signal"] == "BUY"
    state = latest_bar_state(df)
    assert state["signal"] == "BUY"
    assert state["signal_candle_high"] == float(rows[-1]["high"])
