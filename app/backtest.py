"""Historical replay helpers. Supply timestamp-aligned, survivorship-aware data."""
from __future__ import annotations
import pandas as pd
from app.pine_strategy import StrategyConfig, evaluate_strategy


def backtest_spot_strategy(spot_candles: pd.DataFrame, config: StrategyConfig | None = None) -> dict:
    cfg = config or StrategyConfig()
    replay = evaluate_strategy(spot_candles, cfg)
    trades = replay[replay.signal.notna()].copy()
    return {"scope": "spot_only", "signals": int(len(trades)),
            "buy_signals": int((trades.signal == "BUY").sum()),
            "sell_signals": int((trades.signal == "SELL").sum()),
            "replay": replay}


def backtest_spot_to_option(spot_candles: pd.DataFrame,
                            option_candles_by_symbol: dict[str, pd.DataFrame],
                            contract_by_spot_signal: dict[tuple[pd.Timestamp, str], str],
                            liquidity_by_symbol: dict[str, pd.DataFrame] | None = None,
                            config: StrategyConfig | None = None,
                            max_wait_bars: int = 6) -> dict:
    """Research harness for the complete two-stage backtest.

    Keys in contract_by_spot_signal are (spot candle timestamp, 'CE'/'PE').
    After the spot signal, the selected option may confirm on a later candle,
    up to `max_wait_bars` completed option candles later. Option contracts must
    be the historical contracts valid at that time, not today's contracts.
    Liquidity/OI records must be timestamp-aligned with the option confirmation;
    missing records reject the candidate rather than being assumed to pass.
    """
    cfg = config or StrategyConfig()
    spot = evaluate_strategy(spot_candles, cfg)
    confirmed = []
    for ts, row in spot[spot.signal.notna()].iterrows():
        option_type = "CE" if row.signal == "BUY" else "PE"
        symbol = contract_by_spot_signal.get((ts, option_type))
        if not symbol or symbol not in option_candles_by_symbol:
            continue
        option = evaluate_strategy(option_candles_by_symbol[symbol], cfg)
        future = option.loc[option.index > ts]
        if max_wait_bars >= 0:
            future = future.head(max_wait_bars)
        confirmations = future[future.signal == "BUY"]
        if confirmations.empty:
            continue
        confirm_ts, confirm = confirmations.iloc[0].name, confirmations.iloc[0]
        liq = (liquidity_by_symbol or {}).get(symbol)
        if liq is None or confirm_ts not in liq.index or not bool(liq.loc[confirm_ts].get("passed", False)):
            continue
        confirmed.append({"spot_timestamp": ts, "confirmation_timestamp": confirm_ts,
                          "option_symbol": symbol, "entry": confirm["entry_price"],
                          "stop": confirm["stop_price"], "target": confirm["target_price"]})
    return {"scope": "spot_to_option", "spot_signals": int(spot.signal.notna().sum()),
            "confirmed_option_entries": confirmed, "confirmed_count": len(confirmed),
            "limitations": ["Requires historical expired option contracts and timestamp-aligned OHLCV/OI/bid-ask data.",
                            "This research harness does not estimate fill slippage, brokerage, taxes or market impact."]}
