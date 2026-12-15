"""Tests for candidates.py. Synthetic vocabularies for logic; real raw strings (invalid rows or
dev/era_dev only) for examples. Data-gated tests use the local CSCL snapshot."""

import pandas as pd
import pytest

from crash_geocoder import candidates as C
from crash_geocoder import config


def vocab_of(*entries):
    """entries: (official name, boroughcode). One segment per entry."""
    return C.build_vocabulary(pd.DataFrame(entries, columns=["full_street_name", "boroughcode"]))


VOCAB = vocab_of(
    ("FLATBUSH AVE", "3"), ("FLATBUSH AVE", "4"), ("VANDERVOORT AVE", "3"),
    ("FRANKLIN D ROOSEVELT DR", "1"), ("W  10 ST", "1"), ("W  10 ST", "3"), ("W  15 ST", "1"),
    ("VAN CORTLANDT PARK E", "2"), ("VAN CORTLANDT PARK S", "2"), ("KEW GARDENS RD", "4"),
    ("UNNAMED ST", "1"), ("ALLEY", "2"), ("DRIVEWAY", "3"),
)


def one(raw, vocab=VOCAB, fuzzy=True):
    return C.match_strings([raw], vocab, fuzzy=fuzzy)[raw]


# ------------------------------------------------------------------ vocabulary
def test_vocabulary_one_row_per_canonical_name():
    v = vocab_of(("E  16 RD", "4"), ("E 16 RD", "3"), ("E  16 RD", "4"), ("AVE P", "3"))
    row = v[v["name"] == "E 16 RD"].iloc[0]
    assert row["boroughcodes"] == ("3", "4")
    assert row["n_segments"] == 3
    assert row["official_names"] == ("E  16 RD", "E 16 RD")
    assert list(v["name"]) == sorted(v["name"])


def test_generic_names_excluded():
    assert not set(VOCAB["name"]) & {"UNNAMED ST", "ALLEY", "DRIVEWAY"}
    m = one("Unnamed St")
    assert not m.exact and C.accept(m) == ()


# ------------------------------------------------------------------ exact, alias, fuzzy
def test_exact_hit():
    m = one("FLATBUSH AVENUE")  # real invalid-row string
    assert m.exact and m.canonical == "FLATBUSH AVE"
    acc = C.accept(m)
    assert [c.name for c in acc] == ["FLATBUSH AVE"]
    assert acc[0].score == 100.0 and acc[0].boroughcodes == ("3", "4")


def test_alias_hit():
    m = one("FDR DRIVE")  # alias FDR DR -> FRANKLIN D ROOSEVELT DR
    assert m.exact and m.canonical == "FRANKLIN D ROOSEVELT DR"
    assert [c.name for c in C.accept(m)] == ["FRANKLIN D ROOSEVELT DR"]


def test_typo_hit_fuzzy():
    m = one("VANDERVORT AVENUE")
    assert not m.exact
    acc = C.accept(m)
    assert [c.name for c in acc] == ["VANDERVOORT AVE"]
    assert 96 < acc[0].score < 100
    m = one("KEW GARDEN ROAD")
    assert [c.name for c in C.accept(m)] == ["KEW GARDENS RD"]


def test_fuzzy_false_is_exact_only():
    assert one("FLATBUSH AVENUE", fuzzy=False).exact
    m = one("VANDERVORT AVENUE", fuzzy=False)
    assert not m.exact and not any(m.scopes.values())
    assert C.accept(m) == ()
    assert C.resolve_scope(m, None)[2] == C.NO_CANDIDATE


def test_digits_must_match():
    # WEST 155 STREET is one edit away from W 15 ST but is a different street
    m = one("WEST 155 STREET")
    assert C.accept(m) == ()
    assert [c.name for c in C.accept(one("WEST 10 STREET"))] == ["W 10 ST"]


def test_empty_and_missing_strings():
    m = C.match_strings([None, "", float("nan"), "  "], VOCAB)
    assert set(m) == {"", "  "}  # None and NaN share the key ""
    assert all(C.accept(x) == () for x in m.values())


