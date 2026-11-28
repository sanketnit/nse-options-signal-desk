"""Run a full-session (or single-symbol) backtest from cached candles."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.session_backtest import run_session_backtest, ensure_symbol_cache, replay_spot_bars, replay_pipeline_bars
from app.market_data import load_candles, load_manifest, load_option_caches, session_id_for
from app.angel_client import load_master
from app.config import settings


def main():
    parser = argparse.ArgumentParser(description="Backtest opening shortlist + Pine + option confirmation.")
    parser.add_argument("--date", required=True, help="Session date YYYY-MM-DD")
    parser.add_argument("--source", choices=("angel", "csv", "cache"), default="cache",
                        help="If angel/csv, download/import before running (requires --symbol)")
    parser.add_argument("--symbol", help="Single symbol (optional). With session shortlist, omit this.")
    parser.add_argument("--symbols", help="Comma-separated symbols override for shortlist")
    parser.add_argument("--csv", type=Path, help="CSV path when --source csv")
    parser.add_argument("--mode", choices=("pipeline", "spot"), default="pipeline")
    parser.add_argument("--emit", choices=("signals", "all"), default="signals",
                        help="With --symbol: print bar events")
    parser.add_argument("--jsonl", action="store_true")
    parser.add_argument("--no-synthetic-liquidity", action="store_true")
    parser.add_argument("--warmup-days", type=int, default=10)
    parser.add_argument("--spot-only-download", action="store_true")
    args = parser.parse_args()
    session = date.fromisoformat(args.date)
    synthetic = not args.no_synthetic_liquidity

    if args.source in ("angel", "csv"):
        if not args.symbol and not args.symbols:
            parser.error("--source angel|csv requires --symbol or --symbols")
        targets = []
        if args.symbol:
            targets.append(args.symbol.upper())
        if args.symbols:
            targets.extend(s.strip().upper() for s in args.symbols.split(",") if s.strip())
        for sym in dict.fromkeys(targets):
            ensure_symbol_cache(
                sym,
                session,
                source=args.source,
                csv_path=args.csv,
                with_options=not args.spot_only_download and args.mode == "pipeline",
                warmup_days=args.warmup_days,
            )

    # Single-symbol streaming emit (replaces old replay_market.py)
    if args.symbol and args.emit and args.mode in ("spot", "pipeline") and not args.symbols:
        sid = session_id_for(args.symbol, session)
        if args.mode == "spot":
            manifest = load_manifest(sid)
            spot = load_candles(sid, manifest.get("spot_cache", "spot"))
            events = replay_spot_bars(spot, session)
            for event in events:
                if args.emit == "signals" and not event.get("signal"):
                    continue
                print(json.dumps(event, default=str) if args.jsonl else json.dumps(event, indent=2, default=str))
            return
        manifest = load_manifest(sid)
        spot = load_candles(sid, manifest.get("spot_cache", "spot"))
        options = load_option_caches(sid)
        master = load_master(settings.master_path)
        for event in replay_pipeline_bars(
            args.symbol.upper(), spot, options, master, session, synthetic_liquidity=synthetic
        ):
            interesting = event.get("final_alert") or event.get("status") not in (
                "NO_SPOT_SIGNAL",
                "WAITING_FOR_OPTION_CONFIRMATION",
            )
            if args.emit == "signals" and not interesting:
                continue
            print(json.dumps(event, default=str) if args.jsonl else json.dumps(event, indent=2, default=str))
        return

    symbols = None
    if args.symbols:
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    elif args.symbol:
        symbols = [args.symbol.upper()]

    report = run_session_backtest(
        session,
        symbols=symbols,
        synthetic_liquidity=synthetic,
        persist=True,
        mode=args.mode,
    )
    print(json.dumps(report["summary"], indent=2))
    print(f"Final alerts: {report['summary']['final_alerts']}")
    if report.get("report_path"):
        print(f"Report: {report['report_path']}")


if __name__ == "__main__":
    main()
