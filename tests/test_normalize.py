"""Unit tests for normalize(). Real-data examples come from invalid rows or dev/era_dev rows only.

`REAL` lists (raw string, expected canonical, rule). A data-gated test checks that every raw string
occurs in an allowed source (invalid row, or split dev / era_dev), never relying on test/era_test.
CSCL-side examples (official names) are in CSCL_EXAMPLES; those come from the centerline file.
"""

import pandas as pd
import pytest

from crash_geocoder import config
from crash_geocoder.normalize import normalize, normalize_series

REAL = [
    # case and whitespace
    ("Meeker ave", "MEEKER AVE", "uppercase"),
    ("hyatt street", "HYATT ST", "uppercase"),
    ("BEACH 54  STREET", "BCH 54 ST", "whitespace collapse"),
    ("SEAGIRT  BOULEVARD", "SEAGIRT BLVD", "whitespace collapse"),
    # punctuation
    ("O'BRIEN AVENUE", "OBRIEN AVE", "apostrophe dropped"),
    ("CO-OP CITY BLVD", "CO OP CITY BLVD", "hyphen becomes space"),
    ("BROOKLYN-QUEENS EXPRESSWAY", "BROOKLYN QUEENS EXPY", "hyphen becomes space"),
    ("G.C.P. / LAGUARDIA (CDR)", "GCP LAGUARDIA CDR", "periods, slash, parens; letter run"),
    # street types
    ("BRUCKNER BOULEVARD", "BRUCKNER BLVD", "boulevard"),
    ("LINDEN BLVD", "LINDEN BLVD", "blvd"),
    ("BOSTON ROAD", "BOSTON RD", "road"),
    ("LINDEN PLACE", "LINDEN PL", "place"),
    ("RIVERSIDE DRIVE", "RIVERSIDE DR", "drive"),
    ("WELLINGTON COURT", "WELLINGTON CT", "court"),
    ("FEATHERBED LANE", "FEATHERBED LN", "lane"),
    ("RICHMOND TERRACE", "RICHMOND TER", "terrace"),
    ("PARK CIRCLE", "PARK CIR", "circle"),
    ("KINGS HIGHWAY", "KINGS HWY", "highway"),
    ("GRAND ARMY PLAZA", "GRAND ARMY PLZ", "plaza"),
    ("COOPER SQUARE", "COOPER SQ", "square"),
    ("UTICA AV", "UTICA AVE", "av"),
    ("2 AV", "2 AVE", "av"),
    ("VAN SICKLEN STR", "VAN SICKLEN ST", "str"),
    ("SHORE PARKWAY", "SHORE PKWY", "parkway"),
    ("EASTERN PKWY", "EASTERN PKWY", "pkwy"),
    ("VAN WYCK EXPWY", "VAN WYCK EXPY", "expwy"),
    ("MAJOR DEEGAN EP SB EN JEROME AV", "MAJOR DEEGAN EP SB EN JEROME AVE", "av"),
    ("THROGS NECK BRIDGE", "THROGS NECK BRG", "bridge"),
    ("MT OLIVET CRESCENT", "MOUNT OLIVET CRES", "crescent and MT"),
    ("CRESCENT STREET", "CRESCENT ST", "type word at index 0 is a name"),
    ("COURT STREET", "COURT ST", "type word at index 0 is a name"),
    ("DR M L KING JR EXPY", "DR M L KING JR EXPY", "DR at index 0 is not DRIVE"),
    # saint vs street
    ("ST NICHOLAS AVE", "ST NICHOLAS AVE", "ST as saint stays ST"),
    ("SAINT NICHOLAS AVENUE", "ST NICHOLAS AVE", "SAINT -> ST"),
    ("ST JOHNS PL", "ST JOHNS PL", "ST as saint stays ST"),
    ("WEST ST", "WEST ST", "ST as street type, name is a direction"),
    # pre-type
    ("AVENUE U", "AVE U", "pre-type avenue"),
    ("AVENUE K", "AVE K", "pre-type avenue"),
    ("Avenue D", "AVE D", "pre-type avenue, lowercase"),
    # ordinals
    ("1ST AVENUE", "1 AVE", "attached ordinal"),
    ("5TH AVENUE", "5 AVE", "attached ordinal"),
    ("THIRD AVENUE", "3 AVE", "word ordinal"),
    ("FIFTH AVENUE", "5 AVE", "word ordinal"),
    ("THIRD AVE BRIDGE", "3 AVE BRG", "word ordinal and bridge"),
    ("WEST 6TH STREET", "W 6 ST", "ordinal and directional"),
    ("EAST 43RD  STREET", "E 43 ST", "ordinal, RD suffix of 43RD, spacing"),
    ("WEST 155 STREET", "W 155 ST", "directional before a number"),
    # directionals
    ("WEST END AVENUE", "W END AVE", "leading directional before a name"),
    ("EAST BURNSIDE AVENUE", "E BURNSIDE AVE", "leading directional before a name"),
    ("SOUTH AVENUE", "SOUTH AVE", "name that is only a direction plus a type"),
    ("WEST STREET", "WEST ST", "name that is only a direction plus a type"),
    ("CENTRAL PARK WEST", "CENTRAL PARK W", "trailing directional"),
    ("PROSPECT PARK WEST", "PROSPECT PARK W", "trailing directional"),
    ("B Q E SERVICE ROAD EAST", "BQE SERVICE RD E", "letter run and trailing directional"),
    # beach, fort, mount
    ("BEACH 116 STREET", "BCH 116 ST", "BEACH before a number"),
    ("FORT HAMILTON PARKWAY", "FORT HAMILTON PKWY", "FORT stays FORT"),
    ("MT EDEN PARKWAY", "MOUNT EDEN PKWY", "MT -> MOUNT"),
    # extension, roadway, bound words, trailing compass words (CSCL spellings)
    ("FLATBUSH AVENUE EXT", "FLATBUSH AVE EXTENSION", "EXT -> EXTENSION"),
    ("VAN DUZER STREET EXT", "VAN DUZER ST EXTENSION", "EXT -> EXTENSION"),
    ("FLATBUSH AVENUE EXTENSION", "FLATBUSH AVE EXTENSION", "EXTENSION stays"),
    ("METROTECH ROADWAY", "METROTECH RDWY", "ROADWAY -> RDWY"),
    ("BELT PARKWAY EXIT 5 EASTBOUND", "BELT PKWY EXIT 5 EB", "EASTBOUND -> EB"),
    ("BELT PARKWAY EXIT 15 WESTBOUND", "BELT PKWY EXIT 15 WB", "WESTBOUND -> WB"),
    ("MOSHOLU PARKWAY SOUTHBOUND EXIT", "MOSHOLU PKWY SB EXIT", "SOUTHBOUND -> SB"),
    ("FDR DRIVE EXIT 2 NORTHBOUND", "FDR DR EXIT 2 NB", "NORTHBOUND -> NB"),
    ("PROSPECT PARK SOUTHWEST", "PROSPECT PARK SW", "trailing SOUTHWEST -> SW"),
    # bridge qualifiers
    ("VERRAZANO BRIDGE UPPER", "VERRAZANO BRG", "bridge level"),
    ("VERRAZANO BRIDGE LOWER", "VERRAZANO BRG", "bridge level"),
    ("QUEENSBORO BRIDGE UPPER ROADWAY", "QUEENSBORO BRG", "bridge level and roadway"),
    ("WILLIAMSBURG BRIDGE OUTER ROADWAY", "WILLIAMSBURG BRG", "bridge roadway"),
    ("WILLIAMSBURG BRIDGE INNER ROADWAY", "WILLIAMSBURG BRG", "bridge roadway"),
    # ramps
    ("BROOKLYN QUEENS EXPRESSWAY RAMP", "BROOKLYN QUEENS EXPY", "trailing RAMP"),
    ("MAJOR DEEGAN EXPRESSWAY RAMP", "MAJOR DEEGAN EXPY", "trailing RAMP"),
    ("BEACH CHANNEL DRIVE", "BEACH CHANNEL DR", "BEACH not before a number is kept"),
]

