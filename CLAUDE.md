# CLAUDE.md

## Mandatory Maintenance Rule
> [!IMPORTANT]
> **Always keep this file up to date**: Whenever any feature, strategy logic, pipeline step, API endpoint, CLI tool, or data model is added, removed, or modified, the agent **MUST** update `AGENTS.md` in the same change to reflect the current state of the application.

---

## Project Overview

**Angel One NSE Stock Options Signal System** is an **all-in-one local read-only research and signal-generation web app** (replacing external n8n workflows) for NSE single-stock options in India using Angel One SmartAPI + NSE hybrid data.

- **Strict Safety Constraint**: The system **never** places, modifies, or cancels orders. All trade alerts are advisory for manual execution or backtesting.
- **Tech Stack**: Python 3.10+, FastAPI, Uvicorn, APScheduler, Pandas/NumPy, SQLite, SmartAPI (`smartapi-python`), NSE India JSON client.

---

## Core Trading Strategy & Pipeline

1. **Opening 4×3 Sector Scan & Freeze (09:15 IST)** (`app/scanner.py`, `app/nse_client.py`, `app/shortlist.py`):
   - **Hybrid Data Source**: Primary uses NSE official `allIndices` (Sectoral Indices) + `SECURITIES IN F&O` breadth + constituents filtered to Angel One's live NFO `OPTSTK` universe (~218 stocks). Automatically falls back to Angel One `FULL` quotes across the expanded full-F&O `data/sector_map.csv` (~218 mapped stocks) if NSE rate-limits.
   - **Selection**: Selects **top 4 gaining sectors** and **top 4 losing sectors** → **top 3 liquid F&O stocks** per sector (deduplicated across sectors, stronger sector wins; pre-filtered by turnover guard and Angel One nearest-ITM option spread `<= MAX_OPTION_SPREAD_PCT` + two-sided depth) = up to **24 stocks**.
   - **09:15 Freeze**: Freezes this 4×3 watchlist for the session (manual re-freeze available via dashboard / `POST /api/shortlist/refresh`), while live dashboard sectors and Advancers/Decliners breadth refresh every **60 seconds**.
   - **Side-Alignment + Live Breadth Directional Gate**:
     - Gaining-sector stocks evaluate `BUY → CE` only; losing-sector stocks evaluate `SELL → PE` only.
     - Live Advancers vs Decliners acts as a hard directional gate (toggleable live via dashboard / `POST /api/settings/breadth-gate`, default **ON**): `Advancers > Decliners` permits `BUY/CE` only; `Decliners > Advancers` permits `SELL/PE` only.

2. **Exact TradingView Pine Script v5 Parity on 5-Minute Spot Candles (`app/pine_strategy.py`)**:
   - Evaluated **only on completed 5m candles** (`09:20`–`15:00` IST) with a `:15` second post-close delay (`BAR_CLOSE_DELAY_SECONDS=15`) and explicit `drop_incomplete_candle()` guard so forming candles are never evaluated.
   - **Indicators**: Exact Pine `ta.ema()` (returns `na` before bar `N`, seeded with `ta.sma(close, N)` at bar `N`) for EMA 5, EMA 10, EMA 31; Volume SMA (5-period); Risk-to-Reward ratio `2.0`; 45-day warmup (`CANDLE_WARMUP_DAYS=45`). VWAP is visual-only and excluded from signal rules.
   - **Trend & First Clean Retest**: Bullish (`EMA 5 > EMA 10 > EMA 31`) or Bearish (`EMA 5 < EMA 10 < EMA 31`), zone between `EMA 5` and `EMA 10`, move-away required before first clean retest, trend-direction candle close with `volume > volumeSMA`, stateful `strategy.position_size == 0` with TradingView open-proximity tie-breaker.

3. **Two-Stage Armed Setup Watch Window (`app/pipeline.py`, `app/options.py`, `app/live_engine.py`)**:
   - **ITM Strike Selection**:
     - Spot `BUY` → nearest ITM **CE** strike strictly `< signal candle HIGH`.
     - Spot `SELL` → nearest ITM **PE** strike strictly `> signal candle LOW`.
     - Nearest monthly expiry; rolls to next month when `<= EXPIRY_ROLL_SESSIONS` (default `3`) weekday sessions remain.
   - **60-Minute Watch Window**: Spot signal arms a persisted `SETUP` in SQLite (`active_setups`, max 1 per stock) for `SETUP_WATCH_MINUTES` (default `60`). Invalidates early if spot breaks EMA 5/10/31 trend or breaches spot signal SL (`low` for BUY / `high` for SELL).
   - **Option Confirmation**: The locked ITM option contract must independently print a Pine `BUY` signal on its own completed 5m candles (same bar or any subsequent 5m bar within the 60m window).

4. **Liquidity & Fail-Closed Positive OI Filter (`app/options.py`)**:
   - Validates two-sided bid/ask quote with depth > 0 and spread `<= MAX_OPTION_SPREAD_PCT` (default `2.0%`).
   - **Positive OI Filter (both required, fail-closed)**:
     1. Selected ITM option contract has positive intraday OI buildup (`changeInOI > 0` and `OI >= MIN_OPTION_OI`).
     2. Near-ATM option chain OI bias (`±OI_NEAR_ATM_STRIKES`, default `±3` strikes around ATM) aligns with direction (`PE changeInOI > CE changeInOI` for BUY/CE; `CE changeInOI > PE changeInOI` for SELL/PE).
   - Primary OI source: NSE Option Chain (`option-chain-v3`); fallback: Angel One live `opnInterest` delta vs 09:15 day-open baseline persisted in SQLite (`oi_baselines`). If OI fails or is unavailable, logs `REJECTED_OI` / `REJECTED_OI_UNAVAILABLE` and keeps the setup armed until window expiry/invalidation.

