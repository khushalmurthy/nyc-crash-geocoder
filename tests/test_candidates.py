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


def test_direction_guard_blocks_wrong_direction():
    v = vocab_of(("W  16 ST", "1"), ("HUTCHINSON RIVER PKWY ET 2 NB", "2"))
    assert C.accept(one("E 16 STT", v)) == ()  # ratio 85.7 would accept W 16 ST
    assert [c.name for c in C.accept(one("W 16 STT", v))] == ["W 16 ST"]
    # dev example (id dc7605da3c3d1291615d9d103991533e): SB must not match an NB name
    assert C.accept(one("HUTCHINSON RVR PKWY ET 2 A SB", v)) == ()
    v2 = vocab_of(("HUTCHINSON RIVER PKWY ET 2 NB", "2"), ("HUTCHINSON RIVER PKWY ET 2 A SB", "2"))
    assert [c.name for c in C.accept(one("HUTCHINSON RVR PKWY ET 2 A SB", v2))] == [
        "HUTCHINSON RIVER PKWY ET 2 A SB"]


def test_direction_guard_needs_same_multiset():
    v = vocab_of(("CONDUIT AVE E", "4"), ("CONDUIT AVE", "4"), ("CONDUIT AVE E W", "4"))
    # raw has no direction token: the directional names are not candidates
    assert [c.name for c in C.accept(one("CONDUIT AVEE", v))] == ["CONDUIT AVE"]
    # one direction in raw: only the one-direction name qualifies
    assert [c.name for c in C.accept(one("CONDUIT AVEX E", v))] == ["CONDUIT AVE E"]


def test_direction_guard_leaves_exact_and_alias_alone():
    v = vocab_of(("W  16 ST", "1"), ("N  CONDUIT AVE", "4"))
    m = one("WEST 16 STREET", v)
    assert m.exact and [c.name for c in C.accept(m)] == ["W 16 ST"]
    m = one("North Conduit Avenue", v)
    assert m.canonical == "N CONDUIT AVE" and m.exact


def test_ext_matches_extension_exactly():
    v = vocab_of(("FLATBUSH AVE", "3"), ("FLATBUSH AVE EXTENSION", "3"))
    m = one("FLATBUSH AVENUE EXT", v)  # dev example (id 9ea919c809cf9f9328999e24a801df99)
    assert m.exact and [c.name for c in C.accept(m)] == ["FLATBUSH AVE EXTENSION"]


# ------------------------------------------------------------------ acceptance
def test_tie_band_accepts_several():
    v = vocab_of(("OAKLAND AVEB", "3"), ("OAKLAND AVEA", "3"), ("FLATBUSH AVE", "3"))
    acc = C.accept(one("OAKLAND AVEX", v))
    assert [c.name for c in acc] == ["OAKLAND AVEA", "OAKLAND AVEB"]  # name order
    assert acc[0].score == acc[1].score >= config.MIN_SCORE
    # the direction guard removes the E/S tie that used to be accepted for this real string
    assert C.accept(one("VANCORTLANDT PARK WEST")) == ()


def test_accept_candidates_is_pure_and_banded():
    cs = [C.Candidate("A", 95.0, ("1",)), C.Candidate("B", 92.5, ("1",)),
          C.Candidate("C", 91.0, ("1",)), C.Candidate("D", 80.0, ("1",))]
    assert [c.name for c in C.accept_candidates(cs)] == ["A", "B"]  # C is below 95 - TIE_BAND
    assert C.accept_candidates([C.Candidate("D", 80.0, ("1",))]) == ()  # below MIN_SCORE
    assert C.accept_candidates(cs, exact=True) == (cs[0],)
    assert C.accept_candidates([]) == ()


def test_stable_order_on_ties_independent_of_input_order():
    names = [("OAKLAND AVEA", "2"), ("OAKLAND AVEB", "2"), ("OAKLAND AVEC", "2")]
    a = one("OAKLAND AVEX", vocab_of(*names))
    b = one("OAKLAND AVEX", vocab_of(*reversed(names)))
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
                "WHITEPLAINS ROAD", "KEW GARDEN ROAD", "Dead end", "TRIBOROUGH BRIDGE",
                "HUTCHINSON RVR PKWY ET 2 A SB", "FLATBUSH AVENUE EXT"]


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
    assert C.accept(m["VANCORTLANDT PARK WEST"]) == ()  # no W name exists; E/S are blocked
    assert C.accept(m["Dead end"]) == ()
    h = C.match_strings(["HUTCHINSON RVR PKWY ET 2 A SB", "FLATBUSH AVENUE EXT"], real_vocab)
    assert all(c.name.split()[-1] != "NB" for c in C.accept(h["HUTCHINSON RVR PKWY ET 2 A SB"]))
    assert [c.name for c in C.accept(h["FLATBUSH AVENUE EXT"])] == ["FLATBUSH AVE EXTENSION"]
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
