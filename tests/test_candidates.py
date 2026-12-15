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
    v = vocab_of(("FOREST PARK DR", "4"), ("GOWANUS EXPY", "3"))
    m = one("FOREST PARK DRIVE EAST", v)  # alias FOREST PARK DR E -> FOREST PARK DR (invalid rows)
    assert m.exact and m.canonical == "FOREST PARK DR"
    assert [c.name for c in C.accept(m)] == ["FOREST PARK DR"]
    assert one("Gowanus Ramp", v).exact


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

REAL_STRINGS = ["FLATBUSH AVENUE", "FOREST PARK DRIVE EAST", "VANDERVORT AVENUE", "VANCORTLANDT PARK WEST",
                "WHITEPLAINS ROAD", "KEW GARDEN ROAD", "Dead end",
                "HUTCHINSON RVR PKWY ET 2 A SB", "FLATBUSH AVENUE EXT"]


@pytest.fixture(scope="module")
def real_vocab():
    # CSCL-only: the typo examples below are exact LION alternates when LION names are on
    return C.load_vocabulary(cache=False, use_lion=False)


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
    assert m["FOREST PARK DRIVE EAST"].canonical == "FOREST PARK DR" and m["FOREST PARK DRIVE EAST"].exact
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
    assert list(tmp_path.glob("names_*.parquet"))
    b = C.load_vocabulary(cache=True, interim=tmp_path)
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_frame_equal(C.load_vocabulary(cache=True, interim=tmp_path,
                                                    use_lion=False), real_vocab)
    assert len(list(tmp_path.glob("names_*.parquet"))) == 2  # the switch is part of the key


@needs_data
def test_real_lion_vocabulary_adds_names(real_vocab):
    v = C.load_vocabulary(cache=False, use_lion=True)
    assert len(v) > len(real_vocab) and set(real_vocab["name"]) <= set(v["name"])
    assert set(v["name_source"]) == set(C.NAME_SOURCES)
    assert (real_vocab["name_source"] == "cscl").all()
    row = v[v["name"] == "6 AVE"].iloc[0]
    assert {"1", "3", "4"} <= set(row["boroughcodes"])  # Manhattan via AVE OF THE AMERICAS
    assert row["name_source"] == "cscl"  # strongest source wins
    m = C.match_strings(["VANDERVORT AVENUE"], v)["VANDERVORT AVENUE"]
    assert m.exact  # a LION alternate spelling


# ------------------------------------------------------------------ LION names (synthetic)
def cl(*rows):
    """rows: (official name, boroughcode, physicalid)."""
    return pd.DataFrame(rows, columns=["full_street_name", "boroughcode", "physicalid"])


def li(*rows):
    """rows: (physical_id, name, name_type)."""
    return pd.DataFrame(rows, columns=["physical_id", "name", "name_type"])


CENTER = cl(("AVE OF THE AMERICAS", "1", "10"), ("AVE OF THE AMERICAS", "1", "10"),
            ("6 AVE", "3", "20"), ("EXIT ST", "2", "30"), ("UNNAMED ST", "1", "40"),
            ("W  24 ST", "1", "50"))


def test_lion_alternate_attaches_only_to_joined_segments():
    lion = li(("10", "6 AVENUE", "alternate"), ("10", "AVENUE OF THE AMERICAS", "primary"),
              ("20", "6 AVENUE", "primary"), ("99", "NO SUCH WAY", "alternate"))
    table, stats = C.build_name_table(CENTER, lion)
    t = table[table["name"] == "6 AVE"]
    assert sorted(t["seg"]) == [0, 1, 2]  # CSCL segs 0, 1 (physicalid 10) and 2 (physicalid 20)
    assert t.set_index("seg")["src"].to_dict() == {0: 2, 1: 2, 2: 0}  # strongest source per seg
    assert "NO SUCH WAY" not in set(table["name"])  # physical_id with no CSCL segment
    v = C.vocabulary_from_table(table)
    r = v[v["name"] == "6 AVE"].iloc[0]
    assert r["boroughcodes"] == ("1", "3") and r["n_segments"] == 3
    assert r["name_source"] == "cscl"
    assert v[v["name"] == "AVE OF THE AMERICAS"].iloc[0]["boroughcodes"] == ("1",)
    assert stats["lion_rows_joined"] == 5  # 2 LION rows x 2 segs + 1; physical_id 99 does not join


def test_lion_off_is_cscl_only():
    lion = li(("10", "6 AVENUE", "alternate"))
    off = C.build_vocabulary(CENTER)
    assert off.equals(C.build_vocabulary(CENTER, None))
    assert (off["name_source"] == "cscl").all()
    assert off[off["name"] == "6 AVE"].iloc[0]["boroughcodes"] == ("3",)
    on = C.build_vocabulary(CENTER, lion)
    assert on[on["name"] == "6 AVE"].iloc[0]["boroughcodes"] == ("1", "3")


