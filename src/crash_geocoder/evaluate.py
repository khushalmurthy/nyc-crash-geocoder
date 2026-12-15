"""Independent evaluation harness for the street-name geocoder.

The harness never imports normalize/candidates and only talks to `resolve.geocode` through the
fixed contract. Coordinates are hidden: the geocode input holds INPUT_COLUMNS only, and the truth
is joined after geocode returns.

Run modes (see __main__):
  tuning (default): dev + era_dev only. Writes under data/interim/eval/, never to reports/.
  final: test + era_test + the real invalid-row pass. Writes reports/recovery_eval.md. Guarded so
  the test set runs once (data/interim/eval/final_run.json; --force to override).
"""

import json
import logging
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from rapidfuzz import fuzz

from crash_geocoder import audit, config, db, resolve
from crash_geocoder import splits as splits_mod
from crash_geocoder.config import ALIAS_SIM_MAX, ALIAS_SNAP_M, LION_GATE_PCT

log = logging.getLogger(__name__)

GROUND_TRUTH_CAVEAT = (
    "The coordinates on valid rows were likely produced by the city's own geocoder from the same "
    "street names. Distance error therefore measures agreement with the official geocoder, not "
    "with the true crash location."
)
NO_GROUND_TRUTH_LABEL = "no ground truth: not an accuracy figure"

FT_TO_M = 0.3048
WITHIN_M = (50, 200)
CONDITIONS = ("borough_recorded", "borough_hidden")
HEADLINE_CONDITION = "borough_hidden"
# (name, fuzzy flag). Alphabetical order is also the table order: baseline, cscl_only, exact_only.
METHODS = (("baseline", True), ("cscl_only", True), ("exact_only", False))
METHOD_DESCRIPTIONS = {
    "baseline": "name cleanup + rapidfuzz matching + intersection, using official CSCL street "
                "names plus LION primary and alternate names (when config.USE_LION_NAMES is on)",
    "cscl_only": "the same as baseline but with LION names switched off (CSCL names only)",
    "exact_only": "no fuzzy step: only strings that exactly equal an official name after "
                  "cleanup (LION names stay at their config setting)",
}
LION_GATE_DECISION = (
    "The gate fired in tuning run tuning_20261215T000616Z (era_dev, borough as recorded: 1.53% "
    "of rows > 1%). On dev alone it was 0.44-0.45%; the plan's rule said 'dev rows' and was "
    "applied to both tuning splits."
)
BOROUGH_NAMES = tuple(config.BOROUGH_CODES)
CODE_TO_BOROUGH = {v: k for k, v in config.BOROUGH_CODES.items()}
OTHER_BOROUGH = "(other)"

EXAMPLES_PER_CATEGORY = 5
EXAMPLE_SEED = 42

CATEGORIES = (  # priority order, highest first; each failing row gets exactly one
    "same_street", "ambiguous_intersection", "highway_ramp", "wrong_borough", "far",
    "no_intersection", "missing_alias", "typo_unmatched",
)
NOT_FAILURES = ("ok", "not_attempted")

LONG_SUFFIXES = ("AVENUE", "STREET", "ROAD", "BOULEVARD", "PLACE", "DRIVE", "PARKWAY", "LANE",
                 "COURT", "TERRACE", "EXPRESSWAY", "HIGHWAY")
SHORT_SUFFIXES = ("AVE", "ST", "RD", "BLVD", "PL", "DR", "PKWY", "LN", "CT", "TER", "EXPY", "HWY")

EVAL_DIR = config.INTERIM_DIR / "eval"
FINAL_RUN_FILE = EVAL_DIR / "final_run.json"
ALIASES_PATH = config.REPO_ROOT / "src" / "crash_geocoder" / "data" / "street_aliases.csv"
RETIRED_ALIASES_PATH = ALIASES_PATH.with_name("street_aliases_retired.csv")
ALIAS_SOURCES = ("invalid", "dev", "era_dev", "lion")

_TO_2263 = Transformer.from_crs("EPSG:4326", "EPSG:2263", always_xy=True)


# ---------------------------------------------------------------- geometry helpers
def to_xy(lat, lon) -> tuple[np.ndarray, np.ndarray]:
    """EPSG:4326 -> EPSG:2263 (feet). NaN in, NaN out."""
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    x = np.full(lat.shape, np.nan)
    y = np.full(lat.shape, np.nan)
    ok = np.isfinite(lat) & np.isfinite(lon)
    if ok.any():
        x[ok], y[ok] = _TO_2263.transform(lon[ok], lat[ok])
    return x, y


def _bname(v) -> str | None:
    """Borough as a name. Accepts a name, a CSCL code, or null."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    s = str(v).strip().upper()
    if not s:
        return None
    return CODE_TO_BOROUGH.get(s, s)


def _p(num, den) -> float:
    return float(100.0 * num / den) if den else float("nan")


def _empty(v) -> bool:
    return v is None or (isinstance(v, float) and np.isnan(v)) or str(v).strip() == ""


# ---------------------------------------------------------------- population and truth
def load_population(con: duckdb.DuckDBPyConnection, split_names) -> pd.DataFrame:
    """Valid-coordinate rows with on+cross present, in the given splits (sorted by collision_id).

    Columns: collision_id, split, borough (as recorded, trimmed, '' if blank), on_street_name,
    cross_street_name, latitude, longitude. The coordinates are the truth: never pass them on.
    """
    splits_mod.create_split_view(con)
    names = ", ".join("'" + s.replace("'", "''") + "'" for s in split_names)
    return con.execute(f"""
        SELECT c.collision_id, s.split, COALESCE(TRIM(c.borough), '') AS borough,
               c.on_street_name, c.cross_street_name, c.latitude, c.longitude
        FROM crashes c JOIN crash_splits s USING (collision_id)
        WHERE s.split IN ({names}) AND {audit.presence_sql()} = 'on+cross'
        ORDER BY c.collision_id""").df()


def load_invalid_population(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Real invalid on+cross rows (no usable coordinates). No truth exists for these."""
    return con.execute(f"""
        SELECT collision_id, COALESCE(TRIM(borough), '') AS borough, on_street_name,
               cross_street_name
        FROM crashes
        WHERE {audit.status_sql()} <> 'valid' AND {audit.presence_sql()} = 'on+cross'
        ORDER BY collision_id""").df()


def load_centerline_2263() -> gpd.GeoDataFrame:
    return db.load_centerline()[["full_street_name", "boroughcode", "geometry"]].to_crs(2263)


def compute_truth(pop: pd.DataFrame, cl: gpd.GeoDataFrame) -> pd.DataFrame:
    """truth_x, truth_y (EPSG:2263 ft) and truth_borough (name of the nearest segment's borough).

    `cl` is a centerline GeoDataFrame in EPSG:2263 with `boroughcode`.
    """
    x, y = to_xy(pop["latitude"], pop["longitude"])
    pts = gpd.GeoDataFrame({"collision_id": pop["collision_id"].to_numpy()},
                           geometry=gpd.points_from_xy(x, y), crs=2263)
    j = gpd.sjoin_nearest(pts, cl[["boroughcode", "geometry"]], how="left")
    j = j.reset_index().sort_values(["index", "index_right"]).drop_duplicates("index")
    code = j["boroughcode"].astype(str).to_numpy()
    names = [CODE_TO_BOROUGH.get(c, OTHER_BOROUGH) for c in code]
    return pd.DataFrame({"collision_id": pop["collision_id"].to_numpy(), "truth_x": x,
                         "truth_y": y, "truth_borough": names})


def _simple_norm(s) -> str:
    """Evaluator-only cleanup (independent of normalize.py): upper, punctuation to space."""
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", str(s).upper()).split())


