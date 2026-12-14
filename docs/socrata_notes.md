# Socrata API notes

Two sections: what the docs say (with URL), and what was verified empirically on 2026-12-14.
Docs were read via a summarizing fetch tool, so quotes are as relayed; re-check before relying on edge cases.

## A. Documented

### SODA3 query endpoint
- Endpoint: "All resources are accessed through a common endpoint of `/api/v3/views/IDENTIFIER/query.json`." (https://dev.socrata.com/docs/endpoints.html)
- Method: "Developers should now use the HTTP POST method when requesting queries" (https://dev.socrata.com/docs/queries/). Endpoints page: "We strongly prefer that use the HTTP POST method".
- Auth: "Query requests must be either authenticated by a user or marked with a valid application token." (https://dev.socrata.com/docs/endpoints.html). Token goes in `X-App-Token` header (https://dev.socrata.com/docs/app-tokens.html, https://dev.socrata.com/docs/authentication sample request).
- JSON body fields (https://dev.socrata.com/docs/queries/):
  - `query`: SoQL text ("The SoQL query to run")
  - `page`: `{ "pageNumber": 1, "pageSize": 1000 }`, 1-indexed page and rows per page
  - `includeSystem`: default true for `/query`; controls system columns
  - `includeSynthetic`: default true for `/query`; controls "not-explicitly-requested columns"
  - `timeout`: default 600 seconds
  - `orderingSpecifier`: default `total`; may be `discard` if order does not matter
  - `parameters`: for views needing user parameters (details "to be provided later")
  - `serializationOptions`: `/export` only
- Response shape: NOT documented on these pages.
- Max page size: NOT documented. Docs say `$limit`: "Version 2.1 and 3.0 endpoints have no maximum" (https://dev.socrata.com/docs/queries/limit.html); that page's wording is about `$limit`, not `page.pageSize`.
- `/query` vs `/export` are separate endpoints (https://dev.socrata.com/docs/endpoints.html).

### SODA2 `/resource/{id}.json`
- Params `$select/$where/$order/$limit/$offset`. `$limit` default 1,000; "Version 2.0 endpoints have a maximum `$limit` of 50,000"; 2.1 and 3.0 no maximum (https://dev.socrata.com/docs/queries/limit.html).
- `$offset`: "The `OFFSET` is the number of records into a dataset that you want to start, indexed at 0." Used with `$limit` to page (https://dev.socrata.com/docs/queries/offset.html). That page says nothing about `$order` being required for stable paging.
- App token: `X-App-Token` header preferred; `$$app_token` (SODA 2.0/2.1) param alternative (https://dev.socrata.com/docs/app-tokens.html).

### System fields (https://dev.socrata.com/docs/system-fields.html)
- `:id`: "The internal Socrata identifier for this record." Filterable/sortable: docs silent.
- `:created_at`: "A Fixed Timestamp representing when this record was created." Filterable with `$where`. Sortable: silent. Modification behavior: silent.
- `:updated_at`: "A Fixed Timestamp representing when this record was last updated." Filterable with `$where` (per page). Sortable: silent. Whether it changes on row modification: not stated directly; page only implies it: with DataSync/SODA Producer API Socrata can "tell which records within the dataset have actually been modified, and only update them accordingly", and a full replace updates all records, so a `:updated_at` query would show every record as changed. Verdict: UNCLEAR (implied, not stated).
- `:version`: docs silent; the field is not mentioned on that page.

### Throttling
- With token: "we do not throttle API requests that are using an application token", except abusive/malicious traffic. Without: "requests that aren't using an application token come from a shared pool via IP address", with "a much lower throttling limit". No numeric limits published; "We reserve the right to change these throttling limits with notice." (https://dev.socrata.com/docs/app-tokens.html)
- Status codes (https://dev.socrata.com/docs/response-codes.html): 429 "Your client is currently being rate limited."; 400 malformed; 403 not authorized; 500 "Our bad! Something has gone wrong with Socrata's platform." (only 500 listed for 5xx).

## B. Verified empirically (2026-12-14, with app token)

- SODA3 POST `/api/v3/views/h9gi-nx95/query.json`, body `{"query": "SELECT collision_id, crash_date, :id, :updated_at LIMIT 3", "page": {"pageNumber": 1, "pageSize": 3}}`: 200, `application/json`. Response is a bare JSON array of flat objects (no wrapper). Keys per row: `collision_id, crash_date, :id, :updated_at, :version, :created_at`. Since `includeSystem` defaults true, `:version` and `:created_at` come back unrequested. With `"includeSystem": false, "includeSynthetic": false` only `collision_id` came back.
- `page` alone (no LIMIT in query) with pageSize 3 returned 3 rows. Max pageSize not probed.
- SODA3 without token: 403 `{"code":"authentication_required", ... "This request must be authenticated or have an application token"}`.
- `ORDER BY :id` works in SODA3.
- SODA2 GET `$select=collision_id,:id,:updated_at&$order=:id&$limit=3`: 200. `:id` values look like `row-xxxx-xxxx.xxxx` (string).
- SODA2 keyset `$where=:id > '<last id>'` with `$order=:id`: 200; first row returned equals second row of previous page. So `:id` sort and comparison work. Keyset paging on `:id` is viable.
- SODA2 `$where=:updated_at > '2020-01-01T00:00:00.000'`: works (count 2,312,589 = all rows). `> '2099-...'` gives 0. `> '2026-12-01T00:00:00.000Z'` gives 13,900.
- `min(:updated_at)` = 2026-10-29T17:38:26.872Z, `max` = 2026-12-14T14:50:14.351Z. All rows were stamped on or after 2026-10-29 even though crash dates go back to 2012, so a bulk rewrite/republish happened then. `:updated_at` is NOT crash age. Not tested: whether it changes on a single-row edit (cannot modify the data). Treat as unclear; the dedupe plan should not rely on it alone. Use `crash_date` lookback plus `collision_id` dedupe.
- Centerline `inkn-q76z` via SODA3 `SELECT the_geom, full_street_name, boroughcode LIMIT 1`: 200. `the_geom` is a GeoJSON geometry object (dict), e.g. `{"type":"MultiLineString","coordinates":[[[lon,lat],...]]}`, lon/lat order (EPSG:4326). `boroughcode` is a string (e.g. "3"). Same system fields appended.
- Response headers include `x-soda2-fields`, `x-soda2-types`, `x-socrata-requestid`.

## C. Schema (from `/api/views/{id}.json`, see `src/crash_geocoder/schema.py`)
- Crashes: 29 columns, `collision_id` text, `crash_date` calendar_date, `latitude`/`longitude` number, `location` location, `vehicle_type_code1`, `vehicle_type_code2`, `vehicle_type_code_3..5` text. Matches expectation. `:id`/`:updated_at` are not in metadata `columns`; they are system fields.
- Centerline: 64 columns, `the_geom` multiline, `physicalid` number, `full_street_name` text, `boroughcode` text.

## D. Decision: incremental strategy

Incremental ingest re-pulls `crash_date >= (max stored crash_date - LOOKBACK_DAYS)` (default 30) and dedupes on `collision_id` (newest `:updated_at`, then newest batch, wins in the `crashes` view). It does NOT filter on `:updated_at`.

Reasoning: the Socrata system-fields doc (https://dev.socrata.com/docs/system-fields.html) implies `:updated_at` only reflects real row edits when the publisher uses DataSync or the Producer API, and a full replace re-stamps every row. Empirically (section B), `min(:updated_at)` across all rows of h9gi-nx95 is 2026-10-29T17:38:26.872Z although crash dates go back to 2012, so a full replace happened. An `:updated_at` filter would therefore be unreliable (it could return everything). The max `:updated_at` of each pull is still recorded in the manifest for monitoring.

A `--full` refresh supersedes earlier batches, so rows deleted upstream drop out of `crashes`.

Known limitation: edits to crashes older than the lookback window are missed until a `--full` refresh. Recommend a periodic full refresh (for example monthly) with `python -m crash_geocoder ingest --full`.
