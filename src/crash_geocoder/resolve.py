"""Resolve on-street + cross-street pairs to intersection points.

Interface contract (shared by street-normalizer and evaluator; change only with both):

    geocode(rows, fuzzy=True) -> (result, clusters)

`rows` holds only INPUT_COLUMNS. Coordinate columns are rejected, so the pipeline never sees
the answer. A blank borough means: search all boroughs.
"""

import pandas as pd

INPUT_COLUMNS = ("collision_id", "borough", "on_street_name", "cross_street_name")
FORBIDDEN_INPUT = ("latitude", "longitude", "location")

RESULT_COLUMNS = (
    "collision_id", "status", "reason", "method", "latitude", "longitude",
    "borough_inferred", "borough_boundary", "on_match", "cross_match", "on_score", "cross_score",
    "n_clusters",
)
CLUSTER_COLUMNS = (
    "collision_id", "cluster_id", "latitude", "longitude", "boroughcodes", "n_points", "via_names",
)

# status values. "No match" in reports = NO_MATCH_STATUSES.
STATUSES = (
    "resolved", "ambiguous", "no_candidate", "no_candidate_in_borough", "no_intersection",
    "same_street", "not_attempted",
)
NO_MATCH_STATUSES = ("no_candidate", "no_candidate_in_borough", "no_intersection")
AMBIGUOUS_REASONS = ("multi_borough", "multi_location", "multi_name")
METHODS = ("node", "crossing", "near")  # how a resolved point was found


def check_input(rows: pd.DataFrame) -> None:
    bad = [c for c in rows.columns if c.lower() in FORBIDDEN_INPUT]
    if bad:
        raise ValueError(f"geocode input must not contain coordinates: {bad}")
    missing = [c for c in INPUT_COLUMNS if c not in rows.columns]
    if missing:
        raise ValueError(f"geocode input missing columns: {missing}")


def geocode(rows: pd.DataFrame, *, fuzzy: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (result with RESULT_COLUMNS, one row per input row; clusters with CLUSTER_COLUMNS).

    fuzzy=False: exact canonical-name matches only (the floor that shows what rapidfuzz adds).
    """
    check_input(rows)
    raise NotImplementedError("resolve.geocode: implemented in phase 2 step 4")