def true_names(truth: pd.DataFrame, cl: gpd.GeoDataFrame, ids) -> dict[str, set[str]]:
    """Official street names (cleaned) of CSCL segments within ALIAS_SNAP_M of each truth point."""
    ids = list(ids)
    if not ids:
        return {}
    sub = truth[truth["collision_id"].isin(ids)]
    pts = gpd.GeoDataFrame({"collision_id": sub["collision_id"].to_numpy()},
                           geometry=gpd.points_from_xy(sub["truth_x"], sub["truth_y"]), crs=2263)
    pts["geometry"] = pts.buffer(ALIAS_SNAP_M / FT_TO_M)
    j = gpd.sjoin(pts, cl[["full_street_name", "geometry"]], how="inner", predicate="intersects")
    generic = {_simple_norm(g) for g in config.GENERIC_NAMES}
    out: dict[str, set[str]] = {}
    for cid, nm in zip(j["collision_id"], j["full_street_name"], strict=True):
        s = _simple_norm(nm)
        if s and s not in generic:
            out.setdefault(cid, set()).add(s)
    return out


# ---------------------------------------------------------------- one geocode run
def _check_input(inp: pd.DataFrame) -> None:
    assert tuple(inp.columns) == tuple(resolve.INPUT_COLUMNS), "geocode input must be INPUT_COLUMNS"
    assert not {c.lower() for c in inp.columns} & set(resolve.FORBIDDEN_INPUT)


def make_input(pop: pd.DataFrame, condition: str) -> pd.DataFrame:
    """Geocode input: INPUT_COLUMNS only (no coordinates). borough_hidden blanks the borough."""
    if condition not in CONDITIONS:
        raise ValueError(f"unknown condition {condition!r}")
    inp = pop[list(resolve.INPUT_COLUMNS)].copy()
    if condition == "borough_hidden":
        inp["borough"] = ""
    _check_input(inp)
    return inp


def validate_result(result: pd.DataFrame, ids: pd.Series) -> pd.DataFrame:
    missing = [c for c in resolve.RESULT_COLUMNS if c not in result.columns]
    if missing:
        raise ValueError(f"geocode result missing columns: {missing}")
    if not result["collision_id"].is_unique or set(result["collision_id"]) != set(ids):
        raise ValueError("geocode result must have exactly one row per input collision_id")
    bad = set(result["status"].dropna().unique()) - set(resolve.STATUSES)
    if bad or result["status"].isna().any():
        raise ValueError(f"unknown or null status values: {sorted(map(str, bad))}")
    res = result["status"] == "resolved"
    if result.loc[res, ["latitude", "longitude"]].isna().any().any():
        raise ValueError("resolved rows must have latitude/longitude")
    return result


def run_cell(pop_s: pd.DataFrame, truth: pd.DataFrame, geocode_fn, condition: str, fuzzy: bool):
    """Geocode one split once (whole frame). Returns (df with truth + result + err_m, clusters)."""
    result, clusters = geocode_fn(make_input(pop_s, condition), fuzzy=fuzzy)
    result = validate_result(result, pop_s["collision_id"])
    base = pop_s[["collision_id", "split", "borough", "on_street_name", "cross_street_name"]]
    base = base.rename(columns={"borough": "borough_recorded"})
    df = base.merge(truth, on="collision_id", how="left").merge(
        result[list(resolve.RESULT_COLUMNS)].rename(
            columns={"latitude": "res_lat", "longitude": "res_lon"}),
        on="collision_id", how="left", validate="one_to_one")
    rx, ry = to_xy(df["res_lat"], df["res_lon"])
    err = np.hypot(rx - df["truth_x"].to_numpy(), ry - df["truth_y"].to_numpy()) * FT_TO_M
    df["err_m"] = np.where(df["status"] == "resolved", err, np.nan)
    df["inferred_name"] = df["borough_inferred"].map(_bname)
    df = apply_boundary_rule(df.sort_values("collision_id").reset_index(drop=True), clusters)
    return df, clusters


