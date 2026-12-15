"""Tests for the phase 3 diagnosis on tiny synthetic centerlines (EPSG:2263 feet). No real data."""

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString

from crash_geocoder import config, diagnose, resolve

X0, Y0 = 1_000_000.0, 200_000.0
FT = 0.3048


def seg(name, code, *pts):
    return {"full_street_name": name, "boroughcode": code,
            "geometry": LineString([(X0 + x, Y0 + y) for x, y in pts])}


def install(*segs):
    gdf = gpd.GeoDataFrame(list(segs), geometry="geometry", crs="EPSG:2263")
    ctx = resolve.Context.from_centerline(gdf)
    resolve.set_context(ctx)
    return ctx


@pytest.fixture(autouse=True)
def _reset_context():
    yield
    resolve.set_context(None)


def failure_rows(pairs):
    """Rows shaped like diagnose.load_inputs output, geocoded through the real pipeline."""
    raw = pd.DataFrame({
        "collision_id": [f"c{i}" for i in range(len(pairs))], "borough": [""] * len(pairs),
        "on_street_name": [p[0] for p in pairs], "cross_street_name": [p[1] for p in pairs]})
    res, clusters = resolve.geocode(raw)
    rows = res.merge(raw[["collision_id", "on_street_name", "cross_street_name"]], on="collision_id")
    rows["group"] = np.where(rows["status"] == "no_intersection", "no_intersection", "multi_location")
    rows["year"] = 2015
    return rows, clusters


# ------------------------------------------------------------------ near miss
def near_miss(gap_ft):
    return [seg("ELM ST", "3", (0, 0), (0, 500)),
            seg("OAK AVE", "3", (-500, 500 + gap_ft), (500, 500 + gap_ft))]


def test_closest_approach_of_a_near_miss():
    ctx = install(*near_miss(200))
    assert diagnose.closest_approach_ft(ctx, "ELM ST", "OAK AVE") == pytest.approx(200)
    d, a, b = diagnose.pair_closest_m(ctx, ("ELM ST",), ("OAK AVE",))
    assert d == pytest.approx(200 * FT)
    assert {a, b} == {"ELM ST", "OAK AVE"}


def test_no_intersection_row_gets_distance_and_ends_short_category():
    install(*near_miss(400))  # 122 m: beyond NEAR_MISS_M (30 m), so the pipeline says no_intersection
    rows, clusters = failure_rows([("Elm Street", "OAK AVENUE")])
    assert rows["status"].iloc[0] == "no_intersection"
    f = diagnose.add_features(rows, clusters)
    assert f["closest_m"].iloc[0] == pytest.approx(400 * FT)
    assert bool(f["shared_borough"].iloc[0])
    cat, _ = diagnose.categorize_row(f.iloc[0])
    assert cat == diagnose.ENDS_SHORT


def test_far_apart_names_are_wrong_name_at_source():
    install(seg("ELM ST", "3", (0, 0), (0, 500)), seg("OAK AVE", "3", (5000, 0), (6000, 0)))
    rows, clusters = failure_rows([("ELM STREET", "OAK AVENUE")])
    f = diagnose.add_features(rows, clusters)
    assert f["closest_m"].iloc[0] > 1000
    assert diagnose.categorize_row(f.iloc[0])[0] == diagnose.WRONG


# ------------------------------------------------------------------ two parallel service roads
def parallel_service_roads(sep_ft):
    """One name, two parallel parts, both crossed by OAK AVE: two meeting points sep_ft apart."""
    return [
        seg("HARDING EXPY SVC RD", "4", (0, -500), (0, 500)),
        seg("HARDING EXPY SVC RD", "4", (sep_ft, -500), (sep_ft, 500)),
        seg("OAK AVE", "4", (-500, 0), (sep_ft + 500, 0)),
    ]


def test_two_parallel_service_roads_give_two_clusters_with_a_gap():
    install(*parallel_service_roads(600))  # 183 m: more than CLUSTER_M (150 m)
    rows, clusters = failure_rows([("HARDING EXPRESSWAY SERVICE ROAD", "OAK AVENUE")])
    assert rows["status"].iloc[0] == "ambiguous" and rows["reason"].iloc[0] == "multi_location"
    f = diagnose.add_features(rows, clusters)
    r = f.iloc[0]
    assert r["n_clusters_cl"] == 2
    assert r["gap_min_m"] == pytest.approx(600 * FT, abs=0.5)
    assert r["gap_max_m"] == pytest.approx(600 * FT, abs=0.5)
    assert diagnose.categorize_row(r)[0] == diagnose.HWY


