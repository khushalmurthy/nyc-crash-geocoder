import hashlib
import json
import zipfile

import geopandas as gpd
import httpx
import pandas as pd
import pyogrio
import pytest
import respx
from shapely.geometry import LineString

from crash_geocoder import config, db, ingest

VIEW = f"https://data.cityofnewyork.us/api/views/{config.LION_ID}.json"
BLOB = "b-123"
FILE = f"https://data.cityofnewyork.us/api/views/{config.LION_ID}/files/{BLOB}"


def segments():
    return pd.DataFrame({
        "Street": ["AVENUE OF THE AMERICAS", "AVENUE OF THE AMERICAS", "6 AVENUE", "MAIN STREET"],
        "SegmentTyp": ["U", "U", "U", "G"], "FeatureTyp": ["0"] * 4,
        "StreetCode": ["1", "1", "2", "3"], "SegmentID": ["s1", "s2", "s3", "s4"],
        "LBoro": [1, 1, 3, 4], "RBoro": [1, 1, 3, 4],
        "PhysicalID": [10, 11, 12, None],
        "Join_ID": ["J1", "J1", "J2", "J3"], "SpecAddr": [" ", " ", " ", " "]})


def altnames():
    return pd.DataFrame({
        "PDir": [None] * 4, "PType": [None] * 4, "SName": ["6", "6", "AMERICAS", "6"],
        "SType": ["AVE"] * 4, "SDir": [None] * 4,
        "Street": ["AVENUE OF THE AMERICAS", "6 AVENUE", "AMERICAS AVENUE", "6 AVENUE"],
        # trailing blanks as in the real altnames layer; J3 has no alternates
        "Join_ID": ["J1  ", "J1  ", "J1  ", "J2  "]})


def test_build_lion_names_types_and_scope():
    out = ingest.build_lion_names(segments(), altnames())
    assert list(out.columns) == ingest.LION_NAME_COLS
    got = {(r.physical_id, r.name, r.name_type, r.borough_code) for r in out.itertuples()}
    assert ("10", "AVENUE OF THE AMERICAS", "primary", "1") in got
    assert ("10", "6 AVENUE", "alternate", "1") in got and ("11", "6 AVENUE", "alternate", "1") in got
    assert ("10", "AMERICAS AVENUE", "alternate", "1") in got
    # the primary name repeated in altnames is not an alternate
    assert ("10", "AVENUE OF THE AMERICAS", "alternate", "1") not in got
    # 6 AVENUE is only an alternate in Manhattan; in Brooklyn it is the primary name
    assert ("12", "6 AVENUE", "primary", "3") in got and ("12", "6 AVENUE", "alternate", "3") not in got
    # generic segment with no PhysicalID is kept, with a null join key
    assert out[out.segment_id == "s4"].physical_id.isna().all()
    assert not out.duplicated(["physical_id", "segment_id", "name", "name_type"]).any()


def zip_with(path, names):
    with zipfile.ZipFile(path, "w") as z:
        for n in names:
            z.writestr(n, b"x")


