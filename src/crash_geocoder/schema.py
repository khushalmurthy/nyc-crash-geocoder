"""Dataset column names and types (from fetched metadata)."""

import httpx

from crash_geocoder import config


def fetch_view_metadata(dataset_id: str) -> list[dict]:
    """GET /api/views/{id}.json; return [{"field": fieldName, "type": dataTypeName}]."""
    url = f"https://{config.SOCRATA_DOMAIN}/api/views/{dataset_id}.json"
    resp = httpx.get(url, timeout=30, follow_redirects=True)
    resp.raise_for_status()
    return [{"field": c["fieldName"], "type": c["dataTypeName"]} for c in resp.json()["columns"]]


CRASHES_SYSTEM_FIELDS = (":id", ":updated_at")

# Generated from /api/views/h9gi-nx95.json on 2026-12-14.
CRASHES_COLUMNS = (
    ("crash_date", "calendar_date"),
    ("crash_time", "text"),
    ("borough", "text"),
    ("zip_code", "text"),
    ("latitude", "number"),
    ("longitude", "number"),
    ("location", "location"),
    ("on_street_name", "text"),
    ("off_street_name", "text"),
    ("cross_street_name", "text"),
    ("number_of_persons_injured", "number"),
    ("number_of_persons_killed", "number"),
    ("number_of_pedestrians_injured", "number"),
    ("number_of_pedestrians_killed", "number"),
    ("number_of_cyclist_injured", "number"),
    ("number_of_cyclist_killed", "number"),
    ("number_of_motorist_injured", "number"),
    ("number_of_motorist_killed", "number"),
    ("contributing_factor_vehicle_1", "text"),
    ("contributing_factor_vehicle_2", "text"),
    ("contributing_factor_vehicle_3", "text"),
    ("contributing_factor_vehicle_4", "text"),
    ("contributing_factor_vehicle_5", "text"),
    ("collision_id", "text"),
    ("vehicle_type_code1", "text"),
    ("vehicle_type_code2", "text"),
    ("vehicle_type_code_3", "text"),
    ("vehicle_type_code_4", "text"),
    ("vehicle_type_code_5", "text"),
)

# Generated from /api/views/inkn-q76z.json on 2026-12-14.
CENTERLINE_COLUMNS = (
    ("the_geom", "multiline"),
    ("physicalid", "number"),
    ("l_low_hn", "text"),
    ("l_high_hn", "text"),
    ("r_low_hn", "text"),
    ("r_high_hn", "text"),
    ("l_zip", "text"),
    ("r_zip", "text"),
    ("status", "text"),
    ("bike_lane", "text"),
    ("trafdir", "text"),
    ("rw_type", "number"),
    ("pre_type", "text"),
    ("post_type", "text"),
    ("objectid", "number"),
    ("fcc", "text"),
    ("l_blockfaceid", "number"),
    ("r_blockfaceid", "number"),
    ("avgtravtime", "number"),
    ("rwjurisdiction", "text"),
    ("nominaldir", "text"),
    ("accessible", "text"),
    ("nonped", "text"),
    ("boroughcode", "text"),
    ("borough_indicator", "text"),
    ("seglocstatus", "text"),
    ("sandist_ind", "text"),
    ("lsubsect", "text"),
    ("rsubsect", "text"),
    ("continuous_parity_flag", "text"),
    ("twisted_parity_flag", "text"),
    ("posted_speed", "number"),
    ("segmentlength", "number"),
    ("streetwidth", "number"),
    ("streetwidth_irr", "text"),
    ("special_disaster", "text"),
    ("fire_lane", "text"),
    ("created_date", "date"),
    ("modified_date", "date"),
    ("within_bndy_dist", "text"),
    ("truck_route_type", "text"),
    ("collectionmethod", "text"),
    ("from_level_code", "number"),
    ("to_level_code", "number"),
    ("b5sc", "text"),
    ("snow_priority", "text"),
    ("joinid", "text"),
    ("bphys_id", "number"),
    ("carto_display_level", "text"),
    ("number_travel_lanes", "number"),
    ("number_park_lanes", "number"),
    ("number_total_lanes", "number"),
    ("pre_modifier", "text"),
    ("pre_directional", "text"),
    ("post_directional", "text"),
    ("post_modifier", "text"),
    ("full_street_name", "text"),
    ("bike_trafdir", "text"),
    ("shape_length", "number"),
    ("globalid", "text"),
    ("segment_type", "text"),
    ("segment_type_value", "text"),
    ("street_name", "text"),
    ("stname_label", "text"),
)