# ------------------------------------------------------------------ acceptance
def test_tie_band_accepts_several():
    m = one("VANCORTLANDT PARK WEST")  # real invalid-row string; E and S tie
    acc = C.accept(m)
    assert [c.name for c in acc] == ["VAN CORTLANDT PARK E", "VAN CORTLANDT PARK S"]  # name order
    assert acc[0].score == acc[1].score >= config.MIN_SCORE


def test_accept_candidates_is_pure_and_banded():
    cs = [C.Candidate("A", 95.0, ("1",)), C.Candidate("B", 92.5, ("1",)),
          C.Candidate("C", 91.0, ("1",)), C.Candidate("D", 80.0, ("1",))]
    assert [c.name for c in C.accept_candidates(cs)] == ["A", "B"]  # C is below 95 - TIE_BAND
    assert C.accept_candidates([C.Candidate("D", 80.0, ("1",))]) == ()  # below MIN_SCORE
    assert C.accept_candidates(cs, exact=True) == (cs[0],)
    assert C.accept_candidates([]) == ()


def test_stable_order_on_ties_independent_of_input_order():
    names = [("VAN CORTLANDT PARK E", "2"), ("VAN CORTLANDT PARK S", "2"), ("VAN CORTLANDT PARK N", "2")]
    a = one("VANCORTLANDT PARK W", vocab_of(*names))
    b = one("VANCORTLANDT PARK W", vocab_of(*reversed(names)))
    assert a == b
    assert [c.name for c in a.scopes[C.CITY]] == sorted(c.name for c in a.scopes[C.CITY])


def test_no_candidate_citywide():
    m = one("Dead end")  # real invalid-row string
    acc, score, reason = C.resolve_scope(m, None)
    assert acc == () and reason == C.NO_CANDIDATE and 0.0 <= score < config.MIN_SCORE
    # a known borough does not change the reason
    assert C.resolve_scope(m, "2")[2] == C.NO_CANDIDATE


def test_no_candidate_in_borough():
    m = one("WEST 10 STREET")  # exists in boroughs 1 and 3 only
    acc, score, reason = C.resolve_scope(m, "2")
    assert acc == () and reason == C.NO_CANDIDATE_IN_BOROUGH and score == 100.0
    acc, score, reason = C.resolve_scope(m, "3")
    assert [c.name for c in acc] == ["W 10 ST"] and reason is None and score == 100.0
    assert C.resolve_scope(m, None)[2] is None


def test_unresolved_rows_still_carry_a_score():
    m = one("VANDERVORT AVENUE", vocab_of(("VANDERVOOLT AVE", "3"), ("FLATBUSH AVE", "3")))
    assert C.accept(m)  # sanity: fuzzy accepted
    m = one("ZZZZ QQQQ AVE")
    assert C.resolve_scope(m, None)[1] < config.MIN_SCORE


def test_in_borough_name_found_only_by_borough_scope():
    # six better names in borough 1 crowd the top CANDIDATE_K citywide; the borough-3 name is
    # only reachable through the per-borough scope.
    entries = [(f"OAKLAND AVE{c}", "1") for c in "ABCDEF"] + [("OAKLAND AVEXY", "3")]
    v = vocab_of(*entries)
    m = one("OAKLAND AVE", v)
    city = [c.name for c in m.scopes[C.CITY]]
    assert len(city) == config.CANDIDATE_K and "OAKLAND AVEXY" not in city
    assert "OAKLAND AVEXY" not in [c.name for c in C.accept(m)]
    acc, _score, reason = C.resolve_scope(m, "3")
    assert [c.name for c in acc] == ["OAKLAND AVEXY"] and reason is None
    assert acc[0].boroughcodes == ("3",)
    # an in-borough miss with a citywide hit is the in-borough reason
    assert C.resolve_scope(m, "2")[2] == C.NO_CANDIDATE_IN_BOROUGH


def test_borough_code():
    assert C.borough_code("BROOKLYN") == "3"
    assert C.borough_code(" Staten Island ") == "5"
    assert C.borough_code("") is None and C.borough_code(None) is None
    assert C.borough_code(float("nan")) is None


