"""Bulk (and later incremental) ingest to raw Parquet. Raw values are stored as strings."""

import json
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from crash_geocoder import config, schema
from crash_geocoder.socrata import SocrataClient

log = logging.getLogger(__name__)

FIELDS = [name for name, _ in schema.CRASHES_COLUMNS]
# System fields are only returned when aliased (includeSystem=false), see docs/socrata_notes.md.
SYSTEM_ALIASES = {":id": "socrata_id", ":updated_at": "socrata_updated_at"}
assert tuple(SYSTEM_ALIASES) == schema.CRASHES_SYSTEM_FIELDS
RAW_COLS = [*SYSTEM_ALIASES.values(), *FIELDS]
SELECT = ", ".join([*(f"{k} AS {v}" for k, v in SYSTEM_ALIASES.items()), *FIELDS])
COUNT_TOLERANCE = 1_000


def _str(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, str):
        return v
    if isinstance(v, (dict, list)):
        return json.dumps(v, sort_keys=True)
    return json.dumps(v)  # bool -> true/false, numbers -> shortest repr


def coerce_row(row: dict, batch_ts: str) -> dict[str, str | None]:
    out = {c: _str(row.get(c)) for c in RAW_COLS}
    out["_batch_ts"] = batch_ts
    return out


def year_of(crash_date: str | None) -> str:
    y = (crash_date or "")[:4]
    return y if len(y) == 4 and y.isdigit() else "unknown"


def _write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2))
    os.replace(tmp, path)


def _max(a: str | None, b: str | None) -> str | None:
    return b if a is None else a if b is None else max(a, b)


def has_completed_batch(raw_dir: Path = config.RAW_DIR) -> bool:
    return any(raw_dir.glob("crashes/batch=*/_SUCCESS"))


def _unfinished_batch(root: Path, partial: bool) -> Path | None:
    for d in sorted(root.glob("batch=*")):
        ck_file = d / "_checkpoint.json"
        if ck_file.exists() and not (d / "_SUCCESS").exists() and not (d / "_PARTIAL").exists() \
                and json.loads(ck_file.read_text()).get("partial") == partial:
            return d
    return None


def write_page(batch_dir: Path, page: int, rows: list[dict], batch_ts: str) -> None:
    by_year: dict[str, list[dict]] = {}
    for r in rows:
        rec = coerce_row(r, batch_ts)
        by_year.setdefault(year_of(rec["crash_date"]), []).append(rec)
    for year, recs in by_year.items():
        d = batch_dir / f"year={year}"
        d.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pylist(recs, schema=pa.schema(
            [(c, pa.string()) for c in [*RAW_COLS, "_batch_ts"]]))
        final = d / f"part-{page:05d}.parquet"
        tmp = final.with_suffix(".tmp")
        pq.write_table(table, tmp, compression="zstd")
        os.replace(tmp, final)


def bulk_crashes(client: SocrataClient | None = None, raw_dir: Path = config.RAW_DIR,
                 page_size: int = config.PAGE_SIZE, limit_pages: int | None = None) -> dict:
    client = client or SocrataClient()
    partial = limit_pages is not None
    root = raw_dir / "crashes"
    root.mkdir(parents=True, exist_ok=True)

    batch_dir = _unfinished_batch(root, partial)
    if batch_dir:
        ck = json.loads((batch_dir / "_checkpoint.json").read_text())
        log.info("resuming %s at page %d (%d rows)", batch_dir.name, ck["page"], ck["rows"])
    else:
        pull_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        batch_dir = root / f"batch={pull_ts}"
        batch_dir.mkdir(parents=True)
        live = int(client.query(config.CRASHES_ID, "SELECT count(*) AS n")[0]["n"])
        log.info("live count at start: %d", live)
        ck = {"pull_ts": pull_ts, "partial": partial, "live_count_at_start": live,
              "last_id": None, "page": 0, "rows": 0, "max_updated_at": None,
              "max_crash_date": None, "duration_s": 0.0}
        _write_json(batch_dir / "_checkpoint.json", ck)
    pull_ts = ck["pull_ts"]

    t0 = time.monotonic()
    start_page = ck["page"]
    for rows, last_id in client.iter_pages(
            config.CRASHES_ID, SELECT, page_size=page_size, start_after_id=ck["last_id"],
            id_field="socrata_id"):
        ck["page"] += 1
        write_page(batch_dir, ck["page"], rows, pull_ts)
        ck["rows"] += len(rows)
        ck["last_id"] = last_id
        for r in rows:
            ck["max_updated_at"] = _max(ck["max_updated_at"], r.get("socrata_updated_at"))
            ck["max_crash_date"] = _max(ck["max_crash_date"], r.get("crash_date"))
        ck["duration_s"] += time.monotonic() - t0
        t0 = time.monotonic()
        _write_json(batch_dir / "_checkpoint.json", ck)
        log.info("checkpoint: page %d, %d rows", ck["page"], ck["rows"])
        if limit_pages and ck["page"] - start_page >= limit_pages:
            break

    if not partial:
        live = ck["live_count_at_start"]
        if ck["rows"] < live or ck["rows"] - live > COUNT_TOLERANCE:
            raise RuntimeError(f"row count mismatch: stored {ck['rows']} vs live {live} at start")
    record = {
        "pull_ts": pull_ts, "dataset": config.CRASHES_ID, "mode": "bulk", "rows": ck["rows"],
        "live_count_at_start": ck["live_count_at_start"], "max_updated_at": ck["max_updated_at"],
        "max_crash_date": ck["max_crash_date"], "api": client.api_used, "pages": ck["page"],
        "duration_s": round(ck["duration_s"], 1),
        "retries": client.retries, "rate_limited_429": client.rate_limited,
    }
    if partial:
        record["partial"] = True
    manifest = raw_dir / "_manifest.json"
    entries = json.loads(manifest.read_text()) if manifest.exists() else []
    _write_json(manifest, [*entries, record])
    (batch_dir / ("_PARTIAL" if partial else "_SUCCESS")).write_text(pull_ts)
    log.info("done: %s", record)
    return record