def _cluster_boroughs(v) -> set[str]:
    """Borough names from a clusters.boroughcodes cell (list, array, or delimited string)."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return set()
    items = re.split(r"[,;|\[\]'\"]+", v) if isinstance(v, str) else v
    out = {_bname(i) for i in items if not _empty(i)}
    return {b for b in out if b}


def apply_boundary_rule(df: pd.DataFrame, clusters: pd.DataFrame) -> pd.DataFrame:
    """Add inferred_ok and boundary_rescued.

    inferred_ok: borough_inferred equals the truth borough. Exception, for resolved rows with
    borough_boundary True: also ok when the truth borough is among the boroughcodes of the
    cluster nearest the resolved point (the truth borough is arbitrary on a borough line).
    Rows with no cluster record get no exception. boundary_rescued marks rows the exception
    changed from wrong to right.
    """
    ok = (df["inferred_name"] == df["truth_borough"]).to_numpy()
    bnd = ((df["status"] == "resolved")
           & df["borough_boundary"].fillna(False).astype(bool)).to_numpy() & ~ok
    rescued = np.zeros(len(df), dtype=bool)
    if bnd.any() and len(clusters):
        sub = df.loc[bnd, ["collision_id", "res_lat", "res_lon", "truth_borough"]]
        cl = clusters[clusters["collision_id"].isin(sub["collision_id"])]
        if len(cl):
            cx, cy = to_xy(cl["latitude"], cl["longitude"])
            cl = cl.assign(cx=cx, cy=cy).merge(sub, on="collision_id", how="inner")
            rx, ry = to_xy(cl["res_lat"], cl["res_lon"])
            cl["d"] = np.hypot(cl["cx"] - rx, cl["cy"] - ry)
            near = cl.sort_values(["collision_id", "d", "cluster_id"]).drop_duplicates(
                "collision_id")
            hit = {r.collision_id for r in near.itertuples()
                   if r.truth_borough in _cluster_boroughs(r.boroughcodes)}
            rescued = bnd & df["collision_id"].isin(hit).to_numpy()
    df = df.copy()
    df["boundary_rescued"] = rescued
    df["inferred_ok"] = ok | rescued
    return df


# ---------------------------------------------------------------- metrics
def _inferred_ok(df: pd.DataFrame) -> pd.Series:
    if "inferred_ok" in df:
        return df["inferred_ok"]
    return df["inferred_name"] == df["truth_borough"]


def cell_metrics(df: pd.DataFrame, hidden: bool) -> dict:
    n_ = len(df)
    st = df["status"]
    res = st == "resolved"
    c = {
        "n": n_, "n_resolved": int(res.sum()), "n_ambiguous": int((st == "ambiguous").sum()),
        "n_no_match": int(st.isin(resolve.NO_MATCH_STATUSES).sum()),
        "n_same_street": int((st == "same_street").sum()),
        "n_not_attempted": int((st == "not_attempted").sum()),
    }
    if sum(v for k, v in c.items() if k != "n") != n_:
        raise AssertionError("status invariant violated: parts do not sum to n")
    err = df.loc[res, "err_m"]
    out = {
        **c,
        "pct_resolved": _p(c["n_resolved"], n_), "pct_ambiguous": _p(c["n_ambiguous"], n_),
        "pct_no_match": _p(c["n_no_match"], n_), "pct_same_street": _p(c["n_same_street"], n_),
        "pct_not_attempted": _p(c["n_not_attempted"], n_),
        "median_err_m": float(err.median()) if len(err) else float("nan"),
        "n_boundary_rescued": int(df["boundary_rescued"].sum()) if "boundary_rescued" in df else 0,
        "n_far_over_1km": int((err > 1000).sum()),
    }
    for m in WITHIN_M:
        k = int((err <= m).sum())
        out[f"pct_within_{m}m_of_resolved"] = _p(k, c["n_resolved"])
        out[f"pct_within_{m}m_of_all"] = _p(k, n_)
    if hidden:
        ok = int(_inferred_ok(df)[res].sum())
        out["pct_borough_inferred_correct"] = _p(ok, c["n_resolved"])
    else:
        out["pct_borough_inferred_correct"] = float("nan")
    return out


def _borough_groups(df: pd.DataFrame):
    yield "ALL", df
    for b in (*BOROUGH_NAMES, OTHER_BOROUGH):
        sub = df[df["truth_borough"] == b]
        if len(sub):
            yield b, sub


def metrics_table(cells: dict) -> pd.DataFrame:
    rows = []
    for (split, cond, method), (df, _) in cells.items():
        for b, sub in _borough_groups(df):
            rows.append({"split": split, "condition": cond, "method": method,
                         "truth_borough": b, **cell_metrics(sub, cond == "borough_hidden")})
    out = pd.DataFrame(rows)
    return out.sort_values(["split", "condition", "method", "truth_borough"]).reset_index(drop=True)


# ---------------------------------------------------------------- ambiguity audit
def ambiguity_table(cells: dict) -> pd.DataFrame:
    rows = []
    for (split, cond, method), (df, clusters) in cells.items():
        amb = df[df["status"] == "ambiguous"][["collision_id", "reason", "truth_x", "truth_y"]]
        cl = clusters[clusters["collision_id"].isin(amb["collision_id"])].copy()
        cx, cy = to_xy(cl["latitude"], cl["longitude"])
        cl = cl.merge(amb, on="collision_id")
        cl["d_m"] = np.hypot(cx - cl["truth_x"].to_numpy(), cy - cl["truth_y"].to_numpy()) * FT_TO_M
        near = cl.groupby("collision_id")["d_m"].min() <= max(WITHIN_M)
        top = (cl.sort_values(["collision_id", "n_points", "cluster_id"],
                              ascending=[True, False, True]).drop_duplicates("collision_id")
               .set_index("collision_id")["d_m"])
        amb = amb.assign(reason=amb["reason"].fillna("(none)"))
        reasons = [*resolve.AMBIGUOUS_REASONS]
        reasons += sorted(set(amb["reason"]) - set(reasons))
        for reason in ("ALL", *reasons):
            sub = amb if reason == "ALL" else amb[amb["reason"] == reason]
            ids = sub["collision_id"]
            has = ids.isin(near.index)
            k_near = int(near.reindex(ids).fillna(False).sum())
            guess_far = int((top.reindex(ids).dropna() > max(WITHIN_M)).sum())
            rows.append({
                "split": split, "condition": cond, "method": method, "reason": reason,
                "n_ambiguous": len(sub), "n_with_clusters": int(has.sum()),
                "pct_truth_within_200m_of_a_cluster": _p(k_near, int(has.sum())),
                "pct_largest_cluster_guess_over_200m": _p(guess_far, int(has.sum())),
            })
    out = pd.DataFrame(rows)
    return out.sort_values(["split", "condition", "method", "reason"]).reset_index(drop=True)


# ---------------------------------------------------------------- failure categories
_HW = re.compile(r"(^|[^A-Z0-9])(" + "|".join(config.HIGHWAY_KEYWORDS) + r")([^A-Z0-9]|$)")


def is_highway(s) -> bool:
    return bool(_HW.search(str(s).upper())) if not _empty(s) else False


NO_CANDIDATE_STATUSES = ("no_candidate", "no_candidate_in_borough")


def missing_alias_flag(df: pd.DataFrame, names: dict[str, set[str]]) -> pd.Series:
    """True when the missing_alias rule holds, independent of category priority.

    Status is no_candidate / no_candidate_in_borough, and at least one unmatched raw street
    (empty on_match / cross_match; both if neither is empty) has best similarity < ALIAS_SIM_MAX
    to every true name within ALIAS_SNAP_M of the truth point (needs one true name).
    """
    flag = pd.Series(False, index=df.index)
    for i in df.index[df["status"].isin(NO_CANDIDATE_STATUSES)]:
        r = df.loc[i]
        tn = names.get(r["collision_id"], set())
        un = [r[raw] for raw, m in (("on_street_name", "on_match"), ("cross_street_name", "cross_match"))
              if _empty(r[m])] or [r["on_street_name"], r["cross_street_name"]]
        flag[i] = bool(tn) and any(
            max(fuzz.token_sort_ratio(_simple_norm(u), t) for t in tn) < ALIAS_SIM_MAX for u in un)
    return flag


def categorize(df: pd.DataFrame, names: dict[str, set[str]]) -> pd.Series:
    """One category per row. Rules, applied from lowest to highest priority (later wins):

    ok / not_attempted: not failures. A row is ok when resolved, within 200 m, and its inferred
      borough equals the truth borough.
    typo_unmatched: status no_candidate / no_candidate_in_borough and not missing_alias.
    missing_alias: same statuses and missing_alias_flag (see there).
    no_intersection: status no_intersection.
    far: resolved, error > 200 m.
    wrong_borough: resolved and borough_inferred != truth borough (null counts as different).
    highway_ramp: any failing row whose on or cross raw string has a HIGHWAY_KEYWORDS word.
    ambiguous_intersection: status ambiguous (an abstention, not a wrong answer).
    same_street: status same_street.
    """
    st = df["status"]
    res = st == "resolved"
    wrongb = res & ~_inferred_ok(df)
    far = res & (df["err_m"] > max(WITHIN_M))
    cat = pd.Series("ok", index=df.index, dtype=object)
    cat[st == "not_attempted"] = "not_attempted"

    flag = missing_alias_flag(df, names)
    nc = st.isin(NO_CANDIDATE_STATUSES)
    cat[nc] = "typo_unmatched"
    cat[flag] = "missing_alias"
    cat[st == "no_intersection"] = "no_intersection"
    cat[far] = "far"
    cat[wrongb] = "wrong_borough"
    hw = df["on_street_name"].map(is_highway) | df["cross_street_name"].map(is_highway)
    failing = ~cat.isin(NOT_FAILURES)
    cat[failing & hw] = "highway_ramp"
    cat[st == "ambiguous"] = "ambiguous_intersection"
    cat[st == "same_street"] = "same_street"
    return cat


def matched_street_dist(sub: pd.DataFrame, cl: gpd.GeoDataFrame, norm_names: pd.Series):
    """Distance (m) from each row's truth point to the nearest segment of on_match / cross_match.

    The matched name is looked up among CSCL names by cleaned text; if no exact cleaned match,
    the closest name with token_sort_ratio >= 85. NaN when none is found.
    """
    from rapidfuzz import process
    from shapely.geometry import Point

    uniq = sorted(set(norm_names))
    known = set(uniq)
    out = {}
    for col in ("on_match", "cross_match"):
        d = []
        for name, x, y in zip(sub[col], sub["truth_x"], sub["truth_y"], strict=True):
            if _empty(name) or not isinstance(name, str):
                d.append(np.nan)
                continue
            key = _simple_norm(name)
            if key not in known:
                hit = process.extractOne(key, uniq, scorer=fuzz.token_sort_ratio, score_cutoff=85)
                key = hit[0] if hit else None
            if key is None:
                d.append(np.nan)
                continue
            geoms = cl.geometry[(norm_names == key).to_numpy()]
            d.append(float(geoms.distance(Point(x, y)).min()) * FT_TO_M)
        out[col.replace("_match", "_dist_m")] = d
    return pd.DataFrame(out, index=sub.index)


def category_tables(cells: dict, truth: pd.DataFrame, cl):
    """(category counts, examples from headline condition + baseline, alias-flag counts)."""
    counts, examples, flags = [], [], []
    norm_names = cl["full_street_name"].map(_simple_norm)
    for (split, cond, method), (df, _) in cells.items():
        need = df.loc[df["status"].isin(["no_candidate", "no_candidate_in_borough"]), "collision_id"]
        names = true_names(truth, cl, need) if len(need) else {}
        flag = missing_alias_flag(df, names)
        df = df.assign(category=categorize(df, names))
        hw_flag = int((flag & (df["category"] == "highway_ramp")).sum())
        flags.append({"split": split, "condition": cond, "method": method, "n": len(df),
                      "n_missing_alias_flag": int(flag.sum()),
                      "pct_missing_alias_flag": _p(int(flag.sum()), len(df)),
                      "n_highway_ramp_also_alias": hw_flag,
                      "n_far_over_1km": int((df["err_m"] > 1000).sum()),
                      "n_boundary_rescued": int(df["boundary_rescued"].sum())
                      if "boundary_rescued" in df else 0})
        vc = df["category"].value_counts()
        for c in ("ok", *CATEGORIES, "not_attempted"):
            k = int(vc.get(c, 0))
            counts.append({"split": split, "condition": cond, "method": method, "category": c,
                           "n": k, "pct_of_rows": _p(k, len(df))})
        if cond == HEADLINE_CONDITION and method == "baseline":
            for c in CATEGORIES:
                sub = df[df["category"] == c].sort_values("collision_id")
                if len(sub):
                    sub = sub.sample(n=min(EXAMPLES_PER_CATEGORY, len(sub)),
                                     random_state=EXAMPLE_SEED).sort_values("collision_id")
                    if c in ("far", "wrong_borough"):
                        sub = sub.join(matched_street_dist(sub, cl, norm_names))
                    else:
                        sub = sub.assign(on_dist_m=np.nan, cross_dist_m=np.nan)
                    examples.append(sub[[
                        "split", "category", "collision_id", "borough_recorded", "on_street_name",
                        "cross_street_name", "status", "reason", "on_match", "cross_match",
                        "truth_borough", "borough_inferred", "err_m", "on_dist_m",
                        "cross_dist_m"]])
    cnt = pd.DataFrame(counts)
    cnt = cnt.sort_values(["split", "condition", "method", "category"]).reset_index(drop=True)
    ex = pd.concat(examples, ignore_index=True) if examples else pd.DataFrame(
        columns=["split", "category", "collision_id"])
    fl = pd.DataFrame(flags).sort_values(["split", "condition", "method"]).reset_index(drop=True)
    return (cnt, ex.sort_values(["split", "category", "collision_id"]).reset_index(drop=True), fl)


def lion_gate_table(flags: pd.DataFrame) -> pd.DataFrame:
    """Gate number from the missing_alias flag (not the single category), baseline method."""
    sub = flags[flags["method"] == "baseline"]
    out = sub[["split", "condition", "n_missing_alias_flag", "pct_missing_alias_flag",
               "n_highway_ramp_also_alias"]].rename(
        columns={"n_missing_alias_flag": "n_missing_alias",
                 "pct_missing_alias_flag": "pct_missing_alias"})
    out = out.assign(threshold_pct=LION_GATE_PCT,
                     gate_exceeded=out["pct_missing_alias"] > LION_GATE_PCT)
    return out.sort_values(["split", "condition"]).reset_index(drop=True)


# ---------------------------------------------------------------- format shift
PLACEHOLDERS = frozenset({"NULL", "NONE", "N/A", "NA", "UNKNOWN", "NAN", "UNSPECIFIED"})
MATCH_CLASSES = ("exact", "nickname", "missing_suffix", "typo", "unmatched")
_LONG_OF_SHORT = dict(zip(SHORT_SUFFIXES, LONG_SUFFIXES, strict=True))
_SHORT_OF_LONG = {v: k for k, v in _LONG_OF_SHORT.items()}
FIELDS = (("on", "on_street_name"), ("cross", "cross_street_name"))


def is_placeholder(s) -> bool:
    """Blank or a non-name placeholder such as the text `null`."""
    return _empty(s) or str(s).strip().upper() in PLACEHOLDERS


def suffix_token(s) -> str:
    """Last alphanumeric token, upper case ('' if none). Punctuation is ignored."""
    toks = _simple_norm(s).split()
    return toks[-1] if toks else ""


def suffix_style(s) -> str:
    """long (AVENUE), short (AVE) or none, from the last token of the raw string."""
    t = suffix_token(s) if len(_simple_norm(s).split()) > 1 else ""
    return "long" if t in LONG_SUFFIXES else "short" if t in SHORT_SUFFIXES else "none"


def case_style(s) -> str:
    """upper (no lowercase letter), lower, title (Aaa Bbb) or other (mixed)."""
    s = str(s)
    if not re.search("[a-z]", s):
        return "upper"
    if s == s.lower():
        return "lower"
    return "title" if s == s.title() else "other"


def punct_chars(s) -> list[str]:
    return re.findall(r"[^A-Za-z0-9 ]", str(s))


def field_features(df: pd.DataFrame) -> dict:
    """Per-street-field messiness features (prefix on_ / cross_).

    Denominator: strings that are not blank or a placeholder (`null`). Reports lowercase, extra
    whitespace, punctuation, suffix style (long/short/none; long share is of strings with a
    recognized suffix), case style of the lowercase strings, and, when the frame has a
    `<field>_class` column (see stress.classify), the share of each match class.
    """
    out: dict = {}
    for f, col in FIELDS:
        s = df[col].fillna("").astype(str)
        ph = s.map(is_placeholder)
        v = s[~ph]
        n = len(v)
        out[f"{f}_n"] = n
        out[f"{f}_pct_placeholder"] = _p(int(ph.sum()), len(s))
        low = v.str.contains("[a-z]", regex=True)
        out[f"{f}_pct_lowercase"] = _p(int(low.sum()), n)
        out[f"{f}_pct_whitespace"] = _p(int((v != v.str.split().str.join(" ")).sum()), n)
        out[f"{f}_pct_punct"] = _p(int(v.map(lambda x: bool(punct_chars(x))).sum()), n)
        st = v.map(suffix_style)
        rec = int(st.isin(["long", "short"]).sum())
        out[f"{f}_n_recognized"] = rec
        out[f"{f}_pct_long"] = _p(int((st == "long").sum()), rec)
        out[f"{f}_pct_short"] = _p(int((st == "short").sum()), rec)
        out[f"{f}_pct_no_suffix"] = _p(int((st == "none").sum()), n)
        cs = v[low].map(case_style)
        for c in ("lower", "title", "other"):
            out[f"{f}_case_{c}"] = _p(int((cs == c).sum()), len(cs))
        if f"{f}_class" in df.columns:
            cl = df[f"{f}_class"][~ph.to_numpy()]
            for c in MATCH_CLASSES:
                out[f"{f}_pct_{c}"] = _p(int((cl == c).sum()), n)
    return out


def string_features(df: pd.DataFrame, label: str) -> dict:
    on = df["on_street_name"].fillna("").astype(str)
    cross = df["cross_street_name"].fillna("").astype(str)
    lower = on.str.contains("[a-z]", regex=True) | cross.str.contains("[a-z]", regex=True)
    last = on.str.upper().str.split().str[-1]
    long_ = int(last.isin(LONG_SUFFIXES).sum())
    short = int(last.isin(SHORT_SUFFIXES).sum())
    out = {"group": label, "n": len(df), "pct_lowercase": _p(int(lower.sum()), len(df)),
           "n_recognized_suffix": long_ + short, "pct_long_suffix": _p(long_, long_ + short),
           "pct_short_suffix": _p(short, long_ + short)}
    out.update(field_features(df))
    if "on_score" in df.columns and df["on_score"].notna().any():
        sc = pd.to_numeric(df["on_score"], errors="coerce")
        cs = pd.to_numeric(df["cross_score"], errors="coerce")
        out["pct_both_exact"] = _p(int(((sc == 100) & (cs == 100)).sum()), len(df))
        q = sc.dropna().quantile([0.25, 0.5, 0.75])
        out.update(on_score_q25=float(q[0.25]), on_score_q50=float(q[0.5]),
                   on_score_q75=float(q[0.75]))
    else:
        out.update(pct_both_exact=float("nan"), on_score_q25=float("nan"),
                   on_score_q50=float("nan"), on_score_q75=float("nan"))
    return out


# ---------------------------------------------------------------- invalid-row pass
def run_invalid_pass(inv: pd.DataFrame, geocode_fn) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Geocode real invalid on+cross rows with the borough as recorded. Counts only."""
    inp = inv[list(resolve.INPUT_COLUMNS)].copy()
    _check_input(inp)
    result, clusters = geocode_fn(inp, fuzzy=True)
    result = validate_result(result, inv["collision_id"])
    result = result.merge(inv[["collision_id", "borough", "on_street_name", "cross_street_name"]]
                          .rename(columns={"borough": "borough_recorded"}), on="collision_id")
    result["borough_present"] = np.where(result["borough_recorded"].str.len() > 0, "present",
                                         "blank")
    return result.sort_values("collision_id").reset_index(drop=True), clusters


