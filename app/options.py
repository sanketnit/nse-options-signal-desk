"""NSE stock-option contract selection, liquidity, and positive OI filter helpers."""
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

    def as_dict(self) -> dict:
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


def option_contracts(master: pd.DataFrame, underlying: str, as_of: date | None = None) -> list[OptionContract]:
    required = {"exch_seg", "instrumenttype", "name", "symbol", "token", "expiry", "strike"}
    missing = required - set(master.columns)
    if missing:
        raise ValueError(f"Instrument master missing option fields: {sorted(missing)}")
    as_of = as_of or date.today()
    df = master[
        (master.exch_seg.astype(str).str.upper() == "NFO")
        & (master.instrumenttype.astype(str).str.upper() == "OPTSTK")
        & (master.name.astype(str).str.upper() == underlying.upper())
    ].copy()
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
    """Weekday estimate; exchange holidays are not subtracted."""
    return int(len(pd.bdate_range(as_of + timedelta(days=1), expiry)))


def select_itm_contract(
    master: pd.DataFrame,
    underlying: str,
    reference_price: float,
    spot_signal: str,
    as_of: date | None = None,
    roll_if_sessions_le: int = 3,
) -> OptionContract:
    """Map spot BUY->nearest ITM CE (< reference_price); spot SELL->nearest ITM PE (> reference_price).

    Per agreed spec:
      - Spot BUY passes signal candle HIGH as `reference_price` (strike strictly < HIGH).
      - Spot SELL passes signal candle LOW as `reference_price` (strike strictly > LOW).
      - Expiry policy: nearest expiry, rolling to next expiry when <= 3 weekday sessions remain.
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
        itm = [c for c in candidates if c.strike < reference_price]
        return max(itm, key=lambda c: c.strike) if itm else _raise_no_itm(underlying, opt_type, chosen_expiry)
    itm = [c for c in candidates if c.strike > reference_price]
    return min(itm, key=lambda c: c.strike) if itm else _raise_no_itm(underlying, opt_type, chosen_expiry)


def near_atm_contracts(
    master: pd.DataFrame,
    underlying: str,
    spot_price: float,
    expiry: date,
    radius: int = 3,
    as_of: date | None = None,
) -> list[OptionContract]:
    """Return CE and PE contracts within ±`radius` strikes around ATM for `expiry`."""
    contracts = [c for c in option_contracts(master, underlying, as_of or expiry) if c.expiry == expiry]
    if not contracts:
        return []
    strikes = sorted({c.strike for c in contracts})
    atm_idx = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot_price))
    lo = max(0, atm_idx - radius)
    hi = min(len(strikes), atm_idx + radius + 1)
    selected_strikes = set(strikes[lo:hi])
    return [c for c in contracts if c.strike in selected_strikes]


def _raise_no_itm(underlying: str, opt_type: str, expiry: date):
    raise LookupError(f"No ITM {opt_type} contract for {underlying} at expiry {expiry}")


def assess_option_liquidity(
    quote: dict,
    max_spread_pct: float = 2.0,
    min_open_interest: int = 1,
) -> dict:
    """Fail closed when bid/ask, depth or OI is missing; never infer missing data."""
    def number(*keys):
        for key in keys:
            value = quote.get(key)
            if value not in (None, ""):
                try:
                    return float(value)
                except (TypeError, ValueError):
                    pass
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
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "bid": bid,
        "ask": ask,
        "spread_pct": round(spread, 3) if spread is not None else None,
        "open_interest": int(oi) if oi is not None else None,
    }


def evaluate_positive_oi_filter(
    *,
    spot_signal: str,
    contract_oi: float | None,
    contract_change_in_oi: float | None,
    near_atm_ce_oi_change: float | None,
    near_atm_pe_oi_change: float | None,
    source: str,
    min_open_interest: int = 1,
) -> dict:
    """Fail-closed positive OI confirmation filter.

    Requires BOTH:
      1. Selected ITM option contract has positive intraday OI buildup (`contract_change_in_oi > 0`)
         and `contract_oi >= min_open_interest`.
      2. Near-ATM (±3 strikes) option chain OI bias aligns with direction:
         - BUY (CE): `near_atm_pe_oi_change > near_atm_ce_oi_change`
         - SELL (PE): `near_atm_ce_oi_change > near_atm_pe_oi_change`
    """
    direction = spot_signal.upper()
    if direction not in {"BUY", "SELL"}:
        raise ValueError("spot_signal must be BUY or SELL")

    data_available = all(
        v is not None
        for v in (contract_oi, contract_change_in_oi, near_atm_ce_oi_change, near_atm_pe_oi_change)
    )
    if not data_available:
        return {
            "passed": False,
            "available": False,
            "source": source,
            "reason": "OI change data unavailable (fail-closed)",
            "checks": {
                "oi_data_available": False,
                "contract_oi_min": False,
                "contract_oi_positive_buildup": False,
                "chain_oi_bias_aligned": False,
            },
            "contract_oi": int(contract_oi) if contract_oi is not None else None,
            "contract_change_in_oi": contract_change_in_oi,
            "near_atm_ce_oi_change": near_atm_ce_oi_change,
            "near_atm_pe_oi_change": near_atm_pe_oi_change,
        }

    contract_oi_min = float(contract_oi) >= min_open_interest
    contract_buildup = float(contract_change_in_oi) > 0
    if direction == "BUY":
        bias_aligned = float(near_atm_pe_oi_change) > float(near_atm_ce_oi_change)
        bias_label = "PE OI chg > CE OI chg (Bullish)"
    else:
        bias_aligned = float(near_atm_ce_oi_change) > float(near_atm_pe_oi_change)
        bias_label = "CE OI chg > PE OI chg (Bearish)"

    checks = {
        "oi_data_available": True,
        "contract_oi_min": contract_oi_min,
        "contract_oi_positive_buildup": contract_buildup,
        "chain_oi_bias_aligned": bias_aligned,
    }
    passed = all(checks.values())
    reasons = []
    if not contract_oi_min:
        reasons.append(f"OI {int(contract_oi)} < min {min_open_interest}")
    if not contract_buildup:
        reasons.append(f"contract changeInOI {contract_change_in_oi:+.0f} <= 0")
    if not bias_aligned:
        reasons.append(
            f"chain bias failed ({bias_label}; PE Δ={near_atm_pe_oi_change:+.0f}, CE Δ={near_atm_ce_oi_change:+.0f})"
        )

    return {
        "passed": passed,
        "available": True,
        "source": source,
        "reason": "positive OI confirmed" if passed else "; ".join(reasons),
        "checks": checks,
        "contract_oi": int(contract_oi),
        "contract_change_in_oi": round(float(contract_change_in_oi), 2),
        "near_atm_ce_oi_change": round(float(near_atm_ce_oi_change), 2),
        "near_atm_pe_oi_change": round(float(near_atm_pe_oi_change), 2),
    }


def assess_oi_from_nse_chain(
    chain: dict,
    *,
    strike: float,
    spot_signal: str,
    spot_price: float,
    radius: int = 3,
    min_open_interest: int = 1,
) -> dict:
    """Compute positive OI filter from a parsed NSE Option Chain response."""
    rows = chain.get("rows") or []
    if not rows:
        return evaluate_positive_oi_filter(
            spot_signal=spot_signal,
            contract_oi=None,
            contract_change_in_oi=None,
            near_atm_ce_oi_change=None,
            near_atm_pe_oi_change=None,
            source=chain.get("source") or "nse_chain_empty",
            min_open_interest=min_open_interest,
        )

    opt_type = "CE" if spot_signal.upper() == "BUY" else "PE"
    target_row = min(rows, key=lambda r: abs(float(r["strike"]) - float(strike)))
    if abs(float(target_row["strike"]) - float(strike)) > 0.01:
        target_leg = None
    else:
        target_leg = target_row.get(opt_type)

    ref_spot = float(chain.get("underlying_value") or spot_price)
    atm_idx = min(range(len(rows)), key=lambda i: abs(float(rows[i]["strike"]) - ref_spot))
    lo = max(0, atm_idx - radius)
    hi = min(len(rows), atm_idx + radius + 1)
    near_rows = rows[lo:hi]

    ce_changes = [
        float(r["CE"]["change_in_oi"])
        for r in near_rows
        if r.get("CE") and r["CE"].get("change_in_oi") is not None
    ]
    pe_changes = [
        float(r["PE"]["change_in_oi"])
        for r in near_rows
        if r.get("PE") and r["PE"].get("change_in_oi") is not None
    ]

    return evaluate_positive_oi_filter(
        spot_signal=spot_signal,
        contract_oi=(target_leg or {}).get("oi"),
        contract_change_in_oi=(target_leg or {}).get("change_in_oi"),
        near_atm_ce_oi_change=sum(ce_changes) if ce_changes else None,
        near_atm_pe_oi_change=sum(pe_changes) if pe_changes else None,
        source=f"NSE Option Chain ({chain.get('source', 'v3')})",
        min_open_interest=min_open_interest,
    )


def assess_oi_from_angel_deltas(
    *,
    selected_contract: OptionContract,
    near_contracts: list[OptionContract],
    spot_signal: str,
    live_quotes_by_token: dict[str, dict],
    baseline_oi_by_token: dict[str, float],
    min_open_interest: int = 1,
) -> dict:
    """Fallback OI check using Angel One live `opnInterest` minus SQLite day-open baseline."""
    sel_q = live_quotes_by_token.get(str(selected_contract.token)) or {}
    sel_oi = sel_q.get("opnInterest")
    sel_base = baseline_oi_by_token.get(str(selected_contract.token))
    sel_chg = (float(sel_oi) - float(sel_base)) if (sel_oi is not None and sel_base is not None) else None

    ce_deltas: list[float] = []
    pe_deltas: list[float] = []
    for c in near_contracts:
        q = live_quotes_by_token.get(str(c.token)) or {}
        live_oi = q.get("opnInterest")
        base_oi = baseline_oi_by_token.get(str(c.token))
        if live_oi is None or base_oi is None:
            continue
        delta = float(live_oi) - float(base_oi)
        if c.option_type == "CE":
            ce_deltas.append(delta)
        elif c.option_type == "PE":
            pe_deltas.append(delta)

    return evaluate_positive_oi_filter(
        spot_signal=spot_signal,
        contract_oi=float(sel_oi) if sel_oi is not None else None,
        contract_change_in_oi=sel_chg,
        near_atm_ce_oi_change=sum(ce_deltas) if ce_deltas else None,
        near_atm_pe_oi_change=sum(pe_deltas) if pe_deltas else None,
        source="Angel One OI vs 09:15 baseline (fallback)",
        min_open_interest=min_open_interest,
    )
