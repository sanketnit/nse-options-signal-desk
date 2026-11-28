"""Download and cache historical 5-minute candles for offline market replay."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable
import pandas as pd
from app.config import settings
from app.angel_client import AngelClient, load_master, build_fno_equity_universe, AngelAPIError
from app.options import OptionContract, select_itm_contract
from app.pine_strategy import StrategyConfig, latest_signal

REPLAY_ROOT = settings.master_path.parent / "replay"
REQUIRED_COLUMNS = {"open", "high", "low", "close", "volume"}


def _manifest_path(session_id: str) -> Path:
    return REPLAY_ROOT / session_id / "manifest.json"


def _candle_path(session_id: str, name: str) -> Path:
    return REPLAY_ROOT / session_id / f"{name}.csv"


def session_id_for(symbol: str, session: date) -> str:
    return f"{symbol.upper()}_{session.isoformat()}"


def _serialize_frame(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    if not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(out.index, errors="coerce")
    out = out[~out.index.isna()].sort_index()
    for col in REQUIRED_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce")
    return out.dropna(subset=list(REQUIRED_COLUMNS))


def save_candles(session_id: str, name: str, frame: pd.DataFrame) -> Path:
    path = _candle_path(session_id, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    _serialize_frame(frame).to_csv(path, index_label="timestamp")
    return path


def load_candles(session_id: str, name: str) -> pd.DataFrame:
    path = _candle_path(session_id, name)
    if not path.exists():
        raise AngelAPIError(f"Cached candles not found: {path}. Run scripts/download_market_data.py first.")
    frame = pd.read_csv(path, parse_dates=["timestamp"]).set_index("timestamp").sort_index()
    return _serialize_frame(frame)


def _ist_window(start: date, end: date) -> tuple[str, str]:
    return f"{start.isoformat()} 09:15", f"{end.isoformat()} 15:30"


def _write_manifest(session_id: str, manifest: dict) -> Path:
    path = _manifest_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return path


def _read_spot_csv(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    by_lower = {str(c).lower().strip(): c for c in frame.columns}
    time_col = None
    for key in ("timestamp", "datetime", "date", "time"):
        if key in by_lower:
            time_col = by_lower[key]
            break
    if time_col is None:
        raise AngelAPIError("CSV needs a timestamp/datetime column plus open, high, low, close, volume.")
    renames = {time_col: "timestamp"}
    for key in REQUIRED_COLUMNS:
        if key in by_lower:
            renames[by_lower[key]] = key
    frame = frame.rename(columns=renames)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
    missing = REQUIRED_COLUMNS - set(frame.columns)
    if missing:
        raise AngelAPIError(f"CSV missing columns: {sorted(missing)}")
    return _serialize_frame(frame.set_index("timestamp"))


def resolve_underlying(symbol: str) -> pd.Series:
    master = load_master(settings.master_path)
    universe = build_fno_equity_universe(master, settings.sector_map_path)
    row = universe[universe["symbol"].astype(str).str.upper() == symbol.upper()]
    if row.empty:
        raise AngelAPIError(f"{symbol} not found in mapped F&O universe. Check sector_map.csv and refresh master.")
    return row.iloc[0]


def discover_option_contracts(
    spot: pd.DataFrame,
    underlying: str,
    master: pd.DataFrame,
    config: StrategyConfig | None = None,
) -> list[OptionContract]:
    cfg = config or StrategyConfig()
    seen: dict[tuple[str, str], OptionContract] = {}
    for ts in spot.index:
        hist = spot.loc[:ts]
        signal = latest_signal(hist, cfg)
        if not signal or hist.index[-1] != ts:
            continue
        ref_price = float(hist.loc[ts, "high"]) if signal["signal"] == "BUY" else float(hist.loc[ts, "low"])
        try:
            contract = select_itm_contract(master, underlying, ref_price, signal["signal"], as_of=ts.date())
        except LookupError:
            continue
        seen[(contract.token, contract.symbol)] = contract
    return list(seen.values())


def download_session(
    symbol: str,
    session: date,
    *,
    warmup_days: int = 45,
    with_options: bool = True,
    client: AngelClient | None = None,
) -> dict:
    """Pull Angel SmartAPI 5m data through the given session close and cache under data/replay/."""
    if warmup_days < 0:
        raise ValueError("warmup_days must be >= 0")
    start = session - timedelta(days=warmup_days)
    session_id = session_id_for(symbol, session)
    row = resolve_underlying(symbol)
    token = str(row.token)
    own_client = client is None
    client = client or AngelClient()
    from_s, to_s = _ist_window(start, session)
    spot = client.get_candle_data("NSE", token, from_s, to_s, interval="FIVE_MINUTE")
    if spot.empty:
        raise AngelAPIError(f"No spot candles returned for {symbol} ({from_s} → {to_s}).")
    save_candles(session_id, "spot", spot)

    master = load_master(settings.master_path)
    option_manifest: list[dict] = []
    if with_options:
        contracts = discover_option_contracts(spot, symbol, master)
        for contract in contracts:
            opt = client.get_candle_data(
                contract.exchange,
                contract.token,
                from_s,
                to_s,
                interval="FIVE_MINUTE",
            )
            if opt.empty:
                continue
            safe_name = f"opt_{contract.token}"
            save_candles(session_id, safe_name, opt)
            option_manifest.append({**contract.as_dict(), "cache_name": safe_name})

    manifest = {
        "symbol": symbol.upper(),
        "underlying_token": token,
        "session": session.isoformat(),
        "warmup_from": start.isoformat(),
        "downloaded_at": datetime.now().astimezone().isoformat(),
        "interval": "FIVE_MINUTE",
        "spot_cache": "spot",
        "spot_bars": int(len(spot)),
        "options": option_manifest,
        "source": "Angel One SmartAPI",
    }
    _write_manifest(session_id, manifest)
    if own_client:
        del client
    return manifest


def import_session_csv(
    symbol: str,
    session: date,
    spot_csv: Path,
    *,
    warmup_days: int = 10,
) -> dict:
    """Cache candles exported elsewhere (TradingView, broker CSV, etc.)."""
    spot = _read_spot_csv(spot_csv)
    if spot.empty:
        raise AngelAPIError(f"No rows in {spot_csv}")
    session_id = session_id_for(symbol, session)
    save_candles(session_id, "spot", spot)
    start = session - timedelta(days=warmup_days)
    manifest = {
        "symbol": symbol.upper(),
        "session": session.isoformat(),
        "warmup_from": start.isoformat(),
        "downloaded_at": datetime.now().astimezone().isoformat(),
        "interval": "5m",
        "spot_cache": "spot",
        "spot_bars": int(len(spot)),
        "options": [],
        "source": f"CSV import: {spot_csv.name}",
        "notes": ["Spot-only unless you add option CSVs and edit manifest.json manually."],
    }
    _write_manifest(session_id, manifest)
    return manifest


def load_manifest(session_id: str) -> dict:
    path = _manifest_path(session_id)
    if not path.exists():
        raise AngelAPIError(f"No replay manifest for {session_id}. Download it first.")
    return json.loads(path.read_text(encoding="utf-8"))


def load_option_caches(session_id: str) -> dict[str, pd.DataFrame]:
    manifest = load_manifest(session_id)
    out: dict[str, pd.DataFrame] = {}
    for item in manifest.get("options", []):
        out[str(item["token"])] = load_candles(session_id, item["cache_name"])
    return out


def list_sessions(symbol: str | None = None) -> list[str]:
    if not REPLAY_ROOT.exists():
        return []
    sessions = sorted(
        p.name for p in REPLAY_ROOT.iterdir() if p.is_dir() and (p / "manifest.json").exists()
    )
    if symbol:
        prefix = f"{symbol.upper()}_"
        sessions = [s for s in sessions if s.startswith(prefix)]
    return sessions


def session_dates(symbol: str) -> Iterable[date]:
    for sid in list_sessions(symbol):
        _, raw = sid.split("_", 1)
        yield date.fromisoformat(raw)
