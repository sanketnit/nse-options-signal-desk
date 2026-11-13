# Angel One NSE Stock Options Signal System

A **read-only research and signal-generation starter project** for NSE single-stock options using Angel One SmartAPI. It does not place, modify, or cancel orders.

## Confirmed trading workflow

1. At the market open, rank mapped F&O sectors by equal-weighted underlying-stock performance: top 4 gainers and top 4 losers.
2. Shortlist up to 3 F&O stocks from each selected sector.
3. Evaluate the supplied EMA 5/10/31 + Volume SMA + First Clean Retest + VWAP Pine strategy on the **underlying spot stock**, using completed 5-minute candles.
4. Map a spot BUY to the nearest ITM CALL (CE), and a spot SELL to the nearest ITM PUT (PE).
5. Apply the same strategy independently to that option's completed 5-minute candles. The option must generate its own **BUY** signal.
6. Require two-sided bid/ask depth, spread within the configured limit, and available OI before issuing a final alert.
7. Display the option entry, stop and target in the dashboard. The user places any order manually.

A spot signal alone is never a final trade alert.

## What's in this project

- Angel One SmartAPI login and instrument-master download.
- NSE F&O underlying universe intersected with `data/sector_map.csv`.
- Sector ranking, top 3 stocks per sector, market breadth, and a demo dashboard.
- 5-minute historical candle adapter (`AngelClient.get_candle_data`).
- Python translation of the supplied Pine strategy in `app/pine_strategy.py`.
- ITM CE/PE selection, nearest-expiry selection and expiry rollover helper in `app/options.py`.
- Two-stage spot-to-option confirmation and fail-closed OI/liquidity checks in `app/pipeline.py`.
- Spot-only and spot-to-option historical replay harnesses in `app/backtest.py`.
- SQLite signal-event store in `app/storage.py`.
- Read-only FastAPI endpoints and a lightweight dashboard.

## Important implementation status — read before live use

This is a **starter implementation, not a production-ready live trading system**. In particular:

1. The dashboard's sector scanner currently uses SmartAPI FULL quote snapshots and ranks mapped F&O underlyings. It is not yet a true continuously streaming sector engine.
2. `app/pipeline.py` is a testable orchestration component with injected candle/quote loaders. It is **not yet connected to the scheduled scanner**. Live account-specific candle and quote normalization must be validated before enabling that connection.
3. `app/pine_strategy.py` is a first Python translation. It must be replayed bar-by-bar against TradingView before treating signals as identical. The VWAP is visual-only, as in the supplied Pine code. Stop-first is assumed when a candle touches both stop and target.
4. The expiry helper uses weekdays as a trading-session approximation. Exchange holidays are not subtracted yet. It follows the uploaded n8n workflow's policy: nearest expiry, roll to the next expiry when 3 or fewer weekday sessions remain.
5. The option liquidity helper fails closed if bid, ask, either depth side, or OI is missing. It uses a configurable maximum spread (default 2%) and requires OI greater than zero. This is an availability check, not a complete OI trend/ buildup filter; define and validate any OI-change rule before live use.
6. The backtest harness requires historical expired option contracts and time-aligned option OHLCV, OI and bid/ask/depth snapshots. If these are unavailable from the chosen data source, a complete historical spot-to-option backtest cannot be claimed. The starter replay does not yet calculate realistic fills, slippage, brokerage, taxes, lot-wise P&L or drawdown.
7. `data/sector_map.csv` is a starter map. Validate sector membership and ensure the universe reflects current F&O-eligible stocks.
8. The uploaded n8n workflow depended on a separate `live_alerts.py` script and generated JSON files that were not included in the workflow export. This project does not claim to have reconstructed that missing script.

## Setup

Python 3.10+ recommended.

```bash
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
```

Fill `.env` locally with your Angel One credentials:

- `ANGEL_API_KEY`
- `ANGEL_CLIENT_CODE`
- `ANGEL_PIN`
- `ANGEL_TOTP_SECRET`

Never send credentials in chat or commit `.env` to source control. `ANGEL_TOTP_SECRET` is the authenticator enrollment secret, not the six-digit rotating OTP.

Download the current Angel One instrument master:

```bash
python scripts/refresh_master.py
```

Review and maintain `data/sector_map.csv`, then run:

```bash
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/

`DEMO_MODE=true` is the safe default and uses illustrative sample data. Set `DEMO_MODE=false` only after configuring credentials, refreshing the instrument master and validating SmartAPI access.

## Configuration

```dotenv
DEMO_MODE=true
TIMEZONE=Asia/Kolkata
SCAN_INTERVAL_MINUTES=5
TOP_SECTORS=4
TOP_STOCKS_PER_SECTOR=3
MAX_OPTION_SPREAD_PCT=2.0
MIN_OPTION_OI=1
EXPIRY_ROLL_SESSIONS=3
```

## API endpoints

- `GET /api/health` — mode, broker and read-only status.
- `GET /api/config` — active scanner and option-confirmation settings.
- `GET /api/scan/now` — run a sector/underlying snapshot scan.
- `GET /api/scan/latest` — latest saved scan.
- `GET /api/strategy/status` — strategy workflow and integration status.
- `GET /api/signals/recent` — recent SQLite signal events (when recorded by an integration).

There are deliberately no order-placement routes.

## Strategy parameters from the supplied Pine Script

- EMA fast/mid/slow: 5 / 10 / 31.
- Volume SMA: 5; signal candle volume must be greater than its SMA.
- Reward:risk: 2.0.
- Trend: EMA 5 > EMA 10 > EMA 31 for bullish; reverse for bearish.
- Price must move away from the EMA 5/10 zone, then retest it on a directionally colored candle.
- Only the first clean retest per trend is eligible.
- BUY/SELL is evaluated on a completed candle; Pine uses `process_orders_on_close=true`.
- VWAP is plotted only and does not filter entries.

## Backtesting

`app/backtest.py` contains a spot-only replay and a two-stage replay harness. The latter maps each historical spot signal to the option contract that existed at that timestamp, then allows the option to confirm with its own BUY signal within a configurable number of later bars and requires timestamp-aligned liquidity/OI data. Build a complete point-in-time contract master and historical option dataset before relying on results; never substitute today's option contract for a historical expired contract.

## Security and deployment

Keep credentials server-side. Before remote deployment, add user authentication, HTTPS, rate limiting, secret management, restricted network access, structured logs, monitoring, and a controlled shutdown/reconnect strategy. Keep order placement disabled unless separately designed, tested and explicitly authorized.
