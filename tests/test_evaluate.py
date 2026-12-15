from datetime import date

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString

from crash_geocoder import __main__ as cli
from crash_geocoder import config, evaluate, resolve

LAT0, LON0 = 40.7, -73.9
M_PER_DEG_LAT = 111_000.0


def dlat(meters: float) -> float:
    return meters / M_PER_DEG_LAT


# id -> (status, reason, dlat_m, inferred borough, needs_fuzzy, truth borough, on_match, cross_match)
PLAN = {
    "a": ("resolved", None, 0, "MANHATTAN", False, "MANHATTAN", "BROADWAY", "W 4 ST"),
    "b": ("resolved", None, 100, "2", True, "BRONX", "MAIN ST", "2 AVE"),
    "c": ("resolved", None, 500, "BROOKLYN", True, "QUEENS", "PARK AVE", "E 14 ST"),
    "d": ("ambiguous", "multi_borough", None, None, True, "QUEENS", "2 AVE", "E 14 ST"),
    "e": ("no_candidate", None, None, None, True, "BRONX", "", ""),
    "f": ("same_street", None, None, None, False, "BRONX", "", ""),
}


def make_pop() -> pd.DataFrame:
    ids = sorted(PLAN)
    return pd.DataFrame({
        "collision_id": ids, "split": "dev",
        "borough": [PLAN[i][5] for i in ids],
        "on_street_name": ["BROADWAY", "MAIN ST", "PARK AVE", "2 AVE", "FOO BAR RAMP", "5 AVE"],
        "cross_street_name": ["W 4 ST", "2 AVE", "E 14 ST", "E 14 ST", "BAZ QUX", "5 AVE"],
        "latitude": LAT0, "longitude": LON0})


def make_truth(pop) -> pd.DataFrame:
    x, y = evaluate.to_xy(pop["latitude"], pop["longitude"])
    return pd.DataFrame({"collision_id": pop["collision_id"], "truth_x": x, "truth_y": y,
                         "truth_borough": [PLAN[i][5] for i in pop["collision_id"]]})


class FakeGeocode:
    """Obeys the contract and asserts it never sees coordinates."""

    def __init__(self):
        self.calls = []

    def __call__(self, rows, *, fuzzy=True):
        assert tuple(rows.columns) == resolve.INPUT_COLUMNS
        assert not {c.lower() for c in rows.columns} & set(resolve.FORBIDDEN_INPUT)
        self.calls.append((fuzzy, rows["borough"].tolist(), len(rows)))
        recs, cl = [], []
        for cid in rows["collision_id"]:
            status, reason, dm, inf, needs_fuzzy, _, onm, crm = PLAN[cid]
            if needs_fuzzy and not fuzzy:
                status, reason, dm, inf = "no_candidate", None, None, None
            rec = dict.fromkeys(resolve.RESULT_COLUMNS)
            rec.update(collision_id=cid, status=status, reason=reason, borough_inferred=inf,
                       on_match=onm if status != "no_candidate" else None,
                       cross_match=crm if status != "no_candidate" else None,
                       on_score=100.0, cross_score=100.0)
            if status == "resolved":
                rec.update(latitude=LAT0 + dlat(dm), longitude=LON0, method="node")
            if status == "ambiguous":
                # near cluster 0 m away (n_points 1), biggest cluster 1 km away (n_points 5)
                cl.append({"collision_id": cid, "cluster_id": 0, "latitude": LAT0,
                           "longitude": LON0, "boroughcodes": "4", "n_points": 1,
                           "via_names": "x"})
                cl.append({"collision_id": cid, "cluster_id": 1, "latitude": LAT0 + dlat(1000),
                           "longitude": LON0, "boroughcodes": "1", "n_points": 5,
                           "via_names": "y"})
            recs.append(rec)
        clusters = pd.DataFrame(cl, columns=list(resolve.CLUSTER_COLUMNS))
        return pd.DataFrame(recs, columns=list(resolve.RESULT_COLUMNS)), clusters


