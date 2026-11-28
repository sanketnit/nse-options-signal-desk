"""TradingView CSV vs Angel One bar-by-bar parity debugger.

Accepts a TradingView 5-minute chart CSV export (with or without exported EMA
columns), runs our exact Pine Script v5 engine on both TradingView candles and
Angel One candles, and diagnoses every OHLCV / EMA / Volume / Signal delta.
"""
from __future__ import annotations

import io
from typing import Optional
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
from app.pine_strategy import StrategyConfig, evaluate_strategy


IST = ZoneInfo("Asia/Kolkata")


def _normalize_timestamp_index(series: pd.Series) -> pd.DatetimeIndex:
    """Parse TradingView unix-seconds or ISO timestamps into naive IST DatetimeIndex."""
    numeric = pd.to_numeric(series, errors="coerce")
    if numeric.notna().all() and len(numeric) > 0:
        # Unix epoch seconds (or milliseconds if > 1e12)
        unit = "ms" if float(numeric.iloc[0]) > 1e12 else "s"
        dt = pd.to_datetime(numeric, unit=unit, utc=True).dt.tz_convert(IST).dt.tz_localize(None)
        return pd.DatetimeIndex(dt)

    dt = pd.to_datetime(series, errors="coerce")
    if getattr(dt.dt, "tz", None) is not None:
        dt = dt.dt.tz_convert(IST).dt.tz_localize(None)
    return pd.DatetimeIndex(dt)


def parse_tradingview_csv(csv_text: str) -> tuple[pd.DataFrame, dict[str, str]]:
    """Parse a TradingView exported CSV into OHLCV + optional exported indicator columns.

    Returns (dataframe, exported_indicator_map) where exported_indicator_map
    maps canonical keys ('tv_ema5', 'tv_ema10', 'tv_ema31') if present in the CSV.
    """
    if not csv_text or not csv_text.strip():
        raise ValueError("CSV input is empty.")
    raw = pd.read_csv(io.StringIO(csv_text.strip()))
    if raw.empty:
        raise ValueError("CSV contains no rows.")

    lower_map = {str(c).strip().lower(): c for c in raw.columns}
    time_col = None
    for cand in ("time", "timestamp", "datetime", "date"):
        if cand in lower_map:
            time_col = lower_map[cand]
            break
    if time_col is None:
        raise ValueError(f"Could not find time column in CSV headers: {list(raw.columns)}")

    col_map: dict[str, str] = {}
    for target, candidates in {
        "open": ("open",),
        "high": ("high",),
        "low": ("low",),
        "close": ("close",),
        "volume": ("volume", "vol"),
    }.items():
        found = next((lower_map[c] for c in candidates if c in lower_map), None)
        if found is None:
            raise ValueError(f"Missing required column '{target}' in CSV headers: {list(raw.columns)}")
        col_map[target] = found

    idx = _normalize_timestamp_index(raw[time_col])
    df = pd.DataFrame(index=idx)
    df.index.name = "timestamp"
    for target, src in col_map.items():
        df[target] = pd.to_numeric(raw[src], errors="coerce").to_numpy()

    exported: dict[str, str] = {}
    for key, patterns in {
        "tv_ema5": ("ema 5", "ema5", "ema_5"),
        "tv_ema10": ("ema 10", "ema10", "ema_10"),
        "tv_ema31": ("ema 31", "ema31", "ema_31"),
    }.items():
        for pat in patterns:
            if pat in lower_map:
                df[key] = pd.to_numeric(raw[lower_map[pat]], errors="coerce").to_numpy()
                exported[key] = lower_map[pat]
                break

    df = df[~df.index.isna()].dropna(subset=["open", "high", "low", "close", "volume"]).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df, exported


