"""DuckDB access to raw Parquet: `crashes_raw` (all rows) and `crashes` (typed, deduped)."""

import json
from pathlib import Path

import duckdb
import geopandas as gpd
import pandas as pd

from crash_geocoder import config, schema

INT_COLS = [n for n, _ in schema.CRASHES_COLUMNS if n.startswith("number_of_")]
DOUBLE_COLS = ["latitude", "longitude"]


def _typed_select() -> str:
    parts = []
    for name, _ in schema.CRASHES_COLUMNS:
        if name == "crash_date":
            parts.append("CAST(TRY_CAST(crash_date AS TIMESTAMP) AS DATE) AS crash_date")
        elif name in INT_COLS:
            parts.append(f"TRY_CAST(TRY_CAST({name} AS DOUBLE) AS INTEGER) AS {name}")
        elif name in DOUBLE_COLS:
            parts.append(f"TRY_CAST({name} AS DOUBLE) AS {name}")
        else:
            parts.append(name)
    parts += ["socrata_id", "TRY_CAST(socrata_updated_at AS TIMESTAMP) AS updated_at", "_batch_ts"]
    return ", ".join(parts)


def _live_batches(root: Path) -> list[Path]:
    """Latest completed bulk batch plus completed incrementals newer than it (mode from checkpoint)."""
    done = sorted(p.parent for p in Path(root).glob("crashes/batch=*/_SUCCESS"))

    def mode(b: Path) -> str:
        ck = b / "_checkpoint.json"
        return json.loads(ck.read_text()).get("mode", "bulk") if ck.exists() else "bulk"

    bulks = [b for b in done if mode(b) == "bulk"]
    if not bulks:
        return []
    return [b for b in done if b.name >= bulks[-1].name and (b == bulks[-1] or mode(b) != "bulk")]


def connect(root: Path = config.RAW_DIR) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    batches = _live_batches(root)
    if batches:
        globs = ", ".join("'" + str(b / "year=*" / "*.parquet").replace("'", "''") + "'"
                          for b in batches)
        con.execute(
            f"CREATE VIEW crashes_raw AS SELECT * EXCLUDE (batch, year) FROM read_parquet("
            f"[{globs}], hive_partitioning=true, "
            "hive_types={'batch': VARCHAR, 'year': VARCHAR}, union_by_name=true)")
    else:
        cols = ", ".join(f'NULL::VARCHAR AS "{c}"' for c in
                         ["socrata_id", "socrata_updated_at", *(n for n, _ in schema.CRASHES_COLUMNS),
                          "_batch_ts"])
        con.execute(f"CREATE VIEW crashes_raw AS SELECT {cols} WHERE false")
    con.execute(
        f"""CREATE VIEW crashes AS
        SELECT {_typed_select()} FROM crashes_raw
        QUALIFY row_number() OVER (
            PARTITION BY collision_id
            ORDER BY TRY_CAST(socrata_updated_at AS TIMESTAMP) DESC NULLS LAST, _batch_ts DESC) = 1"""
    )
    return con


def load_centerline(root: Path = config.RAW_DIR) -> gpd.GeoDataFrame:
    """Read the newest completed centerline snapshot (EPSG:4326)."""
    done = sorted(Path(root).glob("centerline/snapshot=*/_SUCCESS"))
    if not done:
        raise FileNotFoundError(f"no completed centerline snapshot under {root}/centerline")
    return gpd.read_parquet(done[-1].parent / "centerline.parquet")


def load_lion(root: Path = config.RAW_DIR) -> pd.DataFrame:
    """Read the newest completed LION names snapshot: one row per (segment, name), no geometry."""
    done = sorted(Path(root).glob("lion/snapshot=*/_SUCCESS"))
    if not done:
        raise FileNotFoundError(f"no completed LION snapshot under {root}/lion")
    return pd.read_parquet(done[-1].parent / "lion_names.parquet")