def test_name_source_strength():
    lion = li(("50", "WEST 24 STREET", "primary"), ("50", "TWENTY FOUR ST", "alternate"),
              ("30", "WEST 24 STREET", "alternate"))
    v = C.build_vocabulary(CENTER, lion).set_index("name")
    assert v.loc["W 24 ST", "name_source"] == "cscl"
    assert v.loc["TWENTY FOUR ST", "name_source"] == "lion_alt"
    lion = li(("50", "OLD 24 WAY", "primary"), ("50", "OLD 24 WAY", "alternate"))
    assert C.build_vocabulary(CENTER, lion).set_index("name").loc["OLD 24 WAY", "name_source"] \
        == "lion_primary"


def test_lion_hygiene_drops():
    lion = li(
        ("10", "1 AVENUE NORTHBOUND ROADBED", "alternate"),   # roadbed artifact
        ("10", "1 X RT NORTH", "alternate"),                  # route artifact
        ("10", "130 PLACE SB EXIT I 678", "alternate"),       # ramp artifact
        ("10", "AB", "alternate"),                            # 2 characters
        ("10", "ALLEY", "alternate"),                         # generic
        ("10", " . ", "alternate"),                           # empty after normalize
        ("10", "I 678", "alternate"),                         # kept: a real highway name
        ("10", "DRUMGOOLE ROAD", "alternate"),                # kept
        ("20", "EXIT STREET", "alternate"),                   # CSCL carries EXIT ST: kept
        ("99", "ALTERNATE ONLY WAY", "alternate"),
        (None, "NO PHYSICAL ID", "primary"),
    )
    table, stats = C.build_name_table(CENTER, lion)
    names = set(table["name"])
    assert not names & {"1 AVE NB ROADBED", "1 AVE NORTHBOUND ROADBED", "1 X RT N", "AB", "ALLEY"}
    assert not any(C.lion_name_artifact(n) for n in names - {"EXIT ST"})
    assert {"I 678", "DRUMGOOLE RD", "EXIT ST"} <= names
    assert "NO PHYSICAL ID" not in names
    assert stats["lion_names_artifact"] == 3 and stats["lion_names_short"] == 1
    assert stats["lion_names_empty_or_generic"] == 2


def test_short_lion_name_kept_when_cscl_has_it():
    cen = cl(("AB", "1", "10"), ("MAIN ST", "1", "11"))
    lion = li(("11", "AB", "alternate"))
    table, _ = C.build_name_table(cen, lion)
    assert sorted(table[table["name"] == "AB"]["seg"]) == [0, 1]


def test_cache_key_includes_snapshots_and_switch(tmp_path):
    def root(cscl, lion):
        r = tmp_path / f"{cscl}-{lion}"
        (r / "centerline" / f"snapshot={cscl}").mkdir(parents=True, exist_ok=True)
        (r / "centerline" / f"snapshot={cscl}" / "_SUCCESS").write_text("")
        if lion:
            (r / "lion" / f"snapshot={lion}").mkdir(parents=True, exist_ok=True)
            (r / "lion" / f"snapshot={lion}" / "_SUCCESS").write_text("")
        return r

    out = tmp_path / "interim"
    a = C.name_index_path(root("C1", "L1"), out, True)
    assert a != C.name_index_path(root("C1", "L2"), out, True)   # LION snapshot
    assert a != C.name_index_path(root("C2", "L1"), out, True)   # CSCL snapshot
    assert a != C.name_index_path(root("C1", "L1"), out, False)  # switch
    assert C.name_index_path(root("C1", "L1"), out, False) == C.name_index_path(
        root("C1", "L2"), out, False)  # switch off ignores the LION snapshot
    assert C.name_index_path(tmp_path / "empty", out, True) is None


def test_no_alternate_filtering_beyond_basic_hygiene():
    # a long alternate list and a self-listing segment keep all their (clean) alternates
    junk = [("50", f"JUNK {i} WAY", "alternate") for i in range(15)]
    lion = li(*junk, ("50", "WEST 24 STREET", "primary"), ("50", "WEST 24 STREET", "alternate"),
              ("10", "6 AVENUE", "alternate"))
    table, stats = C.build_name_table(CENTER, lion)
    names = set(table["name"])
    assert {f"JUNK {i} WAY" for i in range(15)} <= names and "6 AVE" in names
    assert not any(k for k in stats if "filter" in k or "crowded" in k)
    import inspect
    assert list(inspect.signature(C.build_name_table).parameters) == ["centerline", "lion"]
