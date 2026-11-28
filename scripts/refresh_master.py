import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import settings
from app.angel_client import download_master

if __name__ == "__main__":
    count = download_master(settings.master_path)
    print(f"Downloaded {count:,} Angel One instruments to {settings.master_path}")
