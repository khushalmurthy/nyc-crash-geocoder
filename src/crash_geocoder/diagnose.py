"""Phase 3, step 1: why do real invalid rows with a blank borough fail to resolve?

Looks only at the two largest failure groups from the phase 2 final run on real invalid
on+cross rows (no coordinates, no ground truth):
  no_intersection  the chosen on- and cross-street never meet (closest approach > NEAR_MISS_M)
  multi_location   the street pair meets in several places more than CLUSTER_M apart

Read-only on the phase 2 outputs. Uses `resolve.get_context()` geometry (EPSG:2263 feet) and does
not touch the test or era_test splits (it needs no split at all). Nothing here changes a rule.
Counts are descriptive; categories are a diagnosis, not an accuracy figure.
"""

from __future__ import annotations

import logging
import re

import numpy as np
import pandas as pd
from pyproj import Transformer

from crash_geocoder import candidates as cand
from crash_geocoder import config, db, resolve
from crash_geocoder.evaluate import is_highway

log = logging.getLogger(__name__)

FT_TO_M = 0.3048
CATEGORIES = (
    "highway service road / parallel roadway",
    "ramp / exit / collector-distributor",
    "wrong or swapped name at source",
    "same name in several places",
    "renamed / removed street",
    "data error (cross = on, placeholder)",
    "street ends short of its cross street",   # added: no_intersection, ordinary street, 30-1000 m
    "meets twice a few hundred metres apart",  # added: multi_location, ordinary street, 150 m-1 km
    "wrong official name chosen by the matcher",  # added: hand label only (sample)
    "other",
)
(HWY, RAMP, WRONG, SAME, RENAMED, DATAERR, ENDS_SHORT, TWICE, NAMECHOICE, OTHER) = CATEGORIES
# Service-road words in a raw string, or in a canonical name (`SR` also abbreviates "Sister", so a
# canonical name only counts when SR ends it, optionally before a direction).
SERVICE_RAW_RE = re.compile(r"\b(SERVICE|SVC|SRVC|FRONTAGE|FRNTG|ROADWAY|RDWY|SR)\b")
SERVICE_NAME_RE = re.compile(r"\b(SVC RD|SERVICE RD)\b|\bSR( [NSEW]B?)?$|\bRDWY\b")
SERVICE_STRIP_RE = re.compile(r"\s*\b(OUTER |INNER )?(SVC RD|SERVICE RD|SR|RDWY)\b( [NSEW]B?)?( [NSEW]B?)?$")
RAMP_RE = re.compile(r"\b(RAMP|RAMPS|EXIT|ENTRANCE|COLLECTOR|DISTRIBUTOR|C/D|CD ROAD)\b")
PLACEHOLDER_RE = re.compile(r"^(NULL|NONE|NA|N A|N/A|UNKNOWN|UNK|UNKNOWN STREET|NOT? KNOWN|"
                            r"[0-9 .\-]*|[^A-Z0-9]*)$")


