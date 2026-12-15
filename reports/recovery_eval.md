# Recovery evaluation

- Generated: 2026-12-15 00:38:57 UTC
- Git commit: c2948a3
- Dataset: NYC Open Data Motor Vehicle Collisions - Crashes (`h9gi-nx95`); street geometry: NYC Street Centerline (`inkn-q76z`)
- Data pulled: latest bulk 2026-12-14 21:42:49 UTC; latest incremental none
- Run type: FINAL (test set, run once). Splits used: era_test, test
- Rows evaluated (valid coordinates, on-street and cross-street present): era_test 13,044; test 42,547
- Thresholds (from config; tuned on dev and era_dev only): CANDIDATE_K=5, MIN_SCORE=85.0, TIE_BAND=3.0, NODE_SNAP_FT=1.0, CLUSTER_M=150.0, NEAR_MISS_M=30.0
- Tuning splits: dev, era_dev. Final splits: test, era_test.

## Summary

**Ground-truth caveat.** The coordinates on valid rows were likely produced by the city's own geocoder from the same street names. Distance error therefore measures agreement with the official geocoder, not with the true crash location.

- Valid points lie a median 0.5 m from the nearest street centerline (audit distance check on 200,000 points). Points that sit this close to a centerline look snapped to it.
- Valid-row street strings are standardized: 0.02% of valid on+cross rows contain lowercase letters, versus 5.0% of invalid on+cross rows.
- In 2012-2015, only 17 of 553,388 rows with a named borough lack coordinates. That fits a pipeline in which the borough and the coordinates came out of the same geocoding step.
This is evidence, not proof.

- `era_test` (13,044 rows, borough hidden): the fuzzy baseline resolved 99.4% of rows, abstained as ambiguous on 0.4%, and found no match on 0.2%. Median error among resolved rows was 1.0 m; 99.7% of resolved rows were within 200 m (99.1% of all rows). Exact matching alone resolved 99.4%.
- `test` (42,547 rows, borough hidden): the fuzzy baseline resolved 98.4% of rows, abstained as ambiguous on 1.3%, and found no match on 0.3%. Median error among resolved rows was 1.0 m; 100.0% of resolved rows were within 200 m (98.4% of all rows). Exact matching alone resolved 98.2%.
- Held-out valid rows are cleaner than the real invalid rows, so these numbers are an upper bound for the rows we actually want to recover (see Format shift).
- The real invalid rows have no ground truth. We report only what the pipeline did with them (no ground truth: not an accuracy figure).

## Headline results (borough hidden)

**Ground-truth caveat.** The coordinates on valid rows were likely produced by the city's own geocoder from the same street names. Distance error therefore measures agreement with the official geocoder, not with the true crash location.

- Valid points lie a median 0.5 m from the nearest street centerline (audit distance check on 200,000 points). Points that sit this close to a centerline look snapped to it.
- Valid-row street strings are standardized: 0.02% of valid on+cross rows contain lowercase letters, versus 5.0% of invalid on+cross rows.
- In 2012-2015, only 17 of 553,388 rows with a named borough lack coordinates. That fits a pipeline in which the borough and the coordinates came out of the same geocoding step.
This is evidence, not proof.

The borough field was blanked for every row, because 77% of real invalid rows have no borough. Rows are grouped by the true borough (the borough of the street segment nearest the true point). "Of resolved" divides by rows that got a point; "of all" divides by every row. Methods: "baseline" is name cleanup + rapidfuzz matching + intersection, using official CSCL street names plus LION primary and alternate names (when config.USE_LION_NAMES is on); "cscl_only" is the same as baseline but with LION names switched off (CSCL names only); "exact_only" is no fuzzy step: only strings that exactly equal an official name after cleanup (LION names stay at their config setting).

| split | method | n | resolved | ambiguous | no match | same street | median error (m) | within 50 m (of resolved) | within 200 m (of resolved) | within 50 m (of all) | within 200 m (of all) | borough inferred right |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| era_test | baseline | 13,044 | 99.4% | 0.4% | 0.2% | 0.0% | 1.0 | 99.1% | 99.7% | 98.6% | 99.1% | 100.0% |
| era_test | cscl_only | 13,044 | 95.8% | 0.4% | 3.8% | 0.0% | 1.0 | 99.1% | 99.7% | 95.0% | 95.5% | 100.0% |
| era_test | exact_only | 13,044 | 99.4% | 0.4% | 0.2% | 0.0% | 1.0 | 99.1% | 99.7% | 98.6% | 99.1% | 100.0% |
| test | baseline | 42,547 | 98.4% | 1.3% | 0.3% | 0.0% | 1.0 | 98.3% | 100.0% | 96.8% | 98.4% | 100.0% |
| test | cscl_only | 42,547 | 98.0% | 1.1% | 0.9% | 0.0% | 1.0 | 98.3% | 99.9% | 96.4% | 98.0% | 100.0% |
| test | exact_only | 42,547 | 98.2% | 1.2% | 0.6% | 0.0% | 1.0 | 98.3% | 100.0% | 96.6% | 98.2% | 100.0% |

## Borough as recorded versus hidden

Overall results under both conditions. With the borough recorded, the search is restricted to that borough, which is the easy case.

