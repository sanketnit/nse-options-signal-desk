"""Small SQLite event store for signal audit history."""
import json, sqlite3
from pathlib import Path
from datetime import datetime, timezone
from app.config import ROOT
DB_PATH = ROOT / "data" / "signals.sqlite3"

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.execute("CREATE TABLE IF NOT EXISTS signal_events (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, underlying TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL)")
    db.commit()
    return db

def record_event(payload: dict):
    with connect() as db:
        db.execute("INSERT INTO signal_events(created_at,underlying,status,payload) VALUES(?,?,?,?)",
                   (datetime.now(timezone.utc).isoformat(), payload.get("underlying", ""), payload.get("status", ""), json.dumps(payload, default=str)))

def recent_events(limit: int = 100):
    with connect() as db:
        rows = db.execute("SELECT created_at,underlying,status,payload FROM signal_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"created_at": r[0], "underlying": r[1], "status": r[2], "payload": json.loads(r[3])} for r in rows]
