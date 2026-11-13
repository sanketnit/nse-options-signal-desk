from app.config import settings
from app.angel_client import download_master

if __name__ == "__main__":
    count = download_master(settings.master_path)
    print(f"Downloaded {count:,} Angel One instruments to {settings.master_path}")
