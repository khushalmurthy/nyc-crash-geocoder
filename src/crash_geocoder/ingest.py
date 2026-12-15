"""Bulk and incremental ingest to raw Parquet. Raw values are stored as strings."""

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import geopandas as gpd
import httpx
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pyogrio
from shapely.geometry import shape

from crash_geocoder import config, db, schema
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


def _unfinished_batch(root: Path, partial: bool, mode: str) -> Path | None:
    for d in sorted(root.glob("batch=*")):
        ck_file = d / "_checkpoint.json"
        if ck_file.exists() and not (d / "_SUCCESS").exists() and not (d / "_PARTIAL").exists() \
                and json.loads(ck_file.read_text()).get("partial") == partial \
                and json.loads(ck_file.read_text()).get("mode", "bulk") == mode:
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


def _pull_batch(mode: str, client: SocrataClient, raw_dir: Path, page_size: int,
                limit_pages: int | None, where: str | None = None,
                extra: dict | None = None) -> dict:
    """Shared batch writer: checkpoint/resume, count assertion, manifest, markers."""
    partial = limit_pages is not None
    root = raw_dir / "crashes"
    root.mkdir(parents=True, exist_ok=True)

    batch_dir = _unfinished_batch(root, partial, mode)
    if batch_dir:
        ck = json.loads((batch_dir / "_checkpoint.json").read_text())
        where = ck.get("where")  # resume with the original filter, not a recomputed one
        log.info("resuming %s at page %d (%d rows)", batch_dir.name, ck["page"], ck["rows"])
    else:
        pull_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        batch_dir = root / f"batch={pull_ts}"
        batch_dir.mkdir(parents=True)
        count_q = "SELECT count(*) AS n" + (f" WHERE {where}" if where else "")
        live = int(client.query(config.CRASHES_ID, count_q)[0]["n"])
        log.info("live count at start: %d", live)
        ck = {"pull_ts": pull_ts, "mode": mode, "partial": partial, "where": where,
              "extra": extra or {}, "live_count_at_start": live,
              "last_id": None, "page": 0, "rows": 0, "max_updated_at": None,
              "max_crash_date": None, "duration_s": 0.0}
        _write_json(batch_dir / "_checkpoint.json", ck)
    pull_ts = ck["pull_ts"]

    t0 = time.monotonic()
    start_page = ck["page"]
    for rows, last_id in client.iter_pages(
            config.CRASHES_ID, SELECT, where=where, page_size=page_size,
            start_after_id=ck["last_id"], id_field="socrata_id"):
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
        "pull_ts": pull_ts, "dataset": config.CRASHES_ID, "mode": mode, "rows": ck["rows"],
        **ck.get("extra", {}),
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


def bulk_crashes(client: SocrataClient | None = None, raw_dir: Path = config.RAW_DIR,
                 page_size: int = config.PAGE_SIZE, limit_pages: int | None = None) -> dict:
    return _pull_batch("bulk", client or SocrataClient(), raw_dir, page_size, limit_pages)


def incremental_crashes(client: SocrataClient | None = None, raw_dir: Path = config.RAW_DIR,
                        page_size: int = config.PAGE_SIZE, limit_pages: int | None = None,
                        lookback_days: int = config.LOOKBACK_DAYS) -> dict:
    """Re-pull rows with crash_date >= (max stored crash_date - lookback_days)."""
    client = client or SocrataClient()
    where = extra = None
    if not _unfinished_batch(raw_dir / "crashes", limit_pages is not None, "incremental"):
        if not has_completed_batch(raw_dir):
            raise RuntimeError("no completed batch in data/raw; run a bulk ingest first (--full)")
        con = db.connect(raw_dir)
        max_date = con.execute("select max(crash_date) from crashes").fetchone()[0]
        con.close()
        if max_date is None:
            raise RuntimeError("completed batches have no parseable crash_date")
        cutoff = (max_date - timedelta(days=lookback_days)).isoformat()
        where = f"crash_date >= '{cutoff}T00:00:00.000'"
        extra = {"lookback_from": cutoff, "lookback_days": lookback_days}
    return _pull_batch("incremental", client, raw_dir, page_size, limit_pages, where, extra)


# -- centerline snapshot ------------------------------------------------------------------
CL_FIELDS = [n for n, _ in schema.CENTERLINE_COLUMNS if n != "the_geom"]
CL_SELECT = ", ".join([":id AS socrata_id", "the_geom", *CL_FIELDS])
CL_COLS = ["socrata_id", *CL_FIELDS]
CL_COUNT_TOLERANCE = 0


