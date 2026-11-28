from contextlib import asynccontextmanager
from datetime import datetime, date, time as dtime
from zoneinfo import ZoneInfo
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from app.config import settings
from app.scanner import run_scan, load_latest
from app.storage import recent_events, events_for_day
from pydantic import BaseModel
from app.shortlist import load_shortlist
from app.live_engine import run_opening_cycle, run_bar_cycle


class BacktestRequest(BaseModel):
    date: str
    symbols: list[str] | None = None
    synthetic_liquidity: bool = True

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
    if now.weekday() >= 5 or now.time() < dtime(9, 15) or now.time() > dtime(15, 30):
        return
    # Opening shortlist job owns 09:15; first strategy bar after a completed candle is 09:20+
    if now.time() == dtime(9, 15):
        return
    try:
        run_bar_cycle(as_of=now)
    except Exception as exc:
        print(f"[ENGINE ERROR] {type(exc).__name__}: {exc}")


def scheduled_display_scan():
    """Refresh dashboard sector snapshot without replacing the frozen shortlist."""
    now = datetime.now(_tz())
    if now.weekday() >= 5 or now.time() < dtime(9, 20) or now.time() > dtime(15, 25):
        return
    try:
        run_scan()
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
            timezone=settings.timezone,
        ),
        id="opening_shortlist",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        scheduled_bar_cycle,
        CronTrigger(
            day_of_week="mon-fri",
            hour="9-15",
            minute="*/5",
            timezone=settings.timezone,
        ),
        id="five_minute_engine",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        scheduled_display_scan,
        CronTrigger(
            day_of_week="mon-fri",
            hour="9-15",
            minute="*/5",
            timezone=settings.timezone,
        ),
        id="five_minute_display_scan",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Angel One NSE Stock Options Signal System", version="0.4.0", lifespan=lifespan)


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
        "timezone": settings.timezone,
    }


@app.get("/api/config")
def config():
    return {
        "broker": "Angel One SmartAPI",
        "market": "NSE stock options on F&O underlyings",
        "timeframe": "5-minute completed candles",
        "opening_scan_time": settings.opening_scan_time,
        "top_gainers_losers": settings.top_gainers_losers,
        "top_sectors_each_side": settings.top_sectors,
        "stocks_per_sector": settings.top_stocks_per_sector,
        "demo_mode": settings.demo_mode,
        "strategy_enabled": settings.strategy_enabled,
        "spot_to_option_confirmation": True,
        "option_signal_required": "BUY",
        "option_liquidity_max_spread_pct": settings.max_option_spread_pct,
        "expiry_policy": "nearest expiry; roll when <= configured weekday sessions remain",
        "orders_enabled": False,
    }


@app.get("/api/scan/now")
def scan_now():
    try:
        return run_scan()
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
        raise HTTPException(status_code=404, detail="No shortlist for today. Wait for 09:15 opening cycle or POST /api/shortlist/refresh.")
    return item


@app.post("/api/shortlist/refresh")
def shortlist_refresh():
    """Manual opening cycle: rebuild and freeze today's strategy shortlist."""
    try:
        return run_opening_cycle()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Shortlist refresh failed: {type(exc).__name__}: {exc}")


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
        "timeframe": "5 minutes",
        "vwap": "visual only; not an entry filter",
        "workflow": [
            "09:15 top 5 gainers + top 5 losers shortlist",
            "spot strategy signal on completed 5m bars",
            "map BUY to ITM CE / SELL to ITM PE using signal close",
            "require BUY signal on selected option",
            "require OI and liquidity checks",
            "publish read-only final alert",
        ],
        "live_pipeline_integrated": integrated,
        "strategy_enabled": settings.strategy_enabled,
        "demo_mode": settings.demo_mode,
        "note": (
            "Live engine is active when DEMO_MODE=false and STRATEGY_ENABLED=true."
            if integrated
            else "Enable by setting DEMO_MODE=false and STRATEGY_ENABLED=true with Angel credentials."
        ),
    }
