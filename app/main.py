from contextlib import asynccontextmanager
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from app.config import settings
from app.scanner import run_scan, load_latest
from app.storage import recent_events

scheduler = BackgroundScheduler(timezone=settings.timezone)

def scheduled_scan():
    now = datetime.now(ZoneInfo(settings.timezone))
    if now.weekday() >= 5 or now.time() < dtime(9, 20) or now.time() > dtime(15, 25):
        return
    try:
        run_scan()
    except Exception as exc:
        print(f"[SCAN ERROR] {type(exc).__name__}: {exc}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler.add_job(scheduled_scan, CronTrigger(day_of_week="mon-fri", hour="9-15", minute="*/5", timezone=settings.timezone),
                      id="five_minute_scan", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)

app = FastAPI(title="Angel One NSE Stock Options Signal System", version="0.3.0", lifespan=lifespan)

@app.get("/", response_class=HTMLResponse)
def dashboard():
    return (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")

@app.get("/api/health")
def health():
    return {"status":"ok", "mode":"DEMO" if settings.demo_mode else "LIVE",
            "broker":"Angel One SmartAPI", "market":"NSE stock options", "orders_enabled":False, "timezone":settings.timezone}

@app.get("/api/config")
def config():
    return {"broker":"Angel One SmartAPI", "market":"NSE stock options on F&O underlyings",
            "timeframe":"5-minute completed candles", "top_sectors_each_side":settings.top_sectors,
            "stocks_per_sector":settings.top_stocks_per_sector, "demo_mode":settings.demo_mode,
            "spot_to_option_confirmation":True, "option_signal_required":"BUY",
            "option_liquidity_max_spread_pct":settings.max_option_spread_pct,
            "expiry_policy":"nearest expiry; roll when <= configured weekday sessions remain",
            "orders_enabled":False}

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


@app.get("/api/signals/recent")
def signals_recent(limit: int = 100):
    return {"items": recent_events(max(1, min(limit, 500))), "orders_enabled": False}

@app.get("/api/strategy/status")
def strategy_status():
    return {"strategy":"EMA 5/10/31 + Volume SMA | First Clean Retest + VWAP",
            "timeframe":"5 minutes", "vwap":"visual only; not an entry filter",
            "workflow":["spot strategy signal", "map BUY to ITM CE / SELL to ITM PE",
                         "require BUY signal on selected option", "require OI and liquidity checks",
                         "publish read-only final alert"],
            "live_pipeline_integrated":False,
            "note":"The option-selection and confirmation modules are implemented as testable components; live candle/quote orchestration still requires account-level SmartAPI validation."}