def invalid_status_table(res: pd.DataFrame) -> pd.DataFrame:
    r = res.assign(reason=res["reason"].fillna("").astype(str))
    g = r.groupby(["borough_present", "status", "reason"]).size().rename("n").reset_index()
    tot = g.groupby("borough_present")["n"].transform("sum")
    g["pct_of_group"] = 100.0 * g["n"] / tot
    return g.sort_values(["borough_present", "status", "reason"]).reset_index(drop=True)


# ---------------------------------------------------------------- evidence and provenance
def load_evidence(con: duckdb.DuckDBPyConnection | None, reports: Path = config.REPORTS_DIR) -> dict:
    ev: dict = {}
    t = reports / "audit_tables"
    try:
        d = pd.read_csv(t / "diagnostic.csv").iloc[0]
        ev["median_m"], ev["sample"] = float(d["median_m"]), int(d["sample"])
    except (OSError, IndexError, KeyError):
        pass
    try:
        e = pd.read_csv(t / "early_named_borough.csv").iloc[0]
        ev["early_total"], ev["early_invalid"] = int(e["named_total"]), int(e["named_invalid"])
    except (OSError, IndexError, KeyError):
        pass
    if con is not None:
        r = con.execute(f"""
            SELECT ({audit.status_sql()} <> 'valid') AS inv, COUNT(*) AS n,
                   SUM((regexp_matches(COALESCE(on_street_name,''), '[a-z]')
                        OR regexp_matches(COALESCE(cross_street_name,''), '[a-z]'))::INT) AS lower_n
            FROM crashes WHERE {audit.presence_sql()} = 'on+cross' GROUP BY 1""").df()
        for _, row in r.iterrows():
            key = "invalid" if row["inv"] else "valid"
            ev[f"lower_{key}_pct"] = _p(row["lower_n"], row["n"])
    return ev


