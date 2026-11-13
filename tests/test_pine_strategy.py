import pandas as pd
from app.pine_strategy import calculate_indicators, evaluate_strategy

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

def test_evaluator_adds_signal_state_columns():
    n = 40
    closes = list(range(100, 100 + n))
    candles = pd.DataFrame({
        "open": [x - 0.2 for x in closes],
        "high": [x + 1 for x in closes],
        "low": [x - 1 for x in closes],
        "close": closes,
        "volume": [1000 + i for i in range(n)],
    })
    out = evaluate_strategy(candles)
    assert "buy_signal" in out.columns
    assert "sell_signal" in out.columns
    assert "simulated_position" in out.columns
