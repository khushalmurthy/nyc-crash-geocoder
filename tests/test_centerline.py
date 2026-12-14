import json

import geopandas as gpd
import httpx
import respx
from shapely.geometry import MultiLineString

from crash_geocoder import config, db, ingest
from crash_geocoder.socrata import SocrataClient

V3 = f"https://data.cityofnewyork.us/api/v3/views/{config.CENTERLINE_ID}/query.json"
GJ = {"type": "MultiLineString", "coordinates": [[[-73.9, 40.7], [-73.8, 40.8]]]}


def client():
    return SocrataClient("tok", sleep=lambda s: None, max_retries=2)


def row(i, geom):
    return {"socrata_id": f"r{i:03d}", "the_geom": geom, "full_street_name": f"ST {i}",
            "boroughcode": "3", "physicalid": 12}


def run(tmp_path, rows):
    with respx.mock:
        respx.post(V3).mock(side_effect=[
            httpx.Response(200, json=[{"n": str(len(rows))}]),
            httpx.Response(200, json=rows),
        ])
        return ingest.centerline_snapshot(client(), tmp_path, page_size=100)


def test_geojson_roundtrip_crs(tmp_path):
    rec = run(tmp_path, [row(1, GJ)])
    assert rec["rows"] == 1 and rec["null_geometry"] == 0
    gdf = db.load_centerline(tmp_path)
    assert gdf.crs.to_epsg() == 4326
    assert gdf.geometry.iloc[0].equals(MultiLineString(GJ["coordinates"]))
    assert gdf["physicalid"].iloc[0] == "12"
    assert isinstance(gdf, gpd.GeoDataFrame)


def test_null_and_garbled_geometry_counted(tmp_path):
    rec = run(tmp_path, [row(1, GJ), row(2, None), row(3, {"type": "Bogus"}),
                         row(4, {"type": "MultiLineString", "coordinates": "x"})])
    assert rec["null_geometry"] == 3
    gdf = db.load_centerline(tmp_path)
    assert gdf.geometry.isna().sum() == 3 and len(gdf) == 4
    meta = json.loads(next(tmp_path.glob("centerline/snapshot=*/_meta.json")).read_text())
    assert meta["null_geometry"] == 3


def test_incomplete_snapshot_ignored(tmp_path):
    run(tmp_path, [row(1, GJ)])
    snap = next(tmp_path.glob("centerline/snapshot=*"))
    (snap / "_SUCCESS").unlink()
    try:
        db.load_centerline(tmp_path)
        raise AssertionError("expected FileNotFoundError")
    except FileNotFoundError:
        pass


def test_newest_completed_snapshot_wins(tmp_path):
    for ts, n in [("20240101T000000Z", 1), ("20250101T000000Z", 2), ("20260101T000000Z", 3)]:
        d = tmp_path / "centerline" / f"snapshot={ts}"
        d.mkdir(parents=True)
        gpd.GeoDataFrame({"a": ["x"] * n}, geometry=gpd.GeoSeries([None] * n, crs=4326)).to_parquet(
            d / "centerline.parquet")
        if ts != "20260101T000000Z":
            (d / "_SUCCESS").write_text(ts)
    assert len(db.load_centerline(tmp_path)) == 2