# official CSCL full_street_name values (note the double spaces and post-directionals)
CSCL_EXAMPLES = [
    ("E  16 RD", "E 16 RD"),
    ("W  205 ST", "W 205 ST"),
    ("DRUMGOOLE RD E", "DRUMGOOLE RD E"),
    ("AVE P", "AVE P"),
    ("N  ST AUSTINS PL", "N ST AUSTINS PL"),
    ("EAST RD", "EAST RD"),
    ("E RD", "E RD"),
    ("N ST", "N ST"),
    ("CENTRAL PARK W", "CENTRAL PARK W"),
    ("FLATBUSH AVE  EXTENSION", "FLATBUSH AVE EXTENSION"),
    ("METROTECH RDWY", "METROTECH RDWY"),
    ("PROSPECT PARK SW", "PROSPECT PARK SW"),
    ("VERRAZZANO BRG", "VERRAZZANO BRG"),
    ("ROBERT F KENNEDY BRG", "ROBERT F KENNEDY BRG"),
    ("BCH 6 ST", "BCH 6 ST"),
    ("HUTCHINSON RIVER PKWY", "HUTCHINSON RIVER PKWY"),
    ("HUTCHINSON RVR PY ET 19 S-W NB", "HUTCHINSON RVR PKWY ET 19 S W NB"),
    ("O'GORMAN AVE", "OGORMAN AVE"),
]


@pytest.mark.parametrize("raw,expected,rule", REAL, ids=[f"{r[2]}: {r[0]}" for r in REAL])
def test_real_examples(raw, expected, rule):
    assert normalize(raw) == expected