def toy_cl(truth) -> gpd.GeoDataFrame:
    x, y = truth["truth_x"].iloc[0], truth["truth_y"].iloc[0]
    return gpd.GeoDataFrame(
        {"full_street_name": ["BROADWAY", "W 4 ST", "UNNAMED ST"], "boroughcode": ["1", "1", "2"]},
        geometry=[LineString([(x - 50, y), (x + 50, y)]), LineString([(x, y - 50), (x, y + 50)]),
                  LineString([(x - 20, y + 5), (x + 20, y + 5)])], crs=2263)


@pytest.fixture
def out():
    pop = make_pop()
    truth = make_truth(pop)
    return evaluate.evaluate_population(pop, truth, toy_cl(truth), FakeGeocode(), ["dev"])


def row(out, cond, method, borough="ALL"):
    m = out.tables["metrics"]
    return m[(m.condition == cond) & (m.method == method) & (m.truth_borough == borough)].iloc[0]


def test_metrics_hand_computed(out):
    r = row(out, "borough_recorded", "baseline")
    assert r.n == 6 and r.n_resolved == 3 and r.n_ambiguous == 1
    assert r.n_no_match == 1 and r.n_same_street == 1
    assert r.pct_resolved == pytest.approx(50.0)
    assert r.median_err_m == pytest.approx(100.0, rel=0.02)  # errors 0, 100, 500 m
    assert r.pct_within_50m_of_resolved == pytest.approx(100 / 3)
    assert r.pct_within_200m_of_resolved == pytest.approx(200 / 3)
    assert r.pct_within_50m_of_all == pytest.approx(100 / 6)
    assert r.pct_within_200m_of_all == pytest.approx(200 / 6)
    assert np.isnan(r.pct_borough_inferred_correct)  # only reported when borough hidden
    h = row(out, "borough_hidden", "baseline")
    assert h.pct_borough_inferred_correct == pytest.approx(200 / 3)  # a ok, b ok (code 2), c wrong
    bx = row(out, "borough_hidden", "baseline", "BRONX")
    assert bx.n == 3 and bx.n_resolved == 1 and bx.median_err_m == pytest.approx(100, rel=0.02)
    e = row(out, "borough_hidden", "exact_only")
    assert e.n_resolved == 1 and e.n_no_match == 4  # b, c, d, e need fuzzy


def test_invariant_sums(out):
    m = out.tables["metrics"]
    parts = ["n_resolved", "n_ambiguous", "n_no_match", "n_same_street", "n_not_attempted"]
    assert (m[parts].sum(axis=1) == m["n"]).all()
    bad = pd.DataFrame({"status": ["resolved", "weird"]})
    with pytest.raises(ValueError):
        evaluate.validate_result(
            pd.DataFrame({c: ["x"] for c in resolve.RESULT_COLUMNS} | {"status": ["weird"]}),
            pd.Series(["x"]))
    del bad


def test_result_must_cover_input():
    res = pd.DataFrame({c: [] for c in resolve.RESULT_COLUMNS})
    with pytest.raises(ValueError):
        evaluate.validate_result(res, pd.Series(["a"]))


def test_geocode_input_has_no_coordinates():
    pop = make_pop()
    inp = evaluate.make_input(pop, "borough_recorded")
    assert tuple(inp.columns) == resolve.INPUT_COLUMNS
    fake = FakeGeocode()
    evaluate.run_cell(pop, make_truth(pop), fake, "borough_hidden", True)  # fake asserts columns


def test_borough_hidden_blanks_borough():
    pop = make_pop()
    truth = make_truth(pop)
    rec, hid = FakeGeocode(), FakeGeocode()
    evaluate.run_cell(pop, truth, rec, "borough_recorded", True)
    evaluate.run_cell(pop, truth, hid, "borough_hidden", True)
    assert any(rec.calls[0][1]) and set(rec.calls[0][1]) == set(pop["borough"])
    assert set(hid.calls[0][1]) == {""}
    with pytest.raises(ValueError):
        evaluate.make_input(pop, "nope")


