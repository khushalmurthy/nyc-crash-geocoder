"""Tests for resolve.geocode on synthetic centerlines (EPSG:2263, feet). No real data needed."""

import math

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from pyproj import Transformer
from shapely.geometry import LineString, MultiLineString

from crash_geocoder import candidates as cand
from crash_geocoder import config, resolve

X0, Y0 = 1_000_000.0, 200_000.0  # somewhere in Brooklyn, state plane feet
TO_LL = Transformer.from_crs("EPSG:2263", "EPSG:4326", always_xy=True)


def seg(name, code, *pts):
    return {"full_street_name": name, "boroughcode": code,
            "geometry": LineString([(X0 + x, Y0 + y) for x, y in pts])}


def install(*segs):
    gdf = gpd.GeoDataFrame(list(segs), geometry="geometry", crs="EPSG:2263")
    resolve.set_context(resolve.Context.from_centerline(gdf))


@pytest.fixture(autouse=True)
def _reset_context():
    yield
    resolve.set_context(None)


def run(on, cross, borough="", fuzzy=True, n=1):
    rows = pd.DataFrame({"collision_id": [f"c{i}" for i in range(n)], "borough": [borough] * n,
                         "on_street_name": [on] * n, "cross_street_name": [cross] * n})
    return resolve.geocode(rows, fuzzy=fuzzy)


def cross_streets(code="3", dx=0.0, dy=0.0):
    """ELM ST (vertical) and OAK AVE (horizontal) split at their shared node (dx, 500+dy)."""
    return [
        seg("ELM ST", code, (dx, dy), (dx, dy + 500)), seg("ELM ST", code, (dx, dy + 500), (dx, dy + 1000)),
        seg("OAK AVE", code, (dx - 500, dy + 500), (dx, dy + 500)),
        seg("OAK AVE", code, (dx, dy + 500), (dx + 500, dy + 500)),
    ]


# ------------------------------------------------------------------ resolved cases
def test_single_node():
    install(*cross_streets("3"))
    res, clu = run("Elm Street", "OAK AVENUE", "BROOKLYN")
    r = res.iloc[0]
    assert r.status == "resolved" and r.method == "node" and r.n_clusters == 1
    lon, lat = TO_LL.transform(X0, Y0 + 500)
    assert r.latitude == pytest.approx(lat, abs=1e-6) and r.longitude == pytest.approx(lon, abs=1e-6)
    assert r.borough_inferred == "BROOKLYN" and not r.borough_boundary
    assert (r.on_match, r.cross_match) == ("ELM ST", "OAK AVE")
    assert (r.on_score, r.cross_score) == (100.0, 100.0)
    assert len(clu) == 1 and clu.iloc[0].boroughcodes == "3"
    assert clu.iloc[0].via_names == "ELM ST | OAK AVE"


def test_divided_road_is_one_cluster():
    # two carriageways of ELM ST 100 ft (30 m) apart meet OAK AVE at two nodes: one cluster
    install(
        seg("ELM ST", "3", (0, 0), (0, 500)), seg("ELM ST", "3", (100, 0), (100, 500)),
        seg("OAK AVE", "3", (-500, 500), (0, 500)), seg("OAK AVE", "3", (0, 500), (100, 500)),
        seg("OAK AVE", "3", (100, 500), (600, 500)),
    )
    res, clu = run("ELM ST", "OAK AVE")
    assert res.iloc[0].status == "resolved" and res.iloc[0].n_clusters == 1
    assert clu.iloc[0].n_points >= 2
    # the output point is one of the node points, not an average between them
    xs = {X0, X0 + 100}
    lons = {TO_LL.transform(x, Y0 + 500)[0] for x in xs}
    assert any(res.iloc[0].longitude == pytest.approx(v, abs=1e-6) for v in lons)


def test_same_pair_in_two_boroughs_blank_borough_is_multi_borough():
    install(*cross_streets("1", 0, 0), *cross_streets("3", 20_000, 0))
    res, clu = run("ELM ST", "OAK AVE")
    r = res.iloc[0]
    assert r.status == "ambiguous" and r.reason == "multi_borough" and r.n_clusters == 2
    assert math.isnan(r.latitude) and math.isnan(r.longitude) and r.method is None
    assert sorted(clu["boroughcodes"]) == ["1", "3"]
    assert set(clu["cluster_id"]) == {0, 1}
    assert (r.on_match, r.cross_match) == ("ELM ST", "OAK AVE")  # best-scored names, no point