def evidence_lines(ev: dict) -> list[str]:
    L = []
    if "median_m" in ev:
        L.append(f"- Valid points lie a median {ev['median_m']:.1f} m from the nearest street "
                 f"centerline (audit distance check on {ev['sample']:,} points). Points that sit "
                 "this close to a centerline look snapped to it.")
    else:
        L.append("- Distance-to-centerline evidence unavailable (reports/audit_tables/"
                 "diagnostic.csv not found).")
    if "lower_valid_pct" in ev and "lower_invalid_pct" in ev:
        L.append(f"- Valid-row street strings are standardized: {ev['lower_valid_pct']:.2f}% of "
                 f"valid on+cross rows contain lowercase letters, versus "
                 f"{ev['lower_invalid_pct']:.1f}% of invalid on+cross rows.")
    if "early_total" in ev:
        L.append(f"- In 2012-2015, only {ev['early_invalid']:,} of {ev['early_total']:,} rows "
                 "with a named borough lack coordinates. That fits a pipeline in which the "
                 "borough and the coordinates came out of the same geocoding step.")
    L.append("This is evidence, not proof.")
    return L


def _alias_file_check(con: duckdb.DuckDBPyConnection | None, path: Path) -> dict:
    """Counts by source and the example-collision checks for one alias CSV."""
    if not path.exists():
        return {"present": False, "path": str(path)}
    a = pd.read_csv(path, dtype=str, keep_default_na=False)
    out = {"present": True, "path": str(path), "n": len(a)}
    by = a.groupby("source").size().rename("n").reset_index() if len(a) else pd.DataFrame(
        columns=["source", "n"])
    out["by_source"] = by.sort_values("source").reset_index(drop=True)
    out["bad_sources"] = sorted(set(a.get("source", [])) - set(ALIAS_SOURCES))
    if con is None or "example_collision_id" not in a.columns:
        out.update(n_in_test=None, n_source_mismatch=None)
        return out
    splits_mod.create_split_view(con)
    ex = pd.DataFrame({"collision_id": a["example_collision_id"], "source": a["source"]})
    con.register("alias_ex", ex)
    j = con.execute("""SELECT e.collision_id, e.source, s.split FROM alias_ex e
                       LEFT JOIN crash_splits s USING (collision_id)""").df()
    con.unregister("alias_ex")
    out["n_in_test"] = int(j["split"].isin(config.TEST_SPLITS).sum())
    exp = {"dev": "dev", "era_dev": "era_dev"}
    mism = 0
    for src, sub in j.groupby("source"):
        if src in exp:
            mism += int((sub["split"] != exp[src]).sum())
        elif src == "invalid":
            mism += int(sub["split"].notna().sum())  # invalid rows have no split
    out["n_source_mismatch"] = mism
    return out


def alias_provenance(con: duckdb.DuckDBPyConnection | None, path: Path = ALIASES_PATH,
                     retired_path: Path = RETIRED_ALIASES_PATH) -> dict:
    """Active aliases (top-level keys) plus retired ones under "retired".

    n_in_test and n_source_mismatch at the top level cover BOTH files.
    """
    out = _alias_file_check(con, path)
    ret = _alias_file_check(con, retired_path)
    out["retired"] = ret
    checked = [d for d in (out, ret) if d.get("present")]
    if checked and all(d.get("n_in_test") is not None for d in checked):
        out["n_in_test"] = sum(d["n_in_test"] for d in checked)
        out["n_source_mismatch"] = sum(d["n_source_mismatch"] for d in checked)
    elif checked:
        out["n_in_test"] = out["n_source_mismatch"] = None
    return out


# ---------------------------------------------------------------- orchestration
@dataclass
class EvalOutput:
    tables: dict[str, pd.DataFrame]
    cells: dict
    split_sizes: dict[str, int]
    timings: dict[str, float] = field(default_factory=dict)


@contextmanager
def method_scope(method: str):
    """cscl_only: LION names off, with the resolve context rebuilt before and after.

    Fails loudly if the switch or resolve.set_context is missing, so a silent no-op cannot
    produce numbers identical to baseline.
    """
    if method != "cscl_only":
        yield
        return
    if not hasattr(resolve, "set_context"):
        raise RuntimeError("resolve.set_context is missing: cannot run cscl_only")
    if not hasattr(config, "USE_LION_NAMES"):
        raise RuntimeError("config.USE_LION_NAMES is missing: cannot run cscl_only")
    old = config.USE_LION_NAMES
    resolve.set_context(None)
    config.USE_LION_NAMES = False
    try:
        yield
    finally:
        config.USE_LION_NAMES = old
        resolve.set_context(None)


def lion_info(root: Path = config.RAW_DIR) -> dict:
    """Newest LION snapshot metadata from data/raw/lion/*/_meta.json (nothing hard-coded)."""
    files = sorted(Path(root).glob("lion/snapshot=*/_meta.json"))
    use = bool(getattr(config, "USE_LION_NAMES", False))
    if not files:
        return {"use": use, "present": False}
    meta = json.loads(files[-1].read_text())
    return {"use": use, "present": True, "snapshot": files[-1].parent.name,
            "version": meta.get("lion_version"), "sha256": meta.get("zip_sha256")}


