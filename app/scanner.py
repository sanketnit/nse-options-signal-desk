"""Hybrid 4x3 Sector & F&O Breadth Scanner (replaces resources/n8n.json).

Primary (LIVE):
  - Official NSE Sectoral Indices (top 4 gainers, top 4 losers) + full F&O breadth
  - Constituents filtered to Angel One's live NFO OPTSTK universe
  - Liquidity pre-check via Angel One nearest-ITM option FULL quotes (spread <= 2%, two-sided depth)
  - Deduplicated across sectors (stronger sector keeps the stock), top 3 liquid stocks per sector

Automatic Fallback (LIVE):
  - If NSE rate-limits or NSE_SCRAPE_ENABLED=false, uses Angel One SmartAPI FULL quotes
    across the expanded ~218-stock F&O sector_map.csv.
"""
from __future__ import annotations

import json
from datetime import datetime, date
from zoneinfo import ZoneInfo
import pandas as pd
from app.config import settings
from app.angel_client import AngelClient, load_master, build_fno_equity_universe
from app.nse_client import get_nse_client, NSEClientError
from app.options import select_itm_contract, assess_option_liquidity


def _demo_scan() -> dict:
    rows = [
        ("INFY", "NIFTY IT", 2.85, 1620.0, 48.0),
        ("TCS", "NIFTY IT", 2.10, 3540.0, 62.0),
        ("COFORGE", "NIFTY IT", 1.75, 2070.0, 31.0),
        ("WIPRO", "NIFTY IT", 0.45, 255.0, 29.0),
        ("RELIANCE", "NIFTY OIL & GAS", 2.15, 1455.0, 95.0),
        ("ONGC", "NIFTY OIL & GAS", 1.35, 284.0, 44.0),
        ("GAIL", "NIFTY OIL & GAS", 0.95, 212.0, 33.0),
        ("BPCL", "NIFTY OIL & GAS", -0.40, 290.0, 27.0),
        ("MARUTI", "NIFTY AUTO", 1.85, 12150.0, 52.0),
        ("M&M", "NIFTY AUTO", 1.40, 3040.0, 41.0),
        ("TVSMOTOR", "NIFTY AUTO", 1.05, 2480.0, 30.0),
        ("EICHERMOT", "NIFTY AUTO", 0.65, 5120.0, 26.0),
        ("HDFCBANK", "NIFTY BANK", 1.25, 1715.0, 120.0),
        ("ICICIBANK", "NIFTY BANK", 0.95, 1265.0, 88.0),
        ("SBIN", "NIFTY BANK", 0.72, 815.0, 74.0),
        ("AXISBANK", "NIFTY BANK", -0.55, 1105.0, 55.0),
        ("TATASTEEL", "NIFTY METAL", -2.35, 148.0, 64.0),
        ("JSWSTEEL", "NIFTY METAL", -1.70, 945.0, 42.0),
        ("HINDALCO", "NIFTY METAL", -1.15, 642.0, 39.0),
        ("SAIL", "NIFTY METAL", -0.80, 134.0, 28.0),
        ("DLF", "NIFTY REALTY", -2.10, 820.0, 38.0),
        ("GODREJPROP", "NIFTY REALTY", -1.65, 1940.0, 34.0),
        ("OBEROIRLTY", "NIFTY REALTY", -1.20, 1790.0, 26.0),
        ("DIVISLAB", "NIFTY PHARMA", -1.90, 5020.0, 35.0),
        ("DRREDDY", "NIFTY PHARMA", -1.10, 1190.0, 32.0),
        ("CIPLA", "NIFTY PHARMA", -0.85, 1390.0, 29.0),
        ("NESTLEIND", "NIFTY FMCG", -1.25, 2280.0, 30.0),
        ("BRITANNIA", "NIFTY FMCG", -0.95, 4960.0, 28.0),
        ("HINDUNILVR", "NIFTY FMCG", -0.60, 2385.0, 45.0),
    ]
    df = pd.DataFrame(rows, columns=["symbol", "sector", "change_pct", "last_price", "turnover_cr"])
    df["previous_close"] = df["last_price"] / (1 + df["change_pct"] / 100.0)
    result = _build_result(df, "DEMO — illustrative 4x3 sample data, not live market data")
    # Attach illustrative option metadata so the UI shows spread pills cleanly in demo mode
    for side_key, opt_side in (("top_gaining_sectors", "CE"), ("top_losing_sectors", "PE")):
        for sec in result[side_key]:
            for st in sec["stocks"]:
                step = 50 if st["last_price"] > 1000 else 10
                strike = (int(st["last_price"] // step) * step) if opt_side == "CE" else (int(st["last_price"] // step + 1) * step)
                st["opt"] = {"side": opt_side, "strike": float(strike), "spread_pct": 0.45, "ok": True}
    return result


def _build_result(df: pd.DataFrame, source: str, breadth_override: dict | None = None) -> dict:
    now = datetime.now(ZoneInfo(settings.timezone))
    if breadth_override:
        breadth = breadth_override
    else:
        adv = int((df.change_pct > 0).sum())
        dec = int((df.change_pct < 0).sum())
        unch = int((df.change_pct == 0).sum())
        total = int(len(df))
        breadth = {
            "advancers": adv,
            "decliners": dec,
            "unchanged": unch,
            "total": total,
            "advance_decline_ratio": round(adv / dec, 3) if dec else None,
            "adv_pct": round(adv / total * 100.0, 1) if total else None,
            "market_bias": "BULLISH" if adv > dec else "BEARISH" if dec > adv else "NEUTRAL",
            "source": "Angel One F&O universe",
        }

    stats = (
        df.groupby("sector", as_index=False)
        .agg(change_pct=("change_pct", "mean"), constituents=("symbol", "count"))
        .sort_values("change_pct", ascending=False)
    )

    top_n_sec = max(1, settings.top_sectors)
    top_n_stk = max(1, settings.top_stocks_per_sector)

    gaining_stats = stats[stats["change_pct"] > 0].head(top_n_sec)
    if gaining_stats.empty:
        gaining_stats = stats.head(top_n_sec)
    losing_stats = stats[stats["change_pct"] < 0].sort_values("change_pct", ascending=True).head(top_n_sec)
    if losing_stats.empty:
        losing_stats = stats.sort_values("change_pct", ascending=True).head(top_n_sec)

    used_symbols: set[str] = set()

    def build_sector_panel(frame: pd.DataFrame, ascending: bool, direction: str) -> list[dict]:
        panel = []
        for _, s in frame.iterrows():
            members = df[df.sector == s.sector].copy()
            if direction == "gainer":
                positive = members[members.change_pct > 0]
                if not positive.empty:
                    members = positive
            else:
                negative = members[members.change_pct < 0]
                if not negative.empty:
                    members = negative
            members = members.sort_values("change_pct", ascending=ascending)
            picks = []
            for r in members.itertuples():
                sym = str(r.symbol).upper()
                if sym in used_symbols:
                    continue
                used_symbols.add(sym)
                picks.append({
                    "symbol": sym,
                    "sector": s.sector,
                    "change_pct": round(float(r.change_pct), 2),
                    "last_price": round(float(r.last_price), 2),
                    "previous_close": round(float(r.previous_close), 2),
                })
                if len(picks) >= top_n_stk:
                    break
            panel.append({
                "sector": s.sector,
                "change_pct": round(float(s.change_pct), 2),
                "constituents": int(s.constituents),
                "stocks": picks,
            })
        return panel

    gaining_sectors = build_sector_panel(gaining_stats, ascending=False, direction="gainer")
    losing_sectors = build_sector_panel(losing_stats, ascending=True, direction="loser")

    n = max(1, settings.top_gainers_losers)
    ranked = df.sort_values("change_pct", ascending=False)

    def stock_rows(frame: pd.DataFrame) -> list[dict]:
        return [
            {
                "symbol": str(r.symbol).upper(),
                "sector": r.sector,
                "change_pct": round(float(r.change_pct), 2),
                "last_price": round(float(r.last_price), 2),
                "previous_close": round(float(r.previous_close), 2),
            }
            for r in frame.itertuples()
        ]

    return {
        "generated_at": now.isoformat(),
        "timezone": settings.timezone,
        "source": source,
        "universe_count": int(len(df)),
        "breadth": breadth,
        "top_gainers": stock_rows(ranked.head(n)),
        "top_losers": stock_rows(ranked.tail(n).iloc[::-1]),
        "top_gaining_sectors": gaining_sectors,
        "top_losing_sectors": losing_sectors,
        "notes": [
            f"Strategy shortlist freezes top {top_n_sec} gaining & top {top_n_sec} losing sectors × top {top_n_stk} liquid F&O stocks each at 09:15.",
            "Gaining sectors evaluate BUY→ITM CE only; losing sectors evaluate SELL→ITM PE only.",
            "Read-only system: no order placement.",
        ],
    }


def _filter_sector_candidates_with_angel_liquidity(
    sector_candidates: list[tuple[dict, list[dict], str]],
    master: pd.DataFrame,
    client: AngelClient,
    as_of: date,
) -> tuple[list[dict], dict]:
    """Select top N liquid stocks per sector using Angel One nearest-ITM option quotes."""
    top_n_stk = max(1, settings.top_stocks_per_sector)
    max_spread = settings.max_option_spread_pct
    min_tov_cr = settings.min_turnover_cr

    # Auto-guard turnover filter exactly as in n8n.json
    all_cands = [s for _, cands, _ in sector_candidates for s in cands]
    with_tov = [s for s in all_cands if s.get("turnover") is not None]
    tov_on = False
    tov_state = "off (no turnover field)"
    if min_tov_cr > 0 and with_tov:
        pass_count = sum(1 for s in with_tov if float(s["turnover"]) / 1e7 >= min_tov_cr)
        if pass_count >= len(with_tov) * 0.2:
            tov_on = True
            tov_state = f"on (>= ₹{min_tov_cr:g} cr)"
        else:
            tov_state = f"auto-off ({pass_count}/{len(with_tov)} passed)"

    # Pre-select candidate contracts to batch-fetch Angel FULL quotes in one call
    candidate_contracts: dict[tuple[str, str], object] = {}
    for _, cands, opt_side in sector_candidates:
        signal_dir = "BUY" if opt_side == "CE" else "SELL"
        for s in cands[: top_n_stk + 5]:
            sym = str(s["symbol"]).upper()
            key = (sym, opt_side)
            if key in candidate_contracts:
                continue
            try:
                c = select_itm_contract(
                    master,
                    sym,
                    float(s["last_price"]),
                    signal_dir,
                    as_of=as_of,
                    roll_if_sessions_le=settings.expiry_roll_sessions,
                )
                candidate_contracts[key] = c
            except Exception:
                continue

    tokens = sorted({str(c.token) for c in candidate_contracts.values()})
    quotes_by_tok: dict[str, dict] = {}
    liq_errors: list[str] = []
    if tokens:
        try:
            quotes_by_tok = client.get_quotes_by_tokens(tokens, exchange="NFO")
        except Exception as exc:
            liq_errors.append(f"Angel NFO quote batch failed: {exc}")

    used: set[str] = set()
    panels: list[dict] = []

    for sec_meta, cands, opt_side in sector_candidates:
        picks: list[dict] = []
        rejected: list[dict] = []
        for s in cands:
            if len(picks) >= top_n_stk:
                break
            sym = str(s["symbol"]).upper()
            if sym in used:
                continue
            if tov_on and s.get("turnover") is not None and float(s["turnover"]) / 1e7 < min_tov_cr:
                rejected.append({"symbol": sym, "reason": "low turnover"})
                continue

            contract = candidate_contracts.get((sym, opt_side))
            if contract is None:
                rejected.append({"symbol": sym, "reason": f"no ITM {opt_side} contract"})
                continue

            quote = quotes_by_tok.get(str(contract.token))
            if not quote:
                # Endpoint failure != illiquid; surface as unchecked (matching n8n.json)
                picks.append({
                    **s,
                    "opt": {
                        "side": opt_side,
                        "strike": contract.strike,
                        "option_symbol": contract.symbol,
                        "expiry": contract.expiry.isoformat(),
                        "unchecked": True,
                    },
                })
                used.add(sym)
                continue

            liq = assess_option_liquidity(
                quote,
                max_spread_pct=max_spread,
                min_open_interest=settings.min_option_oi,
            )
            if liq["passed"]:
                picks.append({
                    **s,
                    "opt": {
                        "side": opt_side,
                        "strike": contract.strike,
                        "option_symbol": contract.symbol,
                        "expiry": contract.expiry.isoformat(),
                        "spread_pct": liq["spread_pct"],
                        "oi": liq["open_interest"],
                        "ok": True,
                    },
                })
                used.add(sym)
            else:
                failed_checks = [k for k, v in liq["checks"].items() if not v]
                rejected.append({
                    "symbol": sym,
                    "reason": ", ".join(failed_checks) or "illiquid",
                    "spread_pct": liq["spread_pct"],
                })

        panels.append({
            "sector": sec_meta["sector"],
            "change_pct": sec_meta["change_pct"],
            "constituents": len(cands),
            "stocks": picks,
            "rejected": rejected[:6],
        })

    liq_meta = {
        "max_spread_pct": max_spread,
        "turnover_filter": tov_state,
        "checked_contracts": len(tokens),
        "errors": liq_errors[:5],
    }
    return panels, liq_meta


def _run_nse_primary_scan(master: pd.DataFrame, client: AngelClient, as_of: date) -> dict:
    nse = get_nse_client()
    fno_universe = build_fno_equity_universe(master, settings.sector_map_path)
    nfo = master[
        (master["exch_seg"].astype(str).str.upper() == "NFO")
        & (master["instrumenttype"].astype(str).str.upper() == "OPTSTK")
    ]
    all_fno_syms = set(nfo["name"].dropna().astype(str).str.strip().str.upper())

    movers = nse.fetch_sectoral_movers(top_n=max(1, settings.top_sectors))
    breadth = nse.fetch_fno_breadth(fno_symbols=all_fno_syms, all_indices_data=movers["all_indices_raw"])

    sector_candidates: list[tuple[dict, list[dict], str]] = []
    all_stocks: list[dict] = []

    for sec in movers["top_gaining_sectors"]:
        cands = nse.fetch_sector_constituents(sec["sector"], sec["index_symbol"], fno_symbols=all_fno_syms)
        cands = sorted([c for c in cands if c["change_pct"] > 0], key=lambda x: x["change_pct"], reverse=True)
        sector_candidates.append((sec, cands, "CE"))
        all_stocks.extend(cands)

    for sec in movers["top_losing_sectors"]:
        cands = nse.fetch_sector_constituents(sec["sector"], sec["index_symbol"], fno_symbols=all_fno_syms)
        cands = sorted([c for c in cands if c["change_pct"] < 0], key=lambda x: x["change_pct"])
        sector_candidates.append((sec, cands, "PE"))
        all_stocks.extend(cands)

    if not any(c for _, c, _ in sector_candidates):
        raise NSEClientError("NSE returned sectoral indices but zero F&O constituents.")

    panels, liq_meta = _filter_sector_candidates_with_angel_liquidity(sector_candidates, master, client, as_of)
    n_gain = len(movers["top_gaining_sectors"])
    gaining_panels = panels[:n_gain]
    losing_panels = panels[n_gain:]

    # Deduplicated individual top gainers/losers summary
    seen_map: dict[str, dict] = {}
    for s in all_stocks:
        seen_map.setdefault(s["symbol"], s)
    ranked = sorted(seen_map.values(), key=lambda x: x["change_pct"], reverse=True)
    n_ind = max(1, settings.top_gainers_losers)

    now = datetime.now(ZoneInfo(settings.timezone))
    return {
        "generated_at": now.isoformat(),
        "timezone": settings.timezone,
        "source": "NSE Sectoral Indices + Angel One Liquidity (Hybrid Primary)",
        "nse_timestamp": movers.get("nse_timestamp"),
        "universe_count": len(all_fno_syms) or len(fno_universe),
        "breadth": breadth or {
            "advancers": sum(1 for x in ranked if x["change_pct"] > 0),
            "decliners": sum(1 for x in ranked if x["change_pct"] < 0),
            "unchanged": sum(1 for x in ranked if x["change_pct"] == 0),
            "total": len(ranked),
            "advance_decline_ratio": None,
            "market_bias": "NEUTRAL",
            "source": "NSE constituents (fallback)",
        },
        "top_gainers": ranked[:n_ind],
        "top_losers": list(reversed(ranked[-n_ind:])),
        "top_gaining_sectors": gaining_panels,
        "top_losing_sectors": losing_panels,
        "liquidity": liq_meta,
        "notes": [
            f"Primary NSE Sectoral Indices: top {settings.top_sectors} gaining & losing sectors × top {settings.top_stocks_per_sector} liquid F&O stocks.",
            f"Option spreads verified via Angel One SmartAPI (<= {settings.max_option_spread_pct}%).",
            "Read-only system: no order placement.",
        ],
    }


def _run_angel_fallback_scan(master: pd.DataFrame, client: AngelClient, as_of: date, fallback_reason: str | None = None) -> dict:
    universe = build_fno_equity_universe(master, settings.sector_map_path)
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
        vol = q.get("tradeVolume") or q.get("volume") or 0
        try:
            turnover = float(vol) * ltp if vol else None
        except (TypeError, ValueError):
            turnover = None
        records.append({
            "symbol": row.symbol,
            "sector": row.sector,
            "last_price": ltp,
            "previous_close": close,
            "change_pct": (ltp / close - 1.0) * 100.0,
            "turnover": turnover,
        })
    if not records:
        raise RuntimeError("SmartAPI returned no usable NSE quotes. Verify login, token IDs, market status and data access.")

    df = pd.DataFrame(records)
    source = "Angel One SmartAPI FULL snapshot (~218 F&O fallback)"
    if fallback_reason:
        source = f"Angel One SmartAPI fallback (NSE unavailable: {fallback_reason[:60]})"

    # Rank sectors & run Angel One option liquidity check
    stats = (
        df.groupby("sector", as_index=False)
        .agg(change_pct=("change_pct", "mean"), constituents=("symbol", "count"))
        .sort_values("change_pct", ascending=False)
    )
    top_n_sec = max(1, settings.top_sectors)
    gaining_stats = stats[stats["change_pct"] > 0].head(top_n_sec)
    if gaining_stats.empty:
        gaining_stats = stats.head(top_n_sec)
    losing_stats = stats[stats["change_pct"] < 0].sort_values("change_pct", ascending=True).head(top_n_sec)
    if losing_stats.empty:
        losing_stats = stats.sort_values("change_pct", ascending=True).head(top_n_sec)

    sector_candidates: list[tuple[dict, list[dict], str]] = []
    for _, s in gaining_stats.iterrows():
        sub = df[(df.sector == s.sector) & (df.change_pct > 0)].sort_values("change_pct", ascending=False)
        if sub.empty:
            sub = df[df.sector == s.sector].sort_values("change_pct", ascending=False)
        cands = [
            {
                "symbol": str(r.symbol).upper(),
                "sector": s.sector,
                "change_pct": round(float(r.change_pct), 2),
                "last_price": round(float(r.last_price), 2),
                "previous_close": round(float(r.previous_close), 2),
                "turnover": r.turnover,
            }
            for r in sub.itertuples()
        ]
        sector_candidates.append(({"sector": s.sector, "change_pct": round(float(s.change_pct), 2)}, cands, "CE"))

    for _, s in losing_stats.iterrows():
        sub = df[(df.sector == s.sector) & (df.change_pct < 0)].sort_values("change_pct", ascending=True)
        if sub.empty:
            sub = df[df.sector == s.sector].sort_values("change_pct", ascending=True)
        cands = [
            {
                "symbol": str(r.symbol).upper(),
                "sector": s.sector,
                "change_pct": round(float(r.change_pct), 2),
                "last_price": round(float(r.last_price), 2),
                "previous_close": round(float(r.previous_close), 2),
                "turnover": r.turnover,
            }
            for r in sub.itertuples()
        ]
        sector_candidates.append(({"sector": s.sector, "change_pct": round(float(s.change_pct), 2)}, cands, "PE"))

    panels, liq_meta = _filter_sector_candidates_with_angel_liquidity(sector_candidates, master, client, as_of)
    base = _build_result(df, source)
    n_gain = len(gaining_stats)
    base["top_gaining_sectors"] = panels[:n_gain]
    base["top_losing_sectors"] = panels[n_gain:]
    base["liquidity"] = liq_meta
    return base


def run_live_scan(client: AngelClient | None = None) -> dict:
    master = load_master(settings.master_path)
    as_of = datetime.now(ZoneInfo(settings.timezone)).date()
    client = client or AngelClient()
    fallback_reason = None
    if settings.nse_scrape_enabled:
        try:
            return _run_nse_primary_scan(master, client, as_of)
        except Exception as exc:
            fallback_reason = f"{type(exc).__name__}: {exc}"
    return _run_angel_fallback_scan(master, client, as_of, fallback_reason=fallback_reason)


def save_result(result: dict) -> dict:
    settings.latest_scan_path.parent.mkdir(parents=True, exist_ok=True)
    settings.latest_scan_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def _is_demo_source(source: str | None) -> bool:
    text = str(source or "").upper()
    return text.startswith("DEMO") or "ILLUSTRATIVE SAMPLE" in text


def load_latest() -> dict | None:
    """Return latest scan, ignoring demo cache when DEMO_MODE=false."""
    if not settings.latest_scan_path.exists():
        return None
    data = json.loads(settings.latest_scan_path.read_text(encoding="utf-8"))
    if not settings.demo_mode and _is_demo_source(data.get("source")):
        return None
    return data


def run_scan(client: AngelClient | None = None) -> dict:
    if settings.demo_mode:
        return save_result(_demo_scan())
    return save_result(run_live_scan(client=client))