# ------------------------------------------------------------------ inputs
def load_inputs(con, results_path=None, clusters_path=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Failure rows (blank borough; no_intersection or multi_location) with crash year, plus
    the clusters of the multi_location rows. Phase 2 files are only read."""
    results_path = results_path or config.INTERIM_DIR / "eval" / "invalid_oncross_results.parquet"
    clusters_path = clusters_path or config.INTERIM_DIR / "eval" / "invalid_oncross_clusters.parquet"
    r = pd.read_parquet(results_path)
    r = r[(r["borough_present"] == "blank")
          & ((r["status"] == "no_intersection") | (r["reason"] == "multi_location"))].copy()
    r["group"] = np.where(r["status"] == "no_intersection", "no_intersection", "multi_location")
    dates = con.execute("SELECT collision_id, crash_date FROM crashes").df()
    r = r.merge(dates, on="collision_id", how="left")
    r["year"] = pd.to_datetime(r["crash_date"]).dt.year
    cl = pd.read_parquet(clusters_path)
    cl = cl[cl["collision_id"].isin(r.loc[r["group"] == "multi_location", "collision_id"])]
    return r.reset_index(drop=True), cl.reset_index(drop=True)


# ------------------------------------------------------------------ geometry
def closest_approach_ft(ctx: resolve.Context, a: str, b: str) -> float:
    """Smallest distance (feet, EPSG:2263) between any part of name a and any part of name b."""
    A, B = ctx.name(a), ctx.name(b)
    Q, T = (A, B) if len(A.lines) <= len(B.lines) else (B, A)
    _, d = T.tree.query_nearest(Q.lines, return_distance=True, all_matches=False)
    return float(d.min()) if len(d) else float("inf")


def pair_closest_m(ctx: resolve.Context, on_names, cross_names) -> tuple[float, str, str]:
    """Closest approach in metres over all accepted name pairs, with the pair that achieves it."""
    best = (float("inf"), "", "")
    for a in on_names:
        for b in cross_names:
            if a == b or not (ctx.has(a) and ctx.has(b)):
                continue
            d = closest_approach_ft(ctx, a, b) * FT_TO_M
            if d < best[0]:
                best = (d, a, b)
    return best


def cluster_gaps_m(clusters: pd.DataFrame) -> pd.DataFrame:
    """Per collision: number of clusters, nearest-pair gap and farthest-pair gap in metres."""
    if clusters.empty:
        return pd.DataFrame(columns=["collision_id", "n_clusters", "gap_min_m", "gap_max_m"])
    tr = Transformer.from_crs("EPSG:4326", "EPSG:2263", always_xy=True)
    x, y = tr.transform(clusters["longitude"].to_numpy(), clusters["latitude"].to_numpy())
    c = clusters.assign(x=x, y=y)
    out = []
    for cid, g in c.groupby("collision_id", sort=False):
        out.append((cid, *_gaps(g["x"].to_numpy(), g["y"].to_numpy())))
    return pd.DataFrame(out, columns=["collision_id", "n_clusters", "gap_min_m", "gap_max_m"])


def _gaps(x: np.ndarray, y: np.ndarray) -> tuple[int, float, float]:
    n = len(x)
    if n < 2:
        return n, float("nan"), float("nan")
    d = np.hypot(x[:, None] - x[None, :], y[:, None] - y[None, :]) * FT_TO_M
    iu = np.triu_indices(n, 1)
    return n, float(d[iu].min()), float(d[iu].max())


# ------------------------------------------------------------------ features
def _accepted(matches: dict, raw) -> tuple[str, ...]:
    m = matches.get("" if raw is None else str(raw))
    if m is None:
        return ()
    acc, _, _ = cand.resolve_scope(m, None)
    return tuple(c.name for c in acc)


def add_features(rows: pd.DataFrame, clusters: pd.DataFrame, ctx: resolve.Context | None = None
                 ) -> pd.DataFrame:
    """Add geometry and name features to the failure rows (does not categorize)."""
    ctx = ctx or resolve.get_context()
    vocab = ctx.vocab.set_index("name")
    src = vocab["name_source"].to_dict()
    boros = vocab["boroughcodes"].to_dict()
    r = rows.copy()
    matches = cand.match_strings([*r["on_street_name"], *r["cross_street_name"]], ctx.vocab)
    r["on_names"] = [_accepted(matches, s) for s in r["on_street_name"]]
    r["cross_names"] = [_accepted(matches, s) for s in r["cross_street_name"]]

    # closest approach (no_intersection only), cached per unique accepted-name pair
    cache: dict[tuple, tuple] = {}
    d_m, pa, pb = [], [], []
    for g, on, cr in zip(r["group"], r["on_names"], r["cross_names"], strict=True):
        if g != "no_intersection":
            d_m.append(np.nan), pa.append(None), pb.append(None)
            continue
        key = (on, cr)
        if key not in cache:
            cache[key] = pair_closest_m(ctx, on, cr)
        d, a, b = cache[key]
        d_m.append(d), pa.append(a or None), pb.append(b or None)
    r["closest_m"], r["closest_on"], r["closest_cross"] = d_m, pa, pb

    # cluster gaps (multi_location only)
    gaps = cluster_gaps_m(clusters)
    r = r.merge(gaps, on="collision_id", how="left", suffixes=("", "_cl"))
    via = (clusters.assign(v=clusters["via_names"].str.split(";"))
           .explode("v").assign(v=lambda d: d["v"].str.split(" | ", regex=False))
           .groupby("collision_id")["v"].agg(lambda s: tuple(sorted({n for p in s for n in p}))))
    r["via"] = r["collision_id"].map(via)

    def involved(row) -> tuple[str, ...]:
        if row["group"] == "multi_location":
            return tuple(row["via"]) if isinstance(row["via"], tuple) else ()
        return tuple(sorted({*row["on_names"], *row["cross_names"]}))

    r["names_involved"] = r.apply(involved, axis=1)
    r["alt_only_name"] = [any(src.get(n) == "lion_alt" for n in ns) for ns in r["names_involved"]]
    r["lion_primary_only_name"] = [
        any(src.get(n) == "lion_primary" for n in ns) and not any(src.get(n) == "lion_alt" for n in ns)
        for ns in r["names_involved"]]
    r["highway_kw"] = [is_highway(a) or is_highway(b)
                       for a, b in zip(r["on_street_name"], r["cross_street_name"], strict=True)]
    r["highway_kw_match"] = [any(is_highway(n) for n in ns) for ns in r["names_involved"]]

    def shared_borough(on, cr) -> bool:
        so = {c for n in on for c in boros.get(n, ())}
        sc = {c for n in cr for c in boros.get(n, ())}
        return bool(so & sc)

    r["shared_borough"] = [shared_borough(a, b) for a, b in zip(r["on_names"], r["cross_names"],
                                                                strict=True)]
    return r


# ------------------------------------------------------------------ categories
def _norm_raw(s) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9/ ]", " ", str(s).upper())).strip()


def categorize_row(row) -> tuple[str, str]:
    """(category, rule label) for one feature row. Rule label 'unassigned' means hand-check.

    Order matters: data error, ramp, service road / highway, then the geometry rules.
    """
    on, cr = _norm_raw(row["on_street_name"]), _norm_raw(row["cross_street_name"])
    if on == cr or PLACEHOLDER_RE.match(on) or PLACEHOLDER_RE.match(cr):
        return DATAERR, "cross equals on, or placeholder text"
    raw = f"{on} {cr}"
    names = " ".join(row["names_involved"])
    if RAMP_RE.search(raw):  # raw text only: a ramp name that only the matcher chose is a name error
        return RAMP, "ramp / exit / collector-distributor word in the raw string"
    service = SERVICE_RAW_RE.search(raw) or any(SERVICE_NAME_RE.search(n) for n in row["names_involved"])
    highway = row["highway_kw"] or row["highway_kw_match"]
    if row["group"] == "multi_location":
        gap = row["gap_min_m"]
        if service or (highway and gap < 300):
            return HWY, "service-road word, or highway name with clusters < 300 m apart"
        if highway:
            return HWY, "highway name, clusters >= 300 m apart"
        if gap > 1000:
            return SAME, "same pair meets in places > 1 km apart"
        return TWICE, "ordinary streets, clusters 150 m to 1 km apart"
    # no_intersection
    if service or highway:
        return HWY, "service-road word or highway name, never meets"
    if not row["shared_borough"]:
        return WRONG, "the two names share no borough"
    if row["closest_m"] > 1000:
        return WRONG, "closest approach > 1 km"
    return ENDS_SHORT, "ordinary streets, closest approach 30 m to 1 km"


# ------------------------------------------------------------------ fixability (rule potential)
def service_parent_names(name: str, vocab_names: list[str]) -> list[str]:
    """Candidate parent roadways of a service-road name (e.g. CROSS BRONX EXPY SVC RD S ->
    CROSS BRONX EXPY): names that start with what is left after stripping the service-road
    suffix, are not themselves service roads, and carry a highway keyword."""
    if not SERVICE_NAME_RE.search(name):
        return []
    stem = SERVICE_STRIP_RE.sub("", name).strip()
    if not stem:
        return []
    return [n for n in vocab_names if n != name and (n == stem or n.startswith(stem + " "))
            and not SERVICE_NAME_RE.search(n) and is_highway(n)]


def parent_rule_status(ctx: resolve.Context, on_names, cross_names, vocab_names) -> str:
    """Status the pair would get if every service-road name were replaced by its parent roadway(s)
    (the original names stay in the pool). Pure what-if; no rule is applied anywhere."""
    def widen(names):
        out = list(names)
        for n in names:
            out += [p for p in service_parent_names(n, vocab_names) if ctx.has(p)]
        return tuple(dict.fromkeys(out))
    on2, cr2 = widen(on_names), widen(cross_names)
    if (on2, cr2) == (tuple(on_names), tuple(cross_names)):
        return "no parent"
    s = resolve._solve(ctx, None, on2, cr2)
    return s.status if s.status != "ambiguous" else f"ambiguous:{s.reason}"


def add_rule_potential(f: pd.DataFrame, ctx: resolve.Context | None = None) -> pd.DataFrame:
    """What-if columns, for the fixability verdicts (nothing is applied to the pipeline)."""
    ctx = ctx or resolve.get_context()
    names = ctx.vocab["name"].tolist()
    f = f.copy()
    cache: dict[tuple, str] = {}
    out = []
    for g, on, cr in zip(f["group"], f["on_names"], f["cross_names"], strict=True):
        if g != "no_intersection" and g != "multi_location":
            out.append("n/a")
            continue
        has_service = any(SERVICE_NAME_RE.search(n) for n in (*on, *cr))
        if not has_service:
            out.append("no service road")
            continue
        key = (on, cr)
        if key not in cache:
            cache[key] = parent_rule_status(ctx, on, cr, names)
        out.append(cache[key])
    f["parent_whatif"] = out
    d = f["closest_m"]
    f["near_le_100"], f["near_le_300"] = d <= 100, d <= 300
    f["fuzzy_name"] = ((f["on_score"] < 100) | (f["cross_score"] < 100))
    return f


# ------------------------------------------------------------------ sample, hand labels, tables
HAND_LABELS_PATH = config.REPO_ROOT / "src" / "crash_geocoder" / "data" / "phase3_hand_labels.csv"
GROUPS = ("no_intersection", "multi_location")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return float(c - h), float(c + h)


def draw_sample(f: pd.DataFrame, n: int | None = None, seed: int | None = None) -> pd.DataFrame:
    """Fixed-seed sample of n rows per failure group (sorted by collision_id first, so the draw
    does not depend on file row order)."""
    n = n or config.DIAGNOSE_SAMPLE_N
    seed = config.DIAGNOSE_SAMPLE_SEED if seed is None else seed
    f = f.sort_values("collision_id")
    return (f.groupby("group", group_keys=False).sample(n=n, random_state=seed)
            .sort_values(["group", "collision_id"]).reset_index(drop=True))


def apply_hand_labels(sample: pd.DataFrame, labels: pd.DataFrame | None) -> pd.DataFrame:
    """final category = hand label if present, else the rule category. `how` records which."""
    s = sample.copy()
    s["category_rule"] = s["cat"]
    s["category"], s["how"], s["hand_note"] = s["cat"], "rule", ""
    if labels is not None and len(labels):
        m = labels.set_index("collision_id")
        hit = s["collision_id"].isin(m.index)
        s.loc[hit, "category"] = s.loc[hit, "collision_id"].map(m["category"])
        s.loc[hit, "hand_note"] = s.loc[hit, "collision_id"].map(m["note"])
        s.loc[hit, "how"] = "hand"
    bad = set(s["category"]) - set(CATEGORIES)
    if bad:
        raise ValueError(f"unknown categories in hand labels: {bad}")
    return s


def load_hand_labels(path=HAND_LABELS_PATH) -> pd.DataFrame | None:
    return pd.read_csv(path, dtype=str).fillna("") if path.exists() else None


def approach_table(f: pd.DataFrame) -> pd.DataFrame:
    """no_intersection: rows by closest approach bucket (m)."""
    b = config.DIAGNOSE_APPROACH_BUCKETS_M
    d = f.loc[f["group"] == "no_intersection", "closest_m"]
    edges = [*b, np.inf]
    labels = ["30-100 m", "100-300 m", "300 m-1 km", "over 1 km"]  # match DIAGNOSE_APPROACH_BUCKETS_M
    cut = pd.cut(d, edges, labels=labels, right=True, include_lowest=True)
    t = cut.value_counts().reindex(labels).rename("rows").reset_index()
    t.columns = ["closest approach", "rows"]
    t["share_pct"] = (100 * t["rows"] / t["rows"].sum()).round(1)
    t.loc[len(t)] = ["median (m)", round(float(d.median()), 0), np.nan]
    return t


def gap_table(f: pd.DataFrame) -> pd.DataFrame:
    """multi_location: clusters per row and nearest-cluster gap buckets."""
    m = f[f["group"] == "multi_location"]
    gap = m["gap_min_m"]
    short, long_ = config.DIAGNOSE_GAP_SHORT_M, config.DIAGNOSE_GAP_LONG_M
    rows = [
        ("rows", len(m)),
        ("2 clusters", int((m["n_clusters_cl"] == 2).sum())),
        ("3 clusters", int((m["n_clusters_cl"] == 3).sum())),
        ("4 or more clusters", int((m["n_clusters_cl"] >= 4).sum())),
        ("nearest-cluster gap 150-200 m", int(((gap >= 150) & (gap < 200)).sum())),
        (f"nearest-cluster gap under {short} m", int((gap < short).sum())),
        (f"nearest-cluster gap {short} m-1 km", int(((gap >= short) & (gap <= long_)).sum())),
        ("nearest-cluster gap over 1 km", int((gap > long_).sum())),
        ("median nearest-cluster gap (m)", round(float(gap.median()))),
    ]
    t = pd.DataFrame(rows, columns=["measure", "rows"])
    t["share_pct"] = (100 * t["rows"] / len(m)).round(1)
    t.loc[t["measure"].str.startswith("median"), "share_pct"] = np.nan
    t.loc[t["measure"] == "rows", "share_pct"] = 100.0
    return t


def feature_table(f: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for g in GROUPS:
        s = f[f["group"] == g]
        n = len(s)
        rows.append({
            "group": g, "rows": n,
            "highway keyword in raw strings, %": round(100 * s["highway_kw"].mean(), 1),
            "highway keyword in matched names, %": round(100 * s["highway_kw_match"].mean(), 1),
            "involves a LION-alternate-only name, %": round(100 * s["alt_only_name"].mean(), 1),
            "involves a LION-primary-only name (no alternate), %": round(100 * s["lion_primary_only_name"].mean(), 1),
            "involves only CSCL names, %": round(100 * (1 - s["alt_only_name"].mean()
                                                       - s["lion_primary_only_name"].mean()), 1),
            "either string matched by fuzzy step, %": round(100 * s["fuzzy_name"].mean(), 1),
            "lowercase raw string, %": round(100 * (s["on_street_name"].str.islower()
                                                    | s["cross_street_name"].str.islower()).mean(), 1),
        })
    return pd.DataFrame(rows)


def year_table(f: pd.DataFrame) -> pd.DataFrame:
    t = pd.crosstab(f["year"].astype("Int64").astype(str), f["group"])
    t.loc["total"] = t.sum()
    for g in GROUPS:
        t[f"{g}_pct"] = (100 * t[g] / t.loc["total", g]).round(1)
    t = t.loc[[*sorted(i for i in t.index if i != "total"), "total"]]
    return t.reset_index().rename(columns={"year": "crash year"})


def category_table(f: pd.DataFrame, sample: pd.DataFrame) -> pd.DataFrame:
    """Rule categories on the full population; hand-checked categories on the sample, with the
    sample share extrapolated to the group total (Wilson 95% interval)."""
    rows = []
    for g in GROUPS:
        full = f[f["group"] == g]
        smp = sample[sample["group"] == g]
        N, n = len(full), len(smp)
        for c in CATEGORIES:
            k_full = int((full["cat"] == c).sum())
            k = int((smp["category"] == c).sum())
            lo, hi = wilson(k, n)
            rows.append({
                "group": g, "category": c,
                "rule_rows_all": k_full, "rule_share_pct": round(100 * k_full / N, 1),
                "sample_rows": k, "sample_hand_rows": int(((smp["category"] == c) & (smp["how"] == "hand")).sum()),
                "extrapolated_rows": int(round(k / n * N)),
                "extrapolated_low": int(round(lo * N)), "extrapolated_high": int(round(hi * N)),
            })
    return pd.DataFrame(rows)


def examples_table(sample: pd.DataFrame, f: pd.DataFrame | None = None, per: int = 5) -> pd.DataFrame:
    """Up to `per` examples per category. A category the sample lacks is topped up from the full
    population (`how` = population, rule category) so every rule category shows real rows."""
    cols = ["group", "category", "how", "collision_id", "year", "on_street_name", "cross_street_name",
            "on_match", "cross_match", "closest_m", "gap_min_m", "n_clusters_cl", "hand_note"]
    out = []
    for c in CATEGORIES:
        got = sample[sample["category"] == c].head(per)[cols]
        if len(got) < per and f is not None:
            extra = (f[(f["cat"] == c) & ~f["collision_id"].isin(sample["collision_id"])]
                     .sort_values("collision_id").head(per - len(got))
                     .assign(category=c, how="population (rule)", hand_note=""))
            got = pd.concat([got, extra[cols]], ignore_index=True)
        out.append(got)
    return pd.concat(out, ignore_index=True)


def top_pairs(f: pd.DataFrame, top: int = 15) -> pd.DataFrame:
    s = f.assign(pair=[" x ".join(sorted([str(a), str(b)]))
                       for a, b in zip(f["on_match"], f["cross_match"], strict=True)])
    rows = []
    for g in GROUPS:
        x = s[s["group"] == g]
        vc = x["pair"].value_counts()
        for rank, (p, k) in enumerate(vc.head(top).items(), 1):
            rows.append({"group": g, "rank": rank, "pair": p, "rows": int(k),
                         "share_pct": round(100 * k / len(x), 1),
                         "cumulative_pct": round(100 * vc.head(rank).sum() / len(x), 1)})
    return pd.DataFrame(rows)


def concentration(f: pd.DataFrame) -> dict:
    out = {}
    for g in GROUPS:
        x = f[f["group"] == g]
        vc = pd.Series([" x ".join(sorted([str(a), str(b)]))
                        for a, b in zip(x["on_match"], x["cross_match"], strict=True)]).value_counts()
        out[g] = {"unique_pairs": len(vc), "top3": int(vc.head(3).sum()), "top10": int(vc.head(10).sum()),
                  "top50": int(vc.head(50).sum()), "n": len(x)}
    return out


def fixability_table(f: pd.DataFrame) -> pd.DataFrame:
    """What-if counts per failure group and category. Rules are tried in the order listed, and a
    row is credited to the first rule that would place it, so counts do not overlap."""
    mid = config.DIAGNOSE_MIDPOINT_MAX_M
    rows = []
    for g in GROUPS:
        s = f[f["group"] == g]
        left = pd.Series(True, index=s.index)
        if g == "no_intersection":
            rules = [
                ("R-parent: service road -> parent roadway, then intersect",
                 s["parent_whatif"] == "resolved"),
                ("R-near100: accept closest approach <= 100 m as a low-confidence point",
                 s["closest_m"] <= 100),
                ("R-near300: accept closest approach 100-300 m as a low-confidence point",
                 s["closest_m"] <= 300),
            ]
        else:
            rules = [
                ("R-parent: service road -> parent roadway, then intersect", s["parent_whatif"] == "resolved"),
                (f"R-midpoint: two clusters within {mid} m -> midpoint, low confidence",
                 (s["n_clusters_cl"] == 2) & (s["gap_max_m"] <= mid)),
            ]
        for name, mask in rules:
            hit = mask & left
            for c in CATEGORIES:
                k = int((hit & (s["cat"] == c)).sum())
                if k:
                    rows.append({"group": g, "rule": name, "category": c, "rows": k})
            left &= ~mask
        for c in CATEGORIES:
            k = int((left & (s["cat"] == c)).sum())
            if k:
                rows.append({"group": g, "rule": "(no rule found)", "category": c, "rows": k})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ run + report
def build(con=None, results_path=None, clusters_path=None) -> pd.DataFrame:
    """Failure rows with features, rule categories and what-if columns (all rows, no sampling)."""
    con = con or db.connect()
    rows, clusters = load_inputs(con, results_path, clusters_path)
    f = add_features(rows, clusters)
    c = f.apply(categorize_row, axis=1, result_type="expand")
    f["cat"], f["rule"] = c[0], c[1]
    return add_rule_potential(f)


def _md(df: pd.DataFrame, index: bool = False) -> str:
    d = df.reset_index() if index else df
    cols = [str(c) for c in d.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for row in d.itertuples(index=False):
        out.append("| " + " | ".join("" if (isinstance(v, float) and np.isnan(v)) else
                                     (f"{v:,}" if isinstance(v, (int, np.integer)) else str(v))
                                     for v in row) + " |")
    return "\n".join(out)


def run_diagnose(out_dir=None, tables_dir=None, report_path=None) -> dict:
    out_dir = out_dir or config.DIAGNOSE_DIR
    tables_dir = tables_dir or config.REPORTS_DIR / "phase3_tables"
    report_path = report_path or config.REPORTS_DIR / "phase3_diagnosis.md"
    for p in (out_dir, tables_dir):
        p.mkdir(parents=True, exist_ok=True)
    f = build()
    keep = [c for c in f.columns if c not in ("on_names", "cross_names", "names_involved", "via")]
    f[keep].to_parquet(out_dir / "features.parquet", index=False)
    sample = apply_hand_labels(draw_sample(f), load_hand_labels())
    tabs = {
        "diag_no_intersection_approach": approach_table(f),
        "diag_multi_location_gaps": gap_table(f),
        "diag_features": feature_table(f),
        "diag_year_mix": year_table(f),
        "diag_categories": category_table(f, sample),
        "diag_examples": examples_table(sample, f),
        "diag_fixability": fixability_table(f),
        "diag_top_pairs": top_pairs(f),
    }
    for k, t in tabs.items():
        t.to_csv(tables_dir / f"{k}.csv", index=False)
    sample[["group", "collision_id", "year", "on_street_name", "cross_street_name", "on_match",
            "cross_match", "closest_m", "gap_min_m", "gap_max_m", "n_clusters_cl", "category_rule",
            "category", "how", "rule", "hand_note"]].to_csv(tables_dir / "diag_sample.csv", index=False)
    conc = concentration(f)
    extra = {
        "n": {g: int((f["group"] == g).sum()) for g in GROUPS},
        "ramp_in_match_only": int(f.apply(lambda r: bool(re.search(r"\b(EXIT|RAMP|ENTRANCE)\b", " ".join(r["names_involved"])))
                                          and not RAMP_RE.search(_norm_raw(r["on_street_name"] + " " + r["cross_street_name"])),
                                          axis=1).sum()),
        "bare_service_name": int(f.apply(lambda r: any(re.match(r"^[NSEW] (SERVICE|SVC) RD", n)
                                                       for n in r["names_involved"]), axis=1).sum()),
        "bqe_raw": int((f["on_street_name"].str.contains(r"\bB\.? ?Q\.? ?E\b", case=False)
                        | f["cross_street_name"].str.contains(r"\bB\.? ?Q\.? ?E\b", case=False)).sum()),
        "concentration": conc,
        "hand_rows": int((sample["how"] == "hand").sum()),
    }
    report_path.write_text(render_report(f, sample, tabs, extra))
    log.info("wrote %s and %d tables", report_path, len(tabs) + 1)
    return {"features": f, "sample": sample, "tables": tabs, "extra": extra}


def render_report(f, sample, tabs, extra) -> str:
    n = extra["n"]
    cat = tabs["diag_categories"]
    fx = tabs["diag_fixability"]

    def fx_rows(g, rule_prefix):
        s = fx[(fx["group"] == g) & fx["rule"].str.startswith(rule_prefix)]
        return int(s["rows"].sum())

    ni, ml = n["no_intersection"], n["multi_location"]
    nf = tabs["diag_features"].set_index("group")
    conc = extra["concentration"]
    fixable_ni = fx_rows("no_intersection", "R-")
    fixable_ml = fx_rows("multi_location", "R-")
    lines = [
        "# Phase 3 diagnosis: why real invalid rows fail to resolve",
        "",
        "Scope: real invalid crash rows (no usable coordinates) that name both an on-street and a "
        "cross-street, have a blank borough, and ended in one of the two largest failure groups of "
        f"the phase 2 final run: `no_intersection` ({ni:,} rows, the two streets never meet) and "
        f"`multi_location` ({ml:,} rows, the streets meet in several places more than 150 m apart). "
        "These rows have no ground truth, so everything below is a count and a diagnosis, not an "
        "accuracy figure. Nothing was changed in the geocoder.",
        "",
        "One caution about all of it: a row has no coordinates in the first place often because the "
        "city's own geocoder also could not place it. These rows are therefore harder than the "
        "held-out rows, in the same ways (ambiguous plazas, service roads, bridge approaches).",
        "",
        "## 1. What the failures look like",
        "",
        "### Never meet (no_intersection)",
        "",
        "Closest approach between the chosen on-street and cross-street geometry, over all accepted "
        "name pairs (the pipeline only accepts a near miss within 30 m).",
        "",
        _md(tabs["diag_no_intersection_approach"]),
        "",
        "### Meet in several places (multi_location)",
        "",
        _md(tabs["diag_multi_location_gaps"]),
        "",
        "### Name and string features",
        "",
        _md(tabs["diag_features"]),
        "",
        "A LION-alternate-only name is a name that CSCL does not carry on any segment and only LION "
        "lists as an alternate. For `multi_location` the names are those on the clusters.",
        "",
        "### Crash year",
        "",
        _md(tabs["diag_year_mix"]),
        "",
        "### The same few pairs repeat",
        "",
        f"`multi_location`: {conc['multi_location']['unique_pairs']:,} distinct street pairs cover "
        f"{ml:,} rows. The top 3 pairs hold {conc['multi_location']['top3']:,} rows "
        f"({100 * conc['multi_location']['top3'] / ml:.0f}%), the top 10 hold "
        f"{100 * conc['multi_location']['top10'] / ml:.0f}%, the top 50 hold "
        f"{100 * conc['multi_location']['top50'] / ml:.0f}%. "
        f"`no_intersection`: {conc['no_intersection']['unique_pairs']:,} distinct pairs; the top 10 "
        f"hold {100 * conc['no_intersection']['top10'] / ni:.0f}%, the top 50 hold "
        f"{100 * conc['no_intersection']['top50'] / ni:.0f}%.",
        "",
        _md(tabs["diag_top_pairs"]),
        "",
        "## 2. Categorized sample",
        "",
        f"Fixed seed {config.DIAGNOSE_SAMPLE_SEED}, {config.DIAGNOSE_SAMPLE_N} rows per group "
        f"(200 total), drawn after sorting by `collision_id`. Every row got a rule category; the rules "
        f"are applied to all {ni + ml:,} rows, so the 'rule' columns are full-population counts. I "
        f"then read all 200 sampled rows. {extra['hand_rows']} were re-labelled by hand "
        "(a wrong official name picked by the matcher; the reasons are in `diag_sample.csv`, column "
        "`hand_note`). The other rows were checked and the rule label kept. Extrapolated rows = sample "
        "share x group total, with a 95% Wilson interval. Hand labels are my judgement from the "
        "strings and the CSCL geometry, not an external source.",
        "",
        "Rules, in the order applied:",
        "1. data error: cross equals on, or a placeholder or empty string;",
        "2. ramp / exit / collector-distributor: such a word is in the raw string;",
        "3. highway service road / parallel roadway: a service-road word in the raw string or the "
        "matched name, or a highway keyword (`config.HIGHWAY_KEYWORDS`) in the raw or matched name "
        "(for `multi_location` with a nearest gap under 300 m, or a service-road word; "
        "highway names with larger gaps also go here);",
        "4. same name in several places: `multi_location`, ordinary streets, gap over 1 km;",
        "5. wrong or swapped name at source: `no_intersection`, ordinary streets, the two names "
        "share no borough or the closest approach is over 1 km;",
        "6. added: street ends short of its cross street: `no_intersection`, ordinary streets, "
        "closest approach 30 m to 1 km, names share a borough;",
        "7. added: meets twice a few hundred metres apart: `multi_location`, ordinary streets, "
        "gap 150 m to 1 km;",
        "8. added, hand label only: wrong official name chosen by the matcher.",
        "",
        "`renamed / removed street` cannot be isolated: the centerline is a current snapshot, so a "
        "street that was renamed or demapped after the crash looks like 'street ends short' or "
        "'wrong name'. No sampled row could be confirmed as renamed or removed. The 2012-2016 "
        "crashes make up most of both groups (see the year table), so some share of the 'street ends "
        "short' rows is probably old geometry, but this cannot be measured here.",
        "",
        _md(cat),
        "",
        "### Five examples per category",
        "",
        _md(tabs["diag_examples"][["group", "category", "how", "on_street_name", "cross_street_name",
                                   "on_match", "cross_match", "closest_m", "gap_min_m", "hand_note"]]
            .assign(closest_m=lambda d: d["closest_m"].round(0),
                    gap_min_m=lambda d: d["gap_min_m"].round(0))),
        "",
        "## 3. What can be fixed, and how",
        "",
        "What-if counts, in the full population. No rule is implemented. Each row is credited to the "
        "first rule that would place it, so counts do not overlap. A rule that adds a "
        "low-confidence point still has to be tested on `dev` and `era_dev`: how far is the point "
        "from the truth when the answer is known?",
        "",
        _md(fx),
        "",
        "Verdicts:",
        "",
        "| Category | Verdict | Rule or reason |",
        "|---|---|---|",
        "| highway service road / parallel roadway (`no_intersection`) | partly fixable by a rule | "
        "Replace a service-road name (`SVC RD`, `SERVICE RD`, `SR`) by its parent roadway "
        "(`CROSS BRONX EXPY SVC RD S` -> `CROSS BRONX EXPY`) and intersect again; rows the "
        "what-if resolves are in the first rule row above. The remainder are highway-to-highway "
        "interchanges and bridge approaches with no shared node; a low-confidence point at the "
        "closest approach (within 300 m) covers some of them. |",
        "| highway service road / parallel roadway (`multi_location`) | partly fixable by a rule | "
        "Two roadways on each side of a highway meet the cross street at two points. If the two clusters are "
        "under 400 m apart, return their midpoint with a low-confidence flag (at most 200 m from "
        "either). Not a true location: only valid for finding the area. |",
        "| ramp / exit / collector-distributor | not fixable | the raw string names a ramp that has no "
        "official name in the vocabulary, or the geometry has no shared node. A few rows only. |",
        "| wrong or swapped name at source | not fixable by a rule; a name-choice model helps only "
        "where the matcher chose wrongly | Two names that share no borough or are over 1 km apart "
        "cannot be a real intersection; the source string is wrong. Fuzzy matches among them "
        "(share in the table) are the only place a reranker could change anything. |",
        "| same name in several places | not fixable | Same two names truly meet in places over 1 km "
        "apart. Without a borough or an address there is no way to choose. Keep refusing to guess. |",
        "| street ends short of its cross street | fixable by a rule (low confidence) | Accept the "
        "closest approach as a point when it is within 100 m (then 300 m) and no other pair "
        "competes; the pipeline already does this at 30 m (`NEAR_MISS_M`). Needs a dev test to set the "
        "radius. |",
        "| meets twice a few hundred metres apart | partly fixable (low confidence) | The same "
        "midpoint rule as for highways; real choice between plaza arms or divided roads, so a point "
        "is only a neighbourhood. A short curated list of the top pairs (the table above) would fix "
        "the largest group but it is hand work. |",
        "| wrong official name chosen by the matcher | fixable only by a name-choice model "
        "(or by two small rules) | Two small rules cover part of it: (a) an alias for `B Q E`, "
        f"{extra['bqe_raw']} raw rows in both groups; (b) do not choose a name containing `EXIT`, "
        f"`RAMP` or `ENTRANCE` when the raw string has none, {extra['ramp_in_match_only']} rows. "
        f"{extra['bare_service_name']} rows are matched to a bare `E/N/S/W SERVICE RD` with no "
        "parent. The rest are a real name-choice problem. |",
        "| data error | not fixable | none of 200 sampled rows; the rule fired on 0 rows in the full set. |",
        "| renamed / removed street | unknown | Needs historical centerlines. |",
        "",
        "### Headroom for a reranker",
        "",
        f"A name-choice model can only change rows where a fuzzy step chose the name: "
        f"{nf.loc['no_intersection', 'either string matched by fuzzy step, %']}% of "
        f"`no_intersection` rows ({int(round(ni * nf.loc['no_intersection', 'either string matched by fuzzy step, %'] / 100)):,}) "
        f"and {nf.loc['multi_location', 'either string matched by fuzzy step, %']}% of `multi_location` rows. "
        f"In the sample, {int((sample['category'] == NAMECHOICE).sum())} of 200 rows were visibly "
        "a wrong name pick. Most of the failures in both groups are geometric, not name choice.",
        "",
        "Totals from the what-if (upper bounds, low-confidence points, not tested against truth): "
        f"{fixable_ni:,} of {ni:,} `no_intersection` rows and {fixable_ml:,} of {ml:,} "
        "`multi_location` rows would receive a point or a flagged midpoint.",
    ]
    return "\n".join(lines) + "\n"
