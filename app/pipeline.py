"""Two-stage spot-to-stock-option signal confirmation with armed setup watch window."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Callable, Optional
import pandas as pd
from app.config import settings
from app.options import OptionContract, select_itm_contract, assess_option_liquidity
from app.pine_strategy import StrategyConfig, latest_signal, latest_bar_state


def strike_reference_price(spot_signal: dict, fallback_price: float) -> float:
    """Spot BUY uses signal candle HIGH; Spot SELL uses signal candle LOW."""
    direction = str(spot_signal.get("signal") or "").upper()
    if direction == "BUY" and spot_signal.get("signal_candle_high") is not None:
        return float(spot_signal["signal_candle_high"])
    if direction == "SELL" and spot_signal.get("signal_candle_low") is not None:
        return float(spot_signal["signal_candle_low"])
    return float(fallback_price)


def build_armed_setup(
    *,
    underlying: str,
    session_date: date,
    spot_signal: dict,
    contract: OptionContract,
    armed_at: datetime,
    watch_minutes: int | None = None,
) -> dict:
    """Create a 60-minute armed setup record locking the selected ITM contract."""
    mins = settings.setup_watch_minutes if watch_minutes is None else watch_minutes
    expires_at = armed_at + timedelta(minutes=mins)
    return {
        "underlying": underlying.upper(),
        "session_date": session_date.isoformat(),
        "side": str(spot_signal["signal"]).upper(),
        "option_type": contract.option_type,
        "option_symbol": contract.symbol,
        "option_token": str(contract.token),
        "strike": float(contract.strike),
        "expiry": contract.expiry.isoformat(),
        "lot_size": int(contract.lot_size),
        "exchange": contract.exchange,
        "spot_signal_ts": str(spot_signal.get("timestamp") or armed_at.isoformat()),
        "spot_signal_high": float(spot_signal["signal_candle_high"]),
        "spot_signal_low": float(spot_signal["signal_candle_low"]),
        "spot_signal_close": float(spot_signal["entry_price"]),
        "spot_stop_price": float(spot_signal["stop_price"]),
        "armed_at": armed_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        "status": "ARMED",
        "selected_option": contract.as_dict(),
        "spot_signal": spot_signal,
    }


def check_setup_invalidation(setup: dict, spot_state: dict | None, now: datetime) -> str | None:
    """Return invalidation reason if setup expired, broke EMA trend, or breached spot SL."""
    try:
        expires_at = datetime.fromisoformat(str(setup["expires_at"]))
        now_cmp = now
        if expires_at.tzinfo is not None and now_cmp.tzinfo is None:
            now_cmp = now_cmp.replace(tzinfo=expires_at.tzinfo)
        elif expires_at.tzinfo is None and now_cmp.tzinfo is not None:
            expires_at = expires_at.replace(tzinfo=now_cmp.tzinfo)
        if now_cmp > expires_at:
            return "EXPIRED_WINDOW"
    except Exception:
        pass

    if not spot_state:
        return None

    side = str(setup.get("side") or "").upper()
    stop_px = float(setup["spot_stop_price"])
    if side == "BUY":
        if not spot_state.get("bull_trend"):
            return "INVALIDATED_TREND_BREAK"
        if spot_state.get("low") is not None and float(spot_state["low"]) <= stop_px:
            return "INVALIDATED_SPOT_SL"
    elif side == "SELL":
        if not spot_state.get("bear_trend"):
            return "INVALIDATED_TREND_BREAK"
        if spot_state.get("high") is not None and float(spot_state["high"]) >= stop_px:
            return "INVALIDATED_SPOT_SL"
    return None


def evaluate_option_confirmation(
    *,
    underlying: str,
    spot_signal: dict,
    contract: OptionContract,
    option_candles: pd.DataFrame,
    option_quote_loader: Callable[[str, str], dict],
    oi_evaluator: Optional[Callable[[OptionContract, str], dict]] = None,
    strategy_config: StrategyConfig | None = None,
    max_spread_pct: float | None = None,
    min_open_interest: int | None = None,
) -> dict:
    """Stage 2: check option BUY signal -> liquidity -> positive OI filter."""
    cfg = strategy_config or StrategyConfig()
    option_signal = latest_signal(option_candles, cfg)
    result = {
        "underlying": underlying.upper(),
        "final_alert": False,
        "status": "WAITING_FOR_OPTION_CONFIRMATION",
        "spot_signal": spot_signal,
        "selected_option": contract.as_dict(),
        "option_signal": option_signal,
    }
    if not option_signal or option_signal["signal"] != "BUY":
        return result

    quote = option_quote_loader(contract.exchange, contract.token)
    spread = settings.max_option_spread_pct if max_spread_pct is None else max_spread_pct
    min_oi = settings.min_option_oi if min_open_interest is None else min_open_interest
    liquidity = assess_option_liquidity(quote, max_spread_pct=spread, min_open_interest=min_oi)
    result["liquidity"] = liquidity
    if not liquidity["passed"]:
        result["status"] = "REJECTED_LIQUIDITY"
        return result

    if oi_evaluator is not None:
        oi_check = oi_evaluator(contract, str(spot_signal["signal"]).upper())
        result["oi_filter"] = oi_check
        if not oi_check.get("passed"):
            result["status"] = "REJECTED_OI" if oi_check.get("available") else "REJECTED_OI_UNAVAILABLE"
            return result

    result["status"] = "FINAL_ALERT"
    result["final_alert"] = True
    result["trade"] = {
        "action": "BUY",
        "instrument": contract.symbol,
        "option_type": contract.option_type,
        "strike": contract.strike,
        "expiry": contract.expiry.isoformat(),
        "entry": option_signal["entry_price"],
        "stop_loss": option_signal["stop_price"],
        "target": option_signal["target_price"],
        "lot_size": contract.lot_size,
    }
    return result


def evaluate_spot_to_option(
    *,
    underlying: str,
    spot_price: float,
    spot_candles: pd.DataFrame,
    instrument_master: pd.DataFrame,
    option_candles_loader: Callable[[str, str], pd.DataFrame],
    option_quote_loader: Callable[[str, str], dict],
    as_of: date | None = None,
    strategy_config: StrategyConfig | None = None,
    max_spread_pct: float | None = None,
    min_open_interest: int | None = None,
    allowed_signal: str | None = None,
    oi_evaluator: Optional[Callable[[OptionContract, str], dict]] = None,
) -> dict:
    """Single-bar spot->option confirmation helper (used by tests & stateless replay).

    Uses signal candle HIGH for spot BUY (CE) and signal candle LOW for spot SELL (PE).
    """
    cfg = strategy_config or StrategyConfig()
    spot_signal = latest_signal(spot_candles, cfg)
    base = {"underlying": underlying, "final_alert": False, "status": "NO_SPOT_SIGNAL"}
    if not spot_signal:
        return base
    if allowed_signal and spot_signal["signal"].upper() != allowed_signal.upper():
        return {**base, "status": "SKIPPED_SIDE_MISMATCH", "spot_signal": spot_signal}

    ref_px = strike_reference_price(spot_signal, spot_price)
    contract = select_itm_contract(
        instrument_master,
        underlying,
        ref_px,
        spot_signal["signal"],
        as_of=as_of,
        roll_if_sessions_le=settings.expiry_roll_sessions,
    )
    option_candles = option_candles_loader(contract.exchange, contract.token)
    return evaluate_option_confirmation(
        underlying=underlying,
        spot_signal=spot_signal,
        contract=contract,
        option_candles=option_candles,
        option_quote_loader=option_quote_loader,
        oi_evaluator=oi_evaluator,
        strategy_config=cfg,
        max_spread_pct=max_spread_pct,
        min_open_interest=min_open_interest,
    )
