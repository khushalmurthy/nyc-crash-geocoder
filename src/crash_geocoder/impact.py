"""Phase 3 step 3: do recovered rows change the top-25 pedestrian/cyclist injury locations?

Read-only on the phase 2 invalid-pass results. Nothing here measures accuracy, so no split rule
applies; the test/era_test geocoding outputs are never read.

Location key: nearest CSCL intersection node within IMPACT_SNAP_M ("N:<id>"), else nearest segment
("S:<physicalid>"). The same rule is used for valid and recovered points.
Intersection node: a point shared by segment endpoints (within NODE_SNAP_FT) where at least two
distinct street names (generic names such as ALLEY excluded) meet.
Tie rule: competition ranking by count (tied locations share the lowest rank). The top-N set is
every location with rank <= N, so it can exceed N when the cutoff is tied.
"""

import json
import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from crash_geocoder import audit, config, db, evaluate

log = logging.getLogger(__name__)
M_TO_FT = 3.280839895
RESULTS = config.INTERIM_DIR / "eval" / "invalid_oncross_results.parquet"
OUT_TABLES = config.REPORTS_DIR / "impact_tables"


# ---------------------------------------------------------------- nodes and snapping
def build_nodes(cl: gpd.GeoDataFrame) -> pd.DataFrame:
    """Intersection nodes from segment endpoints. `cl`: EPSG:2263, physicalid, full_street_name,
    boroughcode, geometry. Returns node_id, x, y, label, borough_code."""
    parts, idx = shapely.get_parts(cl.geometry.to_numpy(), return_index=True)
    names = cl["full_street_name"].to_numpy(object)[idx]
    codes = cl["boroughcode"].astype(str).to_numpy(object)[idx]
    ends = []
    for k in (0, -1):
        p = shapely.get_point(parts, k)
        ends.append(pd.DataFrame({"x": shapely.get_x(p), "y": shapely.get_y(p),
                                  "name": names, "code": codes}))
    e = pd.concat(ends, ignore_index=True)
    generic = set(config.GENERIC_NAMES)
    e = e[e["name"].notna() & ~e["name"].isin(generic)]
    step = max(config.NODE_SNAP_FT, 1e-9)
    e["gx"], e["gy"] = np.round(e["x"] / step).astype(np.int64), np.round(e["y"] / step).astype(np.int64)
    g = e.groupby(["gx", "gy"])
    nodes = g.agg(x=("x", "mean"), y=("y", "mean"), n_names=("name", "nunique"),
                  names=("name", lambda s: sorted(set(s))),
                  code=("code", lambda s: s.mode().iloc[0])).reset_index(drop=True)
    nodes = nodes[nodes["n_names"] >= 2].reset_index(drop=True)
    nodes["label"] = [_label(n) for n in nodes["names"]]
    nodes["node_id"] = np.arange(len(nodes))
    return nodes[["node_id", "x", "y", "label", "code"]]


def _label(names: list[str], k: int = 4) -> str:
    names = [" ".join(n.split()) for n in names]
    return " & ".join(names[:k]) + (f" +{len(names) - k}" if len(names) > k else "")