| split | condition | method | n | resolved | ambiguous | no match | same street | median error (m) | within 50 m (of resolved) | within 200 m (of resolved) | within 50 m (of all) | within 200 m (of all) | borough inferred right |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| era_test | borough_hidden | baseline | 13,044 | 99.4% | 0.4% | 0.2% | 0.0% | 1.0 | 99.1% | 99.7% | 98.6% | 99.1% | 100.0% |
| era_test | borough_hidden | cscl_only | 13,044 | 95.8% | 0.4% | 3.8% | 0.0% | 1.0 | 99.1% | 99.7% | 95.0% | 95.5% | 100.0% |
| era_test | borough_hidden | exact_only | 13,044 | 99.4% | 0.4% | 0.2% | 0.0% | 1.0 | 99.1% | 99.7% | 98.6% | 99.1% | 100.0% |
| era_test | borough_recorded | baseline | 13,044 | 99.6% | 0.1% | 0.3% | 0.0% | 1.0 | 99.2% | 99.7% | 98.8% | 99.3% | n/a |
| era_test | borough_recorded | cscl_only | 13,044 | 96.1% | 0.1% | 3.8% | 0.0% | 1.0 | 99.1% | 99.7% | 95.2% | 95.8% | n/a |
| era_test | borough_recorded | exact_only | 13,044 | 99.6% | 0.1% | 0.3% | 0.0% | 1.0 | 99.2% | 99.7% | 98.8% | 99.3% | n/a |
| test | borough_hidden | baseline | 42,547 | 98.4% | 1.3% | 0.3% | 0.0% | 1.0 | 98.3% | 100.0% | 96.8% | 98.4% | 100.0% |
| test | borough_hidden | cscl_only | 42,547 | 98.0% | 1.1% | 0.9% | 0.0% | 1.0 | 98.3% | 99.9% | 96.4% | 98.0% | 100.0% |
| test | borough_hidden | exact_only | 42,547 | 98.2% | 1.2% | 0.6% | 0.0% | 1.0 | 98.3% | 100.0% | 96.6% | 98.2% | 100.0% |
| test | borough_recorded | baseline | 42,547 | 98.7% | 0.9% | 0.4% | 0.0% | 1.0 | 98.3% | 100.0% | 97.1% | 98.7% | n/a |
| test | borough_recorded | cscl_only | 42,547 | 98.3% | 0.7% | 1.0% | 0.0% | 1.0 | 98.3% | 99.9% | 96.7% | 98.2% | n/a |
| test | borough_recorded | exact_only | 42,547 | 98.5% | 0.9% | 0.6% | 0.0% | 1.0 | 98.3% | 100.0% | 96.8% | 98.4% | n/a |

## By true borough: borough_recorded

Same columns, split by the borough of the nearest street to the true point.

| split | method | true borough | n | resolved | ambiguous | no match | same street | median error (m) | within 50 m (of resolved) | within 200 m (of resolved) | within 50 m (of all) | within 200 m (of all) | borough inferred right |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| era_test | baseline | BRONX | 1,625 | 99.4% | 0.3% | 0.3% | 0.0% | 1.0 | 98.8% | 99.7% | 98.2% | 99.1% | n/a |
| era_test | baseline | BROOKLYN | 4,085 | 99.7% | 0.2% | 0.1% | 0.0% | 1.0 | 99.4% | 99.8% | 99.1% | 99.5% | n/a |
| era_test | baseline | MANHATTAN | 3,334 | 99.5% | 0.0% | 0.5% | 0.0% | 1.0 | 99.5% | 99.8% | 99.0% | 99.3% | n/a |
| era_test | baseline | QUEENS | 3,345 | 99.8% | 0.1% | 0.1% | 0.0% | 1.0 | 98.8% | 99.5% | 98.6% | 99.3% | n/a |
| era_test | baseline | STATEN ISLAND | 655 | 99.7% | 0.2% | 0.2% | 0.0% | 1.0 | 98.8% | 99.5% | 98.5% | 99.2% | n/a |
| era_test | cscl_only | BRONX | 1,625 | 95.6% | 0.3% | 4.1% | 0.0% | 1.0 | 98.6% | 99.7% | 94.3% | 95.3% | n/a |
| era_test | cscl_only | BROOKLYN | 4,085 | 98.1% | 0.2% | 1.7% | 0.0% | 1.0 | 99.4% | 99.8% | 97.5% | 97.9% | n/a |
| era_test | cscl_only | MANHATTAN | 3,334 | 92.4% | 0.0% | 7.6% | 0.0% | 1.0 | 99.5% | 99.8% | 91.9% | 92.2% | n/a |
| era_test | cscl_only | QUEENS | 3,345 | 97.0% | 0.1% | 3.0% | 0.0% | 1.0 | 98.9% | 99.6% | 95.9% | 96.6% | n/a |
| era_test | cscl_only | STATEN ISLAND | 655 | 98.6% | 0.2% | 1.2% | 0.0% | 1.0 | 98.8% | 99.5% | 97.4% | 98.2% | n/a |
| era_test | exact_only | BRONX | 1,625 | 99.4% | 0.3% | 0.3% | 0.0% | 1.0 | 98.8% | 99.7% | 98.2% | 99.1% | n/a |
| era_test | exact_only | BROOKLYN | 4,085 | 99.7% | 0.2% | 0.1% | 0.0% | 1.0 | 99.4% | 99.8% | 99.1% | 99.5% | n/a |
| era_test | exact_only | MANHATTAN | 3,334 | 99.5% | 0.0% | 0.5% | 0.0% | 1.0 | 99.5% | 99.8% | 99.0% | 99.3% | n/a |
| era_test | exact_only | QUEENS | 3,345 | 99.8% | 0.1% | 0.1% | 0.0% | 1.0 | 98.8% | 99.5% | 98.6% | 99.3% | n/a |
| era_test | exact_only | STATEN ISLAND | 655 | 99.7% | 0.2% | 0.2% | 0.0% | 1.0 | 98.8% | 99.5% | 98.5% | 99.2% | n/a |
| test | baseline | BRONX | 6,350 | 98.4% | 1.1% | 0.5% | 0.0% | 1.0 | 95.8% | 99.9% | 94.3% | 98.3% | n/a |
| test | baseline | BROOKLYN | 13,720 | 99.2% | 0.6% | 0.2% | 0.0% | 1.0 | 98.9% | 100.0% | 98.1% | 99.1% | n/a |
| test | baseline | MANHATTAN | 7,654 | 99.0% | 0.4% | 0.6% | 0.0% | 1.0 | 99.8% | 100.0% | 98.8% | 99.0% | n/a |
| test | baseline | QUEENS | 12,604 | 98.4% | 1.2% | 0.5% | 0.0% | 1.1 | 98.0% | 100.0% | 96.4% | 98.3% | n/a |
| test | baseline | STATEN ISLAND | 2,219 | 97.8% | 2.2% | 0.0% | 0.0% | 1.0 | 98.9% | 100.0% | 96.7% | 97.8% | n/a |
| test | cscl_only | BRONX | 6,350 | 98.3% | 1.1% | 0.6% | 0.0% | 1.0 | 95.8% | 99.9% | 94.1% | 98.2% | n/a |
| test | cscl_only | BROOKLYN | 13,720 | 99.1% | 0.6% | 0.3% | 0.0% | 1.0 | 98.9% | 100.0% | 98.0% | 99.1% | n/a |
| test | cscl_only | MANHATTAN | 7,654 | 99.3% | 0.0% | 0.7% | 0.0% | 1.0 | 99.7% | 99.8% | 98.9% | 99.1% | n/a |
| test | cscl_only | QUEENS | 12,604 | 96.9% | 1.0% | 2.2% | 0.0% | 1.1 | 98.1% | 100.0% | 95.0% | 96.8% | n/a |
| test | cscl_only | STATEN ISLAND | 2,219 | 97.7% | 1.7% | 0.6% | 0.0% | 1.0 | 98.9% | 100.0% | 96.7% | 97.7% | n/a |
| test | exact_only | BRONX | 6,350 | 97.7% | 1.1% | 1.2% | 0.0% | 1.0 | 95.8% | 99.9% | 93.7% | 97.7% | n/a |
| test | exact_only | BROOKLYN | 13,720 | 99.1% | 0.6% | 0.2% | 0.0% | 1.0 | 98.9% | 100.0% | 98.0% | 99.1% | n/a |
| test | exact_only | MANHATTAN | 7,654 | 98.8% | 0.4% | 0.8% | 0.0% | 1.0 | 99.8% | 100.0% | 98.6% | 98.8% | n/a |
| test | exact_only | QUEENS | 12,604 | 98.1% | 1.1% | 0.8% | 0.0% | 1.1 | 98.0% | 100.0% | 96.0% | 98.0% | n/a |
| test | exact_only | STATEN ISLAND | 2,219 | 97.7% | 2.2% | 0.2% | 0.0% | 1.0 | 99.0% | 100.0% | 96.7% | 97.7% | n/a |