def test_same_pair_with_known_borough_resolves_there():
    install(*cross_streets("1", 0, 0), *cross_streets("3", 20_000, 0))
    res, _ = run("ELM ST", "OAK AVE", "BROOKLYN")
    r = res.iloc[0]
    assert r.status == "resolved" and r.borough_inferred == "BROOKLYN"
    _, lat = TO_LL.transform(X0 + 20_000, Y0 + 500)
    assert r.latitude == pytest.approx(lat, abs=1e-6)
    res, _ = run("ELM ST", "OAK AVE", "MANHATTAN")
    assert res.iloc[0].borough_inferred == "MANHATTAN"


def test_crescent_meeting_twice_is_multi_location():
    install(
        seg("PINE ST", "3", (0, 0), (2000, 0)),
        seg("CRES ST", "3", (500, -500), (500, 500)),
        seg("CRES ST", "3", (1500, -500), (1500, 500)),
    )
    res, clu = run("PINE ST", "CRES ST")
    r = res.iloc[0]
    assert r.status == "ambiguous" and r.reason == "multi_location" and r.n_clusters == 2
    assert len(clu) == 2 and set(clu["boroughcodes"]) == {"3"}


def test_tie_band_names_to_different_places_is_multi_name():
    install(
        seg("OAK AVE", "2", (0, 0), (20_000, 0)),
        seg("OAKLAND AVEA", "2", (1000, -500), (1000, 500)),
        seg("OAKLAND AVEB", "2", (15_000, -500), (15_000, 500)),
    )
    res, clu = run("OAKLAND AVEX", "OAK AVE")  # A and B tie
    r = res.iloc[0]
    assert r.status == "ambiguous" and r.reason == "multi_name" and r.n_clusters == 2
    assert set(clu["via_names"]) == {"OAKLAND AVEA | OAK AVE", "OAKLAND AVEB | OAK AVE"}
    assert r.on_match == "OAKLAND AVEA" and 0 < r.on_score < 100


def test_overpass_crossing():
    install(seg("BELT EXPY", "3", (0, 500), (1000, 500)), seg("ELM ST", "3", (500, 0), (500, 1000)))
    res, _ = run("Belt Expressway", "ELM ST")
    r = res.iloc[0]
    assert r.status == "resolved" and r.method == "crossing"
    _, lat = TO_LL.transform(X0 + 500, Y0 + 500)
    assert r.latitude == pytest.approx(lat, abs=1e-6)


def test_node_and_crossing_in_different_places_are_both_candidates():
    # a node at one place and a grade-separated crossing far away: two clusters, not one
    install(
        seg("ELM ST", "3", (0, 0), (0, 500)), seg("OAK AVE", "3", (0, 500), (500, 500)),
        seg("ELM ST", "3", (5000, 0), (5000, 1000)), seg("OAK AVE", "3", (4500, 500), (5500, 500)),
    )
    res, clu = run("ELM ST", "OAK AVE")
    assert res.iloc[0].status == "ambiguous" and res.iloc[0].reason == "multi_location"
    assert len(clu) == 2


def test_near_miss_within_and_beyond_threshold():
    ft = config.NEAR_MISS_M * resolve.FT_PER_M
    gap = ft / 3
    install(seg("ELM ST", "3", (0, 0), (0, 400)), seg("OAK AVE", "3", (-300, 400 + gap), (300, 400 + gap)))
    r = run("ELM ST", "OAK AVE")[0].iloc[0]
    assert r.status == "resolved" and r.method == "near"
    _, lat = TO_LL.transform(X0, Y0 + 400 + ft / 6)  # midpoint of the closest approach
    assert r.latitude == pytest.approx(lat, abs=1e-6)
    gap = ft * 2
    install(seg("ELM ST", "3", (0, 0), (0, 400)), seg("OAK AVE", "3", (-300, 400 + gap), (300, 400 + gap)))
    r = run("ELM ST", "OAK AVE")[0].iloc[0]
    assert r.status == "no_intersection" and math.isnan(r.latitude)


def test_near_not_used_when_a_node_exists():
    install(*cross_streets("3"), seg("ELM ST", "3", (9000, 0), (9000, 400)),
            seg("OAK AVE", "3", (8700, 420), (9300, 420)))
    res, _ = run("ELM ST", "OAK AVE")
    assert res.iloc[0].status == "resolved" and res.iloc[0].method == "node"


