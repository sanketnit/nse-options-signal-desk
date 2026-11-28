from datetime import date, timedelta
import pandas as pd
from app.session_backtest import simulate_opening_shortlist, replay_spot_bars, synthetic_quote_from_candle


def _spot_for(symbol_days_back=3, session=date(2026, 11, 12)):
    frames = []
    days = [session - timedelta(days=i) for i in range(symbol_days_back, 0, -1)] + [session]
    px = 100.0
    for day in days:
        if day.weekday() >= 5:
            continue
        idx = pd.date_range(f"{day.isoformat()} 09:15", periods=10, freq="5min")
        rows = []
        for _ in idx:
            o = px
            c = px + 0.3
            rows.append({"open": o, "high": c + 0.2, "low": o - 0.2, "close": c, "volume": 1000})
            px = c
        frames.append(pd.DataFrame(rows, index=idx))
    return pd.concat(frames)


def test_synthetic_quote():
    q = synthetic_quote_from_candle(pd.Series({"close": 12.5, "volume": 100}))
    assert q["best_bid_price"] == 12.5
    assert q["opnInterest"] >= 1


def test_simulate_opening_shortlist():
    session = date(2026, 11, 12)
    universe = pd.DataFrame([
        {"symbol": "AAA", "sector": "IT", "token": "1"},
        {"symbol": "BBB", "sector": "IT", "token": "2"},
        {"symbol": "CCC", "sector": "Banking", "token": "3"},
        {"symbol": "DDD", "sector": "Banking", "token": "4"},
        {"symbol": "EEE", "sector": "Metals", "token": "5"},
        {"symbol": "FFF", "sector": "Metals", "token": "6"},
    ])
    spots = {s: _spot_for(session=session) for s in universe.symbol}
    # Make EEE/FFF weaker on open
    for weak in ("EEE", "FFF"):
        s = spots[weak].copy()
        mask = s.index.normalize() == pd.Timestamp(session)
        s.loc[mask, "close"] = s.loc[mask, "close"] * 0.95
        spots[weak] = s
    shortlist = simulate_opening_shortlist(session, universe, spots)
    assert shortlist["count"] > 0
    assert shortlist["session"] == session.isoformat()
    assert shortlist.get("breadth")


def test_replay_spot_bars_yields_session_only():
    session = date(2026, 11, 12)
    spot = _spot_for(session=session)
    events = list(replay_spot_bars(spot, session))
    assert events
    assert all(e["timestamp"].startswith(session.isoformat()) for e in events)
