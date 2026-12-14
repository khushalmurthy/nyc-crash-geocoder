import json

import httpx
import pytest
import respx

from crash_geocoder import db, ingest
from crash_geocoder.socrata import SocrataClient, SocrataError

V3 = "https://data.cityofnewyork.us/api/v3/views/abcd-1234/query.json"


def client(token="tok"):
    return SocrataClient(token, sleep=lambda s: None, max_retries=4)


def rows(start, n):
    return [{":id": f"row-{i:04d}", "collision_id": str(i)} for i in range(start, start + n)]


@respx.mock
def test_pager_stops_on_short_page_and_passes_keyset():
    route = respx.post(V3).mock(side_effect=[
        httpx.Response(200, json=rows(0, 3)),
        httpx.Response(200, json=rows(3, 2)),
    ])
    pages = list(client().iter_pages("abcd-1234", ":id, collision_id", page_size=3))
    assert [len(p) for p, _ in pages] == [3, 2]
    assert pages[0][1] == "row-0002"
    assert route.call_count == 2
    q1 = json.loads(route.calls[0].request.content)["query"]
    q2 = json.loads(route.calls[1].request.content)["query"]
    assert ":id >" not in q1 and q1.endswith("ORDER BY :id LIMIT 3")
    assert ":id > 'row-0002'" in q2
    body = json.loads(route.calls[0].request.content)
    assert body["includeSystem"] is False and body["includeSynthetic"] is False
    assert route.calls[0].request.headers["X-App-Token"] == "tok"


@respx.mock
def test_429_then_200_succeeds():
    respx.post(V3).mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(200, json=[{"n": "5"}]),
    ])
    c = client()
    assert c.query("abcd-1234", "SELECT count(*) AS n") == [{"n": "5"}]
    assert c.retries == 1 and c.rate_limited == 1


@respx.mock
def test_400_raises_immediately():
    route = respx.post(V3).mock(return_value=httpx.Response(400, text="bad soql " * 200))
    with pytest.raises(SocrataError) as e:
        client().query("abcd-1234", "SELECT nope")
    assert e.value.status == 400 and route.call_count == 1 and len(str(e.value)) < 600


@respx.mock
def test_soda3_403_with_token_does_not_fall_back():
    v2 = respx.get("https://data.cityofnewyork.us/resource/abcd-1234.json")
    respx.post(V3).mock(return_value=httpx.Response(403, json={"code": "forbidden"}))
    with pytest.raises(SocrataError):
        client().query("abcd-1234", "SELECT 1")
    assert not v2.called


@respx.mock
def test_no_token_uses_soda2_translation():
    route = respx.get("https://data.cityofnewyork.us/resource/abcd-1234.json").mock(
        return_value=httpx.Response(200, json=[]))
    c = SocrataClient(None, sleep=lambda s: None)
    c.token = None
    c.query("abcd-1234", "SELECT a, :id WHERE :id > 'x' ORDER BY :id LIMIT 5")
    p = route.calls[0].request.url.params
    assert p["$select"] == "a, :id" and p["$where"] == ":id > 'x'"
    assert p["$order"] == ":id" and p["$limit"] == "5"
    assert c.api_used == "SODA2"


def test_coerce_row_strings_and_missing_keys():
    row = {"socrata_id": "row-1", "crash_date": "2021-09-11T00:00:00.000", "latitude": 40.5,
           "number_of_persons_injured": 2, "location": {"type": "Point", "coordinates": [-73, 40]}}
    out = ingest.coerce_row(row, "TS")
    assert out["latitude"] == "40.5" and out["number_of_persons_injured"] == "2"
    assert json.loads(out["location"])["type"] == "Point"
    assert out["borough"] is None and out["socrata_updated_at"] is None
    assert out["_batch_ts"] == "TS"
    assert all(v is None or isinstance(v, str) for v in out.values())
    assert ingest.year_of(out["crash_date"]) == "2021" and ingest.year_of(None) == "unknown"


def _batch(root, ts, recs, success=True, mode="bulk"):
    d = root / "crashes" / f"batch={ts}"
    ingest.write_page(d, 1, recs, ts)
    (d / "_checkpoint.json").write_text(json.dumps({"mode": mode}))
    if success:
        (d / "_SUCCESS").write_text(ts)


