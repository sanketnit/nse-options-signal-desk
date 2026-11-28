"""Session-wide backtest: simulate 09:15 shortlist then bar-by-bar spot→option pipeline."""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Iterator
import pandas as pd
from app.config import settings
from app.angel_client import load_master, build_fno_equity_universe, AngelAPIError
from app.market_data import (
    load_candles,
    load_manifest,
    load_option_caches,
    session_id_for,
    download_session,
    import_session_csv,
)
from app.pipeline import evaluate_spot_to_option
from app.pine_strategy import StrategyConfig, evaluate_strategy
from app.scanner import _build_result
from app.shortlist import build_shortlist_from_scan


def synthetic_quote_from_candle(row: pd.Series) -> dict:
    px = float(row["close"])
    vol = float(row.get("volume", 0) or 0)
    return {
        "ltp": px,
        "best_bid_price": px,
        "best_ask_price": px,
        "best_bid_qty": max(vol, 1),
        "best_ask_qty": max(vol, 1),
        "opnInterest": max(int(vol), 1),
    }


def _session_mask(index: pd.DatetimeIndex, session: date):
    return pd.Index(index).normalize() == pd.Timestamp(session)


def replay_spot_bars(spot: pd.DataFrame, session: date, config: StrategyConfig | None = None) -> Iterator[dict]:
    cfg = config or StrategyConfig()
    bars = spot.index[_session_mask(spot.index, session)]
    for ts in bars:
        hist = spot.loc[:ts]
        row = evaluate_strategy(hist, cfg).iloc[-1]
        yield {
            "timestamp": ts.isoformat(),
            "close": float(row["close"]),
            "signal": row["signal"] if pd.notna(row.get("signal")) else None,
            "entry_price": float(row["entry_price"]) if pd.notna(row.get("entry_price")) else None,
            "stop_price": float(row["stop_price"]) if pd.notna(row.get("stop_price")) else None,
            "target_price": float(row["target_price"]) if pd.notna(row.get("target_price")) else None,
            "bars_in_history": int(len(hist)),
        }


def replay_pipeline_bars(
    symbol: str,
    spot: pd.DataFrame,
    option_frames: dict[str, pd.DataFrame],
    master: pd.DataFrame,
    session: date,
    *,
    config: StrategyConfig | None = None,
    synthetic_liquidity: bool = True,
) -> Iterator[dict]:
    cfg = config or StrategyConfig()
    bars = spot.index[_session_mask(spot.index, session)]
    for ts in bars:
        hist = spot.loc[:ts]
        spot_price = float(hist.loc[ts, "close"])

        def option_candles_loader(exchange: str, token: str) -> pd.DataFrame:
            frame = option_frames.get(str(token))
            if frame is None:
                return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
            return frame.loc[:ts]

        def option_quote_loader(exchange: str, token: str) -> dict:
            frame = option_frames.get(str(token))
            if frame is None or frame.loc[:ts].empty:
                return {}
            return synthetic_quote_from_candle(frame.loc[:ts].iloc[-1])

        try:
            result = evaluate_spot_to_option(
                underlying=symbol,
                spot_price=spot_price,
                spot_candles=hist,
                instrument_master=master,
                option_candles_loader=option_candles_loader,
                option_quote_loader=option_quote_loader if synthetic_liquidity else lambda *_: {},
                as_of=ts.date(),
                strategy_config=cfg,
            )
        except Exception as exc:
            yield {
                "timestamp": ts.isoformat(),
                "spot_close": spot_price,
                "status": "PIPELINE_ERROR",
                "error": f"{type(exc).__name__}: {exc}",
                "final_alert": False,
            }
            continue
        yield {
            "timestamp": ts.isoformat(),
            "spot_close": spot_price,
            "status": result.get("status"),
            "final_alert": bool(result.get("final_alert")),
            "spot_signal": result.get("spot_signal"),
            "selected_option": result.get("selected_option"),
            "option_signal": result.get("option_signal"),
            "liquidity": result.get("liquidity"),
            "trade": result.get("trade"),
            "liquidity_mode": "synthetic" if synthetic_liquidity else "none",
        }


def _opening_change_from_candles(spot: pd.DataFrame, session: date) -> tuple[float, float, float] | None:
    """Return (last_price, previous_close, change_pct) at session 09:15 bar vs prior session close."""
    if spot.empty:
        return None
    idx = spot.index
    session_bars = spot.loc[_session_mask(idx, session)]
    if session_bars.empty:
        return None
    open_bar = session_bars.iloc[0]
    last_price = float(open_bar["close"])
    prior = spot.loc[idx.normalize() < pd.Timestamp(session)]
    if prior.empty:
        return None
    previous_close = float(prior.iloc[-1]["close"])
    if previous_close <= 0:
        return None
    change_pct = (last_price / previous_close - 1.0) * 100.0
    return last_price, previous_close, change_pct


def simulate_opening_shortlist(
    session: date,
    universe: pd.DataFrame,
    spot_by_symbol: dict[str, pd.DataFrame],
) -> dict:
    records = []
    for row in universe.itertuples():
        symbol = str(row.symbol).upper()
        spot = spot_by_symbol.get(symbol)
        if spot is None:
            continue
        metrics = _opening_change_from_candles(spot, session)
        if metrics is None:
            continue
        last_price, previous_close, change_pct = metrics
        records.append({
            "symbol": symbol,
            "sector": row.sector,
            "last_price": last_price,
            "previous_close": previous_close,
            "change_pct": change_pct,
        })
    if not records:
        raise AngelAPIError("Cannot simulate 09:15 shortlist — no cached opening bars for universe.")
    scan = _build_result(
        pd.DataFrame(records),
        f"Simulated 09:15 open from cached 5m candles ({session.isoformat()})",
    )
    return build_shortlist_from_scan(scan, session=session)


