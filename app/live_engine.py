"""Live opening shortlist + 5-minute spot→option confirmation engine."""
from __future__ import annotations

from datetime import datetime, timedelta, time as dtime, date
from zoneinfo import ZoneInfo
import pandas as pd
from app.config import settings
from app.scanner import run_scan
from app.shortlist import build_shortlist_from_scan, save_shortlist, load_shortlist
from app.angel_client import AngelClient, AngelAPIError, load_master, build_fno_equity_universe
from app.pipeline import evaluate_spot_to_option
from app.storage import record_event, has_final_alert
from app.pine_strategy import StrategyConfig, latest_signal

_client: AngelClient | None = None
_day_alerts: set[tuple[str, str, str]] = set()


def _tz():
    return ZoneInfo(settings.timezone)


def _parse_hhmm(value: str) -> dtime:
    hour, minute = value.strip().split(":")[:2]
    return dtime(int(hour), int(minute))


def _in_rth(now: datetime) -> bool:
    return now.weekday() < 5 and dtime(9, 15) <= now.time() <= dtime(15, 30)


def get_client(force_refresh: bool = False) -> AngelClient:
    global _client
    if force_refresh or _client is None:
        _client = AngelClient()
    return _client


def run_opening_cycle(session: date | None = None) -> dict:
    """9:15 scan → freeze shortlist for the session."""
    now = datetime.now(_tz())
    session = session or now.date()
    scan = run_scan()
    shortlist = save_shortlist(build_shortlist_from_scan(scan, session=session))
    record_event({
        "underlying": "_MARKET_",
        "status": "OPENING_SHORTLIST",
        "session_date": session.isoformat(),
        "count": shortlist.get("count"),
        "breadth": shortlist.get("breadth"),
        "symbols": [s["symbol"] for s in shortlist.get("stocks") or []],
    })
    return shortlist


