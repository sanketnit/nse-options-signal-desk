"""Daily 9:15 shortlist: top N stock gainers + top N losers only (not full universe)."""
from __future__ import annotations

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo
from app.config import settings


def _path_for(session: date):
    return settings.shortlist_dir / f"shortlist_{session.isoformat()}.json"


def build_shortlist_from_scan(scan: dict, session: date | None = None) -> dict:
    """Top gainers + top losers by % change; dedupe if a symbol appears on both sides."""
    tz = ZoneInfo(settings.timezone)
    now = datetime.now(tz)
    session = session or now.date()
    stocks: list[dict] = []
    seen: set[str] = set()
    n = max(1, settings.top_gainers_losers)

    def add_side(items: list, side: str):
        for stock in (items or [])[:n]:
            symbol = str(stock.get("symbol", "")).strip().upper()
            if not symbol or symbol in seen:
                continue
            seen.add(symbol)
            stocks.append({
                "symbol": symbol,
                "sector": stock.get("sector"),
                "side": side,
                "change_pct": stock.get("change_pct"),
                "last_price": stock.get("last_price"),
                "previous_close": stock.get("previous_close"),
            })

    # Prefer explicit stock lists; fall back to flattening sector panels for old scans.
    gainers = scan.get("top_gainers")
    losers = scan.get("top_losers")
    if not gainers:
        gainers = [
            {**s, "sector": sector.get("sector")}
            for sector in (scan.get("top_gaining_sectors") or [])
            for s in (sector.get("stocks") or [])
        ]
    if not losers:
        losers = [
            {**s, "sector": sector.get("sector")}
            for sector in (scan.get("top_losing_sectors") or [])
            for s in (sector.get("stocks") or [])
        ]

    add_side(gainers, "gainer")
    add_side(losers, "loser")

    return {
        "session": session.isoformat(),
        "timezone": settings.timezone,
        "generated_at": now.isoformat(),
        "source": scan.get("source"),
        "breadth": scan.get("breadth"),
        "universe_count": scan.get("universe_count"),
        "top_gainers": scan.get("top_gainers") or gainers[:n],
        "top_losers": scan.get("top_losers") or losers[:n],
        "top_gaining_sectors": scan.get("top_gaining_sectors"),
        "top_losing_sectors": scan.get("top_losing_sectors"),
        "stocks": stocks,
        "count": len(stocks),
        "notes": [
            f"Shortlist is top {n} gainers + top {n} losers only (max {2 * n} names after dedupe).",
            "Frozen at opening scan for the session strategy watchlist.",
            "Display sector panels may refresh; strategy symbols stay this set unless refreshed manually.",
        ],
    }


def save_shortlist(shortlist: dict) -> dict:
    settings.shortlist_dir.mkdir(parents=True, exist_ok=True)
    session = date.fromisoformat(str(shortlist["session"])[:10])
    path = _path_for(session)
    path.write_text(json.dumps(shortlist, indent=2), encoding="utf-8")
    return shortlist


def load_shortlist(session: date | None = None) -> dict | None:
    if session is None:
        session = datetime.now(ZoneInfo(settings.timezone)).date()
    path = _path_for(session)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    source = str(data.get("source") or "").upper()
    # Ignore demo shortlists when running live.
    if not settings.demo_mode and (source.startswith("DEMO") or "ILLUSTRATIVE SAMPLE" in source):
        return None
    # Ignore oversized shortlists from the old sector×3 logic.
    if not settings.demo_mode and int(data.get("count") or 0) > max(2, settings.top_gainers_losers * 2):
        return None
    return data


def shortlist_symbols(shortlist: dict | None) -> list[str]:
    if not shortlist:
        return []
    return [str(s["symbol"]).upper() for s in shortlist.get("stocks") or []]
