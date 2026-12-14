import json
from datetime import date

import pytest

from crash_geocoder import config, db

pytestmark = pytest.mark.skipif(
    not list(config.RAW_DIR.glob("crashes/batch=*/_SUCCESS")),
    reason="no completed crash batch under data/raw")


@pytest.fixture(scope="module")
def con():
    return db.connect()


def test_collision_id_unique(con):
    n, d = con.execute("SELECT COUNT(*), COUNT(DISTINCT collision_id) FROM crashes").fetchone()
    assert n == d


def test_crash_date_parses(con):
    bad = con.execute("""
        SELECT COUNT(*) FROM crashes c JOIN crashes_raw r USING (collision_id)
        WHERE c.crash_date IS NULL AND r.crash_date IS NOT NULL""").fetchone()[0]
    assert bad == 0
    assert con.execute("SELECT COUNT(*) FROM crashes WHERE crash_date IS NULL").fetchone()[0] == 0


def test_no_future_dates(con):
    assert con.execute("SELECT MAX(crash_date) FROM crashes").fetchone()[0] <= date.today()


def test_updated_at_non_null(con):
    assert con.execute("SELECT COUNT(*) FROM crashes WHERE updated_at IS NULL").fetchone()[0] == 0


def test_row_count_matches_manifest(con):
    manifest = json.loads((config.RAW_DIR / "_manifest.json").read_text())
    bulk = max((m for m in manifest if m["dataset"] == config.CRASHES_ID and m["mode"] == "bulk"),
               key=lambda m: m["pull_ts"])
    inc_rows = sum(m["rows"] for m in manifest if m["dataset"] == config.CRASHES_ID
                   and m["mode"] == "incremental" and m["pull_ts"] > bulk["pull_ts"])
    n = con.execute("SELECT COUNT(*) FROM crashes").fetchone()[0]
    # new crashes arrive only via incremental pulls, at most inc_rows per pull
    assert bulk["rows"] <= n <= bulk["rows"] + inc_rows