## By true borough: borough_hidden

Same columns, split by the borough of the nearest street to the true point.

| split | method | true borough | n | resolved | ambiguous | no match | same street | median error (m) | within 50 m (of resolved) | within 200 m (of resolved) | within 50 m (of all) | within 200 m (of all) | borough inferred right |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| era_test | baseline | BRONX | 1,625 | 99.4% | 0.3% | 0.3% | 0.0% | 1.0 | 98.8% | 99.7% | 98.2% | 99.1% | 100.0% |
| era_test | baseline | BROOKLYN | 4,085 | 99.3% | 0.7% | 0.0% | 0.0% | 1.0 | 99.4% | 99.8% | 98.7% | 99.1% | 100.0% |
| era_test | baseline | MANHATTAN | 3,334 | 99.4% | 0.2% | 0.4% | 0.0% | 1.0 | 99.5% | 99.8% | 98.9% | 99.2% | 99.9% |
| era_test | baseline | QUEENS | 3,345 | 99.6% | 0.3% | 0.1% | 0.0% | 1.0 | 98.8% | 99.5% | 98.4% | 99.1% | 99.9% |
| era_test | baseline | STATEN ISLAND | 655 | 99.5% | 0.3% | 0.2% | 0.0% | 1.0 | 98.8% | 99.5% | 98.3% | 99.1% | 100.0% |
| era_test | cscl_only | BRONX | 1,625 | 95.6% | 0.3% | 4.1% | 0.0% | 1.0 | 98.6% | 99.7% | 94.3% | 95.3% | 100.0% |
| era_test | cscl_only | BROOKLYN | 4,085 | 97.6% | 0.7% | 1.7% | 0.0% | 1.0 | 99.3% | 99.8% | 97.0% | 97.4% | 100.0% |
| era_test | cscl_only | MANHATTAN | 3,334 | 92.3% | 0.2% | 7.5% | 0.0% | 1.0 | 99.5% | 99.8% | 91.8% | 92.1% | 99.9% |
| era_test | cscl_only | QUEENS | 3,345 | 96.8% | 0.3% | 2.9% | 0.0% | 1.0 | 98.8% | 99.5% | 95.6% | 96.3% | 99.9% |
| era_test | cscl_only | STATEN ISLAND | 655 | 98.5% | 0.3% | 1.2% | 0.0% | 1.0 | 98.8% | 99.5% | 97.3% | 98.0% | 100.0% |
| era_test | exact_only | BRONX | 1,625 | 99.4% | 0.3% | 0.3% | 0.0% | 1.0 | 98.8% | 99.7% | 98.2% | 99.1% | 100.0% |
| era_test | exact_only | BROOKLYN | 4,085 | 99.3% | 0.7% | 0.0% | 0.0% | 1.0 | 99.4% | 99.8% | 98.7% | 99.1% | 100.0% |
| era_test | exact_only | MANHATTAN | 3,334 | 99.4% | 0.2% | 0.4% | 0.0% | 1.0 | 99.5% | 99.8% | 98.9% | 99.2% | 99.9% |
| era_test | exact_only | QUEENS | 3,345 | 99.6% | 0.3% | 0.1% | 0.0% | 1.0 | 98.8% | 99.5% | 98.4% | 99.1% | 99.9% |
| era_test | exact_only | STATEN ISLAND | 655 | 99.5% | 0.3% | 0.2% | 0.0% | 1.0 | 98.8% | 99.5% | 98.3% | 99.1% | 100.0% |
| test | baseline | BRONX | 6,350 | 98.3% | 1.2% | 0.5% | 0.0% | 1.0 | 95.8% | 99.9% | 94.2% | 98.3% | 100.0% |
| test | baseline | BROOKLYN | 13,720 | 98.6% | 1.2% | 0.1% | 0.0% | 1.0 | 98.9% | 100.0% | 97.5% | 98.6% | 100.0% |
| test | baseline | MANHATTAN | 7,654 | 99.0% | 0.8% | 0.2% | 0.0% | 1.0 | 99.8% | 100.0% | 98.8% | 99.0% | 100.0% |
| test | baseline | QUEENS | 12,604 | 98.1% | 1.5% | 0.5% | 0.0% | 1.1 | 97.9% | 100.0% | 96.0% | 98.0% | 100.0% |
| test | baseline | STATEN ISLAND | 2,219 | 97.7% | 2.3% | 0.0% | 0.0% | 1.0 | 98.9% | 100.0% | 96.6% | 97.7% | 100.0% |
| test | cscl_only | BRONX | 6,350 | 98.2% | 1.1% | 0.6% | 0.0% | 1.0 | 95.8% | 99.9% | 94.1% | 98.1% | 100.0% |
| test | cscl_only | BROOKLYN | 13,720 | 98.6% | 1.2% | 0.2% | 0.0% | 1.0 | 98.8% | 100.0% | 97.5% | 98.6% | 100.0% |
| test | cscl_only | MANHATTAN | 7,654 | 99.4% | 0.3% | 0.4% | 0.0% | 1.0 | 99.7% | 99.8% | 99.0% | 99.2% | 100.0% |
| test | cscl_only | QUEENS | 12,604 | 96.6% | 1.3% | 2.1% | 0.0% | 1.1 | 98.1% | 100.0% | 94.7% | 96.5% | 100.0% |
| test | cscl_only | STATEN ISLAND | 2,219 | 97.7% | 1.8% | 0.6% | 0.0% | 1.0 | 98.9% | 100.0% | 96.6% | 97.7% | 100.0% |
| test | exact_only | BRONX | 6,350 | 97.7% | 1.1% | 1.2% | 0.0% | 1.0 | 95.9% | 99.9% | 93.6% | 97.6% | 100.0% |
| test | exact_only | BROOKLYN | 13,720 | 98.6% | 1.2% | 0.2% | 0.0% | 1.0 | 98.9% | 100.0% | 97.5% | 98.6% | 100.0% |
| test | exact_only | MANHATTAN | 7,654 | 98.8% | 0.8% | 0.4% | 0.0% | 1.0 | 99.8% | 100.0% | 98.6% | 98.8% | 100.0% |
| test | exact_only | QUEENS | 12,604 | 97.8% | 1.4% | 0.8% | 0.0% | 1.1 | 97.9% | 100.0% | 95.7% | 97.7% | 100.0% |
| test | exact_only | STATEN ISLAND | 2,219 | 97.6% | 2.3% | 0.2% | 0.0% | 1.0 | 99.0% | 100.0% | 96.6% | 97.6% | 100.0% |

