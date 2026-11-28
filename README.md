# Angel One NSE Stock Options Signal System

A **read-only research and signal-generation application** for NSE single-stock options using Angel One SmartAPI. It does not place, modify, or cancel orders.

## Confirmed trading workflow

1. At **09:15 IST**, pick the **top 5 individual stock gainers** and **top 5 individual stock losers** from the mapped F&O universe (max 10 names after dedupe); freeze that **shortlist** for the session. Advancers/decliners/breadth show market side.
2. On each completed **5-minute** bar, evaluate the EMA 5/10/31 + Volume SMA + First Clean Retest Pine strategy on each shortlisted **spot** stock.
3. Map spot **BUY → nearest ITM CE** and spot **SELL → nearest ITM PE** using the **signal-bar close**.
4. Require an independent **BUY** signal on that option’s 5m candles.
5. Require basic OI/liquidity (two-sided quote, depth, spread limit, OI available).
6. Publish a **FINAL_ALERT** (entry/stop/target) to SQLite and the dashboard. You place any order manually.

A spot signal alone is never a final trade alert.

## What's in this project

- Angel One SmartAPI login, FULL quotes, and 5m candles.
- Instrument-master download (`scripts/refresh_master.py`).
- Opening shortlist + live confirmation engine (`app/shortlist.py`, `app/live_engine.py`).
- Pine translation (`app/pine_strategy.py`), ITM/expiry helpers (`app/options.py`), pipeline (`app/pipeline.py`).
- Session backtest from cached candles (`app/session_backtest.py`, `scripts/backtest_session.py`).
- SQLite signal store and FastAPI dashboard.

## Important limitations

1. Sector scan uses FULL quote snapshots (not a continuous stream).
2. `app/pine_strategy.py` should be validated bar-by-bar against TradingView. VWAP is visual-only. Stop-first when a bar hits stop and target.
3. Expiry helper uses weekdays only (holidays not subtracted).
4. Liquidity check is availability (OI &gt; 0, spread, spread)—not OI build-up.
5. Historical backtests use **synthetic** bid/ask/OI from option closes unless you archive real quotes. No slippage/brokerage/tax modeling.
6. Keep `data/sector_map.csv` current for F&O membership.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill Angel credentials in `.env`. For tests: `pip install -r requirements-dev.txt`.

```bash
python scripts/refresh_master.py
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/

- `DEMO_MODE=true` — illustrative scan data; live engine skipped.
- Live alerts: `DEMO_MODE=false`, `STRATEGY_ENABLED=true`, valid credentials, refreshed master.

## Configuration

```dotenv
DEMO_MODE=true
STRATEGY_ENABLED=true
OPENING_SCAN_TIME=09:15
TIMEZONE=Asia/Kolkata
TOP_GAINERS_LOSERS=5
MAX_OPTION_SPREAD_PCT=2.0
MIN_OPTION_OI=1
EXPIRY_ROLL_SESSIONS=3
CANDLE_WARMUP_DAYS=10
```

## Live schedule

| Time (IST) | Job |
|------------|-----|
| 09:15 | Opening scan → freeze top 5 gainers + top 5 losers |
| 09:20–15:30 every 5m | Bar cycle: shortlist → Pine → option → OI → FINAL_ALERT |
| 09:20–15:25 every 5m | Display scan refresh (does not replace shortlist) |

Manual: `POST /api/shortlist/refresh`, `POST /api/engine/run-once`.

## API endpoints

- `GET /api/health`, `GET /api/config`
- `GET /api/scan/now`, `GET /api/scan/latest`
- `GET /api/shortlist/today`, `POST /api/shortlist/refresh`
- `GET /api/alerts/today`
- `POST /api/engine/run-once`
- `POST /api/backtest/session` — body `{"date":"YYYY-MM-DD","symbols":["RELIANCE"],"synthetic_liquidity":true}`
- `GET /api/signals/recent`, `GET /api/strategy/status`

No order-placement routes.

## Download candles and backtest

```bash
# Cache Angel 5m spot (+ options discovered from spot signals)
python scripts/download_market_data.py --symbol RELIANCE --date 2026-11-12 --source angel

# Or import your own CSV (timestamp,open,high,low,close,volume)
python scripts/download_market_data.py --symbol RELIANCE --date 2026-11-12 --source csv --csv ./reliance_5m.csv

# Single-symbol spot replay
python scripts/backtest_session.py --date 2026-11-12 --symbol RELIANCE --mode spot --emit all

# Session report (explicit symbols)
python scripts/backtest_session.py --date 2026-11-12 --symbols RELIANCE,INFY --mode pipeline
```

Reports land in `data/backtests/`.

## Strategy parameters (Pine)

- EMA 5 / 10 / 31; volume SMA 5; RR 2.0.
- First clean retest after move-away; directionally colored candle; position flat.
- Entry at **close**; stop at signal low (BUY) / high (SELL).
- VWAP plotted only — not an entry filter.

## Security

Keep credentials server-side. Before remote deployment add auth, HTTPS, rate limits, and monitoring. Keep order placement disabled.
