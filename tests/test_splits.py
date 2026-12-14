from datetime import date

import duckdb
import pandas as pd
import pytest

from crash_geocoder import config, resolve, splits


def _con(rows):
    con = duckdb.connect()
    con.register("crashes_df", pd.DataFrame(rows))
    con.execute("CREATE VIEW crashes AS SELECT * FROM crashes_df")
    return con


def test_bucket_sql_matches_python():
    ids = [f"{i:032x}" for i in range(0, 5000, 7)] + ["12742b7de71125bad20d303bb28d75d5"]
    con = duckdb.connect()
    con.register("t", pd.DataFrame({"collision_id": ids}))
    got = con.execute(f"SELECT collision_id, {splits.bucket_sql()} AS b FROM t").df()
    assert dict(zip(got.collision_id, got.b, strict=True)) == {c: splits.bucket(c) for c in ids}


def test_split_labels_and_no_overlap():
    rows = []
    for i in range(4000):
        y = 2012 + i % 15
        rows.append({"collision_id": f"id{i}", "crash_date": date(y, 6, 1),
                     "latitude": 40.7, "longitude": -73.9})
    rows.append({"collision_id": "bad", "crash_date": date(2026, 1, 1),
                 "latitude": None, "longitude": None})
    con = _con(rows)
    splits.create_split_view(con)
    df = con.execute("SELECT * FROM crash_splits").df()
    assert "bad" not in set(df.collision_id)  # invalid coordinates get no split
    assert df.collision_id.is_unique  # one label per row, so splits cannot overlap
    by_id = dict(zip(df.collision_id, df.split, strict=True))
    for r in rows[:-1]:
        y, b = r["crash_date"].year, splits.bucket(r["collision_id"])
        lo, hi = config.ERA_YEARS
        expect = ("test" if y == config.TEST_YEAR else "dev" if y == config.DEV_YEAR
                  else "era_test" if lo <= y <= hi and b in config.ERA_TEST_BUCKETS
                  else "era_dev" if lo <= y <= hi and b in config.ERA_DEV_BUCKETS
                  else "train_pool")
        assert by_id[r["collision_id"]] == expect
    assert {"test", "dev", "era_test", "era_dev", "train_pool"} <= set(df.split)


def test_split_constants_consistent():
    assert not set(config.ERA_TEST_BUCKETS) & set(config.ERA_DEV_BUCKETS)
    assert config.TEST_YEAR != config.DEV_YEAR
    assert not config.ERA_YEARS[0] <= config.TEST_YEAR <= config.ERA_YEARS[1]
    assert not config.ERA_YEARS[0] <= config.DEV_YEAR <= config.ERA_YEARS[1]
    assert set(config.TEST_SPLITS) | set(config.TUNING_SPLITS) == set(config.HELD_OUT_SPLITS)


def test_geocode_rejects_coordinates():
    rows = pd.DataFrame({c: ["x"] for c in resolve.INPUT_COLUMNS} | {"latitude": [40.7]})
    with pytest.raises(ValueError, match="coordinates"):
        resolve.geocode(rows)