def test_no_intersection():
    install(seg("ELM ST", "3", (0, 0), (0, 500)), seg("OAK AVE", "3", (5000, 0), (5000, 500)))
    r = run("ELM ST", "OAK AVE")[0].iloc[0]
    assert r.status == "no_intersection" and r.n_clusters == 0 and math.isnan(r.longitude)
    assert (r.on_match, r.cross_match) == ("ELM ST", "OAK AVE")


def test_known_borough_filters_points_to_no_intersection():
    # both names exist in Brooklyn, but they only meet in Manhattan
    install(*cross_streets("1"), seg("ELM ST", "3", (9000, 0), (9000, 500)),
            seg("OAK AVE", "3", (12_000, 0), (12_000, 500)))
    r = run("ELM ST", "OAK AVE", "BROOKLYN")[0].iloc[0]
    assert r.status == "no_intersection"
    assert run("ELM ST", "OAK AVE", "MANHATTAN")[0].iloc[0].status == "resolved"


def test_borough_line_pair_sets_boundary():
    install(seg("ELM ST", "3", (0, 0), (0, 500)), seg("OAK AVE", "4", (0, 500), (500, 500)),
            seg("ELM ST", "4", (30_000, 0), (30_000, 500)))  # ELM ST also exists in Queens
    res, clu = run("ELM ST", "OAK AVE")
    r = res.iloc[0]
    assert r.status == "resolved" and r.borough_boundary
    assert r.borough_inferred == "BROOKLYN"  # tie between 3 and 4: smallest code
    assert clu.iloc[0].boroughcodes == "3,4"
    r = run("ELM ST", "OAK AVE", "QUEENS")[0].iloc[0]  # the node touches a Queens segment
    assert r.status == "resolved" and r.borough_boundary


def test_borough_inferred_is_most_frequent_code():
    # three Queens segments and one Brooklyn segment meet at the node
    install(seg("ELM ST", "4", (0, 0), (0, 500)), seg("ELM ST", "4", (0, 500), (0, 1000)),
            seg("OAK AVE", "4", (-500, 500), (0, 500)), seg("OAK AVE", "3", (0, 500), (500, 500)))
    r = run("ELM ST", "OAK AVE")[0].iloc[0]
    assert r.borough_inferred == "QUEENS" and r.borough_boundary


def test_multilinestring_parts_are_used():
    ml = MultiLineString([[(X0, Y0), (X0, Y0 + 500)], [(X0, Y0 + 500), (X0, Y0 + 1000)]])
    gdf = gpd.GeoDataFrame(
        [{"full_street_name": "ELM ST", "boroughcode": "3", "geometry": ml},
         seg("OAK AVE", "3", (-500, 500), (500, 500))], geometry="geometry", crs="EPSG:2263")
    resolve.set_context(resolve.Context.from_centerline(gdf))
    assert run("ELM ST", "OAK AVE")[0].iloc[0].status == "resolved"


# ------------------------------------------------------------------ status before geometry
def test_same_street():
    install(*cross_streets("3"))
    r = run("Elm Street", "ELM ST")[0].iloc[0]
    assert r.status == "same_street" and r.on_match == r.cross_match == "ELM ST"
    assert math.isnan(r.latitude)


def test_not_attempted():
    install(*cross_streets("3"))
    rows = pd.DataFrame({"collision_id": ["a", "b", "c", "d"], "borough": ["", "", "", ""],
                         "on_street_name": ["ELM ST", None, "  ", "ELM ST"],
                         "cross_street_name": [None, "OAK AVE", "OAK AVE", "OAK AVE"]})
    res, _ = resolve.geocode(rows)
    assert res["status"].tolist() == ["not_attempted"] * 3 + ["resolved"]
    assert res.loc[:2, ["latitude", "longitude"]].isna().all().all()


def test_fuzzy_false_is_exact_only():
    install(*cross_streets("3"))
    assert run("ELMM STREET", "OAK AVE")[0].iloc[0].status == "resolved"
    r = run("ELMM STREET", "OAK AVE", fuzzy=False)[0].iloc[0]
    assert r.status == "no_candidate" and r.on_match is None and r.cross_match == "OAK AVE"
    assert 0 < r.on_score < 100 or r.on_score == 0
    assert run("ELM STREET", "OAK AVE", fuzzy=False)[0].iloc[0].status == "resolved"


