import httpx
import pytest

from crash_geocoder import config, schema

CRASH_REQUIRED = {
    "collision_id", "crash_date", "latitude", "longitude", "borough",
    "on_street_name", "cross_street_name", "off_street_name",
}
CENTERLINE_REQUIRED = {"the_geom", "full_street_name", "boroughcode", "physicalid"}


def test_required_columns_present():
    assert CRASH_REQUIRED <= {f for f, _ in schema.CRASHES_COLUMNS}
    assert CENTERLINE_REQUIRED <= {f for f, _ in schema.CENTERLINE_COLUMNS}


def test_types():
    crashes = dict(schema.CRASHES_COLUMNS)
    assert crashes["collision_id"] == "text"
    assert crashes["crash_date"] == "calendar_date"
    assert len(crashes) == len(schema.CRASHES_COLUMNS)


def test_system_fields():
    assert schema.CRASHES_SYSTEM_FIELDS == (":id", ":updated_at")


@pytest.mark.network
@pytest.mark.parametrize(
    "dataset_id,expected",
    [
        (config.CRASHES_ID, schema.CRASHES_COLUMNS),
        (config.CENTERLINE_ID, schema.CENTERLINE_COLUMNS),
    ],
)
def test_schema_drift(dataset_id, expected):
    try:
        live = schema.fetch_view_metadata(dataset_id)
    except httpx.TransportError:
        pytest.skip("no network")
    assert tuple((c["field"], c["type"]) for c in live) == expected