def test_one_geocode_call_per_cell():
    pop = make_pop()
    fake = FakeGeocode()
    evaluate.evaluate_population(pop, make_truth(pop), toy_cl(make_truth(pop)), fake, ["dev"])
    assert len(fake.calls) == 6 and all(c[2] == len(pop) for c in fake.calls)  # whole frame


def test_cscl_only_toggles_lion_and_restores(monkeypatch):
    seen, ctx = [], []
    monkeypatch.setattr(config, "USE_LION_NAMES", True, raising=False)
    monkeypatch.setattr(resolve, "set_context", lambda c: ctx.append(c), raising=False)

    class Spy(FakeGeocode):
        def __call__(self, rows, *, fuzzy=True):
            seen.append(config.USE_LION_NAMES)
            return super().__call__(rows, fuzzy=fuzzy)

    pop = make_pop()
    truth = make_truth(pop)
    o = evaluate.evaluate_population(pop, truth, toy_cl(truth), Spy(), ["dev"])
    # method order baseline, cscl_only, exact_only; two conditions each
    assert seen == [True, True, False, False, True, True]
    assert config.USE_LION_NAMES is True
    assert ctx == [None, None]  # reset before and after the cscl_only scope
    assert set(o.tables["metrics"].method) == {"baseline", "cscl_only", "exact_only"}


def test_cscl_only_restores_on_error_and_fails_loudly(monkeypatch):
    monkeypatch.setattr(config, "USE_LION_NAMES", True, raising=False)
    monkeypatch.setattr(resolve, "set_context", lambda c: None, raising=False)
    with pytest.raises(KeyError), evaluate.method_scope("cscl_only"):
        assert config.USE_LION_NAMES is False
        raise KeyError("x")
    assert config.USE_LION_NAMES is True
    monkeypatch.delattr(resolve, "set_context")
    with pytest.raises(RuntimeError, match="set_context"), evaluate.method_scope("cscl_only"):
        pass
    monkeypatch.delattr(config, "USE_LION_NAMES")
    monkeypatch.setattr(resolve, "set_context", lambda c: None, raising=False)
    with pytest.raises(RuntimeError, match="USE_LION_NAMES"), evaluate.method_scope("cscl_only"):
        pass
    with evaluate.method_scope("baseline"):  # other methods never touch the switch
        pass


def test_lion_info_reads_newest_meta(tmp_path):
    for ts, ver in (("20261215T001020Z", "26b"), ("20261215T001321Z", "26c")):
        d = tmp_path / "lion" / f"snapshot={ts}"
        d.mkdir(parents=True)
        (d / "_meta.json").write_text(f'{{"lion_version": "{ver}", "zip_sha256": "abc{ver}"}}')
    li = evaluate.lion_info(tmp_path)
    assert li["version"] == "26c" and li["snapshot"] == "snapshot=20261215T001321Z"
    assert li["sha256"] == "abc26c" and li["present"]
    assert not evaluate.lion_info(tmp_path / "none")["present"]


def test_ambiguity_audit(out):
    a = out.tables["ambiguity"]
    r = a[(a.condition == "borough_hidden") & (a.method == "baseline") & (a.reason == "ALL")].iloc[0]
    assert r.n_ambiguous == 1 and r.n_with_clusters == 1
    assert r.pct_truth_within_200m_of_a_cluster == 100.0
    assert r.pct_largest_cluster_guess_over_200m == 100.0  # biggest cluster is 1 km away
    mb = a[(a.condition == "borough_hidden") & (a.method == "baseline")
           & (a.reason == "multi_borough")].iloc[0]
    assert mb.n_ambiguous == 1


