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

# (min_lon, min_lat, max_lon, max_lat), EPSG:4326, bounds inclusive.
# Source: total_bounds of the inkn-q76z (CSCL centerline) snapshot 20261214T213714Z, i.e. the
# extent of official NYC street geometry. Not padded.
# A bbox cannot exclude everything outside NYC: parts of NJ (Jersey City, Newark) fall inside it.
# The audit adds a distance-to-nearest-street diagnostic for that reason.
NYC_BBOX = (-74.25495782, 40.4978862, -73.70002141, 40.91511148)

SUSPECT_DISTANCE_M = 200  # diagnostic only: valid points farther than this from any CSCL segment
AUDIT_SAMPLE_SEED = 42
AUDIT_DIAG_SAMPLE = 200_000

# Matched as whole words, uppercase. A rough proxy for road type, not a classification.
HIGHWAY_KEYWORDS = (
    "EXPRESSWAY", "EXPWY", "EXPY", "PARKWAY", "PKWY", "BRIDGE", "TUNNEL",
    "HIGHWAY", "HWY", "RAMP", "EXIT", "THRUWAY", "TURNPIKE",
)


def get_app_token() -> str | None:
    """Load .env and return SOCRATA_APP_TOKEN, or None if unset. Never log the value."""
    load_dotenv(REPO_ROOT / ".env")
    return os.environ.get("SOCRATA_APP_TOKEN")