@pytest.mark.parametrize("raw,expected", CSCL_EXAMPLES)
def test_cscl_names(raw, expected):
    assert normalize(raw) == expected


def test_empty_and_missing():
    assert normalize(None) == ""
    assert normalize(float("nan")) == ""
    assert normalize("") == ""
    assert normalize("   ") == ""
    assert normalize(" . , ") == ""


def test_raw_and_official_forms_agree():
    pairs = [
        ("WEST 155 STREET", "W  155 ST"),
        ("EAST 43RD STREET", "E  43 ST"),
        ("AVENUE U", "AVE U"),
        ("BEACH 116 STREET", "BCH 116 ST"),
        ("SAINT NICHOLAS AVENUE", "ST NICHOLAS AVE"),
        ("MT EDEN PARKWAY", "MOUNT EDEN PKWY"),
        ("PROSPECT PARK WEST", "PROSPECT PARK W"),
        ("CRESCENT STREET", "CRESCENT ST"),
        ("FLATBUSH AVENUE EXT", "FLATBUSH AVE EXTENSION"),
        ("PROSPECT PARK SOUTHWEST", "PROSPECT PARK SW"),
    ]
    for raw, official in pairs:
        assert normalize(raw) == normalize(official)


def test_idempotent():
    for raw, _, _ in REAL:
        once = normalize(raw)
        assert normalize(once) == once
    for raw, _ in CSCL_EXAMPLES:
        once = normalize(raw)
        assert normalize(once) == once


def test_ambiguous_tokens_are_not_collapsed():
    # SAINT name vs street type: different canonical strings
    assert normalize("ST JOHNS PL") != normalize("ST JOHNS ST")
    # a street named EAST ROAD must not become `E RD` (a different CSCL street)
    assert normalize("EAST ROAD") == "EAST RD" != normalize("E RD")
    # a directional before a real name is abbreviated, before only a type it is kept
    assert normalize("WEST BROADWAY") == "W BROADWAY"
    assert normalize("WEST AVENUE") == "WEST AVE"


def test_ext_prefix_words_are_not_extensions():
    assert normalize("EXTERIOR STREET") == "EXTERIOR ST"
    assert normalize("EXT STREET") == "EXT ST"  # index 0 is a name, like COURT ST


def test_ordinal_word_alone_is_kept():
    assert normalize("FIRST") == "FIRST"


def test_normalize_series():
    s = pd.Series(["Meeker ave", None, "Meeker ave", "WEST 155 STREET", float("nan")])
    out = normalize_series(s)
    assert out.tolist() == ["MEEKER AVE", "", "MEEKER AVE", "W 155 ST", ""]
    assert out.index.equals(s.index)


# ------------------------------------------------------------------ data-gated
needs_data = pytest.mark.skipif(
    not list(config.RAW_DIR.glob("crashes/batch=*/_SUCCESS"))
    or not list(config.RAW_DIR.glob("centerline/snapshot=*/_SUCCESS")),
    reason="no crash batch or centerline snapshot under data/raw")


@pytest.fixture(scope="module")
def allowed_strings():
    from crash_geocoder import audit, db, splits
    con = db.connect()
    audit._create_base_view(con)
    splits.create_split_view(con)
    df = con.execute("""
        WITH a AS (
            SELECT on_street_name AS s, collision_id FROM audit_rows WHERE invalid
            UNION ALL SELECT cross_street_name, collision_id FROM audit_rows WHERE invalid
            UNION ALL SELECT r.on_street_name, r.collision_id FROM audit_rows r
                JOIN crash_splits c USING (collision_id) WHERE c.split IN ('dev', 'era_dev')
            UNION ALL SELECT r.cross_street_name, r.collision_id FROM audit_rows r
                JOIN crash_splits c USING (collision_id) WHERE c.split IN ('dev', 'era_dev'))
        SELECT DISTINCT s FROM a WHERE s IS NOT NULL""").df()
    return set(df["s"])


@needs_data
def test_real_examples_come_from_allowed_sources(allowed_strings):
    missing = [raw for raw, _, _ in REAL if raw not in allowed_strings]
    assert not missing, f"not found in invalid or dev/era_dev rows: {missing}"


@pytest.fixture(scope="module")
def official_names():
    from crash_geocoder import db
    g = db.load_centerline()
    return sorted(g["full_street_name"].dropna().unique())


@needs_data
def test_cscl_examples_exist(official_names):
    names = set(official_names)
    missing = [raw for raw, _ in CSCL_EXAMPLES if raw not in names]
    assert not missing, missing


@needs_data
def test_official_names_stay_distinct_and_idempotent(official_names):
    canon = {normalize(n) for n in official_names}
    assert "" not in canon
    assert len(canon) >= 0.99 * len(official_names)  # normalize merges very few official names
    assert all(normalize(c) == c for c in canon)