def test_categories_and_examples(out):
    c = out.tables["categories"]
    c = c[(c.condition == "borough_hidden") & (c.method == "baseline")].set_index("category")["n"]
    # a ok; b ok; c wrong_borough (BROOKLYN vs QUEENS) and far; d ambiguous; e no_candidate with
    # a RAMP keyword -> highway_ramp; f same_street
    assert c["ok"] == 2 and c["wrong_borough"] == 1 and c["ambiguous_intersection"] == 1
    assert c["highway_ramp"] == 1 and c["same_street"] == 1 and c["far"] == 0
    assert c.sum() == 6
    ex = out.tables["examples"]
    assert set(ex.category) == {"wrong_borough", "ambiguous_intersection", "highway_ramp",
                                "same_street"}


def test_missing_alias_vs_typo():
    df = pd.DataFrame({
        "collision_id": ["m", "t"], "status": "no_candidate", "inferred_name": None,
        "truth_borough": "MANHATTAN", "err_m": np.nan, "on_match": None, "cross_match": None,
        "on_street_name": ["SOME OLD NAME", "BRODWAY"], "cross_street_name": ["W 4 ST"] * 2})
    names = {"m": {"BROADWAY", "W 4 ST"}, "t": {"BROADWAY", "W 4 ST"}}
    # both rows: neither street matched, so both raw strings are checked. "SOME OLD NAME" is
    # far from every true name -> missing_alias. "BRODWAY" is close to BROADWAY and W 4 ST exact.
    cat = evaluate.categorize(df, names)
    assert list(cat) == ["missing_alias", "typo_unmatched"]
    assert evaluate.categorize(df, {})[0] == "typo_unmatched"  # no true names known


def test_highway_alias_counts_toward_lion_gate():
    df = pd.DataFrame({
        "collision_id": ["h", "n"], "status": "no_candidate", "inferred_name": None,
        "truth_borough": "MANHATTAN", "err_m": np.nan, "on_match": None, "cross_match": None,
        "on_street_name": ["TRIBOROUGH BRIDGE", "SOME OLD NAME"],
        "cross_street_name": ["W 4 ST", "W 4 ST"]})
    names = {"h": {"ROBERT F KENNEDY BRG", "W 4 ST"}, "n": {"BROADWAY", "W 4 ST"}}
    assert list(evaluate.categorize(df, names)) == ["highway_ramp", "missing_alias"]
    assert evaluate.missing_alias_flag(df, names).all()  # flag ignores category priority
    flags = pd.DataFrame([{"split": "dev", "condition": "borough_hidden", "method": "baseline",
                           "n": 100, "n_missing_alias_flag": 2, "pct_missing_alias_flag": 2.0,
                           "n_highway_ramp_also_alias": 1}])
    g = evaluate.lion_gate_table(flags).iloc[0]
    assert g.n_missing_alias == 2 and g.n_highway_ramp_also_alias == 1 and g.gate_exceeded


def test_alias_constants_live_in_config():
    assert evaluate.ALIAS_SNAP_M is config.ALIAS_SNAP_M
    assert config.ALIAS_SIM_MAX == 60.0 and config.LION_GATE_PCT == 1.0


def test_borough_boundary_rule():
    df = pd.DataFrame({
        "collision_id": ["p", "q", "r", "s"], "status": "resolved",
        "inferred_name": ["BROOKLYN", "BROOKLYN", "BROOKLYN", "BROOKLYN"],
        "truth_borough": ["QUEENS", "QUEENS", "QUEENS", "BROOKLYN"],
        "borough_boundary": [True, False, True, True],
        "res_lat": LAT0, "res_lon": LON0, "err_m": 1.0,
        "on_street_name": "A ST", "cross_street_name": "B ST"})
    cl = pd.DataFrame({
        "collision_id": ["p", "p", "q", "s"], "cluster_id": [0, 1, 0, 0],
        "latitude": [LAT0, LAT0 + dlat(500), LAT0, LAT0], "longitude": LON0,
        "boroughcodes": ["3,4", "1", "3,4", "3"], "n_points": 1, "via_names": "x"})
    out = evaluate.apply_boundary_rule(df, cl)
    # p: boundary, nearest cluster has QUEENS -> rescued. q: not boundary. r: no cluster record.
    # s: already right, not counted as rescued.
    assert list(out.boundary_rescued) == [True, False, False, False]
    assert list(out.inferred_ok) == [True, False, False, True]
    assert evaluate.cell_metrics(out, True)["pct_borough_inferred_correct"] == 50.0
    assert evaluate.cell_metrics(out, True)["n_boundary_rescued"] == 1
    cat = list(evaluate.categorize(out, {}))
    assert cat == ["ok", "wrong_borough", "wrong_borough", "ok"]
    assert evaluate._cluster_boroughs("[3, 4]") == {"BROOKLYN", "QUEENS"}
    assert evaluate._cluster_boroughs(["QUEENS"]) == {"QUEENS"}


