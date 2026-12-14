# Crash coordinate audit

- Generated: 2026-12-14 21:48:25 UTC
- Git commit: 20bdee0
- Dataset: NYC Open Data Motor Vehicle Collisions - Crashes (`h9gi-nx95`)
- Data pulled: latest bulk 2026-12-14 21:42:49 UTC; latest incremental none
- Rows (one per collision_id): 2,312,589
- Crash date range: 2012-07-01 to 2026-12-11
- NYC bounding box (lon/lat): -74.25495782, 40.4978862 to -73.70002141, 40.91511148. Source: the extent of the official NYC street centerline file (`inkn-q76z`), not padded.

## Summary

- 249,624 of 2,312,589 crashes (10.8%) have no usable coordinates (null, zero or outside the bounding box).
- CLAUDE.md says about 11%. Measured 10.8%, so the claim does match.
- 146,077 invalid crashes (58.5% of invalid) name both an on-street and a cross-street and are **potentially recoverable by intersection**.
- 81.6% of invalid crashes have a blank borough.
- Distance check: 7 of 200,000 sampled valid points (0.0%) lie more than 200 m from the nearest street (median 0.5 m).
- Invalid share by period shows a step change, 2012-2016: 15.9%; 2017-2024: 7.7%; 2025-2026: 3.1%. No cause is claimed here.

## Overall

How many crashes fall into each coordinate status (checked in this order).

| status | crashes | share |
|---|---|---|
| null | 240,820 | 10.4% |
| zero | 8,653 | 0.4% |
| out_of_bounds | 151 | 0.0% |
| valid | 2,062,965 | 89.2% |

## By borough

Crash counts and invalid coordinates for each borough value.

| borough | total | invalid | % invalid | null | zero | out_of_bounds |
|---|---|---|---|---|---|---|
| BROOKLYN | 524,984 | 12,858 | 2.4% | 10,497 | 2,359 | 2 |
| QUEENS | 440,711 | 10,769 | 2.4% | 8,932 | 1,837 | 0 |
| MANHATTAN | 358,895 | 11,912 | 3.3% | 10,237 | 1,675 | 0 |
| BRONX | 244,649 | 8,429 | 3.4% | 7,164 | 1,265 | 0 |
| STATEN ISLAND | 68,192 | 1,915 | 2.8% | 1,673 | 241 | 1 |
| (blank) | 675,158 | 203,741 | 30.2% | 202,317 | 1,276 | 148 |

A blank borough is common among invalid rows: 81.6% of invalid rows (203,741) have one, versus 22.9% of valid rows.

In 2012-2015, only 17 of 553,388 rows with a named borough lack usable coordinates. This suggests the borough field is usually filled in from the location, so most invalid rows have no borough. That matters for phase 2: candidate matching often cannot be restricted to a borough.

## By year

How the invalid share changes over time; partial years are marked.

| year | total | invalid | % invalid |
|---|---|---|---|
| 2012 (partial, starts 2012-07-01) | 100,545 | 15,087 | 15.0% |
| 2013 | 203,742 | 31,801 | 15.6% |
| 2014 | 206,046 | 33,295 | 16.2% |
| 2015 | 217,708 | 34,716 | 15.9% |
| 2016 | 229,837 | 37,679 | 16.4% |
| 2017 | 231,007 | 14,090 | 6.1% |
| 2018 | 231,564 | 15,455 | 6.7% |
| 2019 | 211,487 | 17,665 | 8.4% |
| 2020 | 112,924 | 9,081 | 8.0% |
| 2021 | 110,558 | 9,662 | 8.7% |
| 2022 | 103,888 | 10,808 | 10.4% |
| 2023 | 96,608 | 7,591 | 7.9% |
| 2024 | 91,317 | 7,619 | 8.3% |
| 2025 | 85,560 | 2,641 | 3.1% |
| 2026 (partial, to 2026-12-11) | 79,798 | 2,434 | 3.1% |

## Borough by year

Percent of crashes with invalid coordinates, by borough (rows) and year (columns).

