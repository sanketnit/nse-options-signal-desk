"""FastAPI single-server local web app for NSE Stock Options Signal System."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, date, time as dtime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from app.config import settings
from app.scanner import run_scan, load_latest
from app.storage import (
    recent_events,
    events_for_day,
    list_setups,
    get_breadth_gate_enabled,
    set_breadth_gate_enabled,
)
from app.shortlist import load_shortlist
from app.live_engine import run_opening_cycle, run_bar_cycle, get_engine_heartbeat, get_client
from app.parity import compare_tradingview_and_angel, parse_tradingview_csv
from app.angel_client import load_master


class BacktestRequest(BaseModel):
    date: str
    symbols: list[str] | None = None
    synthetic_liquidity: bool = True


class BreadthGateRequest(BaseModel):
    enabled: bool


class ParityDiffRequest(BaseModel):
    tv_csv: str
    symbol: str | None = None
    exchange: str = "NSE"  # "NSE" for spot, "NFO" for option symbol
    angel_csv: str | None = None
    fetch_angel: bool = False
    max_rows: int = 200


scheduler = BackgroundScheduler(timezone=settings.timezone)


def _tz():
    return ZoneInfo(settings.timezone)


def scheduled_opening():
    now = datetime.now(_tz())
    if now.weekday() >= 5:
        return
    try:
        run_opening_cycle(session=now.date())
    except Exception as exc:
        print(f"[OPENING ERROR] {type(exc).__name__}: {exc}")


def scheduled_bar_cycle():
    now = datetime.now(_tz())
    if now.weekday() >= 5 or now.time() < dtime(9, 20) or now.time() > dtime(15, 5):
        return
    try:
        run_bar_cycle(as_of=now)
    except Exception as exc:
        print(f"[ENGINE ERROR] {type(exc).__name__}: {exc}")


def scheduled_display_scan():
    """Refresh live 4x3 sectors & Advancers/Decliners breadth every 60s during RTH."""
    now = datetime.now(_tz())
    if now.weekday() >= 5 or now.time() < dtime(9, 15) or now.time() > dtime(15, 31):
        return
    try:
        client = None if settings.demo_mode else get_client()
        run_scan(client=client)
    except Exception as exc:
        print(f"[SCAN ERROR] {type(exc).__name__}: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    open_h, open_m = settings.opening_scan_time.split(":")[:2]
    scheduler.add_job(
        scheduled_opening,
        CronTrigger(
            day_of_week="mon-fri",
            hour=int(open_h),
            minute=int(open_m),
            second=5,
            timezone=settings.timezone,
        ),
        id="opening_shortlist",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    # Run 5m strategy engine at :15s past each 5m close so Angel One finalizes candles
    scheduler.add_job(
        scheduled_bar_cycle,
        CronTrigger(
            day_of_week="mon-fri",
            hour="9-15",
            minute="*/5",
            second=max(0, min(55, settings.bar_close_delay_seconds)),
            timezone=settings.timezone,
        ),
        id="five_minute_engine",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    # Refresh live breadth + sectors every 60s (replaces n8n's 60s scheduleTrigger)
    scheduler.add_job(
        scheduled_display_scan,
        CronTrigger(
            day_of_week="mon-fri",
            hour="9-15",
            minute="*",
            second=10,
            timezone=settings.timezone,
        ),
        id="one_minute_display_scan",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Angel One NSE Stock Options Signal System", version="1.0.0", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "mode": "DEMO" if settings.demo_mode else "LIVE",
        "broker": "Angel One SmartAPI",
        "market": "NSE stock options",
        "orders_enabled": False,
        "strategy_enabled": settings.strategy_enabled,
        "breadth_gate_enabled": get_breadth_gate_enabled(),
        "timezone": settings.timezone,
        "heartbeat": get_engine_heartbeat(),
    }


@app.get("/api/config")
def config():
    return {
        "broker": "Angel One SmartAPI + NSE Hybrid",
        "market": "NSE stock options on F&O underlyings",
        "timeframe": "5-minute completed candles",
        "opening_scan_time": settings.opening_scan_time,
        "entry_cutoff_time": settings.entry_cutoff_time,
        "bar_close_delay_seconds": settings.bar_close_delay_seconds,
        "candle_warmup_days": settings.candle_warmup_days,
        "top_sectors_each_side": settings.top_sectors,
        "stocks_per_sector": settings.top_stocks_per_sector,
        "setup_watch_minutes": settings.setup_watch_minutes,
        "oi_near_atm_strikes": settings.oi_near_atm_strikes,
        "demo_mode": settings.demo_mode,
        "strategy_enabled": settings.strategy_enabled,
        "breadth_gate_enabled": get_breadth_gate_enabled(),
        "spot_to_option_confirmation": True,
        "strike_selection": "BUY: nearest CE < candle HIGH; SELL: nearest PE > candle LOW",
        "option_signal_required": "BUY",
        "option_liquidity_max_spread_pct": settings.max_option_spread_pct,
        "expiry_policy": f"nearest expiry; roll when <= {settings.expiry_roll_sessions} weekday sessions remain",
        "orders_enabled": False,
    }


@app.get("/api/settings/breadth-gate")
def get_breadth_gate():
    return {"enabled": get_breadth_gate_enabled()}


@app.post("/api/settings/breadth-gate")
def update_breadth_gate(body: BreadthGateRequest):
    return {"enabled": set_breadth_gate_enabled(body.enabled)}


@app.get("/api/scan/now")
def scan_now():
    try:
        client = None if settings.demo_mode else get_client()
        return run_scan(client=client)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Scan failed: {type(exc).__name__}: {exc}")


@app.get("/api/scan/latest")
def latest_scan():
    result = load_latest()
    if result is None:
        raise HTTPException(status_code=404, detail="No scan yet. Call /api/scan/now or wait for scheduled scan.")
    return result


@app.get("/api/shortlist/today")
def shortlist_today():
    item = load_shortlist()
    if item is None:
        raise HTTPException(
            status_code=404,
            detail="No shortlist for today. Wait for 09:15 opening cycle or POST /api/shortlist/refresh.",
        )
    return item


@app.post("/api/shortlist/refresh")
def shortlist_refresh():
    """Manual opening cycle: rebuild and freeze today's 4x3 strategy shortlist."""
    try:
        return run_opening_cycle()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Shortlist refresh failed: {type(exc).__name__}: {exc}")


