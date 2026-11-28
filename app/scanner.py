import json
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
from app.config import settings
from app.angel_client import AngelClient, load_master, build_fno_equity_universe

def _demo_scan():
    rows = [
        ("RELIANCE","Oil Gas",2.15,1450.0), ("ONGC","Oil Gas",1.25,280.0), ("IOC","Oil Gas",-0.40,165.0),
        ("BPCL","Oil Gas",-1.20,290.0), ("HDFCBANK","Banking",1.10,1700.0), ("ICICIBANK","Banking",0.85,1250.0),
        ("SBIN","Banking",-0.35,800.0), ("AXISBANK","Banking",-1.05,1100.0), ("INFY","IT",2.80,1600.0),
        ("TCS","IT",1.90,3500.0), ("HCLTECH","IT",0.60,1500.0), ("WIPRO","IT",-1.40,250.0),
        ("TATASTEEL","Metals",-2.20,150.0), ("JSWSTEEL","Metals",-1.60,950.0), ("HINDALCO","Metals",0.40,650.0),
        ("VEDL","Metals",1.10,450.0), ("MARUTI","Auto",1.80,12000.0), ("M&M","Auto",1.20,3000.0),
        ("TATAMOTORS","Auto",-0.60,700.0), ("BAJAJ-AUTO","Auto",-1.30,9000.0), ("SUNPHARMA","Pharma",0.95,1800.0),
        ("DRREDDY","Pharma",-0.75,1200.0), ("CIPLA","Pharma",0.25,1400.0), ("DIVISLAB","Pharma",-1.85,5000.0),
        ("HINDUNILVR","FMCG",-0.20,2400.0), ("ITC","FMCG",0.50,450.0), ("NESTLEIND","FMCG",-1.10,2300.0),
        ("BRITANNIA","FMCG",-0.70,5000.0),
    ]
    df = pd.DataFrame(rows, columns=["symbol","sector","change_pct","last_price"])
    df["previous_close"] = df["last_price"] / (1 + df["change_pct"] / 100)
    return _build_result(df, "DEMO — illustrative sample data, not live market data")

def _build_result(df, source):
    now = datetime.now(ZoneInfo(settings.timezone))
    breadth = {
        "advancers": int((df.change_pct > 0).sum()),
        "decliners": int((df.change_pct < 0).sum()),
        "unchanged": int((df.change_pct == 0).sum()),
        "total": int(len(df)),
    }
    breadth["advance_decline_ratio"] = round(breadth["advancers"] / breadth["decliners"], 3) if breadth["decliners"] else None
    breadth["market_bias"] = "BULLISH" if breadth["advancers"] > breadth["decliners"] else "BEARISH" if breadth["decliners"] > breadth["advancers"] else "NEUTRAL"

    stats = df.groupby("sector", as_index=False).agg(
        change_pct=("change_pct", "mean"), constituents=("symbol", "count")
    ).sort_values("change_pct", ascending=False)

    def payload(frame, ascending):
        result = []
        for _, s in frame.iterrows():
            members = df[df.sector == s.sector].sort_values("change_pct", ascending=ascending).head(settings.top_stocks_per_sector)
            result.append({
                "sector": s.sector, "change_pct": round(float(s.change_pct), 2),
                "constituents": int(s.constituents),
                "stocks": [{"symbol": r.symbol, "change_pct": round(float(r.change_pct), 2),
                            "last_price": round(float(r.last_price), 2),
                            "previous_close": round(float(r.previous_close), 2)} for r in members.itertuples()]
            })
        return result

    n = max(1, settings.top_gainers_losers)
    ranked = df.sort_values("change_pct", ascending=False)

    def stock_rows(frame):
        return [
            {
                "symbol": r.symbol,
                "sector": r.sector,
                "change_pct": round(float(r.change_pct), 2),
                "last_price": round(float(r.last_price), 2),
                "previous_close": round(float(r.previous_close), 2),
            }
            for r in frame.itertuples()
        ]

    return {
        "generated_at": now.isoformat(), "timezone": settings.timezone, "source": source,
        "universe_count": int(len(df)), "breadth": breadth,
        "top_gainers": stock_rows(ranked.head(n)),
        "top_losers": stock_rows(ranked.tail(n).iloc[::-1]),
        "top_gaining_sectors": payload(stats.head(settings.top_sectors), False),
        "top_losing_sectors": payload(stats.sort_values("change_pct").head(settings.top_sectors), True),
        "notes": [
            f"Strategy shortlist uses top {n} individual gainers and top {n} individual losers only.",
            "Sector panels are display-only; equal-weighted mapped F&O constituents, not official NSE sector indexes.",
            "Only mapped symbols found in the current NFO stock-derivative universe are included.",
            "Read-only system: no order placement."
        ]
    }

def run_live_scan():
    master = load_master(settings.master_path)
    universe = build_fno_equity_universe(master, settings.sector_map_path)
    client = AngelClient()
    quotes = client.get_full_quotes(universe.token.astype(str).tolist())
    quote_by_token = {str(q.get("symbolToken")): q for q in quotes}

    records = []
    for row in universe.itertuples():
        q = quote_by_token.get(str(row.token))
        if not q:
            continue
        ltp = q.get("ltp")
        close = q.get("close")
        if ltp is None or close is None:
            continue
        try:
            ltp, close = float(ltp), float(close)
        except (TypeError, ValueError):
            continue
        if ltp <= 0 or close <= 0:
            continue
        records.append({
            "symbol": row.symbol, "sector": row.sector, "last_price": ltp,
            "previous_close": close, "change_pct": (ltp / close - 1) * 100
        })
    if not records:
        raise RuntimeError("SmartAPI returned no usable NSE quotes. Verify login, token IDs, market status and data access.")
    return _build_result(pd.DataFrame(records), "Angel One SmartAPI FULL market-data snapshot")

def save_result(result):
    settings.latest_scan_path.parent.mkdir(parents=True, exist_ok=True)
    settings.latest_scan_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result

def _is_demo_source(source: str | None) -> bool:
    text = str(source or "").upper()
    return text.startswith("DEMO") or "ILLUSTRATIVE SAMPLE" in text


def load_latest():
    """Return latest scan, ignoring demo cache when DEMO_MODE=false."""
    if not settings.latest_scan_path.exists():
        return None
    data = json.loads(settings.latest_scan_path.read_text(encoding="utf-8"))
    if not settings.demo_mode and _is_demo_source(data.get("source")):
        return None
    if settings.demo_mode and data.get("source") and not _is_demo_source(data.get("source")):
        # Prefer not mixing modes; allow live file in demo only if explicitly kept
        pass
    return data


def run_scan():
    if settings.demo_mode:
        return save_result(_demo_scan())
    return save_result(run_live_scan())