def test_far_over_1km_and_street_distance(out):
    f = out.tables["alias_flag"]
    assert {"n_far_over_1km", "n_boundary_rescued"} <= set(f.columns)
    ex = out.tables["examples"]
    assert {"on_dist_m", "cross_dist_m"} <= set(ex.columns)
    pop = make_pop()
    truth = make_truth(pop)
    cl = toy_cl(truth)
    sub = pd.DataFrame({"on_match": ["BROADWAY"], "cross_match": ["W 4 ST"],
                        "truth_x": [truth.truth_x.iloc[0] + 100], "truth_y": [truth.truth_y.iloc[0]]})
    d = evaluate.matched_street_dist(sub, cl, cl["full_street_name"].map(evaluate._simple_norm))
    # point is 100 ft east of the origin: BROADWAY ends 50 ft short of it, W 4 ST is 100 ft away
    assert d.on_dist_m.iloc[0] == pytest.approx(50 * evaluate.FT_TO_M, abs=0.01)
    assert d.cross_dist_m.iloc[0] == pytest.approx(100 * evaluate.FT_TO_M, abs=0.01)


def test_far_and_no_intersection():
    base = {"collision_id": ["x", "y"], "inferred_name": ["BRONX", None], "truth_borough": "BRONX",
            "on_match": "A", "cross_match": "B", "on_street_name": "A ST", "cross_street_name": "B ST"}
    far = pd.DataFrame(base | {"status": ["resolved", "no_intersection"], "err_m": [250.0, np.nan]})
    assert list(evaluate.categorize(far, {})) == ["far", "no_intersection"]


def test_true_names_and_truth_borough():
    pop = make_pop()
    truth = make_truth(pop)
    cl = toy_cl(truth)
    names = evaluate.true_names(truth, cl, ["e"])
    assert names["e"] == {"BROADWAY", "W 4 ST"}  # UNNAMED ST is generic, excluded
    t = evaluate.compute_truth(pop, cl)
    assert set(t.truth_borough) <= {"MANHATTAN", "BRONX", "(other)"}


def test_string_features():
    df = pd.DataFrame({"on_street_name": ["5 AVENUE", "Broadway", "E 14 ST", "7 AVE"],
                       "cross_street_name": ["W 4 STREET", "W 4 ST", "2 AVE", "x"],
                       "on_score": [100, 80, 100, 90], "cross_score": [100, 90, 100, 100]})
    f = evaluate.string_features(df, "g")
    assert f["pct_lowercase"] == 50.0
    assert f["pct_long_suffix"] == pytest.approx(100 / 3)  # AVENUE vs ST, AVE; Broadway unknown
    assert f["pct_both_exact"] == 50.0
    assert f["on_score_q50"] == 95.0


def test_tuning_refuses_test_splits(tmp_path):
    for s in config.TEST_SPLITS:
        with pytest.raises(ValueError, match="refuses"):
            evaluate.check_tuning_splits([s])
        with pytest.raises(ValueError, match="refuses"):
            evaluate.run_tuning([s], interim=tmp_path)
    with pytest.raises(ValueError):
        evaluate.check_tuning_splits(["dev", "test"])
    assert evaluate.check_tuning_splits(["era_dev", "dev"]) == ["dev", "era_dev"]
    assert cli.main(["evaluate", "--splits", "test"]) == 2
    assert not list(tmp_path.iterdir())  # nothing written