def _completed_bar_end(now: datetime) -> datetime:
    """Last completed 5m bar close time (floor to 5m, then step back one interval if mid-bar)."""
    minute = (now.minute // 5) * 5
    bar_open = now.replace(minute=minute, second=0, microsecond=0)
    if now.minute % 5 == 0 and now.second == 0 and now.microsecond == 0:
        return bar_open
    # If we are inside a bar, the last completed close is current floor.
    # At exactly :20:00 the :15-:20 bar just closed → bar_open is the close stamp Angel uses as open.
    # We treat candle timestamps as bar open times; last completed open is floor-5m when past floor.
    if now > bar_open:
        return bar_open
    return bar_open - timedelta(minutes=5)


def _candle_window(session: date) -> tuple[str, str]:
    start = session - timedelta(days=settings.candle_warmup_days)
    end = session
    return f"{start.isoformat()} 09:15", f"{end.isoformat()} 15:30"


def _token_map(symbols: list[str]) -> dict[str, str]:
    master = load_master(settings.master_path)
    universe = build_fno_equity_universe(master, settings.sector_map_path)
    universe = universe[universe["symbol"].astype(str).str.upper().isin([s.upper() for s in symbols])]
    return {str(r.symbol).upper(): str(r.token) for r in universe.itertuples()}


def evaluate_symbol(
    symbol: str,
    token: str,
    client: AngelClient,
    master: pd.DataFrame,
    fromdate: str,
    todate: str,
    as_of: date,
    config: StrategyConfig | None = None,
) -> dict:
    """Run spot→option pipeline for one underlying using live Angel loaders."""
    cfg = config or StrategyConfig()
    spot = client.get_candle_data("NSE", token, fromdate, todate)
    base = {
        "underlying": symbol,
        "session_date": as_of.isoformat(),
        "status": "NO_SPOT_SIGNAL",
        "final_alert": False,
    }
    if spot is None or spot.empty:
        return {**base, "status": "NO_CANDLES"}

    signal = latest_signal(spot, cfg)
    if not signal:
        return base

    signal_ts = spot.index[-1]
    spot_price = float(spot.iloc[-1]["close"])
    base["signal_timestamp"] = signal_ts.isoformat() if hasattr(signal_ts, "isoformat") else str(signal_ts)
    base["spot_signal"] = signal

    def option_candles_loader(exchange: str, opt_token: str) -> pd.DataFrame:
        return client.get_candle_data(exchange, opt_token, fromdate, todate)

    def option_quote_loader(exchange: str, opt_token: str) -> dict:
        quotes = client.get_quotes_by_tokens([opt_token], exchange=exchange)
        return quotes.get(str(opt_token)) or {}

    try:
        result = evaluate_spot_to_option(
            underlying=symbol,
            spot_price=spot_price,
            spot_candles=spot,
            instrument_master=master,
            option_candles_loader=option_candles_loader,
            option_quote_loader=option_quote_loader,
            as_of=as_of,
            strategy_config=cfg,
            max_spread_pct=settings.max_option_spread_pct,
        )
    except Exception as exc:
        return {**base, "status": "PIPELINE_ERROR", "error": f"{type(exc).__name__}: {exc}"}

    result["session_date"] = as_of.isoformat()
    result["signal_timestamp"] = base["signal_timestamp"]
    result["spot_price"] = spot_price
    return result


def run_bar_cycle(as_of: datetime | None = None) -> dict:
    """Evaluate each shortlist symbol on the latest completed 5m window."""
    now = as_of or datetime.now(_tz())
    if not settings.strategy_enabled:
        return {"skipped": True, "reason": "STRATEGY_ENABLED=false"}
    if settings.demo_mode:
        return {"skipped": True, "reason": "DEMO_MODE=true — live engine disabled"}
    if not _in_rth(now):
        return {"skipped": True, "reason": "outside RTH"}

    session = now.date()
    shortlist = load_shortlist(session)
    if not shortlist or not shortlist.get("stocks"):
        return {"skipped": True, "reason": "no shortlist for today — run opening cycle first"}

    symbols = [s["symbol"] for s in shortlist["stocks"]]
    tokens = _token_map(symbols)
    fromdate, todate = _candle_window(session)
    master = load_master(settings.master_path)

    try:
        client = get_client()
    except AngelAPIError as exc:
        return {"skipped": True, "reason": str(exc)}

    results = []
    alerts = []
    for symbol in symbols:
        token = tokens.get(symbol)
        if not token:
            item = {"underlying": symbol, "status": "TOKEN_MISSING", "final_alert": False}
            results.append(item)
            record_event(item)
            continue
        try:
            item = evaluate_symbol(symbol, token, client, master, fromdate, todate, session)
        except AngelAPIError:
            try:
                client = get_client(force_refresh=True)
                item = evaluate_symbol(symbol, token, client, master, fromdate, todate, session)
            except Exception as exc:
                item = {
                    "underlying": symbol,
                    "status": "API_ERROR",
                    "error": f"{type(exc).__name__}: {exc}",
                    "final_alert": False,
                    "session_date": session.isoformat(),
                }
        except Exception as exc:
            item = {
                "underlying": symbol,
                "status": "ERROR",
                "error": f"{type(exc).__name__}: {exc}",
                "final_alert": False,
                "session_date": session.isoformat(),
            }

        # Deduplicate FINAL_ALERT
        if item.get("final_alert"):
            selected = item.get("selected_option") or {}
            opt_token = str(selected.get("token") or "")
            sig_ts = str(item.get("signal_timestamp") or "")
            key = (symbol.upper(), sig_ts, opt_token)
            if key in _day_alerts or has_final_alert(symbol, sig_ts, opt_token):
                item = {**item, "status": "FINAL_ALERT_DUPLICATE", "final_alert": False}
            else:
                _day_alerts.add(key)
                alerts.append(item)

        record_event(item)
        results.append(item)

    return {
        "session": session.isoformat(),
        "evaluated_at": now.isoformat(),
        "shortlist_count": len(symbols),
        "results": results,
        "final_alerts": alerts,
        "final_alert_count": len(alerts),
    }
