from datetime import date
from app.shortlist import build_shortlist_from_scan
from app.scanner import _build_result
import pandas as pd


def _scan_with_stock_lists():
    return {
        "source": "test",
        "universe_count": 8,
        "breadth": {"advancers": 5, "decliners": 3, "unchanged": 0, "market_bias": "BULLISH"},
        "top_gainers": [
            {"symbol": "INFY", "sector": "IT", "change_pct": 2.5, "last_price": 1600, "previous_close": 1560},
            {"symbol": "TCS", "sector": "IT", "change_pct": 1.9, "last_price": 3500, "previous_close": 3430},
            {"symbol": "MARUTI", "sector": "Auto", "change_pct": 1.8, "last_price": 12000, "previous_close": 11780},
            {"symbol": "RELIANCE", "sector": "Oil Gas", "change_pct": 1.5, "last_price": 1450, "previous_close": 1428},
            {"symbol": "HDFCBANK", "sector": "Banking", "change_pct": 1.1, "last_price": 1700, "previous_close": 1680},
            {"symbol": "EXTRA", "sector": "IT", "change_pct": 1.0, "last_price": 100, "previous_close": 99},
        ],
        "top_losers": [
            {"symbol": "TATASTEEL", "sector": "Metals", "change_pct": -2.2, "last_price": 150, "previous_close": 153},
            {"symbol": "DIVISLAB", "sector": "Pharma", "change_pct": -1.85, "last_price": 5000, "previous_close": 5090},
            {"symbol": "WIPRO", "sector": "IT", "change_pct": -1.4, "last_price": 250, "previous_close": 253},
            {"symbol": "BAJAJ-AUTO", "sector": "Auto", "change_pct": -1.3, "last_price": 9000, "previous_close": 9120},
            {"symbol": "BPCL", "sector": "Oil Gas", "change_pct": -1.2, "last_price": 290, "previous_close": 293},
            {"symbol": "NESTLEIND", "sector": "FMCG", "change_pct": -1.1, "last_price": 2300, "previous_close": 2325},
        ],
    }


def test_shortlist_takes_top_five_each_side_only(monkeypatch):
    monkeypatch.setenv("TOP_GAINERS_LOSERS", "5")
    out = build_shortlist_from_scan(_scan_with_stock_lists(), session=date(2026, 11, 12))
    symbols = [s["symbol"] for s in out["stocks"]]
    assert "EXTRA" not in symbols
    assert "NESTLEIND" not in symbols
    assert out["count"] == 10
    assert symbols[:5] == ["INFY", "TCS", "MARUTI", "RELIANCE", "HDFCBANK"]
    assert [s["side"] for s in out["stocks"] if s["side"] == "gainer"] == ["gainer"] * 5
    assert [s["side"] for s in out["stocks"] if s["side"] == "loser"] == ["loser"] * 5


def test_build_result_exposes_top_gainers_losers():
    df = pd.DataFrame([
        ("A", "IT", 5.0, 100.0, 95.0),
        ("B", "IT", 4.0, 100.0, 96.0),
        ("C", "IT", 3.0, 100.0, 97.0),
        ("D", "Bank", 2.0, 100.0, 98.0),
        ("E", "Bank", 1.0, 100.0, 99.0),
        ("F", "Bank", 0.0, 100.0, 100.0),
        ("G", "Metals", -1.0, 99.0, 100.0),
        ("H", "Metals", -2.0, 98.0, 100.0),
        ("I", "Metals", -3.0, 97.0, 100.0),
        ("J", "Auto", -4.0, 96.0, 100.0),
        ("K", "Auto", -5.0, 95.0, 100.0),
    ], columns=["symbol", "sector", "change_pct", "last_price", "previous_close"])
    result = _build_result(df, "test")
    assert [s["symbol"] for s in result["top_gainers"]] == ["A", "B", "C", "D", "E"]
    assert [s["symbol"] for s in result["top_losers"]] == ["K", "J", "I", "H", "G"]
