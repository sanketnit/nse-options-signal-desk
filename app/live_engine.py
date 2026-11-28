"""Live 09:15 4x3 shortlist + 5-minute spot->armed-setup->option confirmation engine."""
from __future__ import annotations

from datetime import datetime, timedelta, time as dtime, date
from zoneinfo import ZoneInfo
import pandas as pd
from app.config import settings
from app.scanner import run_scan, load_latest
from app.shortlist import build_shortlist_from_scan, save_shortlist, load_shortlist
from app.angel_client import AngelClient, AngelAPIError, load_master, build_fno_equity_universe
from app.nse_client import get_nse_client, NSEClientError
from app.options import (
    OptionContract,
    select_itm_contract,
    near_atm_contracts,
    assess_oi_from_nse_chain,
    assess_oi_from_angel_deltas,
)
from app.pipeline import (
    strike_reference_price,
    build_armed_setup,
    check_setup_invalidation,
    evaluate_option_confirmation,
)
from app.storage import (
    record_event,
    has_final_alert,
    upsert_setup,
    get_setup,
    list_setups,
    update_setup_status,
    record_oi_baselines,
    get_oi_baselines,
    get_breadth_gate_enabled,
)
from app.pine_strategy import StrategyConfig, drop_incomplete_candle, latest_bar_state

_client: AngelClient | None = None
_day_alerts: set[tuple[str, str, str]] = set()
_last_heartbeat: dict = {}


def _tz():
    return ZoneInfo(settings.timezone)


def _parse_hhmm(value: str) -> dtime:
    hour, minute = value.strip().split(":")[:2]
    return dtime(int(hour), int(minute))


def _in_entry_window(now: datetime) -> bool:
    cutoff = _parse_hhmm(settings.entry_cutoff_time)
    return now.weekday() < 5 and dtime(9, 20) <= now.time() <= cutoff


def _in_rth(now: datetime) -> bool:
    return now.weekday() < 5 and dtime(9, 15) <= now.time() <= dtime(15, 30)


def get_client(force_refresh: bool = False) -> AngelClient:
    global _client
    if force_refresh or _client is None:
        _client = AngelClient()
    return _client


def get_engine_heartbeat() -> dict:
    return dict(_last_heartbeat)