@app.get("/api/setups/today")
def setups_today():
    today = datetime.now(_tz()).date()
    active = list_setups(today, status="ARMED")
    all_today = list_setups(today, status=None)
    return {"session": today.isoformat(), "active": active, "all": all_today, "active_count": len(active)}


@app.get("/api/alerts/today")
def alerts_today():
    today = datetime.now(_tz()).date()
    items = events_for_day(today, status="FINAL_ALERT", limit=200)
    return {"session": today.isoformat(), "items": items, "count": len(items)}


@app.post("/api/engine/run-once")
def engine_run_once():
    try:
        return run_bar_cycle()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Engine cycle failed: {type(exc).__name__}: {exc}")


def _resolve_angel_token(master, symbol: str, exchange: str) -> tuple[str, str]:
    sym = symbol.strip().upper()
    exch = exchange.strip().upper()
    sub = master[master["exch_seg"].astype(str).str.upper() == exch]
    if exch == "NSE":
        match = sub[
            (sub["name"].astype(str).str.upper() == sym)
            & (sub["symbol"].astype(str).str.upper().str.endswith("-EQ"))
        ]
        if match.empty:
            match = sub[sub["symbol"].astype(str).str.upper() == sym]
    else:
        match = sub[sub["symbol"].astype(str).str.upper() == sym]
    if match.empty:
        raise LookupError(f"Symbol {sym} not found in {exch} instrument master.")
    row = match.iloc[0]
    return exch, str(row["token"])


