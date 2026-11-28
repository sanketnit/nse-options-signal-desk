from app.quotes import normalize_full_quote, quotes_by_token


def test_normalize_full_quote_maps_depth_and_oi():
    raw = {
        "symbolToken": "999",
        "ltp": 12.5,
        "opnInterest": 1500,
        "depth": {
            "buy": [{"price": 12.4, "quantity": 40}],
            "sell": [{"price": 12.6, "quantity": 55}],
        },
    }
    q = normalize_full_quote(raw)
    assert q["symbol_token"] == "999"
    assert q["best_bid_price"] == 12.4
    assert q["best_ask_price"] == 12.6
    assert q["best_bid_qty"] == 40
    assert q["best_ask_qty"] == 55
    assert q["opnInterest"] == 1500


def test_quotes_by_token():
    out = quotes_by_token([{"symbolToken": "1", "ltp": 10, "bidPrice": 9.9, "askPrice": 10.1, "bidQty": 1, "askQty": 2, "opnInterest": 3}])
    assert "1" in out
    assert out["1"]["best_bid_price"] == 9.9