## Ambiguity audit

When the pipeline finds several possible places it abstains. For those rows we check whether the truth was among the candidates (within 200 m of a candidate cluster) and how often simply picking the biggest cluster would have been more than 200 m wrong.

| split | method | reason | ambiguous rows | with candidate clusters | truth within 200 m of a cluster | biggest-cluster guess over 200 m off |
|---|---|---|---|---|---|---|
| era_test | baseline | ALL | 53 | 53 | 98.1% | 41.5% |
| era_test | baseline | multi_borough | 38 | 38 | 100.0% | 47.4% |
| era_test | baseline | multi_location | 15 | 15 | 93.3% | 26.7% |
| era_test | baseline | multi_name | 0 | 0 | n/a | n/a |
| era_test | cscl_only | ALL | 53 | 53 | 98.1% | 41.5% |
| era_test | cscl_only | multi_borough | 38 | 38 | 100.0% | 47.4% |
| era_test | cscl_only | multi_location | 15 | 15 | 93.3% | 26.7% |
| era_test | cscl_only | multi_name | 0 | 0 | n/a | n/a |
| era_test | exact_only | ALL | 53 | 53 | 98.1% | 41.5% |
| era_test | exact_only | multi_borough | 38 | 38 | 100.0% | 47.4% |
| era_test | exact_only | multi_location | 15 | 15 | 93.3% | 26.7% |
| era_test | exact_only | multi_name | 0 | 0 | n/a | n/a |
| test | baseline | ALL | 536 | 536 | 99.8% | 36.4% |
| test | baseline | multi_borough | 157 | 157 | 100.0% | 49.0% |
| test | baseline | multi_location | 379 | 379 | 99.7% | 31.1% |
| test | baseline | multi_name | 0 | 0 | n/a | n/a |
| test | cscl_only | ALL | 459 | 459 | 100.0% | 38.1% |
| test | cscl_only | multi_borough | 148 | 148 | 100.0% | 50.0% |
| test | cscl_only | multi_location | 310 | 310 | 100.0% | 32.3% |
| test | cscl_only | multi_name | 1 | 1 | 100.0% | 100.0% |
| test | exact_only | ALL | 528 | 528 | 99.8% | 36.7% |
| test | exact_only | multi_borough | 157 | 157 | 100.0% | 49.0% |
| test | exact_only | multi_location | 371 | 371 | 99.7% | 31.5% |
| test | exact_only | multi_name | 0 | 0 | n/a | n/a |

## Failure categories