def test_unique_work_and_dedup_keys():
    m = C.match_strings(["Flatbush Avenue", "FLATBUSH AVENUE", "Flatbush Avenue"], VOCAB)
    assert set(m) == {"Flatbush Avenue", "FLATBUSH AVENUE"}
    assert m["Flatbush Avenue"].canonical == m["FLATBUSH AVENUE"].canonical


# ------------------------------------------------------------------ data-gated
needs_data = pytest.mark.skipif(
    not list(config.RAW_DIR.glob("crashes/batch=*/_SUCCESS"))
    or not list(config.RAW_DIR.glob("centerline/snapshot=*/_SUCCESS")),
    reason="no crash batch or centerline snapshot under data/raw")

REAL_STRINGS = ["FLATBUSH AVENUE", "FDR DRIVE", "VANDERVORT AVENUE", "VANCORTLANDT PARK WEST",
                "WHITEPLAINS ROAD", "KEW GARDEN ROAD", "Dead end", "TRIBOROUGH BRIDGE"]


@pytest.fixture(scope="module")
def real_vocab():
    return C.load_vocabulary(cache=False)


@needs_data
def test_real_strings_come_from_allowed_sources():
    from crash_geocoder import audit, db, splits
    con = db.connect()
    audit._create_base_view(con)
    splits.create_split_view(con)
    df = con.execute("""
        WITH a AS (
            SELECT on_street_name AS s FROM audit_rows WHERE invalid
            UNION ALL SELECT cross_street_name FROM audit_rows WHERE invalid
            UNION ALL SELECT r.on_street_name FROM audit_rows r
                JOIN crash_splits c USING (collision_id) WHERE c.split IN ('dev', 'era_dev')
            UNION ALL SELECT r.cross_street_name FROM audit_rows r
                JOIN crash_splits c USING (collision_id) WHERE c.split IN ('dev', 'era_dev'))
        SELECT DISTINCT s FROM a WHERE s IS NOT NULL""").df()
    missing = [s for s in REAL_STRINGS if s not in set(df["s"])]
    assert not missing, missing


@needs_data
def test_real_vocabulary_properties(real_vocab):
    v = real_vocab
    assert len(v) > 10_000 and v["name"].is_unique
    assert not set(v["name"]) & {C.normalize(g) for g in config.GENERIC_NAMES}
    assert v["boroughcodes"].map(lambda t: list(t) == sorted(t) and len(t) > 0).all()
    assert v["n_segments"].sum() > 100_000


@needs_data
def test_real_matches(real_vocab):
    m = C.match_strings(REAL_STRINGS, real_vocab)
    assert m["FLATBUSH AVENUE"].exact
    assert m["TRIBOROUGH BRIDGE"].exact  # via alias -> ROBERT F KENNEDY BRG
    assert [c.name for c in C.accept(m["TRIBOROUGH BRIDGE"])] == ["ROBERT F KENNEDY BRG"]
    assert m["FDR DRIVE"].canonical == "FRANKLIN D ROOSEVELT DR" and m["FDR DRIVE"].exact
    assert [c.name for c in C.accept(m["VANDERVORT AVENUE"])] == ["VANDERVOORT AVE"]
    assert [c.name for c in C.accept(m["WHITEPLAINS ROAD"])] == ["WHITE PLAINS RD"]
    assert [c.name for c in C.accept(m["KEW GARDEN ROAD"])] == ["KEW GARDENS RD"]
    assert {c.name for c in C.accept(m["VANCORTLANDT PARK WEST"])} == {
        "VAN CORTLANDT PARK E", "VAN CORTLANDT PARK S"}
    assert C.accept(m["Dead end"]) == ()
    # in-borough reason on real data: VANDERVOORT AVE is Brooklyn only
    assert C.resolve_scope(m["VANDERVORT AVENUE"], "3")[2] is None
    assert C.resolve_scope(m["VANDERVORT AVENUE"], "1")[2] == C.NO_CANDIDATE_IN_BOROUGH


@needs_data
def test_vocabulary_cache_roundtrip(tmp_path, real_vocab):
    a = C.load_vocabulary(cache=True, interim=tmp_path)
    assert list(tmp_path.glob("vocab_*.parquet"))
    b = C.load_vocabulary(cache=True, interim=tmp_path)
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_frame_equal(a, real_vocab)