def test_no_candidate_scores_are_set():
    install(*cross_streets("3"))
    r = run("ZZZZ QQQQ", "OAK AVE")[0].iloc[0]
    assert r.status == "no_candidate" and r.on_match is None
    assert not math.isnan(r.on_score) and r.cross_score == 100.0


def test_no_candidate_in_borough():
    install(*cross_streets("3"))
    r = run("ELM ST", "OAK AVE", "QUEENS")[0].iloc[0]
    assert r.status == "no_candidate_in_borough" and r.on_match is None
    assert r.on_score == 100.0  # the exact name exists, just not in Queens


def test_unknown_borough_label_means_citywide():
    install(*cross_streets("3"))
    assert run("ELM ST", "OAK AVE", "(blank)")[0].iloc[0].status == "resolved"


# ------------------------------------------------------------------ contract
def test_one_result_row_per_input_row_and_columns():
    install(*cross_streets("1", 0, 0), *cross_streets("3", 20_000, 0))
    rows = pd.DataFrame({
        "collision_id": ["a", "b", "c", "d", "e", "f"],
        "borough": ["BROOKLYN", "", "", "BROOKLYN", "", "QUEENS"],
        "on_street_name": ["ELM ST", "ELM ST", "ELM ST", "ELM ST", "ZZZZ QQQQ", "ELM ST"],
        "cross_street_name": ["OAK AVE", "OAK AVE", "ELM ST", None, "OAK AVE", "OAK AVE"]})
    res, clu = resolve.geocode(rows)
    assert list(res.columns) == list(resolve.RESULT_COLUMNS)
    assert list(clu.columns) == list(resolve.CLUSTER_COLUMNS)
    assert res["collision_id"].tolist() == rows["collision_id"].tolist()
    assert res["status"].tolist() == ["resolved", "ambiguous", "same_street", "not_attempted",
                                      "no_candidate", "no_candidate_in_borough"]
    assert set(res["status"]) <= set(resolve.STATUSES)
    resolved = res["status"] == "resolved"
    assert res.loc[resolved, ["latitude", "longitude"]].notna().all().all()
    assert res.loc[~resolved, ["latitude", "longitude"]].isna().all().all()
    assert res["borough_boundary"].dtype == bool and res["n_clusters"].dtype.kind == "i"
    assert set(clu["collision_id"]) == {"a", "b"}  # every row with at least one cluster
    assert (clu.groupby("collision_id").size() == pd.Series({"a": 1, "b": 2})).all()
    assert set(res.loc[res["status"] == "ambiguous", "reason"]) <= set(resolve.AMBIGUOUS_REASONS)


def test_duplicate_inputs_get_identical_results():
    install(*cross_streets("3"))
    res, clu = run("ELM ST", "OAK AVE", n=3)
    assert len(res) == 3 and res["latitude"].nunique() == 1
    assert len(clu) == 3 and clu["collision_id"].tolist() == ["c0", "c1", "c2"]


def test_empty_input():
    install(*cross_streets("3"))
    rows = pd.DataFrame({c: pd.Series(dtype=object) for c in resolve.INPUT_COLUMNS})
    res, clu = resolve.geocode(rows)
    assert len(res) == 0 and len(clu) == 0
    assert list(res.columns) == list(resolve.RESULT_COLUMNS)


def test_coordinate_columns_rejected():
    install(*cross_streets("3"))
    rows = pd.DataFrame({"collision_id": ["a"], "borough": [""], "on_street_name": ["ELM ST"],
                         "cross_street_name": ["OAK AVE"], "latitude": [40.7]})
    with pytest.raises(ValueError, match="coordinates"):
        resolve.geocode(rows)
    with pytest.raises(ValueError, match="missing"):
        resolve.geocode(rows[["collision_id", "borough"]])


def test_contract_constants_unchanged():
    assert resolve.INPUT_COLUMNS == ("collision_id", "borough", "on_street_name", "cross_street_name")
    assert resolve.FORBIDDEN_INPUT == ("latitude", "longitude", "location")
    assert len(resolve.RESULT_COLUMNS) == 13 and len(resolve.CLUSTER_COLUMNS) == 7
    assert resolve.METHODS == ("node", "crossing", "near")


def test_generic_names_not_searched():
    install(seg("ALLEY", "3", (0, 0), (0, 500)), seg("OAK AVE", "3", (-500, 500), (500, 500)))
    assert run("ALLEY", "OAK AVE")[0].iloc[0].status == "no_candidate"


