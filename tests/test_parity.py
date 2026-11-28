import pandas as pd
from app.parity import parse_tradingview_csv, compare_tradingview_and_angel
from app.pine_strategy import calculate_indicators


def _sample_candles_csv(include_emas: bool = True, vol_bump_last: int = 5000) -> tuple[str, pd.DataFrame]:
    rows = []
    px = 100.0
    for i in range(42):
        o = px
        c = px + 1.0
        rows.append({"open": o, "high": c + 0.3, "low": o - 0.1, "close": c, "volume": 1000})
        px = c
    rows.append({"open": px - 2.0, "high": px, "low": px - 5.5, "close": px - 0.5, "volume": vol_bump_last})
    idx = pd.date_range("2026-11-12 09:15", periods=len(rows), freq="5min")
    df = pd.DataFrame(rows, index=idx)
    ind = calculate_indicators(df)

    lines = ["time,open,high,low,close,Volume" + (",EMA 5,EMA 10,EMA 31" if include_emas else "")]
    for ts, r in ind.iterrows():
        t_str = ts.isoformat()
        base = f"{t_str},{r['open']},{r['high']},{r['low']},{r['close']},{r['volume']}"
        if include_emas:
            e5 = "" if pd.isna(r["ema5"]) else f"{r['ema5']:.6f}"
            e10 = "" if pd.isna(r["ema10"]) else f"{r['ema10']:.6f}"
            e31 = "" if pd.isna(r["ema31"]) else f"{r['ema31']:.6f}"
            base += f",{e5},{e10},{e31}"
        lines.append(base)
    return "\n".join(lines), df


def test_parity_math_check_exact_zero_diff_against_tv_exported_emas():
    csv_text, df = _sample_candles_csv(include_emas=True)
    parsed, exported = parse_tradingview_csv(csv_text)
    assert len(parsed) == len(df)
    assert set(exported.keys()) == {"tv_ema5", "tv_ema10", "tv_ema31"}

    report = compare_tradingview_and_angel(csv_text, angel_candles=df)
    assert report["python_vs_tv_math_check"]["max_abs_ema31_vs_tv_csv"] <= 1e-5
    assert report["matched_signals"] == 1
    assert report["signal_mismatch_count"] == 0


def test_parity_diagnoses_volume_mismatch_flipping_signal():
    tv_csv, _ = _sample_candles_csv(include_emas=False, vol_bump_last=5000)
    _, angel_df = _sample_candles_csv(include_emas=False, vol_bump_last=500)
    report = compare_tradingview_and_angel(tv_csv, angel_candles=angel_df)
    assert report["signal_mismatch_count"] == 1
    mm = report["signal_mismatches"][0]
    assert mm["tv_signal"] == "BUY"
    assert mm["angel_signal"] is None
    assert "volumeConfirmed differs" in mm["diagnosis"]