def parse_geometry(value):
    """GeoJSON dict (or JSON string) -> shapely geometry in lon/lat; None if null/unparseable."""
    if value is None:
        return None
    try:
        if isinstance(value, str):
            value = json.loads(value)
        geom = shape(value)
        return None if geom.is_empty else geom
    except Exception:  # noqa: BLE001 - any garbled geometry becomes null, counted by caller
        return None


def _centerline_frame(rows: list[dict]) -> gpd.GeoDataFrame:
    data = {c: [_str(r.get(c)) for r in rows] for c in CL_COLS}
    geoms = [parse_geometry(r.get("the_geom")) for r in rows]
    return gpd.GeoDataFrame(data, geometry=gpd.GeoSeries(geoms, crs="EPSG:4326"))


def centerline_snapshot(client: SocrataClient | None = None, raw_dir: Path = config.RAW_DIR,
                        page_size: int = config.PAGE_SIZE) -> dict:
    client = client or SocrataClient()
    root = raw_dir / "centerline"
    root.mkdir(parents=True, exist_ok=True)
    live = int(client.query(config.CENTERLINE_ID, "SELECT count(*) AS n")[0]["n"])
    log.info("live centerline count at start: %d", live)
    pull_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    snap = root / f"snapshot={pull_ts}"
    snap.mkdir()
    t0 = time.monotonic()
    n_geom_null = 0
    with tempfile.TemporaryDirectory(dir=snap, prefix="_stage_") as stage:
        parts = []
        for i, (rows, _) in enumerate(client.iter_pages(
                config.CENTERLINE_ID, CL_SELECT, page_size=page_size, id_field="socrata_id"), 1):
            gdf = _centerline_frame(rows)
            n_geom_null += int(gdf.geometry.isna().sum())
            part = Path(stage) / f"part-{i:05d}.parquet"
            gdf.to_parquet(part)
            parts.append(part)
        if not parts:
            raise RuntimeError("centerline pull returned no rows")
        full = gpd.GeoDataFrame(
            pd.concat([gpd.read_parquet(p) for p in parts], ignore_index=True),
            geometry="geometry", crs="EPSG:4326")
    rows_n = len(full)
    if rows_n < live or rows_n - live > CL_COUNT_TOLERANCE:
        raise RuntimeError(f"row count mismatch: stored {rows_n} vs live {live} at start")
    out = snap / "centerline.parquet"
    full.to_parquet(out)
    null_name = int(full["full_street_name"].isna().sum())
    if n_geom_null:
        log.warning("%d centerline rows have null/unparseable geometry", n_geom_null)
    record = {
        "pull_ts": pull_ts, "dataset": config.CENTERLINE_ID, "mode": "snapshot", "rows": rows_n,
        "live_count_at_start": live, "null_geometry": n_geom_null,
        "null_full_street_name": null_name, "api": client.api_used,
        "duration_s": round(time.monotonic() - t0, 1),
    }
    _write_json(snap / "_meta.json", record)
    manifest = raw_dir / "_manifest.json"
    entries = json.loads(manifest.read_text()) if manifest.exists() else []
    _write_json(manifest, [*entries, record])
    (snap / "_SUCCESS").write_text(pull_ts)
    log.info("done: %s", record)
    return record


# -- LION snapshot (zip blob; not SODA-queryable) -----------------------------------------
LION_ZIP_NAME = "nyclion.zip"
MAX_LION_BYTES = 200 * 1024 * 1024


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def lion_blob_info(http: httpx.Client) -> dict:
    """Blob id, size, name and modified time from the view metadata."""
    url = f"https://{config.SOCRATA_DOMAIN}/api/views/{config.LION_ID}.json"
    r = http.get(url, timeout=30)
    r.raise_for_status()
    v = r.json()
    if not v.get("blobId"):
        raise RuntimeError(f"{config.LION_ID} has no blobId; not a file dataset")
    return {"blob_id": v["blobId"], "blob_filename": v.get("blobFilename", LION_ZIP_NAME),
            "blob_size": v.get("blobFileSize"), "view_last_modified": v.get("viewLastModified"),
            "description": v.get("description", "")}