def _load_symbol_cache(symbol: str, session: date) -> tuple[pd.DataFrame, dict[str, pd.DataFrame], dict]:
    sid = session_id_for(symbol, session)
    manifest = load_manifest(sid)
    spot = load_candles(sid, manifest.get("spot_cache", "spot"))
    options = load_option_caches(sid)
    return spot, options, manifest


def run_session_backtest(
    session: date,
    *,
    symbols: list[str] | None = None,
    synthetic_liquidity: bool = True,
    persist: bool = True,
    mode: str = "pipeline",
) -> dict:
    """
    Full-session backtest.
    If symbols is None, builds shortlist from cached universe candles at 09:15.
    mode: 'pipeline' | 'spot'
    """
    master = load_master(settings.master_path)
    universe = build_fno_equity_universe(master, settings.sector_map_path)

    if symbols:
        watch = [s.upper() for s in symbols]
        shortlist = {
            "session": session.isoformat(),
            "stocks": [{"symbol": s, "side": "manual", "sector": None} for s in watch],
            "count": len(watch),
            "source": "manual symbols",
        }
    else:
        # Need spot caches for as many universe symbols as available under data/replay
        spot_by_symbol: dict[str, pd.DataFrame] = {}
        for row in universe.itertuples():
            symbol = str(row.symbol).upper()
            sid = session_id_for(symbol, session)
            try:
                manifest = load_manifest(sid)
                spot_by_symbol[symbol] = load_candles(sid, manifest.get("spot_cache", "spot"))
            except AngelAPIError:
                continue
        if len(spot_by_symbol) < 5:
            raise AngelAPIError(
                "Not enough cached symbols to simulate opening shortlist. "
                "Download candles for mapped F&O names or pass symbols=[...]."
            )
        shortlist = simulate_opening_shortlist(session, universe, spot_by_symbol)
        watch = [s["symbol"] for s in shortlist["stocks"]]

    per_symbol = []
    final_alerts = []
    spot_signal_count = 0
    option_confirm_count = 0

    for symbol in watch:
        try:
            spot, option_frames, manifest = _load_symbol_cache(symbol, session)
        except AngelAPIError as exc:
            per_symbol.append({"symbol": symbol, "error": str(exc), "events": []})
            continue

        if mode == "spot":
            events = list(replay_spot_bars(spot, session))
            signals = [e for e in events if e.get("signal")]
            spot_signal_count += len(signals)
            per_symbol.append({"symbol": symbol, "mode": "spot", "events": signals, "signal_count": len(signals)})
            continue

        events = list(
            replay_pipeline_bars(
                symbol,
                spot,
                option_frames,
                master,
                session,
                synthetic_liquidity=synthetic_liquidity,
            )
        )
        signals = [e for e in events if e.get("spot_signal")]
        finals = [e for e in events if e.get("final_alert")]
        waiting = [e for e in events if e.get("status") == "WAITING_FOR_OPTION_CONFIRMATION"]
        spot_signal_count += len(signals)
        option_confirm_count += len([e for e in events if (e.get("option_signal") or {}).get("signal") == "BUY"])
        for alert in finals:
            final_alerts.append({"underlying": symbol, **alert})
        per_symbol.append({
            "symbol": symbol,
            "mode": "pipeline",
            "spot_signal_bars": len(signals),
            "waiting_option": len(waiting),
            "final_alerts": finals,
            "events": [e for e in events if e.get("spot_signal") or e.get("final_alert")],
        })

    report = {
        "session": session.isoformat(),
        "mode": mode,
        "shortlist": shortlist,
        "liquidity_mode": "synthetic" if synthetic_liquidity else "none",
        "summary": {
            "symbols": len(watch),
            "spot_signal_events": spot_signal_count,
            "option_buy_confirmations": option_confirm_count,
            "final_alerts": len(final_alerts),
        },
        "final_alerts": final_alerts,
        "per_symbol": per_symbol,
        "limitations": [
            "Historical bid/ask/OI are not stored with candles; synthetic liquidity is research-only.",
            "Opening shortlist simulation needs cached 5m data for mapped universe symbols.",
            "No slippage, brokerage, taxes, or fill modeling.",
        ],
    }

    if persist:
        settings.backtest_dir.mkdir(parents=True, exist_ok=True)
        path = settings.backtest_dir / f"{session.isoformat()}_report.json"
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        report["report_path"] = str(path)
    return report


def ensure_symbol_cache(
    symbol: str,
    session: date,
    *,
    source: str = "cache",
    csv_path=None,
    with_options: bool = True,
    warmup_days: int = 45,
) -> dict:
    """Download or import cache if missing. source: angel|csv|cache."""
    sid = session_id_for(symbol, session)
    if source == "cache":
        return load_manifest(sid)
    if source == "angel":
        return download_session(symbol, session, warmup_days=warmup_days, with_options=with_options)
    if source == "csv":
        if csv_path is None:
            raise AngelAPIError("csv_path required for source=csv")
        return import_session_csv(symbol, session, csv_path, warmup_days=warmup_days)
    raise AngelAPIError(f"Unknown source: {source}")