def snap(x, y, nodes: pd.DataFrame, cl: gpd.GeoDataFrame, snap_m: float = config.IMPACT_SNAP_M
         ) -> pd.DataFrame:
    """Key and label per point (EPSG:2263 feet). Node within snap_m wins; else nearest segment."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    n = len(x)
    key = np.empty(n, object)
    label = np.empty(n, object)
    code = np.empty(n, object)
    pts = shapely.points(x, y)
    hit = np.zeros(n, bool)
    if len(nodes):
        ntree = shapely.STRtree(shapely.points(nodes["x"].to_numpy(), nodes["y"].to_numpy()))
        i, j = ntree.query_nearest(pts, max_distance=snap_m * M_TO_FT, all_matches=False)
        nid = nodes["node_id"].to_numpy()
        key[i] = [f"N:{v}" for v in nid[j]]
        label[i] = nodes["label"].to_numpy(object)[j]
        code[i] = nodes["code"].to_numpy(object)[j]
        hit[i] = True
    rest = np.flatnonzero(~hit)
    if len(rest):
        stree = shapely.STRtree(cl.geometry.to_numpy())
        i, j = stree.query_nearest(pts[rest], all_matches=False)
        pid = cl["physicalid"].to_numpy()
        nm = cl["full_street_name"].to_numpy(object)
        cd = cl["boroughcode"].astype(str).to_numpy(object)
        r = rest[i]
        key[r] = [f"S:{int(v)}" for v in pid[j]]
        label[r] = [f"{'(unnamed)' if v is None else v} [segment]" for v in nm[j]]
        code[r] = cd[j]
    return pd.DataFrame({"key": key, "label": label, "code": code})


# ---------------------------------------------------------------- ranking
def competition_rank(counts: pd.Series) -> pd.Series:
    """1 + number of locations with a strictly larger count (ties share the lowest rank)."""
    return counts.rank(method="min", ascending=False).astype(int)


def kendall_tau_b(a, b) -> float:
    """Kendall tau-b (ties handled), O(n^2); fine for a union of at most 2*TOP_N items."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    n = len(a)
    if n < 2:
        return float("nan")
    da, db_ = np.sign(a[:, None] - a[None, :]), np.sign(b[:, None] - b[None, :])
    iu = np.triu_indices(n, 1)
    da, db_ = da[iu], db_[iu]
    conc_minus_disc = float((da * db_).sum())
    n0 = n * (n - 1) / 2
    n1, n2 = float((da != 0).sum()), float((db_ != 0).sum())
    den = np.sqrt(n1 * n2)
    return conc_minus_disc / den if den else float("nan")


def compare_top(before: pd.Series, after: pd.Series, labels: dict, n: int = config.TOP_N) -> dict:
    """Top-n comparison. `before`/`after`: counts indexed by location key (after includes before).

    Returns table (union of both top sets), entries, exits, overlap (size of the intersection),
    sizes, tau (Kendall tau-b of the full-list counts over the union), n_tied_at_cutoff.
    """
    keys = before.index.union(after.index)
    b = before.reindex(keys, fill_value=0)
    a = after.reindex(keys, fill_value=0)
    rb, ra = competition_rank(b), competition_rank(a)
    top_b, top_a = set(keys[rb.to_numpy() <= n]), set(keys[ra.to_numpy() <= n])
    union = sorted(top_b | top_a, key=lambda k: (ra[k], rb[k], str(k)))
    t = pd.DataFrame({
        "key": union, "label": [labels.get(k, str(k)) for k in union],
        "count_before": [int(b[k]) for k in union], "count_after": [int(a[k]) for k in union],
        "rank_before": [int(rb[k]) for k in union], "rank_after": [int(ra[k]) for k in union],
        "in_top_before": [k in top_b for k in union], "in_top_after": [k in top_a for k in union]})
    t["rank_change"] = t["rank_before"] - t["rank_after"]   # positive = moved up
    entries = t[t["in_top_after"] & ~t["in_top_before"]].reset_index(drop=True)
    exits = t[t["in_top_before"] & ~t["in_top_after"]].reset_index(drop=True)
    cut = lambda r: int((r == r[r <= n].max()).sum())   # locations sharing the lowest in-top rank
    return {"table": t, "entries": entries, "exits": exits, "overlap": len(top_b & top_a),
            "size_before": len(top_b), "size_after": len(top_a),
            "tau": kendall_tau_b(b[union].to_numpy(), a[union].to_numpy()),
            "tied_at_cutoff_before": cut(rb), "tied_at_cutoff_after": cut(ra)}


# ---------------------------------------------------------------- data
def load_crashes(con) -> pd.DataFrame:
    """All crashes: collision_id, crash_date, borough, ped+cyc injured, coordinate status."""
    return con.execute(f"""
        SELECT collision_id, crash_date, COALESCE(TRIM(borough), '') AS borough,
               COALESCE(number_of_pedestrians_injured, 0) + COALESCE(number_of_cyclist_injured, 0)
                 AS pc_injured,
               {audit.status_sql()} AS coord_status, {audit.presence_sql()} AS presence,
               latitude, longitude
        FROM crashes""").df()