Every row that is not a correct answer gets exactly one category. Rules, highest priority first: same_street (on and cross normalize to one street); ambiguous_intersection (abstained); highway_ramp (a highway keyword (EXPRESSWAY, EXPWY, EXPY, PARKWAY, PKWY, BRIDGE, TUNNEL, HIGHWAY, HWY, RAMP, EXIT, THRUWAY, TURNPIKE) appears in either street and the row failed otherwise); wrong_borough (resolved, but the inferred borough differs from the true borough); far (resolved, more than 200 m off); no_intersection (both streets matched, no meeting point); missing_alias; typo_unmatched. The last two are rows where a street found no acceptable candidate. missing_alias means the raw string is a different name, not a typo: the true segment names within 40 m of the true point are looked up, and an unmatched raw street is a different name when its best similarity (rapidfuzz token_sort_ratio on cleaned text) to every true name is below 60. Otherwise it is typo_unmatched. These rules are deterministic heuristics, not hand labels.

Counts, borough hidden:

| category | era_test baseline | era_test cscl_only | era_test exact_only | test baseline | test cscl_only | test exact_only |
|---|---|---|---|---|---|---|
| ok | 12,926 | 12,462 | 12,926 | 41,871 | 41,683 | 41,769 |
| same_street | 0 | 0 | 0 | 0 | 0 | 0 |
| ambiguous_intersection | 53 | 53 | 53 | 536 | 459 | 528 |
| highway_ramp | 24 | 108 | 24 | 52 | 122 | 144 |
| wrong_borough | 5 | 5 | 5 | 1 | 1 | 1 |
| far | 26 | 26 | 26 | 6 | 6 | 6 |
| no_intersection | 8 | 273 | 8 | 48 | 76 | 45 |
| missing_alias | 1 | 13 | 1 | 24 | 185 | 26 |
| typo_unmatched | 1 | 104 | 1 | 9 | 15 | 28 |
| not_attempted | 0 | 0 | 0 | 0 | 0 | 0 |

- `era_test`: 17 of 12,967 resolved rows (0.1%) are more than 1 km from the official point. 3 rows on a borough line were counted as the right borough because the truth borough is among the chosen intersection's boroughs.
- `test`: 5 of 41,883 resolved rows (0.0%) are more than 1 km from the official point. 10 rows on a borough line were counted as the right borough because the truth borough is among the chosen intersection's boroughs.

Some official points appear to be far from the streets named in the row, which points to a bad official point rather than a wrong answer. The far and wrong_borough examples show on_dist_m and cross_dist_m: the distance from the official point to the nearest segment of each street the pipeline matched. Large values are evidence that the official point is off. These rows are NOT excluded from any metric.

Five examples per category (seed 42), borough hidden, baseline method:

**era_test / ambiguous_intersection**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 30ae8daac8def91e30aeef5d13a2a861 |  | RICHMOND TERRACE | SNUG HARBOR ROAD | ambiguous | multi_location | RICHMOND TER | SNUG HARBOR RD | STATEN ISLAND |  | n/a | n/a | n/a |
| 5490ab832671401603396edd402adf62 |  | BELLAMY LOOP | COOP CITY BOULEVARD | ambiguous | multi_location | BELLAMY LOOP | COOP CITY BLVD | BRONX |  | n/a | n/a | n/a |
| c8cce1f45aac011092215ba1ab63a6f3 | BROOKLYN | EAST 7 STREET | AVENUE C | ambiguous | multi_borough | E 7 ST | AVE C | BROOKLYN |  | n/a | n/a | n/a |
| d29768ee90e16d029143e1afd5ec4bf0 | QUEENS | FRANKLIN AVENUE | UNION STREET | ambiguous | multi_borough | FRANKLIN AVE | UNION ST | QUEENS |  | n/a | n/a | n/a |
| ee2815af5468a8e29af3bf33e5066ef5 | BROOKLYN | LINDEN BOULEVARD | HEGEMAN AVENUE | ambiguous | multi_location | LINDEN BLVD | HEGEMAN AVE | BROOKLYN |  | n/a | n/a | n/a |

**era_test / far**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 02d79f1ae69c1cc1cda78719987fbfdf | BRONX | SOUTHERN BOULEVARD | EAST 163 STREET | resolved |  | SOUTHERN BLVD | E 163 ST | BRONX | BRONX | 404 | 0 | 404 |
| 50a7e15fdf1a17a6a3e29aafdeac932c | MANHATTAN | EAST 96 STREET | 3 AVENUE | resolved |  | E 96 ST | 3 AVE | MANHATTAN | MANHATTAN | 1019 | 788 | 645 |
| 7154c239b243ccf286270ddea38771d5 | STATEN ISLAND | ILYSSA WAY | JAMIE LANE | resolved |  | ILYSSA WAY | JAMIE LN | STATEN ISLAND | STATEN ISLAND | 285 | 1 | 148 |
| 8cb67f1648a9d0a4a445cec79b586bca | QUEENS | DITMARS BOULEVARD | 100 STREET | resolved |  | DITMARS BLVD | 100 ST | QUEENS | QUEENS | 240 | 9 | 167 |
| c6a422788fab066a4cfc2f823210237a | QUEENS | DITMARS BOULEVARD | 23 AVENUE | resolved |  | DITMARS BLVD | 23 AVE | QUEENS | QUEENS | 1296 | 53 | 3 |

**era_test / highway_ramp**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0f2ecff4516b5187ef55a66793e1738a |  | WILLIS AVENUE BRIDGE APPROACH | BRUCKNER BOULEVARD | no_candidate |  |  | BRUCKNER BLVD | BRONX |  | n/a | n/a | n/a |
| 6e7ef960eaa143933bc5927353b3c8c5 | BROOKLYN | EAST 53 STREET | KINGS HIGHWAY | resolved |  | E 53 ST | KINGS HWY | BROOKLYN | BROOKLYN | 221 | n/a | n/a |
| 8befe9e52d11793940de38b2278e52b2 | MANHATTAN | TUNNEL EXIT STREET | EAST 35 STREET | no_candidate |  |  | E 35 ST | MANHATTAN |  | n/a | n/a | n/a |
| beea8e2050cb62c0b6a6a3f6f142c09d |  | FLATBUSH AVENUE | EASTERN PARKWAY | no_intersection |  | FLATBUSH AVE | EASTERN PKWY | BROOKLYN |  | n/a | n/a | n/a |
| d7fd801a6b557af1800b36dc2304d888 |  | ULMER STREET | WHITESTONE EXPRESSWAY | resolved |  | ULMER ST | WHITESTONE EXPY | QUEENS | QUEENS | 205 | n/a | n/a |

