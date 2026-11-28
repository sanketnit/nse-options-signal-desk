import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def _reload_env():
    load_dotenv(ROOT / ".env", override=True)


_reload_env()


class Settings:
    master_path = ROOT / "data" / "OpenAPIScripMaster.json"
    sector_map_path = ROOT / "data" / "sector_map.csv"
    latest_scan_path = ROOT / "data" / "latest_scan.json"
    shortlist_dir = ROOT / "data" / "shortlists"
    backtest_dir = ROOT / "data" / "backtests"

    def refresh(self):
        _reload_env()

    @property
    def api_key(self):
        return os.getenv("ANGEL_API_KEY", "").strip()

    @property
    def client_code(self):
        return os.getenv("ANGEL_CLIENT_CODE", "").strip()

    @property
    def pin(self):
        return os.getenv("ANGEL_PIN", "").strip()

    @property
    def totp_secret(self):
        return os.getenv("ANGEL_TOTP_SECRET", "").strip()

    @property
    def demo_mode(self):
        return os.getenv("DEMO_MODE", "true").lower() == "true"

    @property
    def strategy_enabled(self):
        return os.getenv("STRATEGY_ENABLED", "true").lower() == "true"

    @property
    def timezone(self):
        return os.getenv("TIMEZONE", "Asia/Kolkata")

    @property
    def opening_scan_time(self):
        return os.getenv("OPENING_SCAN_TIME", "09:15").strip()

    @property
    def entry_cutoff_time(self):
        return os.getenv("ENTRY_CUTOFF_TIME", "15:00").strip()

    @property
    def bar_close_delay_seconds(self):
        return int(os.getenv("BAR_CLOSE_DELAY_SECONDS", "15"))

    @property
    def scan_interval_minutes(self):
        return int(os.getenv("SCAN_INTERVAL_MINUTES", "5"))

    @property
    def candle_warmup_days(self):
        return int(os.getenv("CANDLE_WARMUP_DAYS", "45"))

    @property
    def top_sectors(self):
        return int(os.getenv("TOP_SECTORS", "4"))

    @property
    def top_stocks_per_sector(self):
        return int(os.getenv("TOP_STOCKS_PER_SECTOR", "3"))

    @property
    def top_gainers_losers(self):
        return int(os.getenv("TOP_GAINERS_LOSERS", "5"))

    @property
    def min_turnover_cr(self):
        return float(os.getenv("MIN_TURNOVER_CR", "25.0"))

    @property
    def setup_watch_minutes(self):
        return int(os.getenv("SETUP_WATCH_MINUTES", "60"))

    @property
    def breadth_gate_default(self):
        return os.getenv("BREADTH_GATE_DEFAULT", "true").lower() == "true"

    @property
    def oi_near_atm_strikes(self):
        return int(os.getenv("OI_NEAR_ATM_STRIKES", "3"))

    @property
    def max_option_spread_pct(self):
        return float(os.getenv("MAX_OPTION_SPREAD_PCT", "2.0"))

    @property
    def expiry_roll_sessions(self):
        return int(os.getenv("EXPIRY_ROLL_SESSIONS", "3"))

    @property
    def min_option_oi(self):
        return int(os.getenv("MIN_OPTION_OI", "1"))

    @property
    def nse_scrape_enabled(self):
        return os.getenv("NSE_SCRAPE_ENABLED", "true").lower() == "true"

    @property
    def host(self):
        return os.getenv("APP_HOST", "127.0.0.1")

    @property
    def port(self):
        return int(os.getenv("APP_PORT", "8000"))


settings = Settings()
