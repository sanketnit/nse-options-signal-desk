"""Small SQLite event store for signal audit history."""
import json, sqlite3
from datetime import datetime, timezone, date
from app.config import ROOT

DB_PATH = ROOT / "data" / "signals.sqlite3"


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.execute(
        "CREATE TABLE IF NOT EXISTS signal_events ("
        "id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, underlying TEXT NOT NULL, "
        "status TEXT NOT NULL, payload TEXT NOT NULL)"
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
    """Return events whose payload.session_date or created_at date matches session (IST-agnostic ISO)."""
    day = session.isoformat()
    items = recent_events(limit=max(limit, 500))
    out = []
    for item in items:
        payload = item.get("payload") or {}
        session_date = str(payload.get("session_date") or "")[:10]
        created = str(item.get("created_at") or "")[:10]
        if session_date != day and created != day:
            # Also match local date embedded in signal_timestamp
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
