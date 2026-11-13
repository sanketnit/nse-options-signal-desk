import pandas as pd
from app.scanner import _build_result

def test_breadth_and_sector_ranking():
    df = pd.DataFrame([
        {"symbol":"A","sector":"IT","change_pct":2.0,"last_price":102.0,"previous_close":100.0},
        {"symbol":"B","sector":"IT","change_pct":1.0,"last_price":101.0,"previous_close":100.0},
        {"symbol":"C","sector":"BANK","change_pct":-2.0,"last_price":98.0,"previous_close":100.0},
        {"symbol":"D","sector":"BANK","change_pct":-1.0,"last_price":99.0,"previous_close":100.0},
    ])
    result = _build_result(df, "TEST")
    assert result["breadth"]["advancers"] == 2
    assert result["breadth"]["decliners"] == 2
    assert result["top_gaining_sectors"][0]["sector"] == "IT"
    assert result["top_losing_sectors"][0]["sector"] == "BANK"