def _completed_bar_end(now: datetime, interval_minutes: int = 5) -> datetime:
    """Exact end timestamp of the latest completed 5m candle (floored to 5m boundary)."""
    minute = (now.minute // interval_minutes) * interval_minutes
    return now.replace(minute=minute, second=0, microsecond=0)


def _candle_window(now: datetime) -> tuple[str, str]:
    """Build exact [fromdate, todate] window ending at the latest completed 5m bar."""
    session = now.date()
    start = session - timedelta(days=settings.candle_warmup_days)
    bar_end = _completed_bar_end(now)
    # Clamp todate inside RTH close
    rth_close = bar_end.replace(hour=15, minute=30, second=0, microsecond=0)
    if bar_end > rth_close:
        bar_end = rth_close
    return f"{start.isoformat()} 09:15", bar_end.strftime("%Y-%m-%d %H:%M")


def _capture_session_oi_baselines(shortlist: dict, session: date, client: AngelClient) -> int:
    """Snapshot 09:15 Angel One OI for ±3 near-ATM CE/PE strikes of shortlisted symbols."""
    try:
        master = load_master(settings.master_path)
    except Exception:
        return 0
    tokens: list[str] = []
    for st in shortlist.get("stocks") or []:
        sym = str(st.get("symbol") or "").upper()
        px = st.get("last_price")
        if not sym or not px:
            continue
        try:
            c = select_itm_contract(
                master, sym, float(px), st.get("allowed_signal") or "BUY",
                as_of=session, roll_if_sessions_le=settings.expiry_roll_sessions,
            )
            near = near_atm_contracts(
                master, sym, float(px), c.expiry,
                radius=settings.oi_near_atm_strikes, as_of=session,
            )
            tokens.extend(str(x.token) for x in near)
        except Exception:
            continue
    unique_tokens = sorted(set(tokens))
    if not unique_tokens:
        return 0
    try:
        quotes = client.get_quotes_by_tokens(unique_tokens, exchange="NFO")
        return record_oi_baselines(session, quotes)
    except Exception:
        return 0


def run_opening_cycle(session: date | None = None) -> dict:
    """09:15 scan -> freeze 4x3 shortlist + capture Angel OI day-open baselines."""
    now = datetime.now(_tz())
    session = session or now.date()
    client = None if settings.demo_mode else get_client()
    scan = run_scan(client=client)
    shortlist = save_shortlist(build_shortlist_from_scan(scan, session=session))
    oi_captured = 0
    if not settings.demo_mode and client is not None:
        oi_captured = _capture_session_oi_baselines(shortlist, session, client)
    record_event({
        "underlying": "_MARKET_",
        "status": "OPENING_SHORTLIST",
        "session_date": session.isoformat(),
        "count": shortlist.get("count"),
        "breadth": shortlist.get("breadth"),
        "oi_baselines_captured": oi_captured,
        "symbols": [s["symbol"] for s in shortlist.get("stocks") or []],
    })
    return shortlist


def _token_map(symbols: list[str]) -> dict[str, str]:
    master = load_master(settings.master_path)
    nfo = master[
        (master["exch_seg"].astype(str).str.upper() == "NFO")
        & (master["instrumenttype"].astype(str).str.upper().isin(["OPTSTK", "FUTSTK"]))
    ]
    fno_set = set(nfo["name"].dropna().astype(str).str.strip().str.upper())
    nse = master[master["exch_seg"].astype(str).str.upper() == "NSE"].copy()
    eq = nse[nse["symbol"].astype(str).str.upper().str.endswith("-EQ")].copy()
    eq["sym_clean"] = eq["name"].astype(str).str.strip().str.upper()
    wanted = {s.upper() for s in symbols}
    matched = eq[eq["sym_clean"].isin(wanted & fno_set)].drop_duplicates("sym_clean")
    return {str(r.sym_clean): str(r.token) for r in matched.itertuples()}


def _breadth_allowed_signal(breadth: dict | None, gate_enabled: bool) -> tuple[str | None, str]:
    """Determine allowed directional signal from live Advancers/Decliners breadth."""
    if not gate_enabled:
        return "ANY", "GATE_OFF"
    if not breadth:
        return None, "BREADTH_UNAVAILABLE"
    adv = int(breadth.get("advancers") or 0)
    dec = int(breadth.get("decliners") or 0)
    if adv > dec:
        return "BUY", "BULLISH"
    if dec > adv:
        return "SELL", "BEARISH"
    return None, "NEUTRAL"


def _make_oi_evaluator(
    *,
    underlying: str,
    spot_price: float,
    master: pd.DataFrame,
    client: AngelClient,
    session: date,
):
    """Fail-closed positive OI evaluator: NSE Option Chain primary, Angel OI-vs-baseline fallback."""
    def _evaluate(contract: OptionContract, spot_signal: str) -> dict:
        if settings.nse_scrape_enabled:
            try:
                chain = get_nse_client().fetch_option_chain(
                    underlying,
                    as_of=session,
                    roll_sessions=settings.expiry_roll_sessions,
                )
                res = assess_oi_from_nse_chain(
                    chain,
                    strike=contract.strike,
                    spot_signal=spot_signal,
                    spot_price=spot_price,
                    radius=settings.oi_near_atm_strikes,
                    min_open_interest=settings.min_option_oi,
                )
                if res.get("available"):
                    return res
            except NSEClientError:
                pass
            except Exception:
                pass

        # Fallback: Angel One live OI minus 09:15 SQLite baseline
        near = near_atm_contracts(
            master,
            underlying,
            spot_price,
            contract.expiry,
            radius=settings.oi_near_atm_strikes,
            as_of=session,
        )
        tokens = sorted({str(contract.token), *(str(c.token) for c in near)})
        try:
            live_quotes = client.get_quotes_by_tokens(tokens, exchange="NFO")
        except Exception:
            live_quotes = {}
        baselines = get_oi_baselines(session, tokens)
        # Seed any missing baselines for future bars (does not fabricate a positive delta now)
        missing_tokens = {t: q for t, q in live_quotes.items() if t not in baselines}
        if missing_tokens:
            record_oi_baselines(session, missing_tokens)
        return assess_oi_from_angel_deltas(
            selected_contract=contract,
            near_contracts=near,
            spot_signal=spot_signal,
            live_quotes_by_token=live_quotes,
            baseline_oi_by_token=baselines,
            min_open_interest=settings.min_option_oi,
        )

    return _evaluate


def _contract_from_setup(setup: dict) -> OptionContract:
    return OptionContract(
        symbol=str(setup["option_symbol"]),
        token=str(setup["option_token"]),
        underlying=str(setup["underlying"]).upper(),
        expiry=date.fromisoformat(str(setup["expiry"])[:10]),
        option_type=str(setup["option_type"]).upper(),
        strike=float(setup["strike"]),
        lot_size=int(setup["lot_size"]),
        exchange=str(setup.get("exchange") or "NFO"),
    )


def evaluate_symbol(
    symbol: str,
    token: str,
    client: AngelClient,
    master: pd.DataFrame,
    fromdate: str,
    todate: str,
    now: datetime,
    *,
    allowed_signal: str | None = None,
    breadth_allowed: str | None = "ANY",
    config: StrategyConfig | None = None,
) -> dict:
    """Run closed-bar spot->armed-setup(60m)->option BUY + liquidity + OI pipeline."""
    cfg = config or StrategyConfig()
    session = now.date()
    base = {
        "underlying": symbol.upper(),
        "session_date": session.isoformat(),
        "status": "NO_SPOT_SIGNAL",
        "final_alert": False,
    }

    spot_raw = client.get_candle_data("NSE", token, fromdate, todate)
    spot = drop_incomplete_candle(spot_raw, now)
    if spot is None or spot.empty:
        return {**base, "status": "NO_CANDLES"}

    spot_state = latest_bar_state(spot, cfg)
    if not spot_state:
        return {**base, "status": "NO_CANDLES"}

    spot_price = float(spot_state["close"])
    bar_ts = str(spot_state["timestamp"])
    base["signal_timestamp"] = bar_ts
    base["spot_price"] = spot_price

    # 1) Check existing armed setup for expiry / early invalidation
    existing = get_setup(symbol, session)
    if existing and existing.get("status") == "ARMED":
        invalid_reason = check_setup_invalidation(existing, spot_state, now)
        if invalid_reason:
            update_setup_status(symbol, session, invalid_reason, {"closed_at": now.isoformat()})
            record_event({
                **base,
                "status": invalid_reason,
                "setup": existing,
                "selected_option": existing.get("selected_option"),
            })
            existing = None

    # 2) If no active ARMED setup, check if spot printed a fresh qualifying signal
    just_armed = False
    if not existing or existing.get("status") != "ARMED":
        spot_sig_dir = spot_state.get("signal")
        if not spot_sig_dir:
            return base
        if allowed_signal and spot_sig_dir != allowed_signal:
            return {**base, "status": "SKIPPED_SIDE_MISMATCH", "spot_signal": spot_state}
        if breadth_allowed != "ANY" and spot_sig_dir != breadth_allowed:
            return {
                **base,
                "status": "BLOCKED_BY_BREADTH_GATE",
                "spot_signal": spot_state,
                "breadth_allowed": breadth_allowed,
            }

        ref_px = strike_reference_price(spot_state, spot_price)
        try:
            contract = select_itm_contract(
                master,
                symbol,
                ref_px,
                spot_sig_dir,
                as_of=session,
                roll_if_sessions_le=settings.expiry_roll_sessions,
            )
        except Exception as exc:
            return {**base, "status": "CONTRACT_ERROR", "error": f"{type(exc).__name__}: {exc}"}

        existing = build_armed_setup(
            underlying=symbol,
            session_date=session,
            spot_signal=spot_state,
            contract=contract,
            armed_at=now,
            watch_minutes=settings.setup_watch_minutes,
        )
        upsert_setup(existing)
        just_armed = True
        record_event({
            **base,
            "status": "SETUP_ARMED",
            "spot_signal": spot_state,
            "selected_option": contract.as_dict(),
            "expires_at": existing["expires_at"],
        })

    # 3) Evaluate armed setup's locked ITM option contract
    setup_side = str(existing["side"]).upper()
    if breadth_allowed != "ANY" and setup_side != breadth_allowed:
        return {
            **base,
            "status": "ARMED_PAUSED_BREADTH_GATE",
            "selected_option": existing.get("selected_option"),
            "expires_at": existing.get("expires_at"),
            "breadth_allowed": breadth_allowed,
        }

    contract = _contract_from_setup(existing)
    opt_raw = client.get_candle_data(contract.exchange, contract.token, fromdate, todate)
    opt_candles = drop_incomplete_candle(opt_raw, now)
    if opt_candles is None or opt_candles.empty:
        return {
            **base,
            "status": "SETUP_ARMED" if just_armed else "ARMED_WAITING_OPTION",
            "selected_option": contract.as_dict(),
            "expires_at": existing.get("expires_at"),
        }

    def option_quote_loader(exchange: str, opt_token: str) -> dict:
        quotes = client.get_quotes_by_tokens([opt_token], exchange=exchange)
        return quotes.get(str(opt_token)) or {}

    oi_eval = _make_oi_evaluator(
        underlying=symbol,
        spot_price=spot_price,
        master=master,
        client=client,
        session=session,
    )

    result = evaluate_option_confirmation(
        underlying=symbol,
        spot_signal=existing.get("spot_signal") or spot_state,
        contract=contract,
        option_candles=opt_candles,
        option_quote_loader=option_quote_loader,
        oi_evaluator=oi_eval,
        strategy_config=cfg,
        max_spread_pct=settings.max_option_spread_pct,
        min_open_interest=settings.min_option_oi,
    )
    opt_ts = str((result.get("option_signal") or {}).get("timestamp") or bar_ts)
    result["session_date"] = session.isoformat()
    result["signal_timestamp"] = opt_ts
    result["spot_price"] = spot_price
    result["expires_at"] = existing.get("expires_at")

    if result.get("final_alert"):
        update_setup_status(
            symbol,
            session,
            "CONFIRMED",
            {"confirmed_at": now.isoformat(), "trade": result.get("trade")},
        )
    elif result.get("status") == "WAITING_FOR_OPTION_CONFIRMATION":
        result["status"] = "SETUP_ARMED" if just_armed else "ARMED_WAITING_OPTION"

    return result


def run_bar_cycle(as_of: datetime | None = None) -> dict:
    """Evaluate every 09:15 shortlisted stock on the latest completed 5m candle."""
    global _last_heartbeat
    now = as_of or datetime.now(_tz())
    if not settings.strategy_enabled:
        return {"skipped": True, "reason": "STRATEGY_ENABLED=false"}
    if settings.demo_mode:
        return {"skipped": True, "reason": "DEMO_MODE=true — live engine disabled"}
    if not _in_rth(now):
        return {"skipped": True, "reason": "outside RTH (09:15–15:30 IST)"}
    if not _in_entry_window(now):
        return {"skipped": True, "reason": f"outside entry window (09:20–{settings.entry_cutoff_time} IST)"}

    session = now.date()
    shortlist = load_shortlist(session)
    if not shortlist or not shortlist.get("stocks"):
        return {"skipped": True, "reason": "no shortlist for today — run opening cycle first"}

    latest_scan = load_latest()
    live_breadth = (latest_scan or {}).get("breadth") or shortlist.get("breadth")
    gate_enabled = get_breadth_gate_enabled()
    breadth_allowed, breadth_bias = _breadth_allowed_signal(live_breadth, gate_enabled)

    stock_rows = shortlist["stocks"]
    symbols = [str(s["symbol"]).upper() for s in stock_rows]
    side_by_sym = {
        str(s["symbol"]).upper(): (
            s.get("allowed_signal")
            or ("BUY" if s.get("side") == "gainer" else "SELL" if s.get("side") == "loser" else None)
        )
        for s in stock_rows
    }

    tokens = _token_map(symbols)
    fromdate, todate = _candle_window(now)
    master = load_master(settings.master_path)

    try:
        client = get_client()
    except AngelAPIError as exc:
        return {"skipped": True, "reason": str(exc)}

    results = []
    alerts = []
    failed_count = 0

    for symbol in symbols:
        token = tokens.get(symbol)
        if not token:
            failed_count += 1
            item = {"underlying": symbol, "status": "TOKEN_MISSING", "final_alert": False}
            results.append(item)
            record_event(item)
            continue
        allowed_sig = side_by_sym.get(symbol)
        try:
            item = evaluate_symbol(
                symbol,
                token,
                client,
                master,
                fromdate,
                todate,
                now,
                allowed_signal=allowed_sig,
                breadth_allowed=breadth_allowed,
            )
        except AngelAPIError:
            try:
                client = get_client(force_refresh=True)
                item = evaluate_symbol(
                    symbol,
                    token,
                    client,
                    master,
                    fromdate,
                    todate,
                    now,
                    allowed_signal=allowed_sig,
                    breadth_allowed=breadth_allowed,
                )
            except Exception as exc:
                failed_count += 1
                item = {
                    "underlying": symbol,
                    "status": "API_ERROR",
                    "error": f"{type(exc).__name__}: {exc}",
                    "final_alert": False,
                    "session_date": session.isoformat(),
                }
        except Exception as exc:
            failed_count += 1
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

        if item.get("status") not in ("NO_SPOT_SIGNAL", "ARMED_WAITING_OPTION"):
            record_event(item)
        results.append(item)

    armed_now = list_setups(session, status="ARMED")
    _last_heartbeat = {
        "at": now.isoformat(),
        "last_cycle": _completed_bar_end(now).strftime("%H:%M"),
        "checked": len(symbols),
        "failed": failed_count,
        "armed_count": len(armed_now),
        "final_alert_count": len(alerts),
        "breadth_gate_enabled": gate_enabled,
        "breadth_bias": breadth_bias,
        "breadth_allowed": breadth_allowed,
    }

    return {
        "session": session.isoformat(),
        "evaluated_at": now.isoformat(),
        "candle_window": {"from": fromdate, "to": todate},
        "breadth_gate_enabled": gate_enabled,
        "breadth_bias": breadth_bias,
        "breadth_allowed": breadth_allowed,
        "shortlist_count": len(symbols),
        "armed_count": len(armed_now),
        "results": results,
        "final_alerts": alerts,
        "final_alert_count": len(alerts),
    }