def test_crashes_view_dedupes_newest_and_ignores_unfinished(tmp_path):
    base = {"crash_date": "2021-09-11T00:00:00.000", "latitude": "40.7"}
    _batch(tmp_path, "20260101T000000Z", [
        {**base, "socrata_id": "r1", "socrata_updated_at": "2026-01-01T00:00:00.000Z", "collision_id": "1",
         "borough": "OLD"},
        {**base, "socrata_id": "r2", "socrata_updated_at": "2026-01-01T00:00:00.000Z", "collision_id": "2",
         "borough": "B"},
    ])
    _batch(tmp_path, "20260201T000000Z", mode="incremental", recs=[
        {**base, "socrata_id": "r1", "socrata_updated_at": "2026-02-01T00:00:00.000Z", "collision_id": "1",
         "borough": "NEW"},
    ])
    _batch(tmp_path, "20260301T000000Z", [
        {**base, "socrata_id": "r3", "socrata_updated_at": "2026-03-01T00:00:00.000Z", "collision_id": "3"},
    ], success=False)
    con = db.connect(tmp_path)
    assert con.execute("select count(*) from crashes_raw").fetchone()[0] == 3
    got = con.execute("select collision_id, borough, crash_date, latitude, socrata_id "
                     "from crashes order by 1").fetchall()
    assert [(g[0], g[1]) for g in got] == [("1", "NEW"), ("2", "B")]
    assert str(got[0][2]) == "2021-09-11" and got[0][3] == 40.7


def test_connect_with_no_batches(tmp_path):
    assert db.connect(tmp_path).execute("select count(*) from crashes").fetchone()[0] == 0


# ---- incremental / resume / CLI routing -------------------------------------------------
CRASH_V3 = "https://data.cityofnewyork.us/api/v3/views/h9gi-nx95/query.json"


def crash(i, date="2026-12-01T00:00:00.000", upd="2026-12-01T00:00:00.000Z", **kw):
    return {"socrata_id": f"row-{i:04d}", "socrata_updated_at": upd, "collision_id": str(i),
            "crash_date": date, **kw}


def _queries(route):
    return [json.loads(c.request.content)["query"] for c in route.calls]


def _answer(pages, count=None):
    """Side effect: count query -> count; else next page."""
    it = iter(pages)

    def f(request):
        q = json.loads(request.content)["query"]
        if "count(*)" in q:
            return httpx.Response(200, json=[{"n": str(count if count is not None else sum(map(len, pages)))}])
        return httpx.Response(200, json=next(it))
    return f


def _seed_bulk(tmp_path):
    _batch(tmp_path, "20260101T000000Z", [
        crash(1, "2026-11-10T00:00:00.000", "2026-10-29T00:00:00.000Z", borough="OLD"),
        crash(2, "2026-12-10T00:00:00.000", "2026-10-29T00:00:00.000Z"),
        crash(3, "2020-01-01T00:00:00.000", "2026-10-29T00:00:00.000Z"),
    ])


def test_incremental_fails_without_batch(tmp_path):
    with pytest.raises(RuntimeError, match="bulk"):
        ingest.incremental_crashes(client(), tmp_path)


@respx.mock
def test_incremental_where_uses_max_date_minus_lookback(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest.config, "CRASHES_ID", "h9gi-nx95")
    _seed_bulk(tmp_path)
    route = respx.post(CRASH_V3).mock(side_effect=_answer([[crash(2)]]))
    rec = ingest.incremental_crashes(client(), tmp_path, lookback_days=30)
    qs = _queries(route)
    cond = "crash_date >= '2026-11-10T00:00:00.000'"  # 2026-12-10 minus 30 days
    assert qs[0].endswith(f"WHERE {cond}") and cond in qs[1]
    assert rec["mode"] == "incremental" and rec["lookback_from"] == "2026-11-10"
    assert rec["rows"] == 1 and rec["live_count_at_start"] == 1
    assert rec["max_updated_at"] == "2026-12-01T00:00:00.000Z"