@app.post("/api/parity/diff")
def parity_diff(body: ParityDiffRequest):
    """Compare a TradingView 5m CSV export bar-by-bar against our Pine engine & Angel One candles."""
    try:
        angel_df = None
        angel_source = None

        if body.angel_csv and body.angel_csv.strip():
            angel_df, _ = parse_tradingview_csv(body.angel_csv)
            angel_source = "Uploaded Angel CSV"
        elif body.fetch_angel and body.symbol:
            if settings.demo_mode:
                raise HTTPException(
                    status_code=400,
                    detail="DEMO_MODE=true: switch to LIVE mode or paste/upload Angel CSV to fetch live Angel candles.",
                )
            tv_df, _ = parse_tradingview_csv(body.tv_csv)
            if tv_df.empty:
                raise ValueError("TradingView CSV has no valid rows.")
            master = load_master(settings.master_path)
            exch, tok = _resolve_angel_token(master, body.symbol, body.exchange)
            start_dt = tv_df.index[0] - timedelta(days=min(settings.candle_warmup_days, 45))
            end_dt = tv_df.index[-1] + timedelta(minutes=5)
            client = get_client()
            angel_df = client.get_candle_data(
                exch,
                tok,
                start_dt.strftime("%Y-%m-%d %H:%M"),
                end_dt.strftime("%Y-%m-%d %H:%M"),
                interval="FIVE_MINUTE",
            )
            angel_source = f"Angel One SmartAPI ({exch}:{body.symbol.upper()} token={tok})"

        report = compare_tradingview_and_angel(
            body.tv_csv,
            angel_candles=angel_df,
            max_rows=max(10, min(body.max_rows, 500)),
        )
        if angel_source:
            report["angel_source"] = angel_source
        return report
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Parity diff failed: {type(exc).__name__}: {exc}")


@app.post("/api/backtest/session")
def backtest_session_api(body: BacktestRequest):
    from app.session_backtest import run_session_backtest
    try:
        session = date.fromisoformat(str(body.date)[:10])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid date: {exc}") from exc
    try:
        return run_session_backtest(
            session,
            symbols=body.symbols,
            synthetic_liquidity=body.synthetic_liquidity,
            persist=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Backtest failed: {type(exc).__name__}: {exc}")


@app.get("/api/signals/recent")
def signals_recent(limit: int = 100):
    return {"items": recent_events(max(1, min(limit, 500))), "orders_enabled": False}


@app.get("/api/strategy/status")
def strategy_status():
    integrated = bool(settings.strategy_enabled and not settings.demo_mode)
    return {
        "strategy": "EMA 5/10/31 + Volume SMA | First Clean Retest + VWAP",
        "timeframe": "5 minutes (completed bars, :15s close delay)",
        "vwap": "visual only; not an entry filter",
        "workflow": [
            "09:15 freeze top 4 gaining & 4 losing sectors × top 3 liquid F&O stocks",
            "live Advancers/Decliners breadth directional gate (toggleable, default ON)",
            "spot Pine signal (gainers=BUY, losers=SELL) on completed 5m bars (09:20–15:00)",
            "map BUY->nearest ITM CE < candle HIGH; SELL->nearest ITM PE > candle LOW",
            "arm 60-min setup watch window (invalidates on trend break or spot SL breach)",
            "confirm option BUY + spread <= 2% + positive contract OI buildup & near-ATM chain OI bias",
            "publish read-only FINAL_ALERT",
        ],
        "live_pipeline_integrated": integrated,
        "strategy_enabled": settings.strategy_enabled,
        "demo_mode": settings.demo_mode,
        "breadth_gate_enabled": get_breadth_gate_enabled(),
        "heartbeat": get_engine_heartbeat(),
        "note": (
            "Live engine is active when DEMO_MODE=false and STRATEGY_ENABLED=true."
            if integrated
            else "Enable by setting DEMO_MODE=false and STRATEGY_ENABLED=true with Angel credentials."
        ),
    }