**era_test / missing_alias**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| f12b351e0bafc3dbb232c50574ac211b | MANHATTAN | EAST 25 STREET | ASSER LEVY PLACE | no_candidate |  | E 25 ST |  | MANHATTAN |  | n/a | n/a | n/a |

**era_test / no_intersection**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 3ba44915180f42ad47d9bac148aec43b | BRONX | EAST GUNHILL ROAD | GRACE AVENUE | no_intersection |  | E GUNHILL RD | GRACE AVE | BRONX |  | n/a | n/a | n/a |
| 9f792a73f964e206acabfc8dbd7ec247 | BRONX | VIRGINIA AVENUE | WESTCHESTER AVENUE | no_intersection |  | VIRGINIA AVE | WESTCHESTER AVE | BRONX |  | n/a | n/a | n/a |
| ad7238c6c2b3cc910720e4cab8ad8692 | QUEENS | JACKSON AVENUE | WEST STREET | no_intersection |  | JACKSON AVE | WEST ST | QUEENS |  | n/a | n/a | n/a |
| ca3e6adb0c047a9639a99aff27974081 | QUEENS | QUEENS BOULEVARD | NORTHERN BOULEVARD | no_intersection |  | QUEENS BLVD | NORTHERN BLVD | QUEENS |  | n/a | n/a | n/a |
| e5004897d45bb0592e134669558d1205 |  | FDR DRIVE | EAST 15 STREET | no_intersection |  | FDR DR | E 15 ST | MANHATTAN |  | n/a | n/a | n/a |

**era_test / typo_unmatched**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 19b0321622394fbfdc8f781038654182 | MANHATTAN | UNION SQUARE SOUTH | BROADWAY | no_candidate |  |  | BROADWAY | MANHATTAN |  | n/a | n/a | n/a |

**era_test / wrong_borough**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 27f162d9a7f364e96aad8e217f06fca3 | BRONX | EAST TREMONT AVENUE | MORRIS AVENUE | resolved |  | E TREMONT AVE | MORRIS AVE | MANHATTAN | BRONX | 17484 | 17391 | 2799 |
| 720dcbbd96fc7193b2243e6f933381df | BROOKLYN | CLASSON AVENUE | FLUSHING AVENUE | resolved |  | CLASSON AVE | FLUSHING AVE | MANHATTAN | BROOKLYN | 4340 | 4329 | 2954 |
| 83140b179772e619e12a638d64159ba7 | QUEENS | 138 PLACE | 90 AVENUE | resolved |  | 138 PL | 90 AVE | BROOKLYN | QUEENS | 12441 | 12049 | 9032 |
| b29d8161a6c7ed7fdd037f4fb64d1e27 | QUEENS | 23 AVENUE | 80 STREET | resolved |  | 23 AVE | 80 ST | QUEENS | BROOKLYN | 19851 | 129 | 5 |
| f35c8662e5a32d2c521fc7afe944a381 | MANHATTAN | 12 AVENUE | WEST 54 STREET | resolved |  | 12 AVE | W 54 ST | QUEENS | MANHATTAN | 22459 | 8839 | 20667 |

**test / ambiguous_intersection**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2aa08bc9c133432074e2d43f5f6f42e6 | QUEENS | NASSAU EXPY | BELT PKWY | ambiguous | multi_location | NASSAU EXPY | BELT PKWY | QUEENS |  | n/a | n/a | n/a |
| 3cbfb08b554986024f22297095d143f1 | QUEENS | FOREST PARK DRIVE | MYRTLE AVENUE | ambiguous | multi_location | FOREST PARK DR | MYRTLE AVE | QUEENS |  | n/a | n/a | n/a |
| 426444ea31e0795361114132f14f5018 | MANHATTAN | EAST 37 STREET | QUEENS MIDTOWN TUNNEL | ambiguous | multi_location | E 37 ST | QUEENS MIDTOWN TUNNEL | MANHATTAN |  | n/a | n/a | n/a |
| 4b6600db0f2284c058d81c8b40a45a91 | QUEENS | CLEARVIEW EXPRESSWAY | LONG ISLAND EXPRESSWAY | ambiguous | multi_location | CLEARVIEW EXPY | LONG ISLAND EXPY | QUEENS |  | n/a | n/a | n/a |
| 765af472087f9aeb8a705281a4efee9b | BROOKLYN | BROOKLYN BRIDGE PEDESTRIAN PATH | ADAMS ST | ambiguous | multi_location | BROOKLYN BRG PEDESTRIAN PATH | ADAMS ST | BROOKLYN |  | n/a | n/a | n/a |

**test / far**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0dafc73af73e65158b6b3a71fe025f62 | BRONX | E 174 ST | WALTON AVE | resolved |  | E 174 ST | WALTON AVE | BRONX | BRONX | 446 | 376 | 1 |
| 141c02940dc62b61411b638c003db7b1 | BRONX | HUTCHINSON RVR PY NB EN BRUCKNER | BRUCKNER BOULEVARD | resolved |  | HUTCHINSON RVR PKWY NB EN BRUCKNER | BRUCKNER BLVD | BRONX | BRONX | 223 | 9 | 1 |
| 42e0cd84b0c5646e9c1f3bc4e24cd513 | BROOKLYN | FOSTER AVE | E 52 ST | resolved |  | FOSTER AVE | E 52 ST | BROOKLYN | BROOKLYN | 430 | 1 | 14 |
| d6e6bcdce53528f939d00e36c92d6033 | BROOKLYN | FOSTER AVE | E 52 ST | resolved |  | FOSTER AVE | E 52 ST | BROOKLYN | BROOKLYN | 430 | 1 | 14 |
| e745a03a9534f55ffdf97129ebb57372 | BROOKLYN | SHORE RD | 92 ST | resolved |  | SHORE RD | 92 ST | BROOKLYN | BROOKLYN | 1709 | 0 | 1684 |

