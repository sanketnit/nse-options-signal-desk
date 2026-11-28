"""SQLite store for signal events, armed setups, OI baselines, and runtime settings."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone, date
from app.config import ROOT, settings

DB_PATH = ROOT / "data" / "signals.sqlite3"


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.execute(
        "CREATE TABLE IF NOT EXISTS signal_events ("
        "id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, underlying TEXT NOT NULL, "
        "status TEXT NOT NULL, payload TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS active_setups ("
        "underlying TEXT PRIMARY KEY, session_date TEXT NOT NULL, side TEXT NOT NULL, "
        "option_type TEXT NOT NULL, option_symbol TEXT NOT NULL, option_token TEXT NOT NULL, "
        "strike REAL NOT NULL, expiry TEXT NOT NULL, lot_size INTEGER NOT NULL, "
        "spot_signal_ts TEXT NOT NULL, spot_signal_high REAL NOT NULL, "
        "spot_signal_low REAL NOT NULL, spot_signal_close REAL NOT NULL, "
        "spot_stop_price REAL NOT NULL, armed_at TEXT NOT NULL, expires_at TEXT NOT NULL, "
        "status TEXT NOT NULL, payload TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS oi_baselines ("
        "session_date TEXT NOT NULL, token TEXT NOT NULL, symbol TEXT NOT NULL, "
        "baseline_oi REAL NOT NULL, captured_at TEXT NOT NULL, "
        "PRIMARY KEY (session_date, token))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS app_settings ("
        "key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    db.commit()
    return db


def record_event(payload: dict):
    with connect() as db:
        db.execute(
            "INSERT INTO signal_events(created_at,underlying,status,payload) VALUES(?,?,?,?)",
            (
                datetime.now(timezone.utc).isoformat(),
                payload.get("underlying", ""),
                payload.get("status", ""),
                json.dumps(payload, default=str),
            ),
        )


def recent_events(limit: int = 100):
    with connect() as db:
        rows = db.execute(
            "SELECT created_at,underlying,status,payload FROM signal_events ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [
        {"created_at": r[0], "underlying": r[1], "status": r[2], "payload": json.loads(r[3])}
        for r in rows
    ]


def events_for_day(session: date, status: str | None = None, limit: int = 500):
    """Return events whose payload.session_date or created_at date matches session."""
    day = session.isoformat()
    items = recent_events(limit=max(limit, 500))
    out = []
    for item in items:
        payload = item.get("payload") or {}
        session_date = str(payload.get("session_date") or "")[:10]
        created = str(item.get("created_at") or "")[:10]
        if session_date != day and created != day:
            sig_ts = str(payload.get("signal_timestamp") or "")[:10]
            if sig_ts != day:
                continue
        if status and item.get("status") != status:
            continue
        out.append(item)
    return out[:limit]


def has_final_alert(underlying: str, signal_timestamp: str, option_token: str) -> bool:
    key_u = underlying.upper()
    for item in recent_events(limit=500):
        if item.get("status") != "FINAL_ALERT":
            continue
        payload = item.get("payload") or {}
        if str(payload.get("underlying", "")).upper() != key_u:
            continue
        if str(payload.get("signal_timestamp") or "") != str(signal_timestamp):
            continue
        selected = payload.get("selected_option") or {}
        if str(selected.get("token") or "") == str(option_token):
            return True
    return False


# ---- Armed setups (60-minute watch window) ----

def upsert_setup(setup: dict) -> dict:
    with connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO active_setups("
            "underlying, session_date, side, option_type, option_symbol, option_token, "
            "strike, expiry, lot_size, spot_signal_ts, spot_signal_high, spot_signal_low, "
            "spot_signal_close, spot_stop_price, armed_at, expires_at, status, payload"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                str(setup["underlying"]).upper(),
                str(setup["session_date"]),
                str(setup["side"]).upper(),
                str(setup["option_type"]).upper(),
                str(setup["option_symbol"]),
                str(setup["option_token"]),
                float(setup["strike"]),
                str(setup["expiry"]),
                int(setup["lot_size"]),
                str(setup["spot_signal_ts"]),
                float(setup["spot_signal_high"]),
                float(setup["spot_signal_low"]),
                float(setup["spot_signal_close"]),
                float(setup["spot_stop_price"]),
                str(setup["armed_at"]),
                str(setup["expires_at"]),
                str(setup.get("status", "ARMED")),
                json.dumps(setup, default=str),
            ),
        )
    return setup


def list_setups(session: date, status: str | None = "ARMED") -> list[dict]:
    day = session.isoformat()
    with connect() as db:
        if status:
            rows = db.execute(
                "SELECT payload FROM active_setups WHERE session_date = ? AND status = ? ORDER BY armed_at DESC",
                (day, status),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT payload FROM active_setups WHERE session_date = ? ORDER BY armed_at DESC",
                (day,),
            ).fetchall()
    return [json.loads(r[0]) for r in rows]


def get_setup(underlying: str, session: date) -> dict | None:
    day = session.isoformat()
    with connect() as db:
        row = db.execute(
            "SELECT payload FROM active_setups WHERE underlying = ? AND session_date = ?",
            (underlying.upper(), day),
        ).fetchone()
    return json.loads(row[0]) if row else None


def update_setup_status(underlying: str, session: date, status: str, extra: dict | None = None) -> dict | None:
    setup = get_setup(underlying, session)
    if not setup:
        return None
    setup["status"] = status
    if extra:
        setup.update(extra)
    return upsert_setup(setup)


# ---- OI Baselines (Angel One fallback) ----

def record_oi_baselines(session: date, quotes_by_token: dict[str, dict]) -> int:
    """Persist first-seen OI per token for the session (INSERT OR IGNORE keeps 09:15 baseline)."""
    day = session.isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()
    inserted = 0
    with connect() as db:
        for token, q in (quotes_by_token or {}).items():
            oi = q.get("opnInterest")
            if oi is None:
                continue
            cur = db.execute(
                "INSERT OR IGNORE INTO oi_baselines(session_date, token, symbol, baseline_oi, captured_at) "
                "VALUES (?,?,?,?,?)",
                (day, str(token), str(q.get("trading_symbol") or ""), float(oi), now_iso),
            )
            inserted += cur.rowcount or 0
    return inserted


def get_oi_baselines(session: date, tokens: list[str] | None = None) -> dict[str, float]:
    day = session.isoformat()
    with connect() as db:
        if tokens:
            placeholders = ",".join("?" for _ in tokens)
            rows = db.execute(
                f"SELECT token, baseline_oi FROM oi_baselines WHERE session_date = ? AND token IN ({placeholders})",
                [day, *[str(t) for t in tokens]],
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT token, baseline_oi FROM oi_baselines WHERE session_date = ?",
                (day,),
            ).fetchall()
    return {str(r[0]): float(r[1]) for r in rows}


# ---- Runtime Settings (e.g., live breadth gate toggle) ----

def get_setting(key: str, default: str | None = None) -> str | None:
    with connect() as db:
        row = db.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(key: str, value: str) -> str:
    with connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO app_settings(key, value, updated_at) VALUES (?,?,?)",
            (key, str(value), datetime.now(timezone.utc).isoformat()),
        )
    return str(value)


def get_breadth_gate_enabled() -> bool:
    raw = get_setting("breadth_gate_enabled")
    if raw is None:
        return settings.breadth_gate_default
    return raw.lower() == "true"


def set_breadth_gate_enabled(enabled: bool) -> bool:
    set_setting("breadth_gate_enabled", "true" if enabled else "false")
    return bool(enabled)