def download_lion_zip(dest_dir: Path, http: httpx.Client | None = None) -> dict:
    """Stream the LION zip into an empty dir. Returns url, size, sha256 and view metadata."""
    http = http or httpx.Client(follow_redirects=True, timeout=120)
    info = lion_blob_info(http)
    if info["blob_size"] and info["blob_size"] > MAX_LION_BYTES:
        raise RuntimeError(f"LION blob is {info['blob_size']} bytes, over the {MAX_LION_BYTES} cap")
    dest_dir.mkdir(parents=True)
    url = (f"https://{config.SOCRATA_DOMAIN}/api/views/{config.LION_ID}/files/{info['blob_id']}"
           f"?download=true&filename={LION_ZIP_NAME}")
    path = dest_dir / LION_ZIP_NAME
    size = 0
    with http.stream("GET", url) as r:  # no token: public blob, token would leak to the S3 redirect
        r.raise_for_status()
        with path.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                size += len(chunk)
                if size > MAX_LION_BYTES:
                    raise RuntimeError("LION download exceeded the size cap")
                f.write(chunk)
    if info["blob_size"] and size != info["blob_size"]:
        raise RuntimeError(f"downloaded {size} bytes, metadata says {info['blob_size']}")
    return {"url": url, "bytes": size, "sha256": _sha256(path), "path": str(path), **info}


LION_GDB_MEMBER = "lion/lion.gdb/"
MAX_LION_UNPACKED = 1024 * 1024 * 1024
LION_SEG_COLS = ["Street", "SegmentTyp", "FeatureTyp", "StreetCode", "SegmentID", "LBoro", "RBoro",
                 "PhysicalID", "Join_ID", "SpecAddr"]
LION_NAME_COLS = ["physical_id", "segment_id", "join_id", "name", "name_type", "borough_code",
                  "l_boro", "r_boro", "street_code", "segment_type", "feature_type",
                  "p_dir", "p_type", "s_name", "s_type", "s_dir"]


