"""Normalize Angel One SmartAPI FULL market-data quotes for liquidity checks."""
from __future__ import annotations

from typing import Any


def _number(payload: dict, *keys: str) -> float | None:
    for key in keys:
        value = payload.get(key)
        if value in (None, ""):
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _depth_side(depth: Any, side: str) -> tuple[float | None, float | None]:
    """Return (best_price, best_qty) for buy or sell book."""
    if not isinstance(depth, dict):
        return None, None
    rows = depth.get(side) or depth.get(side.lower()) or []
    if not isinstance(rows, list) or not rows:
        return None, None
    first = rows[0] if isinstance(rows[0], dict) else {}
    price = _number(first, "price", "Price")
    qty = _number(first, "quantity", "qty", "Quantity")
    return price, qty


def normalize_full_quote(raw: dict | None) -> dict:
    """Map Angel FULL quote payload → keys expected by assess_option_liquidity."""
    if not raw or not isinstance(raw, dict):
        return {}
    depth = raw.get("depth") or raw.get("Depth") or {}
    bid_depth, bid_qty_depth = _depth_side(depth, "buy")
    ask_depth, ask_qty_depth = _depth_side(depth, "sell")

    bid = _number(raw, "best_bid_price", "bidPrice", "bid", "buyPrice") or bid_depth
    ask = _number(raw, "best_ask_price", "askPrice", "ask", "sellPrice") or ask_depth
    bid_qty = _number(raw, "best_bid_qty", "bidQty", "buyQty", "totBuyQuan") or bid_qty_depth
    ask_qty = _number(raw, "best_ask_qty", "askQty", "sellQty", "totSellQuan") or ask_qty_depth
    oi = _number(raw, "opnInterest", "openInterest", "oi", "OI")
    ltp = _number(raw, "ltp", "LTP", "lastPrice", "last_traded_price")
    close = _number(raw, "close", "previousClose", "prevClose")

    return {
        "symbol_token": str(raw.get("symbolToken") or raw.get("symboltoken") or raw.get("token") or ""),
        "trading_symbol": str(raw.get("tradingSymbol") or raw.get("tradingsymbol") or ""),
        "ltp": ltp,
        "close": close,
        "best_bid_price": bid,
        "best_ask_price": ask,
        "best_bid_qty": bid_qty,
        "best_ask_qty": ask_qty,
        "opnInterest": oi,
        "openInterest": oi,
    }


def quotes_by_token(fetched: list[dict], exchange: str | None = None) -> dict[str, dict]:
    """Index normalized FULL quotes by symbol token string."""
    out: dict[str, dict] = {}
    for raw in fetched or []:
        norm = normalize_full_quote(raw)
        token = norm.get("symbol_token")
        if token:
            out[str(token)] = norm
    return out