**test / highway_ramp**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 487842ad6eecc7d622506d30e75a7fe6 | BRONX | NOBLE AVE | CROSS BRONX EXPY | no_intersection |  | NOBLE AVE | CROSS BRONX EXPY | BRONX |  | n/a | n/a | n/a |
| 60b549fdaea6e6b466e2cf6edbb731cb | QUEENS | WHITESTONE EXPY | WHITESTONE EXPY EXIT 13 SB | no_candidate |  | WHITESTONE EXPY |  | QUEENS |  | n/a | n/a | n/a |
| dcacd4fff771fdeb07847d52310905ac | BRONX | BRUCKNER EXPY | BRUCKNER EXPY EXIT 7 B SB | no_candidate |  | BRUCKNER EXPY |  | BRONX |  | n/a | n/a | n/a |
| e1697e1d3b2e3d09c5cc18d6852b207c | BROOKLYN | SHORE PKWY | BELT PARKWAY EXIT 7 SOUTH WB | no_candidate |  | SHORE PKWY |  | BROOKLYN |  | n/a | n/a | n/a |
| eee965c0e2da0b0b9ead1970c00c7a03 | BRONX | NOBLE AVE | CROSS BRONX EXPY | no_intersection |  | NOBLE AVE | CROSS BRONX EXPY | BRONX |  | n/a | n/a | n/a |

**test / missing_alias**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0547be02e5fac3e68109e5ed44c227e0 | MANHATTAN | E 120 ST | PO RANDOLPH HOLDER WAY | no_candidate |  | E 120 ST |  | MANHATTAN |  | n/a | n/a | n/a |
| 526a975d3974d0503707e5eb8c1a2a7e | QUEENS | 69 ROAD | 113 PLACE | no_candidate |  | 69 RD |  | QUEENS |  | n/a | n/a | n/a |
| 94d753882cb3a76cefd6fa506a5d37d8 | BROOKLYN | 4 AVE | ANTHONY J LEONE WAY | no_candidate |  | 4 AVE |  | BROOKLYN |  | n/a | n/a | n/a |
| c598326cf5b79f73683ad0cf79362e0e | BRONX | WESTCHESTER SQ | PONTON AVE | no_candidate |  |  | PONTON AVE | BRONX |  | n/a | n/a | n/a |
| d8928cb1d2366eb618f72fa4f21f5fe5 | QUEENS | 69 ROAD | 113 PLACE | no_candidate |  | 69 RD |  | QUEENS |  | n/a | n/a | n/a |

**test / no_intersection**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| a44ae025c6a8c72787653a8598d715aa | QUEENS | BEACH CHANNEL DR | BEACH 25 ST | no_intersection |  | BEACH CHANNEL DR | BCH 25 ST | QUEENS |  | n/a | n/a | n/a |
| a85830ea8337aa7340847a478261e335 | QUEENS | 206 STREET | NORTHERN BOULEVARD | no_intersection |  | 206 ST | NORTHERN BLVD | QUEENS |  | n/a | n/a | n/a |
| ac75172ff1dcaf9e0966557296d2846d | QUEENS | 14 AVENUE | 144 STREET | no_intersection |  | 14 AVE | 144 ST | QUEENS |  | n/a | n/a | n/a |
| e757fc616f2f814bdf71db464ad9cc61 | QUEENS | WILLETS POINT BLVD | ROOSEVELT AVE | no_intersection |  | WILLETS POINT BLVD | ROOSEVELT AVE | QUEENS |  | n/a | n/a | n/a |
| ec35fd939e5cfdddac98298e4a9a44ff | QUEENS | 61 ST | BORDEN AVE | no_intersection |  | 61 ST | BORDEN AVE | QUEENS |  | n/a | n/a | n/a |

**test / typo_unmatched**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 04980aafb4f61faee23df124f0118107 | QUEENS | 375 Saint Nicholas Ave | Myrtle avenue | no_candidate |  |  | MYRTLE AVE | QUEENS |  | n/a | n/a | n/a |
| 0a1f6f66ea200515d453e4a0bf79d181 | MANHATTAN | W 77 ST | CENTRAL PARK ENTRANCE W 77 ST | no_candidate |  | W 77 ST |  | MANHATTAN |  | n/a | n/a | n/a |
| 846388e31b28c4a0c99e63834afce499 | MANHATTAN | BATTERY PARK UPAS | FDR DRIVE VIA | no_candidate |  | BATTERY PARK PATH |  | MANHATTAN |  | n/a | n/a | n/a |
| d9ab66e081e2e04dc8a75ae34a7089e0 | BRONX | MAJOR DEEGAN EP SB EN JEROME AV | MAJOR DEEGAN EP NB EN E 233 ST | no_candidate |  | MAJOR DEEGAN EP SB EN JEROME AVE |  | BRONX |  | n/a | n/a | n/a |
| e16bf45f63150291f66cacf607ae3560 | STATEN ISLAND | 965 Davis Ave | Mathews ave | no_candidate |  |  | MATHEWS AVE | STATEN ISLAND |  | n/a | n/a | n/a |

**test / wrong_borough**

| collision_id | borough_recorded | on_street_name | cross_street_name | status | reason | on_match | cross_match | truth_borough | borough_inferred | err_m | on_dist_m | cross_dist_m |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1249e8b5c27a1bb736e4a3dbf12023a8 | QUEENS | CONDUIT BLVD | RUBY ST | resolved |  | CONDUIT BLVD | RUBY ST | QUEENS | BROOKLYN | 1 | 1 | 1 |

