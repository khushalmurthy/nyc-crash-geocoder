"""Evaluation splits over crashes with valid coordinates.

One label per row: test (TEST_YEAR), dev (DEV_YEAR), era_test / era_dev (fixed md5 buckets of
ERA_YEARS), train_pool (everything else). Rows without valid coordinates get no split.
The bucket uses md5 of collision_id, so it is stable across DuckDB versions (unlike hash()).
"""

import hashlib
from pathlib import Path

import duckdb

from crash_geocoder import audit, config


def bucket(collision_id: str) -> int:
    """Reference implementation of the SQL bucket expression."""
    return int(hashlib.md5(collision_id.encode()).hexdigest()[:8], 16) % config.SPLIT_BUCKETS


def bucket_sql(col: str = "collision_id") -> str:
    return f"(('0x' || left(md5({col}), 8))::UBIGINT % {config.SPLIT_BUCKETS})"


def split_sql(date_col: str = "crash_date", id_col: str = "collision_id") -> str:
    lo, hi = config.ERA_YEARS
    b = bucket_sql(id_col)
    era = f"year({date_col}) BETWEEN {lo} AND {hi}"
    in_ = lambda xs: "(" + ", ".join(map(str, xs)) + ")"
    return (
        f"CASE WHEN year({date_col}) = {config.TEST_YEAR} THEN 'test' "
        f"WHEN year({date_col}) = {config.DEV_YEAR} THEN 'dev' "
        f"WHEN {era} AND {b} IN {in_(config.ERA_TEST_BUCKETS)} THEN 'era_test' "
        f"WHEN {era} AND {b} IN {in_(config.ERA_DEV_BUCKETS)} THEN 'era_dev' "
        "ELSE 'train_pool' END"
    )


def create_split_view(con: duckdb.DuckDBPyConnection) -> None:
    """TEMP VIEW `crash_splits` (collision_id, split) over valid-coordinate rows of `crashes`."""
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW crash_splits AS
        SELECT collision_id, {split_sql()} AS split
        FROM crashes WHERE {audit.status_sql()} = 'valid'""")


def write_splits(con: duckdb.DuckDBPyConnection, out: Path = config.SPLITS_DIR) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    create_split_view(con)
    path = out / "splits.parquet"
    con.execute(f"COPY (SELECT * FROM crash_splits ORDER BY collision_id) TO '{path}' "
                "(FORMAT PARQUET)")
    return path
