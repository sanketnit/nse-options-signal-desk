"""NSE stock-option contract selection helpers for Angel One's instrument master."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import date, datetime, timedelta
from typing import Any
import pandas as pd

@dataclass(frozen=True)
class OptionContract:
    symbol: str
    token: str
    underlying: str
    expiry: date
    option_type: str
    strike: float
    lot_size: int
    exchange: str = "NFO"

    def as_dict(self):
        result = asdict(self)
        result["expiry"] = self.expiry.isoformat()
        return result


def _expiry(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (datetime, date)):
        return value.date() if isinstance(value, datetime) else value
    raw = str(value).strip()
    for fmt in ("%d%b%Y", "%Y-%m-%d", "%d-%b-%Y", "%d%b%y"):
        try:
            return datetime.strptime(raw.upper(), fmt).date()
        except ValueError:
            pass
    try:
        return pd.to_datetime(raw, errors="raise").date()
    except Exception:
        return None


def _strike(value: Any, spot_price: float) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    # Angel One's master commonly stores strike in paise (e.g. 2500000 = 25000).
    if number > max(spot_price * 10, 100000):
        number /= 100.0
    return number if number > 0 else None


def option_contracts(master: pd.DataFrame, underlying: str, as_of: date | None = None) -> list[OptionContract]:
    required = {"exch_seg", "instrumenttype", "name", "symbol", "token", "expiry", "strike"}
    missing = required - set(master.columns)
    if missing:
        raise ValueError(f"Instrument master missing option fields: {sorted(missing)}")
    as_of = as_of or date.today()
    df = master[(master.exch_seg.astype(str).str.upper() == "NFO") &
                (master.instrumenttype.astype(str).str.upper() == "OPTSTK") &
                (master.name.astype(str).str.upper() == underlying.upper())].copy()
    out = []
    for row in df.to_dict("records"):
        exp = _expiry(row.get("expiry"))
        sym = str(row.get("symbol", "")).upper()
        opt_type = "CE" if sym.endswith("CE") else "PE" if sym.endswith("PE") else ""
        try:
            lot = int(float(row.get("lotsize", row.get("lot_size", 0))))
        except (TypeError, ValueError):
            lot = 0
        try:
            raw_strike = float(row.get("strike"))
            # Angel One's OPTSTK master encodes strikes as strike * 100.
            strike = raw_strike / 100.0 if raw_strike > 10000 else raw_strike
        except (TypeError, ValueError):
            strike = None
        if exp and exp >= as_of and opt_type and strike and lot > 0:
            out.append(OptionContract(sym, str(row["token"]), underlying.upper(), exp, opt_type, strike, lot))
    return out


def trading_sessions_to(expiry: date, as_of: date) -> int:
    """Weekday estimate; exchange holidays are not subtracted in this starter."""
    return int(len(pd.bdate_range(as_of + timedelta(days=1), expiry)))


def select_itm_contract(master: pd.DataFrame, underlying: str, spot_price: float,
                        spot_signal: str, as_of: date | None = None,
                        roll_if_sessions_le: int = 3) -> OptionContract:
    """Map spot BUY->nearest ITM CE; spot SELL->nearest ITM PE.

    Expiry policy follows the supplied n8n workflow: nearest expiry, rolling to
    the following expiry when three or fewer weekday sessions remain.
    """
    as_of = as_of or date.today()
    direction = spot_signal.upper()
    if direction not in {"BUY", "SELL"}:
        raise ValueError("spot_signal must be BUY or SELL")
    contracts = option_contracts(master, underlying, as_of)
    if not contracts:
        raise LookupError(f"No future OPTSTK contracts found for {underlying}")
    expiries = sorted({c.expiry for c in contracts})
    chosen_expiry = expiries[0]
    if trading_sessions_to(chosen_expiry, as_of) <= roll_if_sessions_le and len(expiries) > 1:
        chosen_expiry = expiries[1]
    opt_type = "CE" if direction == "BUY" else "PE"
    candidates = [c for c in contracts if c.expiry == chosen_expiry and c.option_type == opt_type]
    if direction == "BUY":
        itm = [c for c in candidates if c.strike < spot_price]
        return max(itm, key=lambda c: c.strike) if itm else (_raise_no_itm(underlying, opt_type, chosen_expiry))
    itm = [c for c in candidates if c.strike > spot_price]
    return min(itm, key=lambda c: c.strike) if itm else (_raise_no_itm(underlying, opt_type, chosen_expiry))


def _raise_no_itm(underlying, opt_type, expiry):
    raise LookupError(f"No ITM {opt_type} contract for {underlying} at expiry {expiry}")


def assess_option_liquidity(quote: dict, max_spread_pct: float = 2.0,
                            min_open_interest: int = 1) -> dict:
    """Fail closed when bid/ask, depth or OI is missing; never infer missing data."""
    def number(*keys):
        for key in keys:
            value = quote.get(key)
            if value not in (None, ""):
                try: return float(value)
                except (TypeError, ValueError): pass
        return None
    bid = number("best_bid_price", "bidPrice", "bid")
    ask = number("best_ask_price", "askPrice", "ask")
    bid_qty = number("best_bid_qty", "bidQty", "buyQty")
    ask_qty = number("best_ask_qty", "askQty", "sellQty")
    oi = number("opnInterest", "openInterest", "oi")
    spread = ((ask - bid) / ((ask + bid) / 2) * 100) if bid and ask and ask >= bid and (ask + bid) > 0 else None
    checks = {
        "two_sided_quote": bid is not None and ask is not None and bid > 0 and ask >= bid,
        "bid_depth": bid_qty is not None and bid_qty > 0,
        "ask_depth": ask_qty is not None and ask_qty > 0,
        "spread_within_limit": spread is not None and spread <= max_spread_pct,
        "open_interest_available": oi is not None and oi >= min_open_interest,
    }
    return {"passed": all(checks.values()), "checks": checks, "bid": bid, "ask": ask,
            "spread_pct": round(spread, 3) if spread is not None else None,
            "open_interest": int(oi) if oi is not None else None}