## Alternate street names (LION)

Rule: if rows meeting the missing_alias rule exceed 1% of dev rows (either condition), pull LION alternate names.

The gate fired in tuning run tuning_20261215T000616Z (era_dev, borough as recorded: 1.53% of rows > 1%). On dev alone it was 0.44-0.45%; the plan's rule said 'dev rows' and was applied to both tuning splits.

LION names in use (config.USE_LION_NAMES): **True**. Snapshot snapshot=20261215T002614Z, LION version 26c, sha256 9fdf0803d840009d2e25c98b48e3ddb28aa29cb38b9dfd82fe7de8db3b3dac31.

- Effect on `era_test` (borough hidden), baseline vs CSCL-only: resolved 99.4% vs 95.8%; within 200 m of all rows 99.1% vs 95.5%.
- Effect on `test` (borough hidden), baseline vs CSCL-only: resolved 98.4% vs 98.0%; within 200 m of all rows 98.4% vs 98.0%.

The table below is computed on the final splits in this run: final-split failure statistic; not used for any decision.

Source: this run (final splits).

| split | condition | missing_alias rows (flag) | of which also highway_ramp | % of rows | gate exceeded |
|---|---|---|---|---|---|
| era_test | borough_hidden | 6 | 5 | 0.05% | False |
| era_test | borough_recorded | 7 | 5 | 0.05% | False |
| test | borough_hidden | 30 | 6 | 0.07% | False |
| test | borough_recorded | 31 | 6 | 0.07% | False |

## Format shift: held-out versus real invalid rows

Held-out valid rows have cleaner, more standardized strings than real invalid rows, so accuracy on them is an upper bound for the rows we want to recover. Lowercase share = rows where either street has a lowercase letter. Suffix shares are of rows whose on-street ends in a recognized long (AVENUE) or short (AVE) suffix. "Both exact" = rows where both streets scored 100 against the official names. Scores for held-out groups come from the borough-hidden baseline run.

| group | n | lowercase | long suffix | short suffix | both exact | on_score q25 | q50 | q75 |
|---|---|---|---|---|---|---|---|---|
| era_test | 13,044 | 0.0% | 100.0% | 0.0% | 99.9% | 100.0 | 100.0 | 100.0 |
| test | 42,547 | 0.1% | 3.7% | 96.3% | 99.6% | 100.0 | 100.0 | 100.0 |
| invalid on+cross | 146,077 | 5.0% | 97.7% | 2.3% | 95.8% | 100.0 | 100.0 | 100.0 |

## Real invalid on+cross rows

**no ground truth: not an accuracy figure.** These 146,077 rows have no usable coordinates, so there is nothing to compare against. The table shows what the pipeline did with them (borough as recorded; fuzzy baseline). Results are saved in data/interim/ only.

| borough | status | reason | rows | % of borough group |
|---|---|---|---|---|
| blank | ambiguous | multi_borough | 133 | 0.1% |
| blank | ambiguous | multi_location | 7,144 | 6.3% |
| blank | ambiguous | multi_name | 8 | 0.0% |
| blank | no_candidate |  | 3,007 | 2.7% |
| blank | no_intersection |  | 8,023 | 7.1% |
| blank | resolved |  | 93,665 | 83.2% |
| blank | same_street |  | 607 | 0.5% |
| present | ambiguous | multi_location | 47 | 0.1% |
| present | no_candidate |  | 633 | 1.9% |
| present | no_candidate_in_borough |  | 618 | 1.8% |
| present | no_intersection |  | 420 | 1.3% |
| present | resolved |  | 31,690 | 94.6% |
| present | same_street |  | 82 | 0.2% |

## Alias table provenance

LION names are a separate reference vocabulary, not curated aliases; they are not counted here.

Active aliases: 12. By source:

| source | n |
|---|---|
| invalid | 12 |

Retired aliases: 46. By source:

| source | n |
|---|---|
| invalid | 46 |

Aliases were retired when LION names covered the same variant: a curated alias overrides LION's location-specific names, so keeping it could hide the right street for some places.

Checked over both the active and the retired file: aliases whose example row is in test or era_test: **0** (must be 0). Examples whose split disagrees with the stated source: 0.

## Limitations

- The coordinates on valid rows were likely produced by the city's own geocoder from the same street names. Distance error therefore measures agreement with the official geocoder, not with the true crash location.
- Held-out rows are valid, standardized rows. Real invalid rows are messier (more lowercase, other suffix styles), so real-world accuracy is likely lower than shown.
- Hiding the borough for every row is a stress test. Real invalid rows with a blank borough may differ from valid rows in other ways too.
- The true borough is the borough of the nearest street segment. Near borough lines it can differ from the label a person would give.
- On divided roads the pipeline returns a node near the cluster centre; the official point may sit on either carriageway. Small errors (tens of metres) are expected.
- Failure categories and the missing_alias rule are deterministic heuristics; a row can fit several categories and only the highest-priority one is shown.
- The test year is partial, and thresholds were tuned on dev and era_dev only. The test run is meant to happen once.
- Real invalid rows have no ground truth. Their status counts are not an accuracy figure.

## Run timings

| run | seconds |
|---|---|
| era_test/borough_hidden/baseline | 0.5 |
| era_test/borough_hidden/cscl_only | 0.4 |
| era_test/borough_hidden/exact_only | 0.4 |
| era_test/borough_recorded/baseline | 2.5 |
| era_test/borough_recorded/cscl_only | 1.5 |
| era_test/borough_recorded/exact_only | 1.5 |
| invalid_pass | 1.9 |
| test/borough_hidden/baseline | 0.9 |
| test/borough_hidden/cscl_only | 0.9 |
| test/borough_hidden/exact_only | 0.8 |
| test/borough_recorded/baseline | 1.7 |
| test/borough_recorded/cscl_only | 1.6 |
| test/borough_recorded/exact_only | 1.6 |

