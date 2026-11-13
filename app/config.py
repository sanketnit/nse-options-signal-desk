import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

class Settings:
    api_key = os.getenv("ANGEL_API_KEY", "").strip()
    client_code = os.getenv("ANGEL_CLIENT_CODE", "").strip()
    pin = os.getenv("ANGEL_PIN", "").strip()
    totp_secret = os.getenv("ANGEL_TOTP_SECRET", "").strip()
    demo_mode = os.getenv("DEMO_MODE", "true").lower() == "true"
    timezone = os.getenv("TIMEZONE", "Asia/Kolkata")
    scan_interval_minutes = int(os.getenv("SCAN_INTERVAL_MINUTES", "5"))
    top_sectors = int(os.getenv("TOP_SECTORS", "4"))
    top_stocks_per_sector = int(os.getenv("TOP_STOCKS_PER_SECTOR", "3"))
    max_option_spread_pct = float(os.getenv("MAX_OPTION_SPREAD_PCT", "2.0"))
    expiry_roll_sessions = int(os.getenv("EXPIRY_ROLL_SESSIONS", "3"))
    min_option_oi = int(os.getenv("MIN_OPTION_OI", "1"))
    host = os.getenv("APP_HOST", "127.0.0.1")
    port = int(os.getenv("APP_PORT", "8000"))
    master_path = ROOT / "data" / "OpenAPIScripMaster.json"
    sector_map_path = ROOT / "data" / "sector_map.csv"
    latest_scan_path = ROOT / "data" / "latest_scan.json"

settings = Settings()