def evaluate_population(pop: pd.DataFrame, truth: pd.DataFrame, cl, geocode_fn,
                        split_names) -> EvalOutput:
    """Run every split x condition x method once, on the whole frame, and build the tables."""
    cells, timings = {}, {}
    for method, fuzzy in METHODS:
        with method_scope(method):
            for split in sorted(split_names):
                pop_s = pop[pop["split"] == split].sort_values("collision_id").reset_index(
                    drop=True)
                for cond in CONDITIONS:
                    t0 = time.time()
                    cells[(split, cond, method)] = run_cell(pop_s, truth, geocode_fn, cond, fuzzy)
                    timings[f"{split}/{cond}/{method}"] = time.time() - t0
                    log.info("geocoded %s %s %s: %d rows in %.1fs", split, cond, method,
                             len(pop_s), timings[f"{split}/{cond}/{method}"])
    counts, examples, flags = category_tables(cells, truth, cl)
    fs = []
    for split in sorted(split_names):
        df = cells[(split, HEADLINE_CONDITION, "baseline")][0]
        fs.append(string_features(df, split))
    tables = {
        "metrics": metrics_table(cells), "ambiguity": ambiguity_table(cells),
        "categories": counts, "examples": examples, "alias_flag": flags,
        "lion_gate": lion_gate_table(flags),
        "format_shift": pd.DataFrame(fs),
    }
    sizes = {s: int((pop["split"] == s).sum()) for s in sorted(split_names)}
    return EvalOutput(tables, cells, sizes, timings)


def check_tuning_splits(split_names) -> list[str]:
    names = sorted(set(split_names))
    bad = [s for s in names if s in config.TEST_SPLITS]
    if bad:
        raise ValueError(f"tuning run refuses test splits {bad}: use `evaluate --final` (run once)")
    unknown = [s for s in names if s not in config.TUNING_SPLITS]
    if unknown:
        raise ValueError(f"unknown tuning splits {unknown}; allowed {list(config.TUNING_SPLITS)}")
    if not names:
        raise ValueError("no splits given")
    return names


def guard_final(path: Path, force: bool) -> None:
    if path.exists() and not force:
        raise FileExistsError(
            f"{path} exists: the test set was already run (or a run started). The final run is "
            "meant to happen once; pass --force to repeat it.")


def _thresholds() -> dict:
    keys = ("CANDIDATE_K", "MIN_SCORE", "TIE_BAND", "NODE_SNAP_FT", "CLUSTER_M", "NEAR_MISS_M")
    d = {k: getattr(config, k) for k in keys}
    d["GENERIC_NAMES"] = list(config.GENERIC_NAMES)
    return d


def _meta(mode: str, split_names, sizes, geocode_note: str = "") -> dict:
    manifest_path = config.RAW_DIR / "_manifest.json"
    pull = (audit.pull_info(json.loads(manifest_path.read_text())) if manifest_path.exists()
            else {"bulk_ts": "unknown", "inc_ts": "unknown"})
    return {"mode": mode, "splits": list(split_names), "sizes": sizes, "pull": pull,
            "commit": audit.git_commit(), "thresholds": _thresholds(), "lion": lion_info(),
            "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "note": geocode_note}


def write_tables(tables: dict[str, pd.DataFrame], out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in sorted(tables):
        p = out / f"{name}.csv"
        tables[name].round(4).to_csv(p, index=False)
        paths.append(p)
    return paths


def _setup(split_names):
    con = db.connect()
    cl = load_centerline_2263()
    pop = load_population(con, split_names)
    truth = compute_truth(pop, cl)
    return con, cl, pop, truth


def run_tuning(split_names=config.TUNING_SPLITS, geocode_fn=None, interim: Path = EVAL_DIR) -> Path:
    """Tuning run on dev/era_dev. Writes only under `interim`; never to reports/."""
    names = check_tuning_splits(split_names)
    geocode_fn = geocode_fn or resolve.geocode
    log.info("evaluate: TUNING run, splits=%s (never writes reports/)", names)
    t0 = time.time()
    con, cl, pop, truth = _setup(names)
    out = evaluate_population(pop, truth, cl, geocode_fn, names)
    inv = load_invalid_population(con)
    out.tables["format_shift"] = pd.concat(
        [out.tables["format_shift"], pd.DataFrame([string_features(inv, "invalid (strings only)")])],
        ignore_index=True)
    meta = _meta("tuning", names, out.split_sizes)
    meta["alias"] = alias_provenance(con)
    ev = load_evidence(con)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    interim.mkdir(parents=True, exist_ok=True)
    write_tables(out.tables, interim / f"tuning_{stamp}")
    md = interim / f"tuning_{stamp}.md"
    md.write_text(render_report(out, meta, ev))
    log.info("tuning run done in %.1fs: %s", time.time() - t0, md)
    return md


def run_final(force: bool = False, geocode_fn=None, interim: Path = EVAL_DIR,
              reports: Path = config.REPORTS_DIR) -> Path:
    """Final run: test + era_test + invalid-row pass. Writes reports/recovery_eval.md."""
    guard = interim / "final_run.json"
    guard_final(guard, force)
    geocode_fn = geocode_fn or resolve.geocode
    names = sorted(config.TEST_SPLITS)
    log.info("evaluate: FINAL run, splits=%s", names)
    t0 = time.time()
    interim.mkdir(parents=True, exist_ok=True)
    record = {"commit": audit.git_commit(), "started": datetime.now(UTC).isoformat(),
              "splits": names, "thresholds": _thresholds(), "status": "started"}
    guard.write_text(json.dumps(record, indent=2, sort_keys=True))
    con, cl, pop, truth = _setup(names)
    splits_mod.write_splits(con)
    out = evaluate_population(pop, truth, cl, geocode_fn, names)
    inv = load_invalid_population(con)
    t1 = time.time()
    inv_res, inv_clusters = run_invalid_pass(inv, geocode_fn)
    inv_time = time.time() - t1
    inv_res.to_parquet(interim / "invalid_oncross_results.parquet", index=False)
    inv_clusters.to_parquet(interim / "invalid_oncross_clusters.parquet", index=False)
    out.tables["invalid_status"] = invalid_status_table(inv_res)
    out.tables["format_shift"] = pd.concat(
        [out.tables["format_shift"], pd.DataFrame([string_features(inv_res, "invalid on+cross")])],
        ignore_index=True)
    out.timings["invalid_pass"] = inv_time
    meta = _meta("final", names, out.split_sizes)
    meta["alias"] = alias_provenance(con)
    meta["invalid_n"] = len(inv_res)
    meta["total_seconds"] = time.time() - t0
    ev = load_evidence(con, reports)
    empty = pd.DataFrame(columns=["source", "n"])
    out.tables["alias_provenance"] = (meta["alias"]["by_source"] if meta["alias"].get("present")
                                      else empty)
    out.tables["alias_retired"] = (meta["alias"]["retired"]["by_source"]
                                   if meta["alias"]["retired"].get("present") else empty)
    reports.mkdir(parents=True, exist_ok=True)
    write_tables(out.tables, reports / "recovery_eval_tables")
    path = reports / "recovery_eval.md"
    path.write_text(render_report(out, meta, ev))
    record.update(status="completed", finished=datetime.now(UTC).isoformat(),
                  seconds=round(time.time() - t0, 1), report=str(path))
    guard.write_text(json.dumps(record, indent=2, sort_keys=True))
    log.info("final run done in %.1fs: %s", time.time() - t0, path)
    return path


# ---------------------------------------------------------------- rendering
def caveat_block(ev: dict) -> list[str]:
    return [f"**Ground-truth caveat.** {GROUND_TRUTH_CAVEAT}", "", *evidence_lines(ev), ""]


def _f(x, nd: int = 1, suffix: str = "") -> str:
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.{nd}f}{suffix}"


def _short(df: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "split": df["split"], "method": df["method"], "n": df["n"].map(audit.n),
        "resolved": df["pct_resolved"].map(lambda v: _f(v, 1, "%")),
        "ambiguous": df["pct_ambiguous"].map(lambda v: _f(v, 1, "%")),
        "no match": df["pct_no_match"].map(lambda v: _f(v, 1, "%")),
        "same street": df["pct_same_street"].map(lambda v: _f(v, 1, "%")),
        "median error (m)": df["median_err_m"].map(lambda v: _f(v, 1)),
        "within 50 m (of resolved)": df["pct_within_50m_of_resolved"].map(lambda v: _f(v, 1, "%")),
        "within 200 m (of resolved)": df["pct_within_200m_of_resolved"].map(lambda v: _f(v, 1, "%")),
        "within 50 m (of all)": df["pct_within_50m_of_all"].map(lambda v: _f(v, 1, "%")),
        "within 200 m (of all)": df["pct_within_200m_of_all"].map(lambda v: _f(v, 1, "%")),
        "borough inferred right": df["pct_borough_inferred_correct"].map(lambda v: _f(v, 1, "%")),
    })