def test_final_run_guard(tmp_path):
    path = tmp_path / "final_run.json"
    evaluate.guard_final(path, force=False)  # absent: fine
    path.write_text("{}")
    with pytest.raises(FileExistsError):
        evaluate.guard_final(path, force=False)
    evaluate.guard_final(path, force=True)
    with pytest.raises(FileExistsError):
        evaluate.run_final(force=False, interim=tmp_path, reports=tmp_path / "r")
    assert not (tmp_path / "r").exists()  # refused before writing anything
    assert cli.main(["evaluate", "--final", "--splits", "dev"]) == 2


EV = {"median_m": 0.5, "sample": 200000, "early_total": 553388, "early_invalid": 17,
      "lower_valid_pct": 0.03, "lower_invalid_pct": 12.0}


def _render(out, mode):
    meta = {"mode": mode, "splits": ["dev"], "sizes": out.split_sizes, "generated": "t",
            "commit": "c", "pull": {"bulk_ts": "b", "inc_ts": "i"},
            "thresholds": evaluate._thresholds(), "alias": {"present": False}, "invalid_n": 2}
    if mode == "final":
        inv = pd.DataFrame({c: ["x", "y"] for c in resolve.RESULT_COLUMNS} | {
            "status": ["resolved", "ambiguous"], "reason": [None, "multi_borough"],
            "borough_present": ["blank", "present"]})
        out.tables["invalid_status"] = evaluate.invalid_status_table(inv)
    return evaluate.render_report(out, meta, EV)


@pytest.mark.parametrize("mode", ["tuning", "final"])
def test_caveat_in_summary_and_headline(out, mode):
    text = _render(out, mode)
    summary = text.split("## Summary")[1].split("\n## ")[0]
    headline = text.split("## Headline results")[1].split("\n## ")[0]
    assert evaluate.GROUND_TRUTH_CAVEAT in summary
    assert evaluate.GROUND_TRUTH_CAVEAT in headline
    # caveat comes before the headline table
    assert headline.index(evaluate.GROUND_TRUTH_CAVEAT) < headline.index("| split |")
    assert "evidence, not proof" in headline
    assert ("TUNING" in text.splitlines()[0]) == (mode == "tuning")
    assert ("no ground truth: not an accuracy figure" in text) == (mode == "final")
    assert text.count("exact_only") >= 2  # baseline and exact_only are in the tables
    assert "cscl_only" in headline and "Alternate street names (LION)" in text
    assert evaluate.LION_GATE_DECISION in text
    assert "not curated aliases" in text


def test_alias_provenance(tmp_path):
    con = duckdb.connect()
    con.register("df", pd.DataFrame({
        "collision_id": ["t1", "d1", "i1"],
        "crash_date": [date(2026, 3, 1), date(2025, 3, 1), date(2026, 3, 1)],
        "latitude": [40.7, 40.7, None], "longitude": [-73.9, -73.9, None]}))
    con.execute("CREATE VIEW crashes AS SELECT * FROM df")
    no_ret = tmp_path / "none_r.csv"
    missing = evaluate.alias_provenance(con, tmp_path / "none.csv", no_ret)
    assert missing["present"] is False
    p = tmp_path / "a.csv"
    pd.DataFrame({"alias": ["A", "B", "C"], "target": ["X", "Y", "Z"],
                  "source": ["dev", "dev", "invalid"],
                  "example_collision_id": ["d1", "t1", "i1"]}).to_csv(p, index=False)
    r = evaluate.alias_provenance(con, p, no_ret)
    assert r["retired"]["present"] is False
    assert r["n"] == 3 and r["n_in_test"] == 1 and r["n_source_mismatch"] == 1
    assert dict(zip(r["by_source"].source, r["by_source"].n, strict=True)) == {"dev": 2, "invalid": 1}


# ---------------------------------------------------------------- data-gated
needs_data = pytest.mark.skipif(
    not list(config.RAW_DIR.glob("crashes/batch=*/_SUCCESS")), reason="no completed crash batch")


