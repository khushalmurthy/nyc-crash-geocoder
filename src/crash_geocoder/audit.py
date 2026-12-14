"""Coordinate audit over the deduped `crashes` view. All aggregation is DuckDB SQL."""

import logging
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pandas as pd

from crash_geocoder import config, db

log = logging.getLogger(__name__)

STATUSES = ("null", "zero", "out_of_bounds", "valid")
PRESENCE = ("on+cross", "on_only", "cross_only", "off_only", "none")
STATUS_ORDER = "CASE status " + " ".join(f"WHEN '{v}' THEN {i}" for i, v in enumerate(STATUSES)) + " END"
PRESENCE_ORDER = ("CASE presence " + " ".join(f"WHEN '{v}' THEN {i}" for i, v in enumerate(PRESENCE))
                  + " END")
PHRASE = "potentially recoverable by intersection"


# ---------------------------------------------------------------- SQL expressions (one place)
def status_sql(lat: str = "latitude", lon: str = "longitude", bbox=config.NYC_BBOX) -> str:
    """Exclusive status, evaluated in order: null, zero, out_of_bounds, valid."""
    min_lon, min_lat, max_lon, max_lat = bbox
    return (
        f"CASE WHEN {lat} IS NULL OR {lon} IS NULL THEN 'null' "
        f"WHEN {lat} = 0 OR {lon} = 0 THEN 'zero' "
        f"WHEN {lon} < {min_lon!r} OR {lon} > {max_lon!r} "
        f"OR {lat} < {min_lat!r} OR {lat} > {max_lat!r} THEN 'out_of_bounds' "
        "ELSE 'valid' END"
    )


def _has(col: str) -> str:
    return f"(LENGTH(TRIM(COALESCE({col}, ''))) > 0)"


def presence_sql(on: str = "on_street_name", cross: str = "cross_street_name",
                 off: str = "off_street_name") -> str:
    o, c, f = _has(on), _has(cross), _has(off)
    return (
        f"CASE WHEN {o} AND {c} THEN 'on+cross' "
        f"WHEN {o} THEN 'on_only' "
        f"WHEN {c} THEN 'cross_only' "
        f"WHEN {f} THEN 'off_only' "
        "ELSE 'none' END"
    )


def highway_sql(col: str = "on_street_name", keywords=config.HIGHWAY_KEYWORDS) -> str:
    alt = "|".join(keywords)
    return (f"COALESCE(regexp_matches(UPPER({col}), '(^|[^A-Z0-9])({alt})([^A-Z0-9]|$)'), false)")


def borough_sql(col: str = "borough") -> str:
    return f"CASE WHEN LENGTH(TRIM(COALESCE({col}, ''))) = 0 THEN '(blank)' ELSE TRIM({col}) END"