| borough | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BROOKLYN | 0.0% | 0.0% | 0.0% | 0.0% | 11.2% | 2.2% | 2.1% | 2.1% | 2.3% | 3.2% | 5.0% | 1.9% | 1.5% | 2.5% | 2.5% |
| QUEENS | 0.0% | 0.0% | 0.0% | 0.0% | 9.4% | 2.7% | 2.1% | 2.5% | 2.7% | 3.5% | 5.0% | 2.0% | 1.4% | 2.8% | 2.7% |
| MANHATTAN | 0.0% | 0.0% | 0.0% | 0.0% | 12.1% | 4.7% | 5.4% | 3.9% | 3.6% | 4.6% | 5.5% | 2.4% | 2.2% | 4.1% | 4.3% |
| BRONX | 0.0% | 0.0% | 0.0% | 0.0% | 11.1% | 3.8% | 4.1% | 4.5% | 3.9% | 4.7% | 5.4% | 2.6% | 2.7% | 3.2% | 3.6% |
| STATEN ISLAND | 0.0% | 0.0% | 0.0% | 0.0% | 11.6% | 3.0% | 2.9% | 3.9% | 3.7% | 4.8% | 5.4% | 2.7% | 1.9% | 2.4% | 2.1% |
| (blank) | 65.7% | 66.6% | 67.0% | 64.0% | 27.4% | 10.9% | 13.1% | 18.2% | 17.6% | 18.0% | 20.7% | 20.0% | 24.7% | 4.0% | 3.7% |

## Invalid rows by street presence

Which street-name fields are filled in for crashes with invalid coordinates.

146,077 invalid crashes (58.5% of invalid) name both an on-street and a cross-street and are **potentially recoverable by intersection**.

31,858 invalid crashes (12.8%) are `off_only`: they hold a house-number address in `off_street_name` with no on-street or cross-street. This project does not geocode addresses yet.

In this dataset the off-street field never appears together with an on-street or cross-street.

| street fields | invalid | % of invalid | valid (comparison) | % of valid |
|---|---|---|---|---|
| on+cross | 146,077 | 58.5% | 1,275,991 | 61.9% |
| on_only | 41,346 | 16.6% | 336,120 | 16.3% |
| cross_only | 308 | 0.1% | 38 | 0.0% |
| off_only | 31,858 | 12.8% | 388,779 | 18.8% |
| none | 30,035 | 12.0% | 62,037 | 3.0% |

## Severity

Share of crashes with injuries or deaths, for invalid versus valid coordinates.

| rows | total | % with 1+ person injured | crashes with 1+ person killed, per 1,000 | % with 1+ pedestrian injured or killed | % with 1+ cyclist injured or killed | persons killed |
|---|---|---|---|---|---|---|
| invalid | 249,624 | 22.1% | 1.79 | 3.7% | 1.9% | 469 |
| valid | 2,062,965 | 25.4% | 1.53 | 6.3% | 3.1% | 3,290 |

Invalid rows hold 469 recorded deaths. Crashes with a death are more common among invalid rows (1.79 vs 1.53 per 1,000), while invalid rows have lower shares of pedestrian injury or death crashes (3.7% vs 6.3%) and lower shares of cyclist injury or death crashes (1.9% vs 3.1%) than valid rows. Hotspot maps that drop invalid rows leave out these crashes and deaths.

## Road-type hint

Share of crashes whose on-street name contains a highway-style word (EXPRESSWAY, EXPWY, EXPY, PARKWAY, PKWY, BRIDGE, TUNNEL, HIGHWAY, HWY, RAMP, EXIT, THRUWAY, TURNPIKE); this is a rough keyword proxy, not a road classification.

| rows | total | keyword match | % |
|---|---|---|---|
| invalid | 249,624 | 50,447 | 20.2% |
| valid | 2,062,965 | 188,624 | 9.1% |

## Top 25 on-street names among invalid rows

The most frequent raw on-street values for crashes with invalid coordinates. Grouping used TRIM and UPPER only, so spelling variants are counted separately.

