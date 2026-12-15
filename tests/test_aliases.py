"""Alias table checks. The table is built only from invalid rows (source=invalid) in step 2."""

import pandas as pd
import pytest

from crash_geocoder import config
from crash_geocoder.normalize import (
    ALIAS_COLUMNS,
    ALIAS_SOURCES,
    RETIRED_PATH,
    apply_aliases,
    load_alias_table,
    load_aliases,
    load_retired_table,
    normalize,
)

needs_data = pytest.mark.skipif(
    not list(config.RAW_DIR.glob("crashes/batch=*/_SUCCESS"))
    or not list(config.RAW_DIR.glob("centerline/snapshot=*/_SUCCESS")),
    reason="no crash batch or centerline snapshot under data/raw")


@pytest.fixture(scope="module")
def table() -> pd.DataFrame:
    return load_alias_table()


def test_columns(table):
    assert list(table.columns) == ALIAS_COLUMNS


def test_not_empty_and_small(table):
    assert 5 <= len(table) <= 500  # curated, dozens


def test_source_allowed(table):
    assert set(table["source"]) <= set(ALIAS_SOURCES)
    assert set(table["source"]) <= {"invalid", "dev", "era_dev"}


def test_no_alias_maps_to_two_targets(table):
    assert not table["alias"].duplicated().any()


def test_no_alias_equals_target(table):
    assert not (table["alias"] == table["target"]).any()


def test_aliases_and_targets_are_normalized(table):
    assert all(normalize(a) == a for a in table["alias"])
    assert all(normalize(t) == t for t in table["target"])


def test_evidence_and_date(table):
    assert (table["evidence_n"] > 0).all()
    assert set(table["added"]) == {"2026-12-14"}
    assert (table["example_collision_id"].str.len() > 0).all()


def test_no_chains(table):
    # an alias target is never itself an alias, so one lookup is enough
    assert not set(table["target"]) & set(table["alias"])


def test_apply_aliases():
    assert apply_aliases("GOWANUS") == "GOWANUS EXPY"
    assert apply_aliases("GOWANUS EXPY") == "GOWANUS EXPY"
    assert apply_aliases("") == ""
    assert apply_aliases("X", {"X": "Y"}) == "Y"


def test_alias_with_normalize_end_to_end():
    for raw, target in [
        ("Gowanus Ramp", "GOWANUS EXPY"),
        ("FOREST PARK DRIVE EAST", "FOREST PARK DR"),
        ("PROSPECT EXPRESSWAY EAST", "PROSPECT EXPY"),
        ("MOSHOLU PARKWAY EXTENSION", "MOSHOLU PKWY"),
        ("QUEENS MIDTOWN TUNNEL EXIT", "QUEENS MIDTOWN TUNL EXIT"),
    ]:
        assert apply_aliases(normalize(raw)) == target


def test_load_aliases_matches_table(table):
    assert load_aliases() == dict(zip(table["alias"], table["target"], strict=True))


@pytest.fixture(scope="module")
def lion_vocab_names():
    from crash_geocoder import candidates
    return set(candidates.load_vocabulary(use_lion=True)["name"])


@needs_data
def test_targets_exist_in_vocabulary(table, lion_vocab_names):
    from crash_geocoder import candidates
    cscl = set(candidates.load_vocabulary(use_lion=False)["name"])
    missing = sorted(set(table["target"]) - lion_vocab_names)
    assert not missing, missing
    # an alias is applied before lookup, so it must not hide an exact name (CSCL or LION)
    assert not set(table["alias"]) & lion_vocab_names
    assert not set(table["alias"]) & cscl


# ------------------------------------------------------------------ retired aliases
def test_retired_table_shape():
    r = load_retired_table()
    assert list(r.columns) == [*ALIAS_COLUMNS, "retired"]
    assert len(r) > 0 and r["retired"].str.startswith("covered by LION").all()
    assert not set(r["alias"]) & set(load_alias_table()["alias"])  # nothing in both files
    assert RETIRED_PATH.exists()


@needs_data
def test_retired_aliases_are_exact_lion_names(lion_vocab_names):
    r = load_retired_table()
    assert set(r["alias"]) <= lion_vocab_names


@pytest.fixture(scope="module")
def con():
    from crash_geocoder import audit, db, splits
    c = db.connect()
    audit._create_base_view(c)
    splits.create_split_view(c)
    return c


@needs_data
def test_example_collision_ids_belong_to_stated_source(table, con):
    both = pd.concat([table, load_retired_table()])
    ids = both[["example_collision_id", "source"]].drop_duplicates()
    con.register("alias_examples", ids)
    rows = con.execute("""
        SELECT e.example_collision_id AS id, e.source, a.status, s.split
        FROM alias_examples e
        LEFT JOIN audit_rows a ON a.collision_id = e.example_collision_id
        LEFT JOIN crash_splits s ON s.collision_id = e.example_collision_id""").df()
    assert len(rows) == len(ids)
    assert rows["status"].notna().all(), "example collision_id not in crashes"
    held_out = rows[rows["split"].isin(config.TEST_SPLITS)]
    assert held_out.empty, f"example from test/era_test: {held_out['id'].tolist()}"
    bad = []
    for r in rows.itertuples():
        if r.source == "invalid":
            ok = r.status != "valid" and pd.isna(r.split)
        else:  # dev / era_dev: the row must carry that split
            ok = r.split == r.source
        if not ok:
            bad.append((r.id, r.source, r.status, r.split))
    assert not bad, bad


@needs_data
def test_example_row_contains_the_alias(table, con):
    """The example row names the alias (after normalize) in its on or cross street."""
    ids = pd.concat([table, load_retired_table()])[["alias", "example_collision_id"]]
    con.register("alias_ids", ids)
    df = con.execute("""
        SELECT i.alias, a.on_street_name AS on_s, a.cross_street_name AS cross_s
        FROM alias_ids i JOIN audit_rows a ON a.collision_id = i.example_collision_id""").df()
    assert len(df) == len(ids)
    bad = [r.alias for r in df.itertuples()
           if r.alias not in (normalize(r.on_s), normalize(r.cross_s))]
    assert not bad, bad