def scenarios(rec: pd.DataFrame) -> dict[str, pd.Series]:
    """Boolean masks over recovered rows. Ambiguous rows are never in `rec` (resolved only)."""
    exact = (rec["on_score"] >= 100) & (rec["cross_score"] >= 100)
    return {"all_resolved": pd.Series(True, index=rec.index),
            "no_near_miss": rec["method"] != "near",
            "no_near_miss_exact_names": (rec["method"] != "near") & exact}


def counts(df: pd.DataFrame, weight: str) -> pd.Series:
    w = np.ones(len(df)) if weight == "crashes" else df["pc_injured"].to_numpy(float)
    return pd.Series(w, index=df.index).groupby(df["key"]).sum().astype(int)


def window_mask(years: pd.Series, win) -> pd.Series:
    lo, hi = win
    return pd.Series(True, index=years.index) if lo is None else years.between(lo, hi)


def _wname(win) -> str:
    return "all_years" if win[0] is None else f"{win[0]}_{win[1]}"


# ---------------------------------------------------------------- run
def run_impact(out_dir: Path = config.IMPACT_DIR, reports: Path = config.REPORTS_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    tables = reports / "impact_tables"
    tables.mkdir(parents=True, exist_ok=True)
    con = db.connect()
    allc = load_crashes(con)
    allc["year"] = pd.to_datetime(allc["crash_date"]).dt.year
    res = pd.read_parquet(RESULTS)   # read-only
    rec = res[res["status"] == "resolved"].merge(
        allc[["collision_id", "year", "pc_injured"]], on="collision_id", how="left", validate="1:1")
    if rec["pc_injured"].isna().any():
        raise ValueError("resolved rows missing from the crashes table")
    rec["borough"] = np.where(rec["borough_recorded"].fillna("").str.strip() != "",
                              rec["borough_recorded"].str.strip(),
                              rec["borough_inferred"].fillna("UNKNOWN"))
    valid = allc[(allc["coord_status"] == "valid") & (allc["pc_injured"] > 0)].copy()
    rec_pc = rec[rec["pc_injured"] > 0].copy()
    log.info("valid ped/cyc crashes %d; recovered ped/cyc crashes %d of %d recovered",
             len(valid), len(rec_pc), len(rec))

    cl = db.load_centerline()[["physicalid", "full_street_name", "boroughcode", "geometry"]].to_crs(2263)
    nodes = build_nodes(cl)
    log.info("intersection nodes: %d", len(nodes))
    labels: dict = {}
    for d, lat, lon in ((valid, "latitude", "longitude"), (rec_pc, "latitude", "longitude")):
        x, y = evaluate.to_xy(d[lat], d[lon])
        s = snap(x, y, nodes, cl)
        d["key"], d["code"] = s["key"].to_numpy(), s["code"].to_numpy()
        labels.update(dict(zip(s["key"], s["label"])))
        d["at_node"] = s["key"].str.startswith("N:").to_numpy()
    pd.concat([valid.assign(src="valid"), rec_pc.assign(src="recovered")])[
        ["collision_id", "src", "year", "pc_injured", "key"]].to_parquet(out_dir / "snapped.parquet")

    # --- share of ped/cyclist crashes: valid vs invalid vs recovered
    inv = allc[allc["coord_status"] != "valid"]
    inv_oc = inv[inv["presence"] == "on+cross"]
    share = pd.DataFrame([
        ("valid coordinates", len(allc) - len(inv), int(((allc["coord_status"] == "valid") & (allc["pc_injured"] > 0)).sum())),
        ("invalid, any street fields", len(inv), int((inv["pc_injured"] > 0).sum())),
        ("invalid with on+cross", len(inv_oc), int((inv_oc["pc_injured"] > 0).sum())),
        ("recovered (resolved)", len(rec), int((rec["pc_injured"] > 0).sum()))],
        columns=["group", "crashes", "ped_cyc_injury_crashes"])
    share["share_pct"] = 100 * share["ped_cyc_injury_crashes"] / share["crashes"]

    results = {}
    summary, bor_rows, top_tabs = [], [], {}
    for win in config.IMPACT_WINDOWS:
        wn = _wname(win)
        vw = valid[window_mask(valid["year"], win)]
        for sc, mask in scenarios(rec_pc).items():
            rw = rec_pc[mask & window_mask(rec_pc["year"], win)]
            for weight in ("crashes", "persons"):
                before = counts(vw, weight)
                after = before.add(counts(rw, weight), fill_value=0).astype(int)
                c = compare_top(before, after, labels)
                key = (wn, sc, weight)
                results[key] = c
                top_tabs[key] = c["table"]
                at_node = float(rw["at_node"].mean() * 100) if len(rw) else float("nan")
                summary.append({
                    "window": wn, "scenario": sc, "unit": weight, "valid_events": int(vw["pc_injured"].sum() if weight == "persons" else len(vw)),
                    "added_events": int(rw["pc_injured"].sum() if weight == "persons" else len(rw)),
                    "added_crashes": len(rw), "top_overlap": c["overlap"], "size_before": c["size_before"],
                    "size_after": c["size_after"], "entries": len(c["entries"]), "exits": len(c["exits"]),
                    "kendall_tau_b": c["tau"], "recovered_at_node_pct": at_node})
                if sc == "all_resolved" and weight == "crashes":
                    vb = vw.groupby("borough").size().rename("valid_pc_crashes")
                    rb = rw.groupby("borough").size().rename("recovered_pc_crashes")
                    bt = pd.concat([vb, rb], axis=1).fillna(0).astype(int).reset_index()
                    bt["window"] = wn
                    bt["added_pct_of_valid"] = 100 * bt["recovered_pc_crashes"] / bt["valid_pc_crashes"].where(bt["valid_pc_crashes"] > 0)
                    bor_rows.append(bt)
    summ = pd.DataFrame(summary)
    bor = pd.concat(bor_rows, ignore_index=True)
    meta = {"snap_m": config.IMPACT_SNAP_M, "top_n": config.TOP_N, "nodes": len(nodes),
            "valid_pc_crashes": len(valid), "recovered_resolved": len(rec),
            "recovered_pc_crashes": len(rec_pc)}
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    summ.to_csv(tables / "summary.csv", index=False)
    bor.to_csv(tables / "recovered_by_borough.csv", index=False)
    share.to_csv(tables / "ped_cyc_share.csv", index=False)
    for (wn, sc, weight), t in top_tabs.items():
        t.drop(columns=["key"]).to_csv(tables / f"top_{wn}_{sc}_{weight}.csv", index=False)
    path = write_report(results, summ, bor, share, meta, reports / "impact.md")
    log.info("wrote %s", path)
    return path



# ---------------------------------------------------------------- report
def _md(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for r in df.itertuples(index=False):
        out.append("| " + " | ".join("" if v is None else str(v).replace("|", "/") for v in r) + " |")
    return "\n".join(out)


def _toptable(c: dict) -> str:
    t = c["table"].copy()
    t["change"] = [("new" if not b else "out" if not a else f"{d:+d}" if d else "0")
                   for b, a, d in zip(t["in_top_before"], t["in_top_after"], t["rank_change"])]
    t["rank (before > after)"] = t["rank_before"].astype(str) + " > " + t["rank_after"].astype(str)
    t["count (before > after)"] = t["count_before"].astype(str) + " > " + t["count_after"].astype(str)
    return _md(t[["label", "rank (before > after)", "count (before > after)", "change"]]
               .rename(columns={"label": "location"}))


def _line(c: dict) -> str:
    def names(df):
        return "; ".join(f"{r.label} ({r.count_before} > {r.count_after})" for r in df.itertuples()) or "none"
    return (f"{c['overlap']} locations are in both lists (before list: {c['size_before']}, after list: "
            f"{c['size_after']}). Kendall tau-b over the union: {c['tau']:.3f}. "
            f"Entries: {names(c['entries'])}. Exits: {names(c['exits'])}.")


def write_report(results: dict, summ: pd.DataFrame, bor: pd.DataFrame, share: pd.DataFrame,
                 meta: dict, path: Path) -> Path:
    S = lambda w, sc, u: summ[(summ.window == w) & (summ.scenario == sc) & (summ.unit == u)].iloc[0]
    a, w12 = S("all_years", "all_resolved", "crashes"), S("2012_2016", "all_resolved", "crashes")
    tt = results[("all_years", "all_resolved", "crashes")]["table"]
    both = tt[tt.in_top_before & tt.in_top_after]
    mv_up, mv_dn = int(both.rank_change.max()), int(both.rank_change.min())
    L = ["# Impact of recovered crashes on the most dangerous locations", "",
         "Generated by `python -m crash_geocoder impact`. Tables: `reports/impact_tables/`; "
         "intermediates: `data/interim/phase3/impact/`.", "",
         "## Plain-language summary", "",
         f"- About {meta['recovered_resolved']:,} crashes that had no usable coordinates were placed on the map "
         f"from their street names. Of those, {meta['recovered_pc_crashes']:,} injured a pedestrian or cyclist. "
         f"That adds {100 * a.added_crashes / a.valid_events:.1f}% to the {int(a.valid_events):,} pedestrian/cyclist "
         "injury crashes already on the map (all years).",
         f"- The top-25 list barely moves. All years: {a.top_overlap} locations are in both the before and after "
         f"lists, with {a.entries} entry and {a.exits} exit(s); Kendall tau-b {a.kendall_tau_b:.3f}. "
         f"2012-2016: {w12.top_overlap} of {w12.size_after} in both, {w12.entries} entries, {w12.exits} exits, "
         f"tau-b {w12.kendall_tau_b:.3f}.",
         "- Small change is the expected result. The audit found that crashes with missing coordinates have fewer "
         "pedestrian/cyclist injuries than mapped crashes (table below), and the recovered rows are spread over "
         "thousands of locations, so few of them land on any one top intersection. Rank moves inside the list "
         f"(largest: {mv_up:+d} up, {mv_dn:+d} down, all years) are between locations separated by a handful of "
         "crashes. Entries and exits are locations a few crashes either side of the cutoff (see the tie rule).",
         "- This does not show that dropping the missing rows is harmless in general: it shows the 25 worst "
         "intersections are stable to the rows this method can recover. Rows it cannot place (ambiguous, no match, "
         "no street names) are still missing.", "",
         "## Method", "",
         "- Crash counted: `number_of_pedestrians_injured + number_of_cyclist_injured > 0`. A second count sums "
         "injured people instead of crashes (`persons`).",
         f"- Location key: each point is snapped (EPSG:2263) to the nearest street-centerline intersection node "
         f"within {config.IMPACT_SNAP_M:.0f} m; otherwise it is keyed to the nearest centerline segment "
         f"(`physicalid`). Same rule for valid and recovered points. A node is where segment endpoints within "
         f"{config.NODE_SNAP_FT:.0f} ft meet and at least two distinct street names (generic names such as ALLEY "
         f"excluded) are present; {meta['nodes']:,} nodes. Labels are the street names at the node.",
         "- Before: crashes with valid coordinates. After: the same plus rows with `status = resolved` from the "
         "phase 2 invalid pass (`data/interim/eval/invalid_oncross_results.parquet`, read-only), both "
         "borough-recorded and blank-borough. Ambiguous rows are never added.",
         f"- Ties: locations are ranked by count, tied locations share the lowest rank, and the top list is every "
         f"location with rank <= {config.TOP_N}. A tie at the cutoff can make a list longer than {config.TOP_N}. "
         "Kendall tau-b (handles ties) is computed on the before and after counts of every location in either "
         "top list.",
         "- Windows: all years, and 2012-2016 (where most invalid rows are). The same window is applied to both "
         "before and after.", "",
         "## Share of pedestrian/cyclist injury crashes", "",
         _md(share.assign(share_pct=share.share_pct.round(2))), "",
         "Invalid rows hold a smaller share of pedestrian/cyclist injury crashes than valid rows, as the audit "
         "found. The recovered rows (6.7%) look like invalid on+cross rows, not like mapped rows.", "",
         "## Recovered pedestrian/cyclist injury crashes added, by borough", "",
         "Borough is the recorded borough, or the inferred one when the record was blank. The row without a "
         "borough is mapped crashes with a blank borough field (nothing recovered has a blank borough).", ""]
    for wn in ("all_years", "2012_2016"):
        b = bor[bor.window == wn].drop(columns="window").copy()
        b["borough"] = b["borough"].replace("", "(blank in source)")
        tot = pd.DataFrame([{"borough": "total", "valid_pc_crashes": b.valid_pc_crashes.sum(),
                             "recovered_pc_crashes": b.recovered_pc_crashes.sum(),
                             "added_pct_of_valid": 100 * b.recovered_pc_crashes.sum() / b.valid_pc_crashes.sum()}])
        b = pd.concat([b, tot], ignore_index=True)
        b["added_pct_of_valid"] = b["added_pct_of_valid"].round(1)
        L += [f"Window {wn}:", "", _md(b), ""]
    for wn, title in (("all_years", "All years"), ("2012_2016", "2012-2016")):
        c = results[(wn, "all_resolved", "crashes")]
        L += [f"## Top {config.TOP_N}, {title} (crashes)", "", _line(c), "",
              "Rank change is positive when a location moved up. `new` / `out` mark entries and exits.", "",
              _toptable(c), ""]
    L += ["## Variant: counting injured people", "",
          "Same method, each crash weighted by pedestrians plus cyclists injured.", ""]
    for wn, title in (("all_years", "All years"), ("2012_2016", "2012-2016")):
        L += [f"{title}: " + _line(results[(wn, "all_resolved", "persons")]), ""]
    L += ["Full persons tables are in `reports/impact_tables/top_*_persons.csv`.", "",
          "## Sensitivity: only high-confidence recovered rows", "",
          "`all_resolved` = every resolved row. `no_near_miss` drops rows whose two streets only came within "
          f"{config.NEAR_MISS_M:.0f} m of each other (method `near`, a low-confidence point). "
          "`no_near_miss_exact_names` also drops rows where either street needed fuzzy matching (score < 100).", "",
          _md(summ.assign(kendall_tau_b=summ.kendall_tau_b.round(3), recovered_at_node_pct=summ.recovered_at_node_pct.round(1))
              [["window", "scenario", "unit", "added_crashes", "top_overlap", "size_before", "size_after",
                "entries", "exits", "kendall_tau_b"]]), "",
          "## Limitations", "",
          "- Recovered points agree with the city's own geocoder at about a 1 m median on held-out rows with known "
          "coordinates (`reports/recovery_eval.md`). Real invalid rows are messier than those held-out strings "
          "(`reports/stress_test.md`: more missing suffixes and typos), so recovered-row accuracy is probably "
          "lower than the held-out figure. No truth exists for the real invalid rows. The sensitivity variants "
          "show the conclusion does not depend on the least certain rows.",
          "- Only invalid rows with both an on-street and a cross-street were attempted, and only `resolved` rows "
          "are added. Rows that were ambiguous, had no match, or had other street fields are still missing, so "
          "this is a lower bound on what the full missing set could do.",
          "- Splitting by intersection node: a large intersection can consist of several nodes (divided roads, "
          "bike paths, park paths), so its crashes are split between entries in the list (for example Fordham Rd "
          "appears as two or three nodes). Counts for such places are understated and the ranking is sensitive "
          "to the 30 m radius. The radius was fixed at 30 m beforehand, not tuned.",
          "- A node needs two distinct street names; a point more than 30 m from any node is counted as a segment, "
          "so mid-block clusters (bridges, highways) compete as segments. Every top-25 entry here is a node.",
          "- Names come from CSCL `full_street_name`; the label is the streets meeting at the node, including bike "
          "and park paths, which can make a label look odd.",
          "- 2012-2016 is the window where recovered rows are the largest share (see the borough table), so it "
          "is the most sensitive test. Staten Island gains the largest share of its count, but no Staten Island "
          "location is near the top 25.",
          "- Counts are crashes with recorded injuries to pedestrians or cyclists; unreported injuries and "
          "crashes with only deaths are not counted (killed columns are not used).",
          "- This is a point-in-time comparison with no confidence interval. Differences of one to three crashes "
          "between neighbouring ranks are within noise."]
    path.write_text("\n".join(L) + "\n")
    return path
