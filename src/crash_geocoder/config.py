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
LION_ID = "2v4z-66xt"  # file/blob dataset (nyclion.zip), not SODA-queryable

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


# ---------------------------------------------------------------- phase 2: geocoding baseline
INTERIM_DIR = DATA_DIR / "interim"
SPLITS_DIR = DATA_DIR / "splits"

# Crash `borough` label -> CSCL `boroughcode`. Confirmed from data on 2026-12-14: for 20,000
# sampled valid 2025 crashes, the nearest CSCL segment had this code for >= 99.4% of each label.
BOROUGH_CODES = {
    "MANHATTAN": "1",
    "BRONX": "2",
    "BROOKLYN": "3",
    "QUEENS": "4",
    "STATEN ISLAND": "5",
}

# Candidate generation. Initial values; tune on dev/era_dev only, never on test/era_test.
CANDIDATE_K = 5          # top-k official names kept per raw string
MIN_SCORE = 85.0         # rapidfuzz score (0-100) a candidate needs to be accepted
TIE_BAND = 3.0           # also accept candidates within this many points of the best score
SCORE_FLOOR = 60.0       # scores below this are dropped; far below MIN_SCORE so a rejected
                         # string still reports how close its best candidate was. Not tuned.

# Resolution. Initial values; tune on dev/era_dev only.
NODE_SNAP_FT = 1.0       # segment endpoints closer than this share a node (EPSG:2263 feet)
CLUSTER_M = 150.0        # single-linkage radius for grouping candidate intersection points.
# Tuned on dev + era_dev, borough hidden (2026-12-14): 60/100/150/200 m gave dev resolved
# 96.37/97.76/98.07/98.20%, within 200 m of resolved 99.96/99.96/99.95/99.95%. 150 m keeps
# precision flat; gains beyond it are small. multi_location gaps: median 228 m.
NEAR_MISS_M = 30.0       # closest approach accepted as a low-confidence intersection

# Add LION (2v4z-66xt) primary and alternate names to the candidate vocabulary, attached to the
# CSCL segments they join to by physicalid. False = CSCL names only.
USE_LION_NAMES = True

# CSCL names that label a kind of segment rather than a street. All occur in all 5 boroughs
# (probe of inkn-q76z snapshot 20261214T214635Z). Excluded from the candidate vocabulary.
GENERIC_NAMES = (
    "ALLEY", "BIKE PATH", "CONNECTOR", "DRIVEWAY", "PEDESTRIAN AND BIKE PATH LINK",
    "PEDESTRIAN OPAS", "PEDESTRIAN PATH", "UNNAMED ST",
)

# Evaluation splits over rows with valid coordinates (see splits.py). Fixed: phase 3 reuses them.
TEST_YEAR = 2026         # most recent year (partial)
DEV_YEAR = 2025
ERA_YEARS = (2012, 2016)  # inclusive; the period most invalid rows come from
SPLIT_BUCKETS = 100       # bucket = int(md5(collision_id)[:8], 16) % SPLIT_BUCKETS
ERA_TEST_BUCKETS = (0, 1)
ERA_DEV_BUCKETS = (2, 3)
HELD_OUT_SPLITS = ("test", "era_test", "dev", "era_dev")  # phase 3 must never train on these
TEST_SPLITS = ("test", "era_test")  # evaluated once, after thresholds are frozen
TUNING_SPLITS = ("dev", "era_dev")
ALIAS_SNAP_M = 40.0      # evaluator: CSCL segments within this many metres of the truth give the true names
ALIAS_SIM_MAX = 60.0     # evaluator: raw street with best similarity (0-100) below this to all true names = missing alias
LION_GATE_PCT = 1.0      # evaluator: pull LION if missing-alias rows exceed this % of dev rows


def get_app_token() -> str | None:
    """Load .env and return SOCRATA_APP_TOKEN, or None if unset. Never log the value."""
    load_dotenv(REPO_ROOT / ".env")
    return os.environ.get("SOCRATA_APP_TOKEN")


# ---------------------------------------------------------------- phase 3 diagnosis (step 1)
DIAGNOSE_SAMPLE_SEED = 20261215   # fixed seed for the categorized sample
DIAGNOSE_SAMPLE_N = 100           # rows sampled per failure group
DIAGNOSE_APPROACH_BUCKETS_M = (30, 100, 300, 1000)   # no_intersection closest approach (m), then >1 km
DIAGNOSE_GAP_SHORT_M = 300        # multi_location: nearest-cluster gap below this = close pair
DIAGNOSE_GAP_LONG_M = 1000        # ... above this = same name in several places
DIAGNOSE_MIDPOINT_MAX_M = 400     # what-if: 2 clusters within this gap could share a midpoint
DIAGNOSE_DIR = INTERIM_DIR / "phase3" / "diagnosis"


# ---------------------------------------------------------------- phase 3 stress test (step 2, evaluator)
STRESS_SEED = 20261216            # seeds every corruption stream and the hand-label sample
STRESS_DROP_POINTS = 2.0          # decision rule: placement must drop by more than this (points)
STRESS_HEADROOM_POINTS = 1.0      # decision rule: oracle headroom must be at least this (points)


# ---------------------------------------------------------------- phase 3 impact analysis (step 3, evaluator)
IMPACT_SNAP_M = 30.0              # a point within this many metres of an intersection node is keyed to it
TOP_N = 25                        # size of the "most dangerous locations" list
IMPACT_WINDOWS = ((None, None), (2012, 2016))   # (first year, last year); None = all years
IMPACT_DIR = INTERIM_DIR / "phase3" / "impact"