def _normalize_frame_index(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    if not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(out.index, errors="coerce")
    if out.index.tz is not None:
        out.index = out.index.tz_convert(IST).tz_localize(None)
    out = out[~out.index.isna()].sort_index()
    return out[~out.index.duplicated(keep="last")]


def _diagnose_signal_mismatch(tv_row: pd.Series, ag_row: pd.Series) -> str:
    reasons: list[str] = []
    if bool(tv_row["bull_trend"]) != bool(ag_row["bull_trend"]) or bool(tv_row["bear_trend"]) != bool(ag_row["bear_trend"]):
        reasons.append("EMA 5/10/31 trend alignment differs")
    if bool(tv_row["in_zone"]) != bool(ag_row["in_zone"]):
        l_diff = float(ag_row["low"]) - float(tv_row["low"])
        h_diff = float(ag_row["high"]) - float(tv_row["high"])
        reasons.append(f"inZone differs (high Δ={h_diff:+.2f}, low Δ={l_diff:+.2f})")
    if bool(tv_row["volume_confirmed"]) != bool(ag_row["volume_confirmed"]):
        reasons.append(
            f"volumeConfirmed differs (TV vol={tv_row['volume']:.0f} vs SMA {tv_row['volume_sma']:.0f}; "
            f"Angel vol={ag_row['volume']:.0f} vs SMA {ag_row['volume_sma']:.0f})"
        )
    if (float(tv_row["close"]) > float(tv_row["open"])) != (float(ag_row["close"]) > float(ag_row["open"])):
        reasons.append("candle color (close vs open) differs")
    if bool(tv_row["bullish_move_away"]) != bool(ag_row["bullish_move_away"]) or bool(tv_row["bearish_move_away"]) != bool(ag_row["bearish_move_away"]):
        reasons.append("prior moveAway state differs (earlier bar/warmup divergence)")
    if bool(tv_row["bullish_retest_used"]) != bool(ag_row["bullish_retest_used"]) or bool(tv_row["bearish_retest_used"]) != bool(ag_row["bearish_retest_used"]):
        reasons.append("retestUsed state differs (signal fired on an earlier bar)")
    if str(tv_row["simulated_position"]) != str(ag_row["simulated_position"]):
        reasons.append(f"prior simulated position differs (TV={tv_row['simulated_position']} vs Angel={ag_row['simulated_position']})")
    return "; ".join(reasons) if reasons else "Minor floating-point boundary difference"


def _round_or_none(val, digits: int = 4):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    return round(float(val), digits)


def compare_tradingview_and_angel(
    tv_csv_text: str,
    angel_candles: Optional[pd.DataFrame] = None,
    config: StrategyConfig = StrategyConfig(),
    max_rows: int = 200,
) -> dict:
    """Compare TradingView CSV candles (and optional exported EMAs) against our engine & Angel candles."""
    tv_raw, exported_cols = parse_tradingview_csv(tv_csv_text)
    tv_eval = evaluate_strategy(tv_raw[["open", "high", "low", "close", "volume"]], config)

    # 1) Math self-check: our Python Pine EMA vs TradingView's own exported EMA columns (if included in CSV)
    math_check: dict[str, Optional[float]] = {}
    for tv_key, py_col in (("tv_ema5", "ema5"), ("tv_ema10", "ema10"), ("tv_ema31", "ema31")):
        if tv_key in tv_raw.columns:
            both = pd.DataFrame({"tv": tv_raw[tv_key], "py": tv_eval[py_col]}).dropna()
            if not both.empty:
                diff = (both["py"] - both["tv"]).abs()
                math_check[f"max_abs_{py_col}_vs_tv_csv"] = round(float(diff.max()), 6)
                math_check[f"last_bar_{py_col}_diff"] = round(float((both["py"] - both["tv"]).iloc[-1]), 6)

    tv_signals = tv_eval[tv_eval["signal"].notna()]
    report: dict = {
        "tv_bars": int(len(tv_eval)),
        "tv_range": {
            "start": tv_eval.index[0].isoformat() if len(tv_eval) else None,
            "end": tv_eval.index[-1].isoformat() if len(tv_eval) else None,
        },
        "tv_exported_ema_columns": exported_cols,
        "python_vs_tv_math_check": math_check,
        "tv_signals": [
            {
                "timestamp": ts.isoformat(),
                "signal": str(r["signal"]),
                "close": _round_or_none(r["close"], 2),
                "ema5": _round_or_none(r["ema5"], 4),
                "ema10": _round_or_none(r["ema10"], 4),
                "ema31": _round_or_none(r["ema31"], 4),
                "volume": _round_or_none(r["volume"], 0),
                "volume_sma": _round_or_none(r["volume_sma"], 2),
            }
            for ts, r in tv_signals.iterrows()
        ],
    }

    if angel_candles is None or angel_candles.empty:
        report["angel_compared"] = False
        report["note"] = "No Angel One candles supplied; verified TradingView CSV through exact Pine engine."
        report["rows"] = [
            {
                "timestamp": ts.isoformat(),
                "tv_close": _round_or_none(r["close"], 2),
                "tv_ema5": _round_or_none(r["ema5"], 4),
                "tv_ema10": _round_or_none(r["ema10"], 4),
                "tv_ema31": _round_or_none(r["ema31"], 4),
                "tv_vol": _round_or_none(r["volume"], 0),
                "tv_signal": r["signal"] if pd.notna(r["signal"]) else None,
            }
            for ts, r in tv_eval.tail(max_rows).iterrows()
        ]
        return report

    ag_norm = _normalize_frame_index(angel_candles[["open", "high", "low", "close", "volume"]])
    ag_eval = evaluate_strategy(ag_norm, config)

    overlap = tv_eval.index.intersection(ag_eval.index)
    # Missing bars inside the overlapping time span
    if len(overlap) > 0:
        span_start, span_end = overlap[0], overlap[-1]
        tv_span = tv_eval.loc[span_start:span_end].index
        ag_span = ag_eval.loc[span_start:span_end].index
        missing_in_angel = [ts.isoformat() for ts in tv_span.difference(ag_span)]
        missing_in_tv = [ts.isoformat() for ts in ag_span.difference(tv_span)]
    else:
        missing_in_angel, missing_in_tv = [], []

    def _max_diff(col: str) -> Optional[float]:
        if len(overlap) == 0:
            return None
        s = (ag_eval.loc[overlap, col] - tv_eval.loc[overlap, col]).dropna().abs()
        return round(float(s.max()), 4) if not s.empty else None

    signal_mismatches = []
    matched_signals = 0
    rows = []

    for ts in overlap:
        tr = tv_eval.loc[ts]
        ar = ag_eval.loc[ts]
        t_sig = tr["signal"] if pd.notna(tr["signal"]) else None
        a_sig = ar["signal"] if pd.notna(ar["signal"]) else None
        if t_sig and a_sig and t_sig == a_sig:
            matched_signals += 1
        elif t_sig != a_sig:
            signal_mismatches.append({
                "timestamp": ts.isoformat(),
                "tv_signal": t_sig,
                "angel_signal": a_sig,
                "diagnosis": _diagnose_signal_mismatch(tr, ar),
                "tv_close": _round_or_none(tr["close"], 2),
                "angel_close": _round_or_none(ar["close"], 2),
                "tv_ema31": _round_or_none(tr["ema31"], 4),
                "angel_ema31": _round_or_none(ar["ema31"], 4),
                "tv_volume": _round_or_none(tr["volume"], 0),
                "angel_volume": _round_or_none(ar["volume"], 0),
            })

    for ts in overlap[-max_rows:]:
        tr = tv_eval.loc[ts]
        ar = ag_eval.loc[ts]
        rows.append({
            "timestamp": ts.isoformat(),
            "tv_close": _round_or_none(tr["close"], 2),
            "angel_close": _round_or_none(ar["close"], 2),
            "close_diff": _round_or_none(float(ar["close"]) - float(tr["close"]), 2),
            "high_diff": _round_or_none(float(ar["high"]) - float(tr["high"]), 2),
            "low_diff": _round_or_none(float(ar["low"]) - float(tr["low"]), 2),
            "tv_vol": _round_or_none(tr["volume"], 0),
            "angel_vol": _round_or_none(ar["volume"], 0),
            "vol_diff": _round_or_none(float(ar["volume"]) - float(tr["volume"]), 0),
            "tv_ema5": _round_or_none(tr["ema5"], 4),
            "angel_ema5": _round_or_none(ar["ema5"], 4),
            "ema5_diff": _round_or_none(ar["ema5"] - tr["ema5"], 4) if pd.notna(ar["ema5"]) and pd.notna(tr["ema5"]) else None,
            "tv_ema10": _round_or_none(tr["ema10"], 4),
            "angel_ema10": _round_or_none(ar["ema10"], 4),
            "tv_ema31": _round_or_none(tr["ema31"], 4),
            "angel_ema31": _round_or_none(ar["ema31"], 4),
            "ema31_diff": _round_or_none(ar["ema31"] - tr["ema31"], 4) if pd.notna(ar["ema31"]) and pd.notna(tr["ema31"]) else None,
            "tv_signal": tr["signal"] if pd.notna(tr["signal"]) else None,
            "angel_signal": ar["signal"] if pd.notna(ar["signal"]) else None,
        })

    report.update({
        "angel_compared": True,
        "angel_bars": int(len(ag_eval)),
        "overlap_bars": int(len(overlap)),
        "missing_in_angel_count": len(missing_in_angel),
        "missing_in_angel_sample": missing_in_angel[:20],
        "missing_in_tv_count": len(missing_in_tv),
        "max_abs_diff": {
            "open": _max_diff("open"),
            "high": _max_diff("high"),
            "low": _max_diff("low"),
            "close": _max_diff("close"),
            "volume": _max_diff("volume"),
            "ema5": _max_diff("ema5"),
            "ema10": _max_diff("ema10"),
            "ema31": _max_diff("ema31"),
        },
        "matched_signals": matched_signals,
        "signal_mismatch_count": len(signal_mismatches),
        "signal_mismatches": signal_mismatches,
        "rows": rows,
    })
    return report
