from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import pandas as pd


@dataclass
class StrategyConfig:
    ema_fast: int = 5
    ema_mid: int = 10
    ema_slow: int = 31
    volume_length: int = 5
    rr_ratio: float = 2.0


REQUIRED_COLUMNS = {"open", "high", "low", "close", "volume"}


def calculate_indicators(candles: pd.DataFrame, config: StrategyConfig = StrategyConfig()) -> pd.DataFrame:
    """
    Calculate the indicators used by the supplied Pine Script.
    Input must contain completed OHLCV candles, oldest first.
    """
    missing = REQUIRED_COLUMNS - set(candles.columns)
    if missing:
        raise ValueError(f"Missing candle columns: {sorted(missing)}")
    if candles.empty:
        return candles.copy()

    df = candles.copy().sort_index()
    for col in REQUIRED_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # TradingView ta.ema is an exponential moving average with alpha=2/(length+1).
    df["ema5"] = df["close"].ewm(span=config.ema_fast, adjust=False, min_periods=1).mean()
    df["ema10"] = df["close"].ewm(span=config.ema_mid, adjust=False, min_periods=1).mean()
    df["ema31"] = df["close"].ewm(span=config.ema_slow, adjust=False, min_periods=1).mean()
    df["volume_sma"] = df["volume"].rolling(config.volume_length, min_periods=config.volume_length).mean()
    # Pine VWAP is visual only and is intentionally not part of signal conditions.
    return df


def evaluate_strategy(
    candles: pd.DataFrame,
    config: StrategyConfig = StrategyConfig(),
    initial_position: Optional[dict] = None,
) -> pd.DataFrame:
    """
    Stateful, closed-candle translation of the user's Pine Script.

    Expected columns: open, high, low, close, volume.
    Optional index: candle timestamps.

    Returns the input plus indicators and:
      buy_signal, sell_signal, signal, entry_price, stop_price, target_price,
      simulated_position, exit_event.

    Position state is simulated because the Pine strategy requires
    strategy.position_size == 0. `initial_position` can restore state between
    batches; persist the returned final position in the calling application.

    For a candle that touches both stop and target, this implementation uses
    the conservative stop-first assumption. Verify such bars against TradingView.
    """
    if config.rr_ratio <= 0:
        raise ValueError("rr_ratio must be greater than zero")

    df = calculate_indicators(candles, config)
    if df.empty:
        for col in ["buy_signal", "sell_signal", "signal", "entry_price",
                    "stop_price", "target_price", "simulated_position", "exit_event"]:
            df[col] = []
        return df

    bullish_move_away = False
    bearish_move_away = False
    bullish_retest_used = False
    bearish_retest_used = False

    position = dict(initial_position) if initial_position else None

    buy_signals, sell_signals, signals = [], [], []
    entries, stops, targets, positions, exits = [], [], [], [], []

    for _, row in df.iterrows():
        values = [row.get(c) for c in ["open", "high", "low", "close", "volume",
                                       "ema5", "ema10", "ema31", "volume_sma"]]
        if any(pd.isna(v) for v in values):
            buy_signals.append(False); sell_signals.append(False); signals.append(None)
            entries.append(None); stops.append(None); targets.append(None)
            positions.append("FLAT" if position is None else position["side"])
            exits.append(None)
            continue

        o, h, l, c, vol, ema5, ema10, ema31, vol_sma = map(float, values)
        bull_trend = ema5 > ema10 and ema10 > ema31
        bear_trend = ema5 < ema10 and ema10 < ema31

        zone_high = max(ema5, ema10)
        zone_low = min(ema5, ema10)
        in_zone = l <= zone_high and h >= zone_low
        volume_confirmed = vol > vol_sma

        if not bull_trend:
            bullish_move_away = False
            bullish_retest_used = False
        if not bear_trend:
            bearish_move_away = False
            bearish_retest_used = False

        if bull_trend and c > zone_high:
            bullish_move_away = True
        if bear_trend and c < zone_low:
            bearish_move_away = True

        bull_retest = bull_trend and bullish_move_away and in_zone
        bear_retest = bear_trend and bearish_move_away and in_zone
        bullish_candle = c > o
        bearish_candle = c < o

        # Simulate exits from a previously open position. An entry generated
        # on this candle is not eligible for stop/target evaluation until later bars.
        exit_event = None
        if position is not None:
            if position["side"] == "LONG":
                stop_hit = l <= position["stop_price"]
                target_hit = h >= position["target_price"]
                if stop_hit and target_hit:
                    exit_event = "STOP_AND_TARGET_TOUCHED_STOP_ASSUMED"
                    position = None
                elif stop_hit:
                    exit_event = "STOP"
                    position = None
                elif target_hit:
                    exit_event = "TARGET"
                    position = None
            elif position["side"] == "SHORT":
                stop_hit = h >= position["stop_price"]
                target_hit = l <= position["target_price"]
                if stop_hit and target_hit:
                    exit_event = "STOP_AND_TARGET_TOUCHED_STOP_ASSUMED"
                    position = None
                elif stop_hit:
                    exit_event = "STOP"
                    position = None
                elif target_hit:
                    exit_event = "TARGET"
                    position = None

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
            risk = c - l
            if risk > 0:
                entry, stop, target = c, l, c + risk * config.rr_ratio
                position = {"side": "LONG", "entry_price": entry,
                            "stop_price": stop, "target_price": target}
                bullish_retest_used = True
                signal = "BUY"

        elif sell:
            risk = h - c
            if risk > 0:
                entry, stop, target = c, h, c - risk * config.rr_ratio
                position = {"side": "SHORT", "entry_price": entry,
                            "stop_price": stop, "target_price": target}
                bearish_retest_used = True
                signal = "SELL"

        buy_signals.append(bool(signal == "BUY"))
        sell_signals.append(bool(signal == "SELL"))
        signals.append(signal)
        entries.append(entry)
        stops.append(stop)
        targets.append(target)
        positions.append("FLAT" if position is None else position["side"])
        exits.append(exit_event)

    df["buy_signal"] = buy_signals
    df["sell_signal"] = sell_signals
    df["signal"] = signals
    df["entry_price"] = entries
    df["stop_price"] = stops
    df["target_price"] = targets
    df["simulated_position"] = positions
    df["exit_event"] = exits
    return df


def latest_signal(candles: pd.DataFrame, config: StrategyConfig = StrategyConfig()) -> Optional[dict]:
    """Convenience wrapper: return the latest candle's signal if one exists."""
    result = evaluate_strategy(candles, config)
    if result.empty:
        return None
    row = result.iloc[-1]
    if not row.get("signal"):
        return None
    return {
        "signal": row["signal"],
        "signal_candle_high": float(row["high"]),
        "signal_candle_low": float(row["low"]),
        "entry_price": float(row["entry_price"]),
        "stop_price": float(row["stop_price"]),
        "target_price": float(row["target_price"]),
        "ema5": float(row["ema5"]),
        "ema10": float(row["ema10"]),
        "ema31": float(row["ema31"]),
        "volume": float(row["volume"]),
        "volume_sma": float(row["volume_sma"]),
    }