@respx.mock
def test_incremental_overlap_keeps_newer_version_no_dupes(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest.config, "CRASHES_ID", "h9gi-nx95")
    _seed_bulk(tmp_path)
    respx.post(CRASH_V3).mock(side_effect=_answer([[
        crash(1, "2026-11-10T00:00:00.000", "2026-12-05T00:00:00.000Z", borough="NEW"),
        crash(4, "2026-12-11T00:00:00.000")]]))
    ingest.incremental_crashes(client(), tmp_path)
    con = db.connect(tmp_path)
    assert con.execute("select count(*), count(distinct collision_id) from crashes").fetchone() == (4, 4)
    assert con.execute("select borough from crashes where collision_id='1'").fetchone()[0] == "NEW"
    assert con.execute("select count(*) from crashes_raw").fetchone()[0] == 5


class Boom(Exception):
    pass


@respx.mock
def test_resume_after_midpull_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest.config, "CRASHES_ID", "h9gi-nx95")
    p1 = [crash(i) for i in range(1, 4)]
    p2 = [crash(i) for i in range(4, 6)]

    class Dying(SocrataClient):
        def iter_pages(self, *a, **kw):
            yield p1, p1[-1]["socrata_id"]
            raise Boom

    respx.post(CRASH_V3).mock(side_effect=_answer([], count=5))
    with pytest.raises(Boom):
        ingest.bulk_crashes(Dying("tok", sleep=lambda s: None), tmp_path, page_size=3)
    batch = next((tmp_path / "crashes").glob("batch=*"))
    ck = json.loads((batch / "_checkpoint.json").read_text())
    assert ck["last_id"] == "row-0003" and ck["rows"] == 3 and not (batch / "_SUCCESS").exists()
    # unfinished batch is ignored (written parquet exists, but no _SUCCESS)
    assert any(batch.glob("year=*/*.parquet"))
    assert db.connect(tmp_path).execute("select count(*) from crashes_raw").fetchone()[0] == 0

    respx.reset()
    route = respx.post(CRASH_V3).mock(side_effect=_answer([p2]))
    rec = ingest.bulk_crashes(client(), tmp_path, page_size=3)
    assert ":id > 'row-0003'" in _queries(route)[0]
    assert (batch / "_SUCCESS").exists() and rec["rows"] == 5
    assert next((tmp_path / "crashes").glob("batch=*")) == batch  # same batch resumed
    con = db.connect(tmp_path)
    assert con.execute("select count(*), count(distinct collision_id) from crashes_raw").fetchone() == (5, 5)


def test_cli_routing(tmp_path, monkeypatch):
    from crash_geocoder import __main__ as cli
    calls = []
    monkeypatch.setattr(ingest, "bulk_crashes", lambda **kw: calls.append("bulk"))
    monkeypatch.setattr(ingest, "incremental_crashes", lambda **kw: calls.append("inc"))
    monkeypatch.setattr(ingest, "has_completed_batch", lambda *a: False)
    assert cli.main(["ingest"]) == 0
    monkeypatch.setattr(ingest, "has_completed_batch", lambda *a: True)
    assert cli.main(["ingest"]) == 0
    assert cli.main(["ingest", "--full"]) == 0
    assert calls == ["bulk", "inc", "bulk"]


def test_full_refresh_supersedes_earlier_batches(tmp_path):
    _batch(tmp_path, "20260101T000000Z", [crash(1, borough="A"), crash(2, borough="A"), crash(3)])
    _batch(tmp_path, "20260201T000000Z", [crash(1, borough="INC")], mode="incremental")
    _batch(tmp_path, "20260301T000000Z", [crash(1, borough="B"), crash(2, borough="B")])
    con = db.connect(tmp_path)
    assert con.execute("select collision_id, borough from crashes order by 1").fetchall() == [
        ("1", "B"), ("2", "B")]
    assert con.execute("select count(*) from crashes_raw").fetchone()[0] == 2
    _batch(tmp_path, "20260401T000000Z", [crash(2, borough="C")], mode="incremental")
    assert db.connect(tmp_path).execute("select count(*) from crashes_raw").fetchone()[0] == 3
