"""Daily 09:15 frozen shortlist: top 4 gaining + top 4 losing sectors × top 3 liquid F&O stocks each."""
from __future__ import annotations

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo
from app.config import settings


def _path_for(session: date):
    return settings.shortlist_dir / f"shortlist_{session.isoformat()}.json"


def build_shortlist_from_scan(scan: dict, session: date | None = None) -> dict:
    """Build side-aligned 4x3 sector shortlist (up to 24 unique stocks).

    Gaining-sector stocks -> side='gainer', allowed_signal='BUY', option_type='CE'.
    Losing-sector stocks  -> side='loser',  allowed_signal='SELL', option_type='PE'.
    Falls back to flat top_gainers / top_losers if a legacy scan has no sector panels.
    """
    tz = ZoneInfo(settings.timezone)
    now = datetime.now(tz)
    session = session or now.date()
    top_sec = max(1, settings.top_sectors)
    top_stk = max(1, settings.top_stocks_per_sector)

    stocks: list[dict] = []
    seen: set[str] = set()

    def add_stock(stock: dict, side: str, sector_name: str | None):
        symbol = str(stock.get("symbol", "")).strip().upper()
        if not symbol or symbol in seen:
            return False
        seen.add(symbol)
        stocks.append({
            "symbol": symbol,
            "sector": sector_name or stock.get("sector"),
            "side": side,
            "allowed_signal": "BUY" if side == "gainer" else "SELL",
            "option_type": "CE" if side == "gainer" else "PE",
            "change_pct": stock.get("change_pct"),
            "last_price": stock.get("last_price"),
            "previous_close": stock.get("previous_close"),
            "opt": stock.get("opt"),
        })
        return True

    gaining_sectors = (scan.get("top_gaining_sectors") or [])[:top_sec]
    losing_sectors = (scan.get("top_losing_sectors") or [])[:top_sec]

    if gaining_sectors or losing_sectors:
        for sec in gaining_sectors:
            added = 0
            for st in (sec.get("stocks") or []):
                if added >= top_stk:
                    break
                if add_stock(st, "gainer", sec.get("sector")):
                    added += 1
        for sec in losing_sectors:
            added = 0
            for st in (sec.get("stocks") or []):
                if added >= top_stk:
                    break
                if add_stock(st, "loser", sec.get("sector")):
                    added += 1
    else:
        n = max(1, settings.top_gainers_losers)
        for st in (scan.get("top_gainers") or [])[:n]:
            add_stock(st, "gainer", st.get("sector"))
        for st in (scan.get("top_losers") or [])[:n]:
            add_stock(st, "loser", st.get("sector"))

    return {
        "session": session.isoformat(),
        "timezone": settings.timezone,
        "generated_at": now.isoformat(),
        "source": scan.get("source"),
        "breadth": scan.get("breadth"),
        "universe_count": scan.get("universe_count"),
        "top_gainers": scan.get("top_gainers") or [],
        "top_losers": scan.get("top_losers") or [],
        "top_gaining_sectors": gaining_sectors,
        "top_losing_sectors": losing_sectors,
        "stocks": stocks,
        "count": len(stocks),
        "notes": [
            f"Frozen 09:15 shortlist: top {top_sec} gaining & top {top_sec} losing sectors × top {top_stk} liquid F&O stocks (max {top_sec * top_stk * 2} unique names).",
            "Gaining-sector stocks evaluate BUY→CE only; losing-sector stocks evaluate SELL→PE only.",
            "Dashboard sectors & Advancers/Decliners breadth refresh live; strategy watchlist stays frozen unless manually re-frozen.",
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
    if not settings.demo_mode and (source.startswith("DEMO") or "ILLUSTRATIVE SAMPLE" in source):
        return None
    return data


def shortlist_symbols(shortlist: dict | None) -> list[str]:
    if not shortlist:
        return []
    return [str(s["symbol"]).upper() for s in shortlist.get("stocks") or []]