@needs_data
def test_splits_do_not_overlap():
    from crash_geocoder import db, splits

    con = db.connect()
    splits.create_split_view(con)
    dup = con.execute("""SELECT COUNT(*) FROM (SELECT collision_id FROM crash_splits
                         GROUP BY 1 HAVING COUNT(*) > 1)""").fetchone()[0]
    assert dup == 0
    held = ", ".join(f"'{s}'" for s in config.HELD_OUT_SPLITS)
    n_held, n_distinct = con.execute(
        f"SELECT COUNT(*), COUNT(DISTINCT collision_id) FROM crash_splits WHERE split IN ({held})"
    ).fetchone()
    assert n_held == n_distinct
    pop = evaluate.load_population(con, ["test", "dev"])
    assert set(pop["split"]) == {"test", "dev"}
    assert not (set(pop.loc[pop.split == "test", "collision_id"])
                & set(pop.loc[pop.split == "dev", "collision_id"]))
    f = config.SPLITS_DIR / "splits.parquet"
    if f.exists():
        on_disk = pd.read_parquet(f)
        assert on_disk["collision_id"].is_unique


def test_alias_provenance_checks_active_and_retired(tmp_path):
    con = duckdb.connect()
    con.register("df", pd.DataFrame({
        "collision_id": ["t1", "d1", "i1"],
        "crash_date": [date(2026, 3, 1), date(2025, 3, 1), date(2026, 3, 1)],
        "latitude": [40.7, 40.7, None], "longitude": [-73.9, -73.9, None]}))
    con.execute("CREATE VIEW crashes AS SELECT * FROM df")
    act, ret = tmp_path / "a.csv", tmp_path / "r.csv"
    pd.DataFrame({"alias": ["A"], "target": ["X"], "source": ["invalid"],
                  "example_collision_id": ["i1"]}).to_csv(act, index=False)
    pd.DataFrame({"alias": ["B", "C"], "target": ["Y", "Z"], "source": ["invalid", "dev"],
                  "example_collision_id": ["i1", "t1"],
                  "retired": "covered by LION"}).to_csv(ret, index=False)
    r = evaluate.alias_provenance(con, act, ret)
    assert r["n"] == 1 and r["retired"]["n"] == 2
    assert dict(zip(r["retired"]["by_source"].source, r["retired"]["by_source"].n,
                    strict=True)) == {"dev": 1, "invalid": 1}
    assert r["n_in_test"] == 1  # the retired file's test-split example is caught
    assert r["n_source_mismatch"] == 1  # retired "dev" alias whose example is in test


def test_final_run_is_self_contained(tmp_path, monkeypatch):
    pop = make_pop().assign(split="test")
    truth = make_truth(pop)
    monkeypatch.setattr(config, "TEST_SPLITS", ("test",))
    monkeypatch.setattr(evaluate, "_setup", lambda names: (duckdb.connect(), toy_cl(truth), pop,
                                                           truth))
    monkeypatch.setattr(evaluate.splits_mod, "write_splits", lambda con: None)
    monkeypatch.setattr(evaluate, "load_invalid_population", lambda con: pop[
        list(resolve.INPUT_COLUMNS)].iloc[:2])
    monkeypatch.setattr(evaluate, "alias_provenance",
                        lambda con: {"present": False, "retired": {"present": False}})
    monkeypatch.setattr(evaluate, "load_evidence", lambda con, reports=None: EV)
    interim, reports = tmp_path / "interim", tmp_path / "reports"
    path = evaluate.run_final(geocode_fn=FakeGeocode(), interim=interim, reports=reports)
    text = path.read_text()
    assert "Alternate street names (LION)" in text
    assert evaluate.LION_GATE_DECISION in text
    assert "final-split failure statistic; not used for any decision" in text
    assert "Source: tuning" not in text and "TUNING" not in text
    assert text.count("tuning_20261215T000616Z") == 1  # only inside the fixed decision statement
    assert (reports / "recovery_eval_tables" / "lion_gate.csv").exists()
    assert not list(interim.glob("tuning_*"))
