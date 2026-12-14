import pytest

from crash_geocoder.config import NYC_BBOX


def inside(lon, lat):
    min_lon, min_lat, max_lon, max_lat = NYC_BBOX
    return min_lon <= lon <= max_lon and min_lat <= lat <= max_lat


@pytest.mark.parametrize("name,lon,lat", [
    ("Times Square (Manhattan)", -73.9855, 40.7580),
    ("Downtown Brooklyn", -73.9857, 40.6928),
    ("Flushing (Queens)", -73.8300, 40.7570),
    ("Bronx Zoo", -73.8770, 40.8506),
    ("St. George ferry terminal (Staten Island)", -74.0736, 40.6437),
])
def test_includes_boroughs(name, lon, lat):
    assert inside(lon, lat), name


@pytest.mark.parametrize("name,lon,lat", [
    ("Philadelphia", -75.1652, 39.9526),
    ("Albany", -73.7562, 42.6526),
    ("Montauk", -71.9540, 41.0359),
    ("(0, 0)", 0.0, 0.0),
])
def test_excludes_outside(name, lon, lat):
    assert not inside(lon, lat), name