def _create_base_view(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW audit_rows AS
        SELECT *, {status_sql()} AS status, {presence_sql()} AS presence,
               {borough_sql()} AS borough_label, year(crash_date) AS yr,
               {highway_sql()} AS is_highway,
               (status <> 'valid') AS invalid
        FROM crashes""")


# ---------------------------------------------------------------- formatting helpers
def n(x) -> str:
    return f"{int(x):,}"


def pct(num, den) -> str:
    return f"{100 * num / den:.1f}%" if den else "n/a"


def md_table(df: pd.DataFrame) -> str:
    head = "| " + " | ".join(map(str, df.columns)) + " |"
    sep = "|" + "|".join("---" for _ in df.columns) + "|"
    rows = ["| " + " | ".join(map(str, r)) + " |" for r in df.itertuples(index=False)]
    return "\n".join([head, sep, *rows])


def git_commit() -> str:
    try:
        cwd = config.REPO_ROOT
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cwd, capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", ".", ":(exclude)reports"], cwd=cwd, capture_output=True,
                               text=True, check=True).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _fmt_ts(ts: str) -> str:
    try:
        return datetime.strptime(ts, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%d %H:%M:%S UTC")
    except ValueError:
        return ts


def pull_info(manifest: list[dict]) -> dict:
    crashes = [m for m in manifest if m.get("dataset") == config.CRASHES_ID]
    bulk = [m for m in crashes if m.get("mode") == "bulk"]
    inc = [m for m in crashes if m.get("mode") == "incremental"]
    return {
        "bulk_ts": _fmt_ts(max(m["pull_ts"] for m in bulk)) if bulk else "none",
        "bulk_rows": max(bulk, key=lambda m: m["pull_ts"])["rows"] if bulk else None,
        "inc_ts": _fmt_ts(max(m["pull_ts"] for m in inc)) if inc else "none",
        "lookback_days": inc[-1].get("lookback_days", config.LOOKBACK_DAYS) if inc else
        config.LOOKBACK_DAYS,
    }


# ---------------------------------------------------------------- tables
def compute_tables(con: duckdb.DuckDBPyConnection) -> dict[str, pd.DataFrame]:
    _create_base_view(con)
    q = lambda sql: con.execute(sql).df()
    t: dict[str, pd.DataFrame] = {}
    t["overall"] = q(f"SELECT status, COUNT(*) AS n FROM audit_rows GROUP BY status ORDER BY {STATUS_ORDER}")
    t["by_borough"] = q("""
        SELECT borough_label AS borough, COUNT(*) AS total, SUM(invalid::INT) AS invalid,
               SUM((status='null')::INT) AS null_n, SUM((status='zero')::INT) AS zero_n,
               SUM((status='out_of_bounds')::INT) AS out_of_bounds_n
        FROM audit_rows GROUP BY 1 ORDER BY (borough_label = '(blank)'), total DESC, borough_label""")
    t["by_year"] = q("""
        SELECT yr AS year, COUNT(*) AS total, SUM(invalid::INT) AS invalid
        FROM audit_rows GROUP BY 1 ORDER BY 1""")
    t["borough_year"] = q("""
        SELECT borough_label AS borough, yr AS year, COUNT(*) AS total, SUM(invalid::INT) AS invalid
        FROM audit_rows GROUP BY 1, 2 ORDER BY 1, 2""")
    t["presence"] = q(f"""
        SELECT invalid, presence, COUNT(*) AS n FROM audit_rows GROUP BY 1, 2
        ORDER BY invalid, {PRESENCE_ORDER}""")
    t["severity"] = q("""
        SELECT invalid, COUNT(*) AS total,
          SUM((COALESCE(number_of_persons_injured,0) >= 1)::INT) AS injured,
          SUM((COALESCE(number_of_persons_killed,0) >= 1)::INT) AS killed,
          SUM((COALESCE(number_of_pedestrians_injured,0) + COALESCE(number_of_pedestrians_killed,0)
               >= 1)::INT) AS ped,
          SUM((COALESCE(number_of_cyclist_injured,0) + COALESCE(number_of_cyclist_killed,0)
               >= 1)::INT) AS cyclist,
          SUM(COALESCE(number_of_persons_killed,0)) AS persons_killed
        FROM audit_rows GROUP BY 1 ORDER BY invalid""")
    t["highway"] = q("""
        SELECT invalid, COUNT(*) AS total, SUM(is_highway::INT) AS highway
        FROM audit_rows GROUP BY 1 ORDER BY invalid""")
    t["top_on_street"] = q("""
        SELECT UPPER(TRIM(on_street_name)) AS on_street_name, COUNT(*) AS n
        FROM audit_rows WHERE invalid AND LENGTH(TRIM(COALESCE(on_street_name,''))) > 0
        GROUP BY 1 ORDER BY n DESC, 1 LIMIT 25""")
    t["early_named_borough"] = q("""
        SELECT COUNT(*) AS named_total, COALESCE(SUM(invalid::INT), 0) AS named_invalid
        FROM audit_rows WHERE yr BETWEEN 2012 AND 2015 AND borough_label <> '(blank)'""")
    t["examples"] = q(f"""
        SELECT collision_id, CAST(crash_date AS VARCHAR) AS crash_date, borough, on_street_name, cross_street_name,
               off_street_name, latitude, longitude
        FROM (SELECT * FROM audit_rows WHERE invalid ORDER BY collision_id)
        USING SAMPLE reservoir(10 ROWS) REPEATABLE ({config.AUDIT_SAMPLE_SEED})
        ORDER BY collision_id""")
    return t


def meta_from_con(con: duckdb.DuckDBPyConnection, manifest: list[dict]) -> dict:
    total, dmin, dmax = con.execute(
        "SELECT COUNT(*), MIN(crash_date), MAX(crash_date) FROM crashes").fetchone()
    return {"rows": total, "date_min": dmin, "date_max": dmax, **pull_info(manifest),
            "commit": git_commit(), "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")}


# ---------------------------------------------------------------- diagnostic
def distance_diagnostic(con: duckdb.DuckDBPyConnection, root: Path = config.RAW_DIR) -> dict:
    """Distance of a sample of valid points to the nearest CSCL segment (EPSG:2263, feet->m)."""
    import geopandas as gpd

    t0 = time.time()
    pts = con.execute(f"""
        SELECT collision_id, latitude, longitude FROM
          (SELECT * FROM audit_rows WHERE status = 'valid' ORDER BY collision_id)
        USING SAMPLE reservoir({config.AUDIT_DIAG_SAMPLE} ROWS) REPEATABLE ({config.AUDIT_SAMPLE_SEED})
        """).df()
    g = gpd.GeoDataFrame(pts, geometry=gpd.points_from_xy(pts.longitude, pts.latitude),
                         crs="EPSG:4326").to_crs(2263)
    cl = db.load_centerline(root)[["geometry"]].to_crs(2263)
    j = gpd.sjoin_nearest(g, cl, how="left", distance_col="dist_ft")
    d = j.groupby(level=0)["dist_ft"].min() * 0.3048  # ties duplicate rows; keep one per point
    out = {
        "sample": len(d),
        "far_pct": float((d > config.SUSPECT_DISTANCE_M).mean() * 100),
        "far_n": int((d > config.SUSPECT_DISTANCE_M).sum()),
        "median_m": float(d.median()),
        "p95_m": float(d.quantile(0.95)),
    }
    log.info("distance diagnostic: %d points in %.1fs", out["sample"], time.time() - t0)
    return out


# ---------------------------------------------------------------- report
def _get(df: pd.DataFrame, key: str, val, col: str) -> int:
    r = df[df[key] == val]
    return int(r[col].iloc[0]) if len(r) else 0


def render_report(t: dict[str, pd.DataFrame], meta: dict, diag: dict | None) -> str:
    L: list[str] = []
    add = L.append
    ov = t["overall"].set_index("status")["n"].to_dict()
    total = sum(ov.values())
    inv = total - ov.get("valid", 0)
    inv_pct = 100 * inv / total if total else 0.0
    min_lon, min_lat, max_lon, max_lat = config.NYC_BBOX

    add("# Crash coordinate audit\n")
    add(f"- Generated: {meta['generated']}")
    add(f"- Git commit: {meta['commit']}")
    add(f"- Dataset: NYC Open Data Motor Vehicle Collisions - Crashes (`{config.CRASHES_ID}`)")
    add(f"- Data pulled: latest bulk {meta['bulk_ts']}; latest incremental {meta['inc_ts']}")
    add(f"- Rows (one per collision_id): {n(meta['rows'])}")
    add(f"- Crash date range: {meta['date_min']} to {meta['date_max']}")
    add(f"- NYC bounding box (lon/lat): {min_lon}, {min_lat} to {max_lon}, {max_lat}. Source: the "
        f"extent of the official NYC street centerline file (`{config.CENTERLINE_ID}`), not padded.\n")

    # 2 summary
    pres = t["presence"]
    inv_p = pres[pres.invalid]
    both = _get(inv_p, "presence", "on+cross", "n")
    match = "does match" if abs(inv_pct - 11) <= 1.0 else "does not match"
    add("## Summary\n")
    add(f"- {n(inv)} of {n(total)} crashes ({inv_pct:.1f}%) have no usable coordinates (null, "
        "zero or outside the bounding box).")
    add(f"- CLAUDE.md says about 11%. Measured {inv_pct:.1f}%, so the claim {match}.")
    add(f"- {n(both)} invalid crashes ({pct(both, inv)} of invalid) name both an on-street and a "
        f"cross-street and are **{PHRASE}**.")
    bb = t["by_borough"]
    blank = bb[bb.borough == "(blank)"]
    if len(blank):
        add(f"- {pct(int(blank.invalid.iloc[0]), inv)} of invalid crashes have a blank borough.")
    if diag:
        add(f"- Distance check: {n(diag['far_n'])} of {n(diag['sample'])} sampled valid points "
            f"({diag['far_pct']:.1f}%) lie more than {config.SUSPECT_DISTANCE_M} m from the "
            f"nearest street (median {diag['median_m']:.1f} m).")
    yb = t["by_year"].dropna(subset=["year"])
    periods = []
    for lo, hi in ((2012, 2016), (2017, 2024), (2025, 2026)):
        sub = yb[(yb.year >= lo) & (yb.year <= hi)]
        periods.append(f"{lo}-{hi}: {pct(sub.invalid.sum(), sub.total.sum())}")
    add("- Invalid share by period shows a step change, "
        + "; ".join(periods) + ". No cause is claimed here.\n")

    # 3 overall
    add("## Overall\n")
    add("How many crashes fall into each coordinate status (checked in this order).\n")
    df = pd.DataFrame({"status": list(STATUSES),
                       "crashes": [n(ov.get(s, 0)) for s in STATUSES],
                       "share": [pct(ov.get(s, 0), total) for s in STATUSES]})
    add(md_table(df) + "\n")

    # 4 borough
    add("## By borough\n")
    add("Crash counts and invalid coordinates for each borough value.\n")
    df = pd.DataFrame({
        "borough": bb.borough, "total": bb.total.map(n), "invalid": bb.invalid.map(n),
        "% invalid": [pct(a, b) for a, b in zip(bb.invalid, bb.total, strict=True)],
        "null": bb.null_n.map(n), "zero": bb.zero_n.map(n),
        "out_of_bounds": bb.out_of_bounds_n.map(n)})
    add(md_table(df) + "\n")
    if len(blank):
        b_inv, b_tot = int(blank.invalid.iloc[0]), int(blank.total.iloc[0])
        common = b_tot and b_inv / max(inv, 1) > 0.5
        if common:
            add(f"A blank borough is common among invalid rows: {pct(b_inv, inv)} of invalid rows "
                f"({n(b_inv)}) have one, versus {pct(b_tot - b_inv, total - inv)} of valid rows.\n")
        else:
            add(f"A blank borough is not the main pattern: {pct(b_inv, inv)} of invalid rows "
                f"have one, versus {pct(b_tot - b_inv, total - inv)} of valid rows.\n")

    en = t["early_named_borough"]
    if len(en):
        add(f"In 2012-2015, only {n(en.named_invalid.iloc[0] or 0)} of "
            f"{n(en.named_total.iloc[0])} rows with a named borough lack usable coordinates. "
            "This suggests the borough field is usually filled in from the location, so most "
            "invalid rows have no borough. That matters for phase 2: candidate matching often "
            "cannot be restricted to a borough.\n")

    # 5 year
    by = t["by_year"].dropna(subset=["year"])
    ymax = int(by.year.max()) if len(by) else None
    labels = []
    for y in by.year.astype(int):
        if y == 2012:
            labels.append("2012 (partial, starts 2012-07-01)")
        elif y == ymax:
            labels.append(f"{y} (partial, to {meta['date_max']})")
        else:
            labels.append(str(y))
    add("## By year\n")
    add("How the invalid share changes over time; partial years are marked.\n")
    df = pd.DataFrame({"year": labels, "total": by.total.map(n), "invalid": by.invalid.map(n),
                       "% invalid": [pct(a, b) for a, b in zip(by.invalid, by.total, strict=True)]})
    add(md_table(df) + "\n")

    # 6 borough x year
    add("## Borough by year\n")
    add("Percent of crashes with invalid coordinates, by borough (rows) and year (columns).\n")
    by_ = t["borough_year"].dropna(subset=["year"]).copy()
    by_["p"] = 100 * by_.invalid / by_.total
    pv = by_.pivot(index="borough", columns="year", values="p")
    order = [b for b in bb.borough if b in pv.index]
    pv = pv.reindex(order)
    pv.columns = [str(int(c)) for c in pv.columns]
    pv = pv.map(lambda v: "" if pd.isna(v) else f"{v:.1f}%").reset_index()
    add(md_table(pv) + "\n")

    # 7 presence
    add("## Invalid rows by street presence\n")
    add("Which street-name fields are filled in for crashes with invalid coordinates.\n")
    add(f"{n(both)} invalid crashes ({pct(both, inv)} of invalid) name both an on-street and a "
        f"cross-street and are **{PHRASE}**.\n")
    oa = _get(inv_p, "presence", "off_only", "n")
    add(f"{n(oa)} invalid crashes ({pct(oa, inv)}) are `off_only`: they hold a house-number "
        "address in `off_street_name` with no on-street or cross-street. This project does not "
        "geocode addresses yet.\n")
    add("In this dataset the off-street field never appears together with an on-street or "
        "cross-street.\n")
    val_p = pres[~pres.invalid]
    vt = int(val_p.n.sum())
    df = pd.DataFrame({
        "street fields": list(PRESENCE),
        "invalid": [n(_get(inv_p, "presence", p, "n")) for p in PRESENCE],
        "% of invalid": [pct(_get(inv_p, "presence", p, "n"), inv) for p in PRESENCE],
        "valid (comparison)": [n(_get(val_p, "presence", p, "n")) for p in PRESENCE],
        "% of valid": [pct(_get(val_p, "presence", p, "n"), vt) for p in PRESENCE]})
    add(md_table(df) + "\n")

    # 8 severity
    add("## Severity\n")
    add("Share of crashes with injuries or deaths, for invalid versus valid coordinates.\n")
    sv = t["severity"].set_index("invalid")
    cols = {"injured": "% with 1+ person injured", "killed": "crashes with 1+ person killed, per 1,000",
            "ped": "% with 1+ pedestrian injured or killed",
            "cyclist": "% with 1+ cyclist injured or killed"}
    rows = []
    for flag, name in ((True, "invalid"), (False, "valid")):
        if flag in sv.index:
            r = sv.loc[flag]
            rows.append({"rows": name, "total": n(r.total),
                         **{v: (f"{1000 * r[k] / r.total:.2f}" if k == "killed" else pct(r[k], r.total))
                           for k, v in cols.items()},
                         "persons killed": n(r.persons_killed)})
    add(md_table(pd.DataFrame(rows)) + "\n")
    if True in sv.index and False in sv.index:
        a, b = sv.loc[True], sv.loc[False]
        def cmp(k):
            return "higher" if a[k] / a.total > b[k] / b.total else "lower"

        add(f"Invalid rows hold {n(a.persons_killed)} recorded deaths. Crashes with a death are "
            f"{'more' if cmp('killed') == 'higher' else 'less'} common among invalid rows "
            f"({1000 * a.killed / a.total:.2f} vs {1000 * b.killed / b.total:.2f} per 1,000), "
            f"while invalid rows have {cmp('ped')} shares of pedestrian injury or death crashes "
            f"({pct(a.ped, a.total)} vs {pct(b.ped, b.total)}) and {cmp('cyclist')} shares of "
            f"cyclist injury or death crashes ({pct(a.cyclist, a.total)} vs "
            f"{pct(b.cyclist, b.total)}) than valid rows. Hotspot maps that drop invalid rows "
            "leave out these crashes and deaths.\n")

    # 9 highway
    add("## Road-type hint\n")
    add("Share of crashes whose on-street name contains a highway-style word "
        f"({', '.join(config.HIGHWAY_KEYWORDS)}); this is a rough keyword proxy, not a road "
        "classification.\n")
    hw = t["highway"].set_index("invalid")
    rows = []
    for flag, name in ((True, "invalid"), (False, "valid")):
        if flag in hw.index:
            rows.append({"rows": name, "total": n(hw.loc[flag].total),
                         "keyword match": n(hw.loc[flag].highway),
                         "%": pct(hw.loc[flag].highway, hw.loc[flag].total)})
    add(md_table(pd.DataFrame(rows)) + "\n")

    # 10 top streets
    add("## Top 25 on-street names among invalid rows\n")
    add("The most frequent raw on-street values for crashes with invalid coordinates. Grouping "
        "used TRIM and UPPER only, so spelling variants are counted separately.\n")
    ts = t["top_on_street"]
    add(md_table(pd.DataFrame({"on_street_name": ts.on_street_name, "crashes": ts.n.map(n)}))
        + "\n")

    # 11 examples
    add("## Example invalid rows\n")
    add("Ten randomly chosen invalid rows (reproducible, seed "
        f"{config.AUDIT_SAMPLE_SEED}).\n")
    ex = t["examples"].astype(object).fillna("").astype(str)
    add(md_table(ex) + "\n")

    # 12 diagnostic
    add("## Diagnostic: valid rows far from any street\n")
    if diag:
        add(f"From a reproducible random sample of {n(diag['sample'])} valid rows, "
            f"{diag['far_pct']:.1f}% ({n(diag['far_n'])}) lie farther than "
            f"{config.SUSPECT_DISTANCE_M} m from the nearest street centerline. Median distance "
            f"{diag['median_m']:.1f} m; 95th percentile {diag['p95_m']:.1f} m. Distances use "
            f"both layers in EPSG:2263, feet converted to meters (x0.3048).\n")
        add("These points have coordinates but may be misplaced (outside NYC but inside the "
            "bounding box, or snapped wrong). They are NOT reclassified. Phase 2 may revisit "
            "them.\n")
    else:
        add("Not run.\n")

    # 13 limitations
    add("## Limitations\n")
    add("- The bounding box is a rectangle, not the city boundary. Points in New Jersey or the "
        "water can sit inside it and count as valid; the distance diagnostic above points at "
        "this.")
    add("- The highway keyword match is a proxy and misses unnamed or oddly spelled roads.")
    add("- Blank-borough rows appear in the borough tables as (blank), but per-borough rates "
        "miss them, so true per-borough invalid rates are understated by an unknown amount.")
    add(f"- Data freshness: bulk pull {meta['bulk_ts']}, latest incremental {meta['inc_ts']}. "
        "Later edits upstream are not reflected.")
    add(f"- Incremental pulls only re-read the last {meta['lookback_days']} days of crash dates, "
        "so edits to older crashes are missed until a full refresh.")
    add("- The label \"potentially recoverable by intersection\" means only that both street "
        "names are present; matching them to official streets may still fail.")
    return "\n".join(L) + "\n"


def write_csvs(t: dict[str, pd.DataFrame], diag: dict | None, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    frames = dict(t)
    if diag:
        frames["diagnostic"] = pd.DataFrame([diag])
    paths = []
    for name, df in frames.items():
        p = out / f"{name}.csv"
        df.to_csv(p, index=False)
        paths.append(p)
    return paths


def run_audit(root: Path = config.RAW_DIR, reports: Path = config.REPORTS_DIR,
              out: Path | None = None) -> Path:
    import json

    t0 = time.time()
    con = db.connect(root)
    manifest = json.loads((root / "_manifest.json").read_text())
    tables = compute_tables(con)
    diag = distance_diagnostic(con, root)
    meta = meta_from_con(con, manifest)
    text = render_report(tables, meta, diag)
    assert not re.search(r"(?<!potentially )recoverable", text, re.IGNORECASE), "wording rule violated"
    if out is None:
        reports.mkdir(parents=True, exist_ok=True)
        write_csvs(tables, diag, reports / "audit_tables")
        path = reports / "audit.md"
    else:  # preview: leave reports/ untouched
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    log.info("audit written to %s in %.1fs", path, time.time() - t0)
    return path