def test_cluster_gaps_three_points():
    clusters = pd.DataFrame({"collision_id": ["a"] * 3, "latitude": [40.70, 40.70, 40.70],
                             "longitude": [-73.99, -73.9895, -73.98]})
    g = diagnose.cluster_gaps_m(clusters).iloc[0]
    assert g["n_clusters"] == 3 and 0 < g["gap_min_m"] < g["gap_max_m"]


def test_same_name_far_apart_is_same_name_in_several_places():
    install(
        seg("MAIN ST", "3", (0, 0), (0, 500)), seg("MAIN ST", "3", (6000, 0), (6000, 500)),
        seg("ELM ST", "3", (-500, 250), (6500, 250)))
    rows, clusters = failure_rows([("MAIN STREET", "ELM STREET")])
    f = diagnose.add_features(rows, clusters)
    assert f["gap_min_m"].iloc[0] > config.DIAGNOSE_GAP_LONG_M
    assert diagnose.categorize_row(f.iloc[0])[0] == diagnose.SAME


# ------------------------------------------------------------------ small pure helpers
def test_service_parent_names():
    names = ["HARDING EXPY", "HARDING EXPY SVC RD S", "HARDING EXPY SVC RD N", "HARDING ST", "OAK AVE"]
    assert diagnose.service_parent_names("HARDING EXPY SVC RD S", names) == ["HARDING EXPY"]
    assert diagnose.service_parent_names("OAK AVE", names) == []
    # SR inside a name is not a service road ("sister")
    assert diagnose.service_parent_names("SR MARY WAY", ["SR MARY WAY"]) == []


def test_parent_rule_resolves_a_service_road_that_misses_the_cross_street():
    ctx = install(
        seg("HARDING EXPY", "4", (0, -500), (0, 500)),
        seg("HARDING EXPY SVC RD", "4", (500, -500), (500, 500)),   # parallel, never meets OAK AVE
        seg("OAK AVE", "4", (-500, 0), (100, 0)))
    names = ctx.vocab["name"].tolist()
    assert resolve._solve(ctx, None, ("HARDING EXPY SVC RD",), ("OAK AVE",)).status == "no_intersection"
    assert diagnose.parent_rule_status(ctx, ("HARDING EXPY SVC RD",), ("OAK AVE",), names) == "resolved"


def test_data_error_rule():
    row = {"on_street_name": "ELM ST", "cross_street_name": "elm st", "names_involved": ("ELM ST",),
           "group": "no_intersection", "highway_kw": False, "highway_kw_match": False,
           "shared_borough": True, "closest_m": 100.0, "gap_min_m": np.nan}
    assert diagnose.categorize_row(row)[0] == diagnose.DATAERR
    row.update(on_street_name="ELM ST", cross_street_name="N/A")
    assert diagnose.categorize_row(row)[0] == diagnose.DATAERR


def test_wilson_interval_contains_the_estimate():
    lo, hi = diagnose.wilson(10, 100)
    assert lo < 0.10 < hi and 0 <= lo and hi <= 1
    assert all(np.isnan(v) for v in diagnose.wilson(0, 0))


def test_sample_is_deterministic_and_stratified():
    f = pd.DataFrame({"collision_id": [f"id{i:04d}" for i in range(500)],
                      "group": ["no_intersection"] * 250 + ["multi_location"] * 250})
    a, b = diagnose.draw_sample(f.sample(frac=1, random_state=1), n=20), diagnose.draw_sample(f, n=20)
    assert a["collision_id"].tolist() == b["collision_id"].tolist()
    assert a["group"].value_counts().to_dict() == {"multi_location": 20, "no_intersection": 20}


def test_hand_labels_override_and_reject_unknown_categories():
    s = pd.DataFrame({"collision_id": ["a", "b"], "cat": [diagnose.HWY, diagnose.HWY]})
    lab = pd.DataFrame({"collision_id": ["b"], "category": [diagnose.NAMECHOICE], "note": ["x"]})
    out = diagnose.apply_hand_labels(s, lab)
    assert out["category"].tolist() == [diagnose.HWY, diagnose.NAMECHOICE]
    assert out["how"].tolist() == ["rule", "hand"]
    with pytest.raises(ValueError):
        diagnose.apply_hand_labels(s, lab.assign(category="nonsense"))


def test_diagnose_does_not_import_the_splits_module():
    import inspect
    assert "splits" not in {m for m in vars(diagnose) if inspect.ismodule(getattr(diagnose, m))}
