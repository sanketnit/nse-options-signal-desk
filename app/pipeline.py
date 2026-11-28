"""Two-stage spot-to-stock-option signal confirmation."""
from __future__ import annotations
from datetime import date
from typing import Callable
import pandas as pd
from app.config import settings
from app.options import select_itm_contract, assess_option_liquidity
from app.pine_strategy import StrategyConfig, latest_signal


def evaluate_spot_to_option(*, underlying: str, spot_price: float, spot_candles: pd.DataFrame,
                            instrument_master: pd.DataFrame,
                            option_candles_loader: Callable[[str, str], pd.DataFrame],
                            option_quote_loader: Callable[[str, str], dict],
                            as_of: date | None = None,
                            strategy_config: StrategyConfig | None = None,
                            max_spread_pct: float | None = None,
                            min_open_interest: int | None = None) -> dict:
    """Return a final alert only when spot signal, option BUY, OI and liquidity pass.

    The loaders are injected so demo/tests never pretend to be live broker data.
    `option_candles_loader(exchange, token)` must return completed OHLCV candles.
    `option_quote_loader(exchange, token)` must return a normalized quote dict.
    """
    cfg = strategy_config or StrategyConfig()
    spot_signal = latest_signal(spot_candles, cfg)
    base = {"underlying": underlying, "final_alert": False, "status": "NO_SPOT_SIGNAL"}
    if not spot_signal:
        return base
    contract = select_itm_contract(instrument_master, underlying, spot_price,
                                   spot_signal["signal"], as_of=as_of)
    option_candles = option_candles_loader(contract.exchange, contract.token)
    option_signal = latest_signal(option_candles, cfg)
    result = {**base, "status": "WAITING_FOR_OPTION_CONFIRMATION",
              "spot_signal": spot_signal, "selected_option": contract.as_dict()}
    if not option_signal or option_signal["signal"] != "BUY":
        result["option_signal"] = option_signal
        return result
    quote = option_quote_loader(contract.exchange, contract.token)
    spread = settings.max_option_spread_pct if max_spread_pct is None else max_spread_pct
    min_oi = settings.min_option_oi if min_open_interest is None else min_open_interest
    liquidity = assess_option_liquidity(quote, max_spread_pct=spread, min_open_interest=min_oi)
    result.update({"option_signal": option_signal, "liquidity": liquidity,
                   "status": "FINAL_ALERT" if liquidity["passed"] else "REJECTED_LIQUIDITY",
                   "final_alert": liquidity["passed"]})
    if liquidity["passed"]:
        result["trade"] = {"action": "BUY", "instrument": contract.symbol,
                           "entry": option_signal["entry_price"],
                           "stop_loss": option_signal["stop_price"],
                           "target": option_signal["target_price"],
                           "lot_size": contract.lot_size}
    return result
