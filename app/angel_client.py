import json
import time
import requests
from app.config import settings

MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"

class AngelAPIError(RuntimeError):
    pass

class AngelClient:
    def __init__(self):
        missing = [k for k, v in {
            "ANGEL_API_KEY": settings.api_key,
            "ANGEL_CLIENT_CODE": settings.client_code,
            "ANGEL_PIN": settings.pin,
            "ANGEL_TOTP_SECRET": settings.totp_secret,
        }.items() if not v]
        if missing:
            raise AngelAPIError("Missing credentials in .env: " + ", ".join(missing))
        try:
            import pyotp
            from SmartApi import SmartConnect
        except ImportError as exc:
            raise AngelAPIError("Install requirements.txt to use live Angel One data.") from exc
        self.api = SmartConnect(api_key=settings.api_key)
        otp = pyotp.TOTP(settings.totp_secret).now()
        login = self.api.generateSession(settings.client_code, settings.pin, otp)
        if not login or not login.get("status"):
            raise AngelAPIError(f"Angel One login failed: {login}")
        self.auth = login.get("data", {})
        if not self.auth.get("jwtToken"):
            raise AngelAPIError("Login succeeded but jwtToken missing in response.")

    def get_full_quotes(self, tokens, exchange="NSE"):
        # SmartAPI market-data FULL mode. Split batches conservatively.
        out = []
        for i in range(0, len(tokens), 50):
            batch = tokens[i:i + 50]
            response = self.api.getMarketData("FULL", {exchange: batch})
            if not response or response.get("status") is not True:
                raise AngelAPIError(f"SmartAPI market-data request failed: {response}")
            data = response.get("data") or {}
            fetched = data.get("fetched") or []
            out.extend(fetched)
            unfetched = data.get("unfetched") or []
            if unfetched:
                print(f"[WARN] Angel One unfetched tokens: {unfetched[:10]}")
            if i + 50 < len(tokens):
                time.sleep(0.35)
        return out

    def get_candle_data(self, exchange, token, fromdate, todate, interval="FIVE_MINUTE"):
        """Fetch historical candles. Call only for completed candle windows."""
        params = {"exchange": exchange, "symboltoken": str(token), "interval": interval,
                  "fromdate": fromdate, "todate": todate}
        response = self.api.getCandleData(params)
        if not response or response.get("status") is not True:
            raise AngelAPIError(f"SmartAPI candle request failed: {response}")
        rows = (response.get("data") or [])
        import pandas as pd
        frame = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
        if not frame.empty:
            frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
            for col in ["open", "high", "low", "close", "volume"]:
                frame[col] = pd.to_numeric(frame[col], errors="coerce")
            frame = frame.dropna(subset=["timestamp", "open", "high", "low", "close", "volume"]).set_index("timestamp").sort_index()
        return frame

    def get_quotes_by_tokens(self, tokens, exchange="NSE"):
        """FULL quotes keyed by token string (normalized via app.quotes)."""
        from app.quotes import quotes_by_token
        return quotes_by_token(self.get_full_quotes(list(tokens), exchange=exchange))

    def get_candles_for_symbols(self, rows, fromdate, todate, interval="FIVE_MINUTE", exchange="NSE"):
        """Fetch 5m candles for a list of {symbol, token} rows. Returns {symbol: DataFrame}."""
        import time
        out = {}
        for i, row in enumerate(rows):
            symbol = str(row.get("symbol") if isinstance(row, dict) else row.symbol).upper()
            token = str(row.get("token") if isinstance(row, dict) else row.token)
            try:
                out[symbol] = self.get_candle_data(exchange, token, fromdate, todate, interval=interval)
            except AngelAPIError as exc:
                print(f"[WARN] candles failed for {symbol}: {exc}")
                out[symbol] = __import__("pandas").DataFrame(
                    columns=["open", "high", "low", "close", "volume"]
                )
            if i + 1 < len(rows):
                time.sleep(0.35)
        return out


def download_master(path):
    response = requests.get(MASTER_URL, timeout=60)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list) or len(payload) < 1000:
        raise AngelAPIError("Angel One instrument master response looks invalid.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return len(payload)

def load_master(path):
    if not path.exists():
        raise AngelAPIError(f"Instrument master not found: {path}. Run scripts/refresh_master.py")
    import pandas as pd
    return pd.read_json(path)

def build_fno_equity_universe(master, sector_map_path):
    import pandas as pd
    required = {"exch_seg", "symbol", "token", "name", "instrumenttype"}
    missing = required - set(master.columns)
    if missing:
        raise AngelAPIError(f"Instrument master missing columns {sorted(missing)}; columns found: {list(master.columns)}")

    nfo = master[master["exch_seg"].astype(str).str.upper().eq("NFO")].copy()
    stock_derivs = nfo[nfo["instrumenttype"].astype(str).str.upper().isin(["OPTSTK", "FUTSTK"])]
    fno_underlyings = set(stock_derivs["name"].dropna().astype(str).str.strip().str.upper())

    nse = master[master["exch_seg"].astype(str).str.upper().eq("NSE")].copy()
    eq = nse[nse["symbol"].astype(str).str.upper().str.endswith("-EQ")].copy()
    eq["symbol_clean"] = eq["name"].astype(str).str.strip().str.upper()
    eq["token"] = eq["token"].astype(str)
    eq = eq[eq["symbol_clean"].isin(fno_underlyings)].drop_duplicates("symbol_clean")

    sectors = pd.read_csv(sector_map_path)
    sectors.columns = [str(c).strip().lower() for c in sectors.columns]
    if not {"symbol", "sector"}.issubset(sectors.columns):
        raise AngelAPIError("sector_map.csv must contain symbol,sector")
    sectors["symbol"] = sectors["symbol"].astype(str).str.strip().str.upper()
    sectors["sector"] = sectors["sector"].astype(str).str.strip()
    sectors = sectors[sectors["symbol"].isin(fno_underlyings)]

    universe = sectors.merge(eq[["symbol_clean", "token"]], left_on="symbol", right_on="symbol_clean", how="inner")
    if universe.empty:
        raise AngelAPIError("No mapped NSE F&O stocks matched the Angel One master. Check master schema and sector_map.csv.")
    return universe[["symbol", "sector", "token"]].drop_duplicates("symbol").reset_index(drop=True)
