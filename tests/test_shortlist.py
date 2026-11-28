from datetime import date
import pandas as pd
from app.shortlist import build_shortlist_from_scan
from app.scanner import _build_result


def _scan_with_4x3_sectors():
    return {
        "source": "test_hybrid",
        "universe_count": 218,
        "breadth": {"advancers": 140, "decliners": 70, "unchanged": 8, "market_bias": "BULLISH"},
        "top_gaining_sectors": [
            {
                "sector": f"GAIN_SEC_{i}",
                "change_pct": 2.5 - i * 0.3,
                "stocks": [
                    {"symbol": f"G{i}A", "change_pct": 3.0, "last_price": 1000, "previous_close": 970},
                    {"symbol": f"G{i}B", "change_pct": 2.2, "last_price": 500, "previous_close": 489},
                    {"symbol": f"G{i}C", "change_pct": 1.5, "last_price": 250, "previous_close": 246},
                    {"symbol": f"G{i}EXTRA", "change_pct": 1.0, "last_price": 200, "previous_close": 198},
                ],
            }
            for i in range(1, 6)  # 5 sectors supplied, only top 4 should be taken
        ],
        "top_losing_sectors": [
            {
                "sector": f"LOSE_SEC_{i}",
                "change_pct": -2.5 + i * 0.3,
                "stocks": [
                    {"symbol": f"L{i}A", "change_pct": -3.0, "last_price": 1000, "previous_close": 1030},
                    {"symbol": f"L{i}B", "change_pct": -2.2, "last_price": 500, "previous_close": 511},
                    {"symbol": f"L{i}C", "change_pct": -1.5, "last_price": 250, "previous_close": 254},
                ],
            }
            for i in range(1, 6)
        ],
    }


def test_shortlist_builds_4x3_side_aligned_stocks(monkeypatch):
    monkeypatch.setenv("TOP_SECTORS", "4")
    monkeypatch.setenv("TOP_STOCKS_PER_SECTOR", "3")
    out = build_shortlist_from_scan(_scan_with_4x3_sectors(), session=date(2026, 11, 28))
    assert out["count"] == 24
    gainers = [s for s in out["stocks"] if s["side"] == "gainer"]
    losers = [s for s in out["stocks"] if s["side"] == "loser"]
    assert len(gainers) == 12
    assert len(losers) == 12
    assert all(s["allowed_signal"] == "BUY" and s["option_type"] == "CE" for s in gainers)
    assert all(s["allowed_signal"] == "SELL" and s["option_type"] == "PE" for s in losers)
    assert all("EXTRA" not in s["symbol"] for s in out["stocks"])


def test_build_result_exposes_4x3_sectors_and_top_lists():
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
    assert result["top_gaining_sectors"][0]["sector"] == "IT"
    assert result["top_losing_sectors"][0]["sector"] == "Auto"