def _esc(df: pd.DataFrame) -> pd.DataFrame:
    return df.astype(object).fillna("").astype(str).apply(lambda c: c.str.replace("|", "/",
                                                                                regex=False))


def render_report(out: EvalOutput, meta: dict, ev: dict) -> str:
    T = out.tables
    m = T["metrics"]
    final = meta["mode"] == "final"
    L: list[str] = []
    add = L.append
    add("# Recovery evaluation\n" if final else
        "# Recovery evaluation: TUNING RUN (not a final result)\n")
    add(f"- Generated: {meta['generated']}")
    add(f"- Git commit: {meta['commit']}")
    add(f"- Dataset: NYC Open Data Motor Vehicle Collisions - Crashes (`{config.CRASHES_ID}`); "
        f"street geometry: NYC Street Centerline (`{config.CENTERLINE_ID}`)")
    add(f"- Data pulled: latest bulk {meta['pull']['bulk_ts']}; latest incremental "
        f"{meta['pull']['inc_ts']}")
    add("- Run type: " + ("FINAL (test set, run once). Splits used: " if final else
                          "TUNING (dev splits only; numbers here are for choosing thresholds and "
                          "are never final results). Splits used: ")
        + ", ".join(meta["splits"]))
    add("- Rows evaluated (valid coordinates, on-street and cross-street present): "
        + "; ".join(f"{s} {audit.n(k)}" for s, k in meta["sizes"].items()))
    add("- Thresholds (from config; tuned on dev and era_dev only): "
        + ", ".join(f"{k}={v}" for k, v in meta["thresholds"].items() if k != "GENERIC_NAMES"))
    add(f"- Tuning splits: {', '.join(config.TUNING_SPLITS)}. Final splits: "
        f"{', '.join(config.TEST_SPLITS)}.\n")

    # summary
    add("## Summary\n")
    add("\n".join(caveat_block(ev)))
    for s in meta["splits"]:
        b = m[(m.split == s) & (m.condition == HEADLINE_CONDITION) & (m.truth_borough == "ALL")]
        if {"baseline", "exact_only", "cscl_only"} <= set(b.method):
            r = b[b.method == "baseline"].iloc[0]
            e = b[b.method == "exact_only"].iloc[0]
            add(f"- `{s}` ({audit.n(r['n'])} rows, borough hidden): the fuzzy baseline resolved "
                f"{_f(r.pct_resolved)}% of rows, abstained as ambiguous on {_f(r.pct_ambiguous)}%, "
                f"and found no match on {_f(r.pct_no_match)}%. Median error among resolved rows "
                f"was {_f(r.median_err_m)} m; {_f(r.pct_within_200m_of_resolved)}% of resolved "
                f"rows were within 200 m ({_f(r.pct_within_200m_of_all)}% of all rows). "
                f"Exact matching alone resolved {_f(e.pct_resolved)}%.")
    if final:
        add("- Held-out valid rows are cleaner than the real invalid rows, so these numbers are "
            "an upper bound for the rows we actually want to recover (see Format shift).")
        add(f"- The real invalid rows have no ground truth. We report only what the pipeline did "
            f"with them ({NO_GROUND_TRUTH_LABEL}).\n")
    else:
        add("")

    # headline
    add("## Headline results (borough hidden)\n")
    add("\n".join(caveat_block(ev)))
    add("The borough field was blanked for every row, because 77% of real invalid rows have no "
        "borough. Rows are grouped by the true borough (the borough of the street segment nearest "
        "the true point). \"Of resolved\" divides by rows that got a point; \"of all\" divides by "
        "every row. Methods: " + "; ".join(f"\"{k}\" is {v}" for k, v in
                                          METHOD_DESCRIPTIONS.items()) + ".\n")
    h = m[(m.condition == HEADLINE_CONDITION) & (m.truth_borough == "ALL")]
    add(audit.md_table(_short(h)) + "\n")

    add("## Borough as recorded versus hidden\n")
    add("Overall results under both conditions. With the borough recorded, the search is "
        "restricted to that borough, which is the easy case.\n")
    a = m[m.truth_borough == "ALL"]
    t = _short(a)
    t.insert(1, "condition", a["condition"].to_numpy())
    add(audit.md_table(t) + "\n")

    for cond in CONDITIONS:
        add(f"## By true borough: {cond}\n")
        add("Same columns, split by the borough of the nearest street to the true point.\n")
        sub = m[(m.condition == cond) & (m.truth_borough != "ALL")]
        t = _short(sub)
        t.insert(2, "true borough", sub["truth_borough"].to_numpy())
        add(audit.md_table(t) + "\n")

    # ambiguity
    add("## Ambiguity audit\n")
    add("When the pipeline finds several possible places it abstains. For those rows we check "
        "whether the truth was among the candidates (within 200 m of a candidate cluster) and "
        "how often simply picking the biggest cluster would have been more than 200 m wrong.\n")
    am = T["ambiguity"]
    am = am[am.condition == HEADLINE_CONDITION]
    add(audit.md_table(pd.DataFrame({
        "split": am.split, "method": am.method, "reason": am.reason,
        "ambiguous rows": am.n_ambiguous.map(audit.n),
        "with candidate clusters": am.n_with_clusters.map(audit.n),
        "truth within 200 m of a cluster": am.pct_truth_within_200m_of_a_cluster.map(
            lambda v: _f(v, 1, "%")),
        "biggest-cluster guess over 200 m off": am.pct_largest_cluster_guess_over_200m.map(
            lambda v: _f(v, 1, "%"))})) + "\n")

    # failures
    add("## Failure categories\n")
    add("Every row that is not a correct answer gets exactly one category. Rules, highest "
        "priority first: same_street (on and cross normalize to one street); "
        "ambiguous_intersection (abstained); highway_ramp (a highway keyword "
        f"({', '.join(config.HIGHWAY_KEYWORDS)}) appears in either street and the row failed "
        "otherwise); wrong_borough (resolved, but the inferred borough differs from the true "
        "borough); far (resolved, more than 200 m off); no_intersection (both streets matched, no "
        "meeting point); missing_alias; typo_unmatched. The last two are rows where a street found "
        f"no acceptable candidate. missing_alias means the raw string is a different name, not a "
        f"typo: the true segment names within {ALIAS_SNAP_M:.0f} m of the true point are looked "
        f"up, and an unmatched raw street is a different name when its best similarity "
        f"(rapidfuzz token_sort_ratio on cleaned text) to every true name is below "
        f"{ALIAS_SIM_MAX:.0f}. Otherwise it is typo_unmatched. These rules are deterministic "
        "heuristics, not hand labels.\n")
    cc = T["categories"]
    cc = cc[cc.condition == HEADLINE_CONDITION]
    piv = cc.pivot_table(index="category", columns=["split", "method"], values="n",
                         aggfunc="sum")
    piv = piv.reindex(["ok", *CATEGORIES, "not_attempted"]).fillna(0).astype(int)
    piv.columns = [f"{s} {m_}" for s, m_ in piv.columns]
    add("Counts, borough hidden:\n")
    add(audit.md_table(piv.map(audit.n).reset_index()) + "\n")
    fl = T["alias_flag"]
    fl = fl[(fl.condition == HEADLINE_CONDITION) & (fl.method == "baseline")]
    for r in fl.itertuples():
        res_n = int(m[(m.split == r.split) & (m.condition == HEADLINE_CONDITION)
                      & (m.method == "baseline") & (m.truth_borough == "ALL")].n_resolved.iloc[0])
        add(f"- `{r.split}`: {audit.n(r.n_far_over_1km)} of {audit.n(res_n)} resolved rows "
            f"({_f(_p(r.n_far_over_1km, res_n))}%) are more than 1 km from the official point. "
            f"{audit.n(r.n_boundary_rescued)} rows on a borough line were counted as the right "
            "borough because the truth borough is among the chosen intersection's boroughs.")
    add("\nSome official points appear to be far from the streets named in the row, which "
        "points to a bad official point rather than a wrong answer. The far and wrong_borough "
        "examples show on_dist_m and cross_dist_m: the distance from the official point to the "
        "nearest segment of each street the pipeline matched. Large values are evidence that the "
        "official point is off. These rows are NOT excluded from any metric.\n")
    add("Five examples per category (seed 42), borough hidden, baseline method:\n")
    ex = T["examples"]
    for (s, c), sub in ex.groupby(["split", "category"], sort=True):
        add(f"**{s} / {c}**\n")
        e = sub.drop(columns=["split", "category"]).copy()
        for col in ("err_m", "on_dist_m", "cross_dist_m"):
            e[col] = e[col].map(lambda v: _f(v, 0))
        add(audit.md_table(_esc(e)) + "\n")

    # LION gate
    add("## Alternate street names (LION)\n")
    add(f"Rule: if rows meeting the missing_alias rule exceed {LION_GATE_PCT:.0f}% of dev rows "
        "(either condition), pull LION alternate names.\n")
    add(LION_GATE_DECISION + "\n")
    li = meta.get("lion", {"use": bool(getattr(config, "USE_LION_NAMES", False)),
                           "present": False})
    add(f"LION names in use (config.USE_LION_NAMES): **{li['use']}**."
        + (f" Snapshot {li['snapshot']}, LION version {li['version']}, sha256 {li['sha256']}."
           if li.get("present") else " No LION snapshot found under data/raw/lion/.") + "\n")
    for sp in meta["splits"]:
        g = m[(m.split == sp) & (m.condition == HEADLINE_CONDITION) & (m.truth_borough == "ALL")
              ].set_index("method")
        if {"baseline", "cscl_only"} <= set(g.index):
            b_, c_ = g.loc["baseline"], g.loc["cscl_only"]
            add(f"- Effect on `{sp}` (borough hidden), baseline vs CSCL-only: resolved "
                f"{_f(b_.pct_resolved)}% vs {_f(c_.pct_resolved)}%; within 200 m of all rows "
                f"{_f(b_.pct_within_200m_of_all)}% vs {_f(c_.pct_within_200m_of_all)}%.")
    if final:
        add("\nThe table below is computed on the final splits in this run: final-split failure "
            "statistic; not used for any decision.\n")
        lg = T["lion_gate"]
        add("Source: this run (final splits).\n")
    else:
        add("\nThe missing_alias table below is from this tuning run (TUNING numbers, used only "
            "for the gate decision).\n")
        lg = T["lion_gate"]
        add("Source: this run.\n")
    if lg is not None:
        add(audit.md_table(pd.DataFrame({
            "split": lg.split, "condition": lg.condition,
            "missing_alias rows (flag)": lg.n_missing_alias.map(audit.n),
            "of which also highway_ramp": lg.n_highway_ramp_also_alias.map(audit.n),
            "% of rows": lg.pct_missing_alias.map(lambda v: _f(v, 2, "%")),
            "gate exceeded": lg.gate_exceeded})) + "\n")

    # format shift
    add("## Format shift: held-out versus real invalid rows\n")
    add("Held-out valid rows have cleaner, more standardized strings than real invalid rows, so "
        "accuracy on them is an upper bound for the rows we want to recover. Lowercase share = "
        "rows where either street has a lowercase letter. Suffix shares are of rows whose "
        "on-street ends in a recognized long (AVENUE) or short (AVE) suffix. \"Both exact\" = "
        "rows where both streets scored 100 against the official names. Scores for held-out "
        "groups come from the borough-hidden baseline run.\n")
    fs = T["format_shift"]
    add(audit.md_table(pd.DataFrame({
        "group": fs.group, "n": fs.n.map(audit.n),
        "lowercase": fs.pct_lowercase.map(lambda v: _f(v, 1, "%")),
        "long suffix": fs.pct_long_suffix.map(lambda v: _f(v, 1, "%")),
        "short suffix": fs.pct_short_suffix.map(lambda v: _f(v, 1, "%")),
        "both exact": fs.pct_both_exact.map(lambda v: _f(v, 1, "%")),
        "on_score q25": fs.on_score_q25.map(_f), "q50": fs.on_score_q50.map(_f),
        "q75": fs.on_score_q75.map(_f)})) + "\n")

    # invalid pass
    if final:
        ist = T["invalid_status"]
        add("## Real invalid on+cross rows\n")
        add(f"**{NO_GROUND_TRUTH_LABEL}.** These {audit.n(meta['invalid_n'])} rows have no "
            "usable coordinates, so there is nothing to compare against. The table shows what "
            "the pipeline did with them (borough as recorded; fuzzy baseline). Results are "
            "saved in data/interim/ only.\n")
        add(audit.md_table(pd.DataFrame({
            "borough": ist.borough_present, "status": ist.status, "reason": ist.reason,
            "rows": ist.n.map(audit.n), "% of borough group": ist.pct_of_group.map(
                lambda v: _f(v, 1, "%"))})) + "\n")

    # alias provenance
    al = meta.get("alias", {"present": False})
    add("## Alias table provenance\n")
    add("LION names are a separate reference vocabulary, not curated aliases; they are not "
        "counted here.\n")
    if not al.get("present"):
        add("`street_aliases.csv` does not exist yet, so there are no active aliases to audit.\n")
    else:
        add(f"Active aliases: {audit.n(al['n'])}. By source:\n")
        add(audit.md_table(al["by_source"].assign(n=al["by_source"]["n"].map(audit.n))) + "\n")
        if al.get("bad_sources"):
            add(f"Unexpected source values: {al['bad_sources']}.\n")
    rt = al.get("retired", {"present": False})
    if rt.get("present"):
        add(f"Retired aliases: {audit.n(rt['n'])}. By source:\n")
        add(audit.md_table(rt["by_source"].assign(n=rt["by_source"]["n"].map(audit.n))) + "\n")
        add("Aliases were retired when LION names covered the same variant: a curated alias "
            "overrides LION's location-specific names, so keeping it could hide the right "
            "street for some places.\n")
    if al.get("present") or rt.get("present"):
        if al.get("n_in_test") is None:
            add("Example collision ids could not be checked.\n")
        else:
            add("Checked over both the active and the retired file: aliases whose example row "
                f"is in test or era_test: **{al['n_in_test']}** (must be 0). Examples whose "
                f"split disagrees with the stated source: {al['n_source_mismatch']}.\n")

    # limitations
    add("## Limitations\n")
    for s in (
        GROUND_TRUTH_CAVEAT,
        ("Held-out rows are valid, standardized rows. Real invalid rows are messier (more "
        "lowercase, other suffix styles), so real-world accuracy is likely lower than shown."),
        ("Hiding the borough for every row is a stress test. Real invalid rows with a blank "
        "borough may differ from valid rows in other ways too."),
        ("The true borough is the borough of the nearest street segment. Near borough lines it can "
        "differ from the label a person would give."),
        ("On divided roads the pipeline returns a node near the cluster centre; the official point "
        "may sit on either carriageway. Small errors (tens of metres) are expected."),
        ("Failure categories and the missing_alias rule are deterministic heuristics; a row can "
        "fit several categories and only the highest-priority one is shown."),
        ("The test year is partial, and thresholds were tuned on dev and era_dev only. The test "
        "run is meant to happen once."),
        ("Real invalid rows have no ground truth. Their status counts are not an accuracy figure."),
    ):
        add(f"- {s}")
    add("")
    if out.timings:
        add("## Run timings\n")
        add(audit.md_table(pd.DataFrame({
            "run": sorted(out.timings),
            "seconds": [f"{out.timings[k]:.1f}" for k in sorted(out.timings)]})) + "\n")
    return "\n".join(L) + "\n"
