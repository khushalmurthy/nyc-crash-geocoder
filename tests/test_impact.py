"""Impact analysis: node snapping, tie handling, rank-change logic on tiny synthetic data."""

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString

from crash_geocoder import config, impact


def tiny_cl() -> gpd.GeoDataFrame:
    # Two streets crossing at (0, 0), plus an ALLEY that touches only one street (no node).
    lines = [LineString([(-1000, 0), (0, 0)]), LineString([(0, 0), (1000, 0)]),
             LineString([(0, -1000), (0, 0)]), LineString([(0, 0), (0, 1000)]),
             LineString([(1000, 0), (1000, 500)])]
    return gpd.GeoDataFrame({"physicalid": [1, 2, 3, 4, 5],
                             "full_street_name": ["MAIN ST", "MAIN ST", "OAK AVE", "OAK AVE", "ALLEY"],
                             "boroughcode": ["1"] * 5}, geometry=lines, crs=2263)


def test_nodes_need_two_distinct_names():
    nodes = impact.build_nodes(tiny_cl())
    assert len(nodes) == 1                       # (0,0) only; MAIN/ALLEY at (1000,0) excluded as generic
    assert nodes.iloc[0]["label"] == "MAIN ST & OAK AVE"


def test_snap_node_within_radius_else_segment():
    cl = tiny_cl()
    nodes = impact.build_nodes(cl)
    r_ft = config.IMPACT_SNAP_M * impact.M_TO_FT
    s = impact.snap([r_ft - 1, r_ft + 50], [0, 0], nodes, cl)
    assert s["key"].iloc[0].startswith("N:")
    assert s["key"].iloc[1] == "S:2"             # past the radius: nearest segment (MAIN ST east)
    assert "[segment]" in s["label"].iloc[1]


def test_competition_rank_ties_share_lowest_rank():
    r = impact.competition_rank(pd.Series({"a": 5, "b": 3, "c": 3, "d": 1}))
    assert r.to_dict() == {"a": 1, "b": 2, "c": 2, "d": 4}


def test_top_set_includes_ties_at_cutoff():
    before = pd.Series({"a": 5, "b": 3, "c": 3, "d": 1})
    c = impact.compare_top(before, before, {}, n=2)
    assert c["size_before"] == 3                 # b and c tie at rank 2
    assert c["overlap"] == 3 and len(c["entries"]) == 0 and len(c["exits"]) == 0
    assert c["tau"] == pytest.approx(1.0)


def test_rank_change_entries_exits():
    before = pd.Series({"a": 10, "b": 9, "c": 8, "d": 7})
    after = before.copy()
    after["d"] = 12                              # d jumps from rank 4 to rank 1
    after["e"] = 8                               # new location that was absent before
    c = impact.compare_top(before, after, {"d": "D"}, n=2)
    t = c["table"].set_index("key")
    assert t.loc["d", "rank_before"] == 4 and t.loc["d", "rank_after"] == 1
    assert t.loc["d", "rank_change"] == 3        # positive = moved up
    assert list(c["entries"]["key"]) == ["d"] and set(c["exits"]["key"]) == {"b"}
    assert t.loc["d", "label"] == "D"
    assert t.loc["e", "count_before"] == 0 if "e" in t.index else True


def test_kendall_tau_b():
    assert impact.kendall_tau_b([1, 2, 3], [1, 2, 3]) == pytest.approx(1.0)
    assert impact.kendall_tau_b([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
    assert impact.kendall_tau_b([1, 1, 2], [1, 2, 3]) == pytest.approx(2 / np.sqrt(2 * 3))
    assert np.isnan(impact.kendall_tau_b([1, 1], [1, 2]))


def test_scenarios_flag_near_and_fuzzy():
    rec = pd.DataFrame({"method": ["node", "near", "node"], "on_score": [100.0, 100.0, 90.0],
                        "cross_score": [100.0, 100.0, 100.0]})
    sc = impact.scenarios(rec)
    assert sc["all_resolved"].tolist() == [True, True, True]
    assert sc["no_near_miss"].tolist() == [True, False, True]
    assert sc["no_near_miss_exact_names"].tolist() == [True, False, False]