| on_street_name | crashes |
|---|---|
| HORACE HARDING EXPRESSWAY | 2,745 |
| VERRAZANO BRIDGE UPPER | 2,197 |
| FLATBUSH AVENUE | 2,166 |
| TRIBOROUGH BRIDGE | 2,020 |
| BELT PARKWAY | 2,016 |
| NORTHERN BOULEVARD | 1,828 |
| BRUCKNER BOULEVARD | 1,770 |
| VANWYCK EXPRESSWAY | 1,670 |
| QUEENS BOULEVARD | 1,643 |
| BROADWAY | 1,592 |
| ROCKAWAY BOULEVARD | 1,557 |
| 12 AVENUE | 1,556 |
| GRAND CENTRAL PARKWAY | 1,447 |
| BRONX WHITESTONE BRIDGE | 1,409 |
| RICHMOND AVENUE | 1,361 |
| OCEAN PARKWAY | 1,342 |
| ATLANTIC AVENUE | 1,313 |
| STATEN ISLAND EXPRESSWAY | 1,307 |
| JAMAICA AVENUE | 1,291 |
| LINDEN BOULEVARD | 1,185 |
| HAMILTON AVENUE | 1,122 |
| ASTORIA BOULEVARD | 1,071 |
| BROOKLYN QUEENS EXPRESSWAY | 1,044 |
| FDR DRIVE | 1,025 |
| 3 AVENUE | 1,022 |

## Example invalid rows

Ten randomly chosen invalid rows (reproducible, seed 42).

| collision_id | crash_date | borough | on_street_name | cross_street_name | off_street_name | latitude | longitude |
|---|---|---|---|---|---|---|---|
| 12742b7de71125bad20d303bb28d75d5 | 2016-03-16 | BRONX | UNIVERSITY AVENUE | EAMES PLACE |  |  |  |
| 14c04dc1d3ef06ca3dc91ee1fa23d42d | 2019-12-11 |  | TRIBOROUGH BRIDGE |  |  |  |  |
| 17de5b8a62727b9dc2284b20efb0deda | 2013-05-02 |  | HORACE HARDING EXPRESSWAY | 138 STREET |  |  |  |
| 1a795f3f19eee9ad9bc319451659dc8e | 2013-08-23 |  | RICHMOND AVENUE | MORNINGSTAR ROAD |  |  |  |
| 1d9eea7300135b27178b388b6a4d1311 | 2021-09-29 | BRONX |  |  | 3463      3 AVENUE | 0.0 | 0.0 |
| 217a1af6de694129c9700a956136ff3f | 2015-12-22 |  | ELDERTS LANE | LIBERTY AVENUE |  |  |  |
| 22b803cc747dfc2350e16630db5fabd9 | 2013-06-28 |  | 101 AVENUE | 109 STREET |  |  |  |
| 249a069c7e628f9b87248b20b4496006 | 2022-04-27 | BROOKLYN |  |  | 245       KENT AVENUE | 0.0 | 0.0 |
| 27b01deb5380f3042d03b4ea8bc982df | 2018-01-30 |  | BEACH 38 STREET | norton drive |  |  |  |
| 293e83bd15ca3bec92a225b01b9bf737 | 2012-07-17 |  | GRAND AVENUE | 69 LANE |  |  |  |

## Diagnostic: valid rows far from any street

From a reproducible random sample of 200,000 valid rows, 0.0% (7) lie farther than 200 m from the nearest street centerline. Median distance 0.5 m; 95th percentile 5.5 m. Distances use both layers in EPSG:2263, feet converted to meters (x0.3048).

These points have coordinates but may be misplaced (outside NYC but inside the bounding box, or snapped wrong). They are NOT reclassified. Phase 2 may revisit them.

## Limitations

- The bounding box is a rectangle, not the city boundary. Points in New Jersey or the water can sit inside it and count as valid; the distance diagnostic above points at this.
- The highway keyword match is a proxy and misses unnamed or oddly spelled roads.
- Blank-borough rows appear in the borough tables as (blank), but per-borough rates miss them, so true per-borough invalid rates are understated by an unknown amount.
- Data freshness: bulk pull 2026-12-14 21:42:49 UTC, latest incremental none. Later edits upstream are not reflected.
- Incremental pulls only re-read the last 30 days of crash dates, so edits to older crashes are missed until a full refresh.
- The label "potentially recoverable by intersection" means only that both street names are present; matching them to official streets may still fail.
