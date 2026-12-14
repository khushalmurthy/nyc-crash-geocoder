"""Central config: paths, dataset ids, ingest constants."""

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
REPORTS_DIR = REPO_ROOT / "reports"

SOCRATA_DOMAIN = "data.cityofnewyork.us"
CRASHES_ID = "h9gi-nx95"
CENTERLINE_ID = "inkn-q76z"

PAGE_SIZE = 50_000
MAX_RETRIES = 6
LOOKBACK_DAYS = 30
RELOAD_GUARD_FRACTION = 0.5

# TODO(Step 6): derive from the NYC borough boundary extent. Do not invent numbers.
NYC_BBOX = None


def get_app_token() -> str | None:
    """Load .env and return SOCRATA_APP_TOKEN, or None if unset. Never log the value."""
    load_dotenv(REPO_ROOT / ".env")
    return os.environ.get("SOCRATA_APP_TOKEN")