# ------------------------------------------------------------------ helpers
def test_single_linkage_chains_within_radius():
    x = np.array([0.0, 90.0, 180.0, 1000.0, 1050.0])
    lab = resolve._single_linkage(x, np.zeros(5), 100.0)
    assert lab.tolist() == [0, 0, 0, 1, 1]  # 0 and 180 link through 90
    assert resolve._single_linkage(x[:1], np.zeros(1), 100.0).tolist() == [0]


def test_vocabulary_matches_candidates_module():
    install(*cross_streets("3"))
    v = resolve.get_context().vocab
    assert list(v["name"]) == ["ELM ST", "OAK AVE"]
    assert cand.accept(cand.match_strings(["Elm Street"], v)["Elm Street"])[0].name == "ELM ST"


# ------------------------------------------------------------------ LION names on CSCL geometry
def lion_world(use_lion: bool):
    """Manhattan AVE OF THE AMERICAS carries the LION alternate 6 AVENUE; Brooklyn has 6 AVE."""
    def s(name, code, pid, *pts):
        d = seg(name, code, *pts)
        d["physicalid"] = pid
        return d

    segs = [
        s("AVE OF THE AMERICAS", "1", "10", (0, 0), (0, 500)),
        s("AVE OF THE AMERICAS", "1", "10", (0, 500), (0, 1000)),
        s("W  24 ST", "1", "11", (-500, 500), (0, 500)),
        s("W  24 ST", "1", "11", (0, 500), (500, 500)),
        s("6 AVE", "3", "20", (20_000, 0), (20_000, 500)),
        s("6 AVE", "3", "20", (20_000, 500), (20_000, 1000)),
        s("9 ST", "3", "21", (19_500, 500), (20_000, 500)),
        s("9 ST", "3", "21", (20_000, 500), (20_500, 500)),
    ]
    gdf = gpd.GeoDataFrame(segs, geometry="geometry", crs="EPSG:2263")
    lion = pd.DataFrame([
        ("10", "AVENUE OF THE AMERICAS", "primary"), ("10", "6 AVENUE", "alternate"),
        ("11", "WEST 24 STREET", "primary"), ("20", "6 AVENUE", "primary"),
        ("21", "9 STREET", "primary")], columns=["physical_id", "name", "name_type"])
    table, _ = cand.build_name_table(gdf, lion if use_lion else None)
    resolve.set_context(resolve.Context.from_centerline(gdf, table=table))


def test_lion_alternate_resolves_on_manhattan_segment():
    lion_world(True)
    res, _ = run("6 AVENUE", "WEST 24 STREET")
    r = res.iloc[0]
    assert r.status == "resolved" and r.borough_inferred == "MANHATTAN" and r.method == "node"
    _, lat = TO_LL.transform(X0, Y0 + 500)
    assert r.latitude == pytest.approx(lat, abs=1e-6)
    assert (r.on_match, r.cross_match) == ("6 AVE", "W 24 ST")


def test_lion_same_name_resolves_on_brooklyn_segment():
    lion_world(True)
    r = run("6 AVE", "9 STREET")[0].iloc[0]
    assert r.status == "resolved" and r.borough_inferred == "BROOKLYN"
    _, lat = TO_LL.transform(X0 + 20_000, Y0 + 500)
    assert r.latitude == pytest.approx(lat, abs=1e-6)
    # with the borough known, the name's presence in that borough decides
    assert run("6 AVE", "WEST 24 STREET", "BROOKLYN")[0].iloc[0].status == "no_candidate_in_borough"
    assert run("6 AVE", "WEST 24 STREET", "MANHATTAN")[0].iloc[0].status == "resolved"


def test_lion_switch_off_gives_cscl_only_behaviour():
    lion_world(False)
    assert run("6 AVE", "9 STREET")[0].iloc[0].status == "resolved"
    r = run("6 AVE", "WEST 24 STREET")[0].iloc[0]
    assert r.status == "no_intersection"  # 6 AVE exists only in Brooklyn without LION


def test_alternate_does_not_move_geometry():
    lion_world(True)
    ctx = resolve.get_context()
    n = ctx.name("6 AVE")
    assert len(n.lines) == 4  # Brooklyn (2) + Manhattan (2) CSCL parts, nothing else
    assert sorted(set(n.code.tolist())) == [1, 3]
