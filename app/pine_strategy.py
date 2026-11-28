"""TradingView Pine Script v5 exact-parity strategy engine.

Matches the user's strategy:
  "EMA 5/10/31 + Volume SMA | First Clean Retest + VWAP"
  (VWAP is visual-only and does NOT affect buy/sell conditions.)

Key parity guarantees vs TradingView:
  - ta.ema(close, N): na for first N-1 valid bars, seeded with ta.sma(close, N)
    on bar N, then alpha = 2 / (N + 1) recursive smoothing.
  - ta.sma(volume, 5): rolling arithmetic mean requiring full 5 bars.
  - Closed-bar filtering via drop_incomplete_candle() so forming bars are never
    evaluated as closed signals.
  - Stateful simulation of bullishMoveAway, bearishMoveAway, bullishRetestUsed,
    bearishRetestUsed, and strategy.position_size == 0 with TradingView's
    open-proximity tie-breaker when a bar touches both stop and target.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional
import numpy as np
import pandas as pd


@dataclass
class StrategyConfig:
    ema_fast: int = 5
    ema_mid: int = 10
    ema_slow: int = 31
    volume_length: int = 5
    rr_ratio: float = 2.0
    tie_breaker: str = "tv_ohlc"  # "tv_ohlc" (TradingView open-proximity) | "stop_first"


REQUIRED_COLUMNS = {"open", "high", "low", "close", "volume"}


def pine_ema(series: pd.Series, length: int) -> pd.Series:
    """Exact TradingView Pine Script v5 ta.ema(source, length).

    Returns NaN until `length` non-NaN observations exist, seeds the first value
    with their simple moving average (ta.sma), then applies alpha = 2/(length+1).
    """
    if length < 1:
        raise ValueError("EMA length must be >= 1")
    values = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
    n = len(values)
    out = np.full(n, np.nan, dtype=float)
    if n == 0:
        return pd.Series(out, index=series.index, dtype=float)

    alpha = 2.0 / (length + 1.0)
    seed_buf: list[float] = []
    prev_ema = np.nan

    for i in range(n):
        v = values[i]
        if np.isnan(v):
            continue
        if np.isnan(prev_ema):
            seed_buf.append(v)
            if len(seed_buf) == length:
                prev_ema = float(np.mean(seed_buf))
                out[i] = prev_ema
        else:
            prev_ema = alpha * v + (1.0 - alpha) * prev_ema
            out[i] = prev_ema

    return pd.Series(out, index=series.index, dtype=float)


def drop_incomplete_candle(
    candles: pd.DataFrame,
    now: datetime,
    interval_minutes: int = 5,
) -> pd.DataFrame:
    """Drop any currently forming candle whose open timestamp >= current bar open.

    Angel One FIVE_MINUTE candles are timestamped by bar OPEN time:
      - 09:15 bar covers 09:15:00..09:19:59 and completes at 09:20:00.
      - At 09:20:15, floor_bar_open = 09:20:00, so keeping index < 09:20:00
        retains 09:15 as the latest completed bar and drops any live 09:20 bar.
    """
    if candles is None or candles.empty:
        return candles
    if not isinstance(candles.index, pd.DatetimeIndex):
        return candles

    floored_minute = (now.minute // interval_minutes) * interval_minutes
    bar_open = now.replace(minute=floored_minute, second=0, microsecond=0)
    cutoff = pd.Timestamp(bar_open)

    idx = candles.index
    if idx.tz is None and cutoff.tzinfo is not None:
        cutoff = cutoff.tz_localize(None)
    elif idx.tz is not None and cutoff.tzinfo is None:
        cutoff = cutoff.tz_localize(idx.tz)
    elif idx.tz is not None and cutoff.tzinfo is not None:
        cutoff = cutoff.tz_convert(idx.tz)

    return candles.loc[idx < cutoff].copy()


def calculate_session_vwap(candles: pd.DataFrame) -> pd.Series:
    """Visual-only intraday session VWAP (hlc3, reset daily) for chart display."""
    if candles.empty:
        return pd.Series(dtype=float, index=candles.index)
    hlc3 = (candles["high"] + candles["low"] + candles["close"]) / 3.0
    vol = candles["volume"].clip(lower=0)
    if isinstance(candles.index, pd.DatetimeIndex):
        day_key = candles.index.normalize()
        cum_pv = (hlc3 * vol).groupby(day_key).cumsum()
        cum_v = vol.groupby(day_key).cumsum().replace(0, np.nan)
        return cum_pv / cum_v
    cum_pv = (hlc3 * vol).cumsum()
    cum_v = vol.cumsum().replace(0, np.nan)
    return cum_pv / cum_v


def calculate_indicators(candles: pd.DataFrame, config: StrategyConfig = StrategyConfig()) -> pd.DataFrame:
    """Calculate the exact indicators used by the supplied Pine Script.

    Input must contain completed OHLCV candles, oldest first.
    VWAP is intentionally NOT added to strategy columns (visual only).
    """
    missing = REQUIRED_COLUMNS - set(candles.columns)
    if missing:
        raise ValueError(f"Missing candle columns: {sorted(missing)}")
    if candles.empty:
        return candles.copy()

    df = candles.copy().sort_index()
    for col in REQUIRED_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df["ema5"] = pine_ema(df["close"], config.ema_fast)
    df["ema10"] = pine_ema(df["close"], config.ema_mid)
    df["ema31"] = pine_ema(df["close"], config.ema_slow)
    df["volume_sma"] = df["volume"].rolling(config.volume_length, min_periods=config.volume_length).mean()
    return df


def _resolve_both_touched(side: str, open_px: float, high_px: float, low_px: float, tie_breaker: str) -> str:
    if tie_breaker == "stop_first":
        return "STOP_AND_TARGET_TOUCHED_STOP_ASSUMED"
    # TradingView standard broker emulator OHLC heuristic:
    # whichever of high/low is closer to open is assumed to be hit first.
    high_first = abs(open_px - high_px) < abs(open_px - low_px)
    if side == "LONG":
        return "BOTH_TOUCHED_TARGET_FIRST_TV" if high_first else "BOTH_TOUCHED_STOP_FIRST_TV"
    return "BOTH_TOUCHED_STOP_FIRST_TV" if high_first else "BOTH_TOUCHED_TARGET_FIRST_TV"


def evaluate_strategy(
    candles: pd.DataFrame,
    config: StrategyConfig = StrategyConfig(),
    initial_position: Optional[dict] = None,
) -> pd.DataFrame:
    """Stateful, closed-candle translation of the user's Pine Script v5.

    Expected columns: open, high, low, close, volume.
    Optional index: candle timestamps.
    """
    if config.rr_ratio <= 0:
        raise ValueError("rr_ratio must be greater than zero")

    df = calculate_indicators(candles, config)
    extra_cols = [
        "bull_trend", "bear_trend", "in_zone", "volume_confirmed",
        "bullish_move_away", "bearish_move_away",
        "bullish_retest_used", "bearish_retest_used",
        "buy_signal", "sell_signal", "signal",
        "entry_price", "stop_price", "target_price",
        "simulated_position", "exit_event",
    ]
    if df.empty:
        for col in extra_cols:
            df[col] = []
        return df

    bullish_move_away = False
    bearish_move_away = False
    bullish_retest_used = False
    bearish_retest_used = False

    position = dict(initial_position) if initial_position else None

    bull_trends, bear_trends, in_zones, vol_confs = [], [], [], []
    b_moves, s_moves, b_useds, s_useds = [], [], [], []
    buy_signals, sell_signals, signals = [], [], []
    entries, stops, targets, positions, exits = [], [], [], [], []

    for _, row in df.iterrows():
        o = row["open"]
        h = row["high"]
        l = row["low"]
        c = row["close"]
        vol = row["volume"]
        ema5 = row["ema5"]
        ema10 = row["ema10"]
        ema31 = row["ema31"]
        vol_sma = row["volume_sma"]

        # Simulate intrabar exit on previously open position first (matches TV strategy.exit).
        exit_event = None
        if position is not None and not any(pd.isna(x) for x in (o, h, l, c)):
            o_f, h_f, l_f = float(o), float(h), float(l)
            if position["side"] == "LONG":
                stop_hit = l_f <= position["stop_price"]
                target_hit = h_f >= position["target_price"]
                if stop_hit and target_hit:
                    exit_event = _resolve_both_touched("LONG", o_f, h_f, l_f, config.tie_breaker)
                    position = None
                elif stop_hit:
                    exit_event = "STOP"
                    position = None
                elif target_hit:
                    exit_event = "TARGET"
                    position = None
            elif position["side"] == "SHORT":
                stop_hit = h_f >= position["stop_price"]
                target_hit = l_f <= position["target_price"]
                if stop_hit and target_hit:
                    exit_event = _resolve_both_touched("SHORT", o_f, h_f, l_f, config.tie_breaker)
                    position = None
                elif stop_hit:
                    exit_event = "STOP"
                    position = None
                elif target_hit:
                    exit_event = "TARGET"
                    position = None

        emas_valid = not any(pd.isna(x) for x in (o, h, l, c, ema5, ema10, ema31))
        if not emas_valid:
            # In Pine Script, comparisons with na evaluate to false, so not bullTrend is true.
            bull_trend = False
            bear_trend = False
            in_zone = False
            volume_confirmed = False
            bullish_move_away = False
            bearish_move_away = False
            bullish_retest_used = False
            bearish_retest_used = False

            bull_trends.append(False); bear_trends.append(False)
            in_zones.append(False); vol_confs.append(False)
            b_moves.append(False); s_moves.append(False)
            b_useds.append(False); s_useds.append(False)
            buy_signals.append(False); sell_signals.append(False); signals.append(None)
            entries.append(None); stops.append(None); targets.append(None)
            positions.append("FLAT" if position is None else position["side"])
            exits.append(exit_event)
            continue

        o_f, h_f, l_f, c_f = float(o), float(h), float(l), float(c)
        e5, e10, e31 = float(ema5), float(ema10), float(ema31)

        bull_trend = e5 > e10 and e10 > e31
        bear_trend = e5 < e10 and e10 < e31

        zone_high = max(e5, e10)
        zone_low = min(e5, e10)
        in_zone = l_f <= zone_high and h_f >= zone_low
        volume_confirmed = (not pd.isna(vol)) and (not pd.isna(vol_sma)) and (float(vol) > float(vol_sma))

        # Pine order: reset moveAway if trend changed, then set moveAway on current bar.
        if not bull_trend:
            bullish_move_away = False
            bullish_retest_used = False
        if not bear_trend:
            bearish_move_away = False
            bearish_retest_used = False

        if bull_trend and c_f > zone_high:
            bullish_move_away = True
        if bear_trend and c_f < zone_low:
            bearish_move_away = True

        bull_retest = bull_trend and bullish_move_away and in_zone
        bear_retest = bear_trend and bearish_move_away and in_zone
        bullish_candle = c_f > o_f
        bearish_candle = c_f < o_f

        buy = (
            bull_retest and bullish_candle and volume_confirmed
            and not bullish_retest_used and position is None
        )
        sell = (
            bear_retest and bearish_candle and volume_confirmed
            and not bearish_retest_used and position is None
        )

        entry = stop = target = None
        signal = None

        if buy:
            risk = c_f - l_f
            if risk > 0:
                entry, stop, target = c_f, l_f, c_f + risk * config.rr_ratio
                position = {
                    "side": "LONG",
                    "entry_price": entry,
                    "stop_price": stop,
                    "target_price": target,
                }
                bullish_retest_used = True
                signal = "BUY"

        elif sell:
            risk = h_f - c_f
            if risk > 0:
                entry, stop, target = c_f, h_f, c_f - risk * config.rr_ratio
                position = {
                    "side": "SHORT",
                    "entry_price": entry,
                    "stop_price": stop,
                    "target_price": target,
                }
                bearish_retest_used = True
                signal = "SELL"

        bull_trends.append(bull_trend); bear_trends.append(bear_trend)
        in_zones.append(in_zone); vol_confs.append(volume_confirmed)
        b_moves.append(bullish_move_away); s_moves.append(bearish_move_away)
        b_useds.append(bullish_retest_used); s_useds.append(bearish_retest_used)
        buy_signals.append(bool(signal == "BUY"))
        sell_signals.append(bool(signal == "SELL"))
        signals.append(signal)
        entries.append(entry)
        stops.append(stop)
        targets.append(target)
        positions.append("FLAT" if position is None else position["side"])
        exits.append(exit_event)

    df["bull_trend"] = bull_trends
    df["bear_trend"] = bear_trends
    df["in_zone"] = in_zones
    df["volume_confirmed"] = vol_confs
    df["bullish_move_away"] = b_moves
    df["bearish_move_away"] = s_moves
    df["bullish_retest_used"] = b_useds
    df["bearish_retest_used"] = s_useds
    df["buy_signal"] = buy_signals
    df["sell_signal"] = sell_signals
    df["signal"] = signals
    df["entry_price"] = entries
    df["stop_price"] = stops
    df["target_price"] = targets
    df["simulated_position"] = positions
    df["exit_event"] = exits
    return df


def latest_bar_state(candles: pd.DataFrame, config: StrategyConfig = StrategyConfig()) -> Optional[dict]:
    """Return full state & signal metadata for the latest completed candle."""
    result = evaluate_strategy(candles, config)
    if result.empty:
        return None
    row = result.iloc[-1]
    ts = result.index[-1]
    def _opt_float(val):
        return None if pd.isna(val) else float(val)
    return {
        "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
        "open": _opt_float(row["open"]),
        "high": _opt_float(row["high"]),
        "low": _opt_float(row["low"]),
        "close": _opt_float(row["close"]),
        "volume": _opt_float(row["volume"]),
        "ema5": _opt_float(row["ema5"]),
        "ema10": _opt_float(row["ema10"]),
        "ema31": _opt_float(row["ema31"]),
        "volume_sma": _opt_float(row["volume_sma"]),
        "bull_trend": bool(row["bull_trend"]),
        "bear_trend": bool(row["bear_trend"]),
        "in_zone": bool(row["in_zone"]),
        "volume_confirmed": bool(row["volume_confirmed"]),
        "bullish_move_away": bool(row["bullish_move_away"]),
        "bearish_move_away": bool(row["bearish_move_away"]),
        "simulated_position": row["simulated_position"],
        "exit_event": row["exit_event"],
        "signal": row["signal"] if pd.notna(row["signal"]) else None,
        "signal_candle_high": _opt_float(row["high"]),
        "signal_candle_low": _opt_float(row["low"]),
        "entry_price": _opt_float(row["entry_price"]),
        "stop_price": _opt_float(row["stop_price"]),
        "target_price": _opt_float(row["target_price"]),
    }


def latest_signal(candles: pd.DataFrame, config: StrategyConfig = StrategyConfig()) -> Optional[dict]:
    """Convenience wrapper: return the latest candle's signal if one exists."""
    state = latest_bar_state(candles, config)
    if not state or not state.get("signal"):
        return None
    return {
        "signal": state["signal"],
        "timestamp": state["timestamp"],
        "signal_candle_high": state["signal_candle_high"],
        "signal_candle_low": state["signal_candle_low"],
        "entry_price": state["entry_price"],
        "stop_price": state["stop_price"],
        "target_price": state["target_price"],
        "ema5": state["ema5"],
        "ema10": state["ema10"],
        "ema31": state["ema31"],
        "volume": state["volume"],
        "volume_sma": state["volume_sma"],
    }
