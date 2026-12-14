import re

import duckdb
import pandas as pd
import pytest

from crash_geocoder import audit, config

MIN_LON, MIN_LAT, MAX_LON, MAX_LAT = config.NYC_BBOX


def classify(rows):
    con = duckdb.connect()
    con.execute("CREATE TABLE t (lat DOUBLE, lon DOUBLE)")
    for r in rows:
        con.execute("INSERT INTO t VALUES (?, ?)", r)
    return [x[0] for x in con.execute(f"SELECT {audit.status_sql('lat', 'lon')} FROM t").fetchall()]


@pytest.mark.parametrize("lat,lon,expected", [
    (None, None, "null"),
    (40.7, None, "null"),
    (None, -73.9, "null"),
    (0.0, 0.0, "zero"),
    (0.0, -73.9, "zero"),
    (40.7, 0.0, "zero"),
    (45.0, -73.9, "out_of_bounds"),
    (40.7, -80.0, "out_of_bounds"),
    (MIN_LAT, MIN_LON, "valid"),
    (MAX_LAT, MAX_LON, "valid"),
    (MIN_LAT, MAX_LON, "valid"),
    (MAX_LAT, MIN_LON, "valid"),
    (MIN_LAT - 1e-6, -73.9, "out_of_bounds"),
    (40.7, MAX_LON + 1e-6, "out_of_bounds"),
    (40.7580, -73.9855, "valid"),
    (0.0, None, "null"),  # null AND zero-like: null wins because order matters
    (None, 0.0, "null"),
])
def test_status(lat, lon, expected):
    assert classify([(lat, lon)]) == [expected]


def presence(rows):
    con = duckdb.connect()
    con.execute("CREATE TABLE t (a VARCHAR, c VARCHAR, f VARCHAR)")
    for r in rows:
        con.execute("INSERT INTO t VALUES (?, ?, ?)", r)
    return [x[0] for x in con.execute(
        f"SELECT {audit.presence_sql('a', 'c', 'f')} FROM t").fetchall()]


def test_presence_categories():
    rows = [("A", "B", None), ("A", "B", "C"), ("A", None, None), ("A", " ", ""), (None, "B", "C"),
            (None, "B", None), (None, None, "C"), ("  ", "", None), (None, None, None)]
    assert presence(rows) == ["on+cross", "on+cross", "on_only", "on_only", "cross_only",
                              "cross_only", "off_only", "none", "none"]
    assert set(presence(rows)) == set(audit.PRESENCE)


def test_highway_keyword():
    con = duckdb.connect()
    sql = audit.highway_sql("s")
    q = lambda v: con.execute(f"SELECT {sql} FROM (SELECT ?::VARCHAR AS s)", [v]).fetchone()[0]
    assert q("BROOKLYN QUEENS EXPRESSWAY")
    assert q("  fdr drive ramp ")
    assert q("WEST ST EXIT 5")
    assert not q("EXITO ST")
    assert not q("BRIDGEPORT AVE")
    assert not q(None)


def fixture_con():
    con = duckdb.connect()
    inside = (40.7580, -73.9855)
    rows = [
        ("1", "2020-01-01", "MANHATTAN", *inside, "BROADWAY", "W 42 ST", None, 1, 0, 0, 0),
        ("2", "2020-01-02", "BROOKLYN", None, None, "BQE", "ATLANTIC AVE", None, 0, 1, 1, 0),
        ("3", "2021-03-01", None, 0.0, 0.0, "MAIN ST", "", "10 MAIN ST", 2, 0, 0, 1),
        ("4", "2021-03-02", "", 45.0, -73.9, None, None, None, 0, 0, 0, 0),
        ("5", "2021-03-03", "QUEENS", *inside, "FOO AVE", "BAR ST", None, 0, 0, 0, 0),
    ]
    con.execute("""CREATE TABLE crashes (collision_id VARCHAR, crash_date DATE, borough VARCHAR,
        latitude DOUBLE, longitude DOUBLE, on_street_name VARCHAR, cross_street_name VARCHAR,
        off_street_name VARCHAR, number_of_persons_injured INT, number_of_persons_killed INT,
        number_of_pedestrians_injured INT, number_of_pedestrians_killed INT,
        number_of_cyclist_injured INT, number_of_cyclist_killed INT)""")
    for r in rows:
        r = list(r)
        # r layout: id,date,borough,lat,lon,on,cross,off,inj,kill,pedinj,cycinj -> expand
        base = r[:8]
        inj, kill, ped, cyc = r[8:12]
        con.execute("INSERT INTO crashes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [*base, inj, kill, ped, 0, cyc, 0])
    return con


def test_status_counts_sum_and_report():
    con = fixture_con()
    t = audit.compute_tables(con)
    assert int(t["overall"].n.sum()) == 5
    assert int(t["by_borough"].total.sum()) == 5
    assert "(blank)" in set(t["by_borough"].borough)
    meta = {"rows": 5, "date_min": "2020-01-01", "date_max": "2021-03-03", "bulk_ts": "x",
            "inc_ts": "y", "lookback_days": 30, "commit": "abc", "generated": "now"}
    text = audit.render_report(t, meta, None)
    assert "potentially recoverable by intersection" in text
    assert not re.search(r"(?<!potentially )recoverable", text, re.IGNORECASE)
    assert isinstance(pd.DataFrame(t["examples"]), pd.DataFrame)


def test_csv_outputs_byte_identical(tmp_path):
    diag = {"sample": 5, "far_pct": 0.0, "far_n": 0, "median_m": 0.5, "p95_m": 1.0}
    outs = []
    for i in range(2):
        con = fixture_con()
        t = audit.compute_tables(con)
        d = tmp_path / f"run{i}"
        audit.write_csvs(t, diag, d)
        outs.append({p.name: p.read_bytes() for p in sorted(d.glob("*.csv"))})
    assert outs[0] == outs[1]
    assert "seconds" not in outs[0]["diagnostic.csv"].decode()
    assert outs[0]["overall.csv"].decode().splitlines()[1].startswith("null,")