@pytest.mark.parametrize("bad", ["../evil.txt", "/abs.txt", "lion/lion.gdb/../../evil", "C:/x.txt"])
def test_zip_slip_refused(tmp_path, bad):
    z = tmp_path / "a.zip"
    zip_with(z, ["lion/lion.gdb/a.gdbtable", bad])
    with pytest.raises(RuntimeError, match="unsafe path"):
        ingest.safe_extract_gdb(z, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists() and not list((tmp_path / "out").rglob("*.gdbtable"))


def test_extract_only_gdb_members(tmp_path):
    z = tmp_path / "a.zip"
    zip_with(z, ["lion/lion.gdb/a.gdbtable", "lion/ReadMe.txt", "lion/x.lyr"])
    gdb = ingest.safe_extract_gdb(z, tmp_path / "out")
    assert (gdb / "a.gdbtable").exists() and not (tmp_path / "out/lion/ReadMe.txt").exists()


def make_zip(tmp_path):
    """A real (tiny) file geodatabase inside a zip, as DCP ships it."""
    gdb = tmp_path / "build" / "lion" / "lion.gdb"
    gdb.parent.mkdir(parents=True)
    seg = segments()
    geom = gpd.GeoSeries([LineString([(0, 0), (1, 1)])] * len(seg), crs="EPSG:2263")
    pyogrio.write_dataframe(gpd.GeoDataFrame(seg, geometry=geom), gdb, layer="lion",
                            driver="OpenFileGDB")
    pyogrio.write_dataframe(altnames(), gdb, layer="altnames", driver="OpenFileGDB", append=True)
    z = tmp_path / "nyclion.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for f in gdb.rglob("*"):
            zf.write(f, f.relative_to(tmp_path / "build").as_posix())
    return z.read_bytes()


def mock_http(content):
    respx.get(VIEW).mock(return_value=httpx.Response(200, json={
        "blobId": BLOB, "blobFilename": "nyclion.zip", "blobFileSize": len(content),
        "viewLastModified": 1793650398, "description": "x. Current version: 26c"}))
    respx.get(FILE).mock(return_value=httpx.Response(200, content=content))


def test_lion_snapshot_records_hash_size_and_roundtrips(tmp_path):
    content = make_zip(tmp_path)
    raw = tmp_path / "raw"
    with respx.mock:
        mock_http(content)
        rec = ingest.lion_snapshot(httpx.Client(follow_redirects=True), raw)
    snap = next(raw.glob("lion/snapshot=*"))
    assert rec["zip_bytes"] == len(content) and rec["zip_sha256"] == hashlib.sha256(content).hexdigest()
    assert rec["lion_version"] == "26c" and rec["view_last_modified"] == 1793650398
    assert (snap / "download" / "nyclion.zip").read_bytes() == content
    assert not (snap / "download" / "extracted").exists()
    assert (snap / "_SUCCESS").exists() and json.loads((snap / "_meta.json").read_text()) == rec
    assert json.loads((raw / "_manifest.json").read_text())[-1]["dataset"] == config.LION_ID
    names = db.load_lion(raw)
    assert len(names) == rec["rows"] and set(names.name_type) == {"primary", "alternate"}
    assert rec["lion_segments"] == 4 and rec["altnames_rows"] == 4


def test_download_size_mismatch_and_cap(tmp_path):
    with respx.mock:
        respx.get(VIEW).mock(return_value=httpx.Response(200, json={
            "blobId": BLOB, "blobFileSize": 10}))
        respx.get(FILE).mock(return_value=httpx.Response(200, content=b"short"))
        with pytest.raises(RuntimeError, match="metadata says"):
            ingest.download_lion_zip(tmp_path / "d", httpx.Client(follow_redirects=True))
    with respx.mock:
        respx.get(VIEW).mock(return_value=httpx.Response(200, json={
            "blobId": BLOB, "blobFileSize": ingest.MAX_LION_BYTES + 1}))
        with pytest.raises(RuntimeError, match="cap"):
            ingest.download_lion_zip(tmp_path / "d2", httpx.Client(follow_redirects=True))


def test_load_lion_ignores_incomplete_and_takes_newest(tmp_path):
    for ts, n, ok in [("20240101T000000Z", 1, True), ("20250101T000000Z", 2, True),
                      ("20260101T000000Z", 3, False)]:
        d = tmp_path / "lion" / f"snapshot={ts}"
        d.mkdir(parents=True)
        pd.DataFrame({"name": ["a"] * n}).to_parquet(d / "lion_names.parquet")
        if ok:
            (d / "_SUCCESS").write_text(ts)
    assert len(db.load_lion(tmp_path)) == 2
    with pytest.raises(FileNotFoundError):
        db.load_lion(tmp_path / "none")


def test_special_address_join_ids_do_not_attach_other_streets_alternates():
    """Real pattern: W 27 ST has a street-level row (13-char Join_ID, blank SpecAddr) and a
    vanity-address row (15-char Join_ID ending in V, shared by many streets, space-padded in
    altnames)."""
    segs = pd.DataFrame({
        "Street": ["WEST 27 STREET", "WEST 27 STREET", "WEST 120 STREET", "WEST 120 STREET"],
        "SegmentTyp": ["U"] * 4, "FeatureTyp": ["0"] * 4, "StreetCode": ["134310"] * 2 + ["136170"] * 2,
        "SegmentID": ["0033885", "0033885", "0044444", "0044444"],
        "LBoro": [1, 1, 1, 1], "RBoro": [1, 1, 1, 1], "PhysicalID": [80065, 80065, 80066, 80066],
        "Join_ID": ["1490002000000", "11361001000000V", "1546502000000", "11361001000000V"],
        "SpecAddr": [" ", "V", " ", "V"]})
    alts = pd.DataFrame({
        "PDir": [None] * 4, "PType": [None] * 4, "SName": ["27", "212", "120", "NORMAN"],
        "SType": ["ST"] * 4, "SDir": [None] * 4,
        "Street": ["WEST 27 STREET", "WEST 212 STREET", "WEST 120 STREET", "PEALE WAY"],
        "Join_ID": ["1490002000000  ", "11361001000000V", "1546502000000  ", "11361001000000V"]})
    out = ingest.build_lion_names(segs, alts)
    assert "WEST 212 STREET" not in set(out.name) and "PEALE WAY" not in set(out.name)
    assert set(out.name) == {"WEST 27 STREET", "WEST 120 STREET"}
    assert (out.name_type == "primary").all()
    assert out.groupby("physical_id").name.nunique().eq(1).all()