5. **Final Alert, Persistence & Parity Debugger (`app/storage.py`, `app/parity.py`, `app/dashboard.html`)**:
   - When all checks pass, records a deduplicated `FINAL_ALERT` in SQLite (`data/signals.sqlite3`) with entry (option close), stop-loss (option low), target (`entry + risk * 2.0`), lot size, spread, and OI metrics.
   - Dashboard serves 3 tabs: **Live Scanner & Signals** (with 1-click TradingView option chart links, browser sound + desktop alerts, live breadth gate toggle), **TradingView Parity Debugger** (bar-by-bar CSV diff vs Angel One), and **Session Backtest**.

---

## Key Gotchas & Architecture Caveats

- **Exact `ta.ema()` Seeding & Warmup**: Never replace `pine_ema()` with `Series.ewm(min_periods=1)`. TradingView seeds `ta.ema(close, N)` with `ta.sma(close, N)` on bar `N`. Keep `CANDLE_WARMUP_DAYS >= 30` (default `45`) so EMA 31 and prior trade state converge.
- **Closed-Bar Execution Only**: Always pass `_candle_window(now)` and filter with `drop_incomplete_candle(df, now)`. Never pass hardcoded `15:30` `todate` during live market hours.
- **Broker Feed vs TradingView OHLCV**: Live signals use Angel One completed 5m bars; TradingView is the rules/debug reference, not a guaranteed identical wick/volume feed. Use the **TradingView Parity Debugger** (`POST /api/parity/diff`) to measure and diagnose deltas. The app fixes **Pine math + closed-bar timing**, not by rewriting Angel OHLCV to match TV. See `docs/trader-brief/` §11.
- **Demo Mode**: When `DEMO_MODE=true` in `.env`, illustrative 4×3 sample data is served and live broker queries are bypassed.

---

## Repository Structure & Modules

- `app/`
  - `main.py`: FastAPI server, APScheduler jobs (09:15 opening, 60s display scan, 5m+15s engine), REST API routes (`/` + `/api/*` including `/api/setups/today`, `/api/settings/breadth-gate`, `/api/parity/diff`).
  - `angel_client.py`: Angel One SmartAPI client (login/TOTP, FULL quotes, historical 5m candles, master loader).
  - `nse_client.py`: Cookie-aware NSE India client (sectoral indices, constituents, full F&O breadth, option chain v3 with `changeinOpenInterest`).
  - `scanner.py`: Hybrid 4×3 sector & F&O breadth scanner (NSE primary + Angel One ~218-stock fallback + Angel option liquidity pre-filter).
  - `shortlist.py`: 09:15 IST frozen 4×3 side-aligned shortlist manager.
  - `pine_strategy.py`: Exact TradingView Pine Script v5 `pine_ema()`, `drop_incomplete_candle()`, and stateful closed-candle evaluator.
  - `parity.py`: TradingView CSV parser and bar-by-bar parity diff + mismatch root-cause diagnoser.
  - `options.py`: ITM contract selection (`< HIGH` for BUY CE / `> LOW` for SELL PE), near-ATM strike lookup, liquidity checks, and fail-closed positive OI filter.
  - `pipeline.py`: Strike reference resolver, 60-min armed setup builder/invalidator, and two-stage option confirmation evaluator.
  - `live_engine.py`: 09:15 opening + OI baseline capture, live breadth gate enforcement, and 5-minute armed-setup confirmation loop.
  - `quotes.py`: Quote normalization and batch quote parser.
  - `storage.py`: SQLite persistence (`data/signals.sqlite3`) for `signal_events`, `active_setups`, `oi_baselines`, and `app_settings`.
  - `market_data.py`: Candle caching and offline replay data management.
  - `session_backtest.py`: Replay engine for historical sessions.
  - `config.py`: Application settings loaded from `.env`.
  - `dashboard.html`: Single-page 3-tab dark-mode local web terminal (Scanner & Signals, TradingView Parity Debugger, Session Backtest).
- `scripts/`
  - `refresh_master.py`: Fetches and updates `data/OpenAPIScripMaster.json`.
  - `download_market_data.py`: Downloads historical 5m spot & option candles to `data/replay/`.
  - `backtest_session.py`: CLI runner for historical session backtesting.
- `data/`
  - `sector_map.csv`: Expanded ~218 NSE F&O stock-to-sector mapping for Angel One fallback.
  - `signals.sqlite3`: SQLite database for runtime events, armed setups, OI baselines, and settings.
  - `replay/`: Cached historical sessions and manifests.
- `tests/`: Pytest suite covering Pine parity, CSV diff debugger, hybrid 4×3 shortlist, strike selection, positive OI filter, armed setups, API endpoints, and backtests.
- `docs/trader-brief/`: Institutional trader-facing PDF brief (`NSE_Stock_Options_Signal_System_Trader_Brief.pdf`) covering the full advisory pipeline, diagrams, worked example, day-of checklist, and status glossary; rebuild with `python docs/trader-brief/build_trader_brief.py`.

---

## Agent Guidelines & Issue Tracking

### Issue Tracker
Issues and specs are tracked as local markdown files under `.scratch/<feature>/`. See `docs/agents/issue-tracker.md`.

### Triage Labels
Uses the five default canonical triage labels (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain Docs
Single-context repo (`GLOSSARY.md` + `docs/adr/` at the repo root). See `docs/agents/domain.md`.
