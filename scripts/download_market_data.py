"""Download or import 5-minute candles for offline session backtest."""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.market_data import download_session, import_session_csv, session_id_for


def main():
    parser = argparse.ArgumentParser(description="Cache 5m candles (Angel SmartAPI or CSV).")
    parser.add_argument("--symbol", required=True, help="Underlying symbol, e.g. RELIANCE")
    parser.add_argument("--date", required=True, help="Session date YYYY-MM-DD")
    parser.add_argument("--source", choices=("angel", "csv"), default="angel")
    parser.add_argument("--warmup-days", type=int, default=10)
    parser.add_argument("--spot-only", action="store_true", help="Angel only: skip option downloads")
    parser.add_argument("--csv", type=Path, help="With --source csv: path to OHLCV CSV")
    args = parser.parse_args()
    session = date.fromisoformat(args.date)

    if args.source == "angel":
        manifest = download_session(
            args.symbol,
            session,
            warmup_days=args.warmup_days,
            with_options=not args.spot_only,
        )
    else:
        if not args.csv:
            parser.error("--csv is required when --source csv")
        manifest = import_session_csv(args.symbol, session, args.csv, warmup_days=args.warmup_days)

    sid = session_id_for(args.symbol, session)
    print(f"Cached replay session: {sid}")
    print(f"Source: {manifest.get('source')}")
    print(f"Spot bars: {manifest['spot_bars']}")
    print(f"Option series cached: {len(manifest.get('options', []))}")
    for note in manifest.get("notes", []):
        print(f"Note: {note}")
    print(f"Path: data/replay/{sid}/")


if __name__ == "__main__":
    main()