def safe_extract_gdb(zip_path: Path, dest: Path, member_prefix: str = LION_GDB_MEMBER) -> Path:
    """Extract only `member_prefix` entries. Refuses the whole archive on zip-slip or symlinks."""
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        for i in infos:
            n = i.filename
            parts = n.replace("\\", "/").split("/")
            if n.startswith(("/", "\\")) or ".." in parts or (len(n) > 1 and n[1] == ":"):
                raise RuntimeError(f"unsafe path in zip, refusing archive: {n!r}")
            if ((i.external_attr >> 16) & 0o170000) == 0o120000:
                raise RuntimeError(f"symlink in zip, refusing archive: {n!r}")
        wanted = [i for i in infos if i.filename.startswith(member_prefix) and not i.is_dir()]
        if not wanted:
            raise RuntimeError(f"no entries under {member_prefix} in {zip_path.name}")
        if sum(i.file_size for i in wanted) > MAX_LION_UNPACKED:
            raise RuntimeError("zip members unpack to more than the size cap")
        for i in wanted:
            target = (root / i.filename).resolve()
            if not target.is_relative_to(root):
                raise RuntimeError(f"unsafe path in zip, refusing archive: {i.filename!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)
    return root / member_prefix.rstrip("/")


def build_lion_names(segments: pd.DataFrame, altnames: pd.DataFrame) -> pd.DataFrame:
    """One row per (physical_id, segment_id, name). LION `Street` is 'primary'; `altnames` rows
    sharing the segment's Join_ID (whitespace-stripped) that differ from it are 'alternate'.

    Only street-level Join_IDs get alternates: rows whose `SpecAddr` is blank (13-char IDs =
    borough + 5-digit code + 4 LGCs, one street per ID). Special-address rows (SpecAddr A, B, V,
    X, ...) have 15-char IDs ending in the SpecAddr letter, built from SAFStreetCode, and one ID
    is shared by many unrelated streets (up to 63), so their altnames rows would attach other
    streets' names (e.g. WEST 212 STREET onto WEST 27 STREET). Their primary name is kept."""
    s = segments.copy()
    s["jid"] = s["Join_ID"].str.strip()
    s["physical_id"] = s["PhysicalID"].astype("Int64").astype("string")
    s["borough_code"] = s["LBoro"].fillna(s["RBoro"]).astype("Int64").astype("string")
    base = pd.DataFrame({
        "physical_id": s["physical_id"], "segment_id": s["SegmentID"], "join_id": s["jid"],
        "borough_code": s["borough_code"],
        "l_boro": s["LBoro"].astype("Int64").astype("string"),
        "r_boro": s["RBoro"].astype("Int64").astype("string"),
        "street_code": s["StreetCode"], "segment_type": s["SegmentTyp"],
        "feature_type": s["FeatureTyp"]})
    prim = base.assign(name=s["Street"].str.strip(), name_type="primary")
    a = altnames.copy()
    a["jid"] = a["Join_ID"].str.strip()
    a["name"] = a["Street"].str.strip()
    a = a.rename(columns={"PDir": "p_dir", "PType": "p_type", "SName": "s_name", "SType": "s_type",
                          "SDir": "s_dir"})[["jid", "name", "p_dir", "p_type", "s_name", "s_type",
                                             "s_dir"]].drop_duplicates(["jid", "name"])
    street_level = s["SpecAddr"].isna() | (s["SpecAddr"].str.strip() == "")
    alt = base[street_level.to_numpy()].merge(
        a, left_on="join_id", right_on="jid", how="inner").drop(columns="jid")
    alt = alt[alt["name"] != alt["join_id"].map(dict(zip(s["jid"], s["Street"].str.strip())))]
    alt = alt[alt["name"].notna() & (alt["name"] != "")].assign(name_type="alternate")
    out = pd.concat([prim, alt], ignore_index=True)
    for c in LION_NAME_COLS:
        if c not in out:
            out[c] = pd.NA
    out = out[LION_NAME_COLS].drop_duplicates(["physical_id", "segment_id", "name", "name_type"])
    return out.reset_index(drop=True)


def _unfinished_lion_snapshot(root: Path) -> Path | None:
    for d in sorted(root.glob("snapshot=*"), reverse=True):
        if (d / "_SUCCESS").exists():
            continue
        dl = d / "download" / "_download.json"
        zp = d / "download" / LION_ZIP_NAME
        if dl.exists() and zp.exists() and _sha256(zp) == json.loads(dl.read_text())["sha256"]:
            return d
    return None


def lion_snapshot(http: httpx.Client | None = None, raw_dir: Path = config.RAW_DIR) -> dict:
    """Download nyclion.zip, parse lion + altnames layers, write lion_names.parquet.
    Reuses a verified, unfinished download from an earlier interrupted run."""
    root = raw_dir / "lion"
    root.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    snap = _unfinished_lion_snapshot(root)
    if snap:
        dl = json.loads((snap / "download" / "_download.json").read_text())
        log.info("reusing verified download in %s", snap.name)
    else:
        pull_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        snap = root / f"snapshot={pull_ts}"
        dl = download_lion_zip(snap / "download", http)
        dl["description"] = dl.get("description", "")
        _write_json(snap / "download" / "_download.json", dl)
    pull_ts = snap.name.split("=", 1)[1]
    m = re.search(r"Current version:\s*(\w+)", dl.get("description", ""))
    zip_path = snap / "download" / LION_ZIP_NAME
    extracted = snap / "download" / "extracted"
    shutil.rmtree(extracted, ignore_errors=True)
    gdb = safe_extract_gdb(zip_path, extracted)
    n_seg = int(pyogrio.read_info(gdb, layer="lion")["features"])
    n_alt = int(pyogrio.read_info(gdb, layer="altnames")["features"])
    segs = pyogrio.read_dataframe(gdb, layer="lion", columns=LION_SEG_COLS, read_geometry=False)
    alts = pyogrio.read_dataframe(gdb, layer="altnames", read_geometry=False)
    if len(segs) != n_seg or len(alts) != n_alt:
        raise RuntimeError(f"row count mismatch: read {len(segs)}/{len(alts)} vs layer "
                           f"{n_seg}/{n_alt}")
    names = build_lion_names(segs, alts)
    if names.empty:
        raise RuntimeError("LION parse produced no rows")
    names.to_parquet(snap / "lion_names.parquet", index=False)
    record = {
        "pull_ts": pull_ts, "dataset": config.LION_ID, "mode": "snapshot", "rows": len(names),
        "lion_segments": n_seg, "altnames_rows": n_alt,
        "distinct_names": int(names["name"].nunique()),
        "name_types": {k: int(v) for k, v in names["name_type"].value_counts().items()},
        "lion_version": m.group(1) if m else None,
        "view_last_modified": dl.get("view_last_modified"), "url": dl["url"],
        "zip_bytes": dl["bytes"], "zip_sha256": dl["sha256"], "api": "blob-download",
        "duration_s": round(time.monotonic() - t0, 1),
    }
    shutil.rmtree(extracted)  # keep the zip, drop the extracted geodatabase
    _write_json(snap / "_meta.json", record)
    manifest = raw_dir / "_manifest.json"
    entries = json.loads(manifest.read_text()) if manifest.exists() else []
    _write_json(manifest, [*entries, record])
    (snap / "_SUCCESS").write_text(pull_ts)
    log.info("done: %s", record)
    return record
