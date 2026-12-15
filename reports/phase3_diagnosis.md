# Phase 3 diagnosis: why real invalid rows fail to resolve

Scope: real invalid crash rows (no usable coordinates) that name both an on-street and a cross-street, have a blank borough, and ended in one of the two largest failure groups of the phase 2 final run: `no_intersection` (8,023 rows, the two streets never meet) and `multi_location` (7,144 rows, the streets meet in several places more than 150 m apart). These rows have no ground truth, so everything below is a count and a diagnosis, not an accuracy figure. Nothing was changed in the geocoder.

One caution about all of it: a row has no coordinates in the first place often because the city's own geocoder also could not place it. These rows are therefore harder than the held-out rows, in the same ways (ambiguous plazas, service roads, bridge approaches).

## 1. What the failures look like

### Never meet (no_intersection)

Closest approach between the chosen on-street and cross-street geometry, over all accepted name pairs (the pipeline only accepts a near miss within 30 m).

| closest approach | rows | share_pct |
|---|---|---|
| 30-100 m | 2,293 | 28.6 |
| 100-300 m | 2,497 | 31.1 |
| 300 m-1 km | 1,811 | 22.6 |
| over 1 km | 1,422 | 17.7 |
| median (m) | 228 |  |

### Meet in several places (multi_location)

| measure | rows | share_pct |
|---|---|---|
| rows | 7,144 | 100.0 |
| 2 clusters | 6,215 | 87.0 |
| 3 clusters | 469 | 6.6 |
| 4 or more clusters | 460 | 6.4 |
| nearest-cluster gap 150-200 m | 1,691 | 23.7 |
| nearest-cluster gap under 300 m | 2,917 | 40.8 |
| nearest-cluster gap 300 m-1 km | 3,629 | 50.8 |
| nearest-cluster gap over 1 km | 598 | 8.4 |
| median nearest-cluster gap (m) | 313 |  |

### Name and string features

| group | rows | highway keyword in raw strings, % | highway keyword in matched names, % | involves a LION-alternate-only name, % | involves a LION-primary-only name (no alternate), % | involves only CSCL names, % | either string matched by fuzzy step, % | lowercase raw string, % |
|---|---|---|---|---|---|---|---|---|
| no_intersection | 8,023 | 30.2 | 25.6 | 25.5 | 1.9 | 72.6 | 7.3 | 6.6 |
| multi_location | 7,144 | 22.2 | 19.8 | 6.1 | 2.0 | 91.9 | 0.5 | 0.9 |

A LION-alternate-only name is a name that CSCL does not carry on any segment and only LION lists as an alternate. For `multi_location` the names are those on the clusters.

### Crash year

| crash year | multi_location | no_intersection | no_intersection_pct | multi_location_pct |
|---|---|---|---|---|
| 2012 | 505 | 370 | 4.6 | 7.1 |
| 2013 | 1,105 | 539 | 6.7 | 15.5 |
| 2014 | 1,006 | 698 | 8.7 | 14.1 |
| 2015 | 1,067 | 1,256 | 15.7 | 14.9 |
| 2016 | 580 | 964 | 12.0 | 8.1 |
| 2017 | 519 | 855 | 10.7 | 7.3 |
| 2018 | 604 | 834 | 10.4 | 8.5 |
| 2019 | 548 | 795 | 9.9 | 7.7 |
| 2020 | 275 | 346 | 4.3 | 3.8 |
| 2021 | 247 | 342 | 4.3 | 3.5 |
| 2022 | 278 | 374 | 4.7 | 3.9 |
| 2023 | 227 | 365 | 4.5 | 3.2 |
| 2024 | 176 | 249 | 3.1 | 2.5 |
| 2025 | 6 | 32 | 0.4 | 0.1 |
| 2026 | 1 | 4 | 0.0 | 0.0 |
| total | 7,144 | 8,023 | 100.0 | 100.0 |

### The same few pairs repeat

`multi_location`: 312 distinct street pairs cover 7,144 rows. The top 3 pairs hold 2,419 rows (34%), the top 10 hold 53%, the top 50 hold 80%. `no_intersection`: 3,420 distinct pairs; the top 10 hold 12%, the top 50 hold 28%.

| group | rank | pair | rows | share_pct | cumulative_pct |
|---|---|---|---|---|---|
| no_intersection | 1 | E 57 ST x QUEENSBORO BRG | 161 | 2.0 | 2.0 |
| no_intersection | 2 | BRONX RIVER PKWY x E FORDHAM RD | 124 | 1.5 | 3.6 |
| no_intersection | 3 | EASTERN PKWY x FLATBUSH AVE | 108 | 1.3 | 4.9 |
| no_intersection | 4 | MC GUINNESS BLVD S x MEEKER AVE | 104 | 1.3 | 6.2 |
| no_intersection | 5 | CROSS BRONX EXPY x NOBLE AVE | 97 | 1.2 | 7.4 |
| no_intersection | 6 | 8 AVE x W 110 ST | 81 | 1.0 | 8.4 |
| no_intersection | 7 | 12 AVE x W 38 ST | 76 | 0.9 | 9.4 |
| no_intersection | 8 | PARK DR x SHORE RD | 74 | 0.9 | 10.3 |
| no_intersection | 9 | RIVERSIDE DR x W 168 ST | 66 | 0.8 | 11.1 |
| no_intersection | 10 | BOSTON RD x E FORDHAM RD | 66 | 0.8 | 11.9 |
| no_intersection | 11 | NORTHERN BLVD x QUEENS PLZ N | 62 | 0.8 | 12.7 |
| no_intersection | 12 | CENTRAL PARK W x W 110 ST | 61 | 0.8 | 13.5 |
| no_intersection | 13 | DYER AVE x W 31 ST | 61 | 0.8 | 14.2 |
| no_intersection | 14 | BRONX RIVER PKWY x MOSHOLU PKWY | 60 | 0.7 | 15.0 |
| no_intersection | 15 | 232 ST x NORTHERN BLVD | 58 | 0.7 | 15.7 |
| multi_location | 1 | FLATBUSH AVE x GRAND ARMY PLZ | 1,010 | 14.1 | 14.1 |
| multi_location | 2 | BROOKVILLE BLVD x ROCKAWAY BLVD | 991 | 13.9 | 28.0 |
| multi_location | 3 | 3 AVE x HAMILTON AVE | 418 | 5.9 | 33.9 |
| multi_location | 4 | LINDEN BLVD x S CONDUIT AVE | 352 | 4.9 | 38.8 |
| multi_location | 5 | GRAND CENTRAL PKWY x UNION TPKE | 224 | 3.1 | 41.9 |
| multi_location | 6 | GRAND CENTRAL PKWY x LITTLE NECK PKWY | 189 | 2.6 | 44.6 |
| multi_location | 7 | DRAPER PL x RICHMOND AVE | 185 | 2.6 | 47.2 |
| multi_location | 8 | FOSTER AVE x KINGS HWY | 157 | 2.2 | 49.4 |
| multi_location | 9 | FOREST PARK DR x MYRTLE AVE | 133 | 1.9 | 51.2 |
| multi_location | 10 | HYLAN BLVD x STEUBEN ST | 124 | 1.7 | 53.0 |
| multi_location | 11 | 3 AVE x 65 ST | 106 | 1.5 | 54.4 |
| multi_location | 12 | RIVERSIDE DR x W 158 ST | 100 | 1.4 | 55.8 |
| multi_location | 13 | ALAMEDA AVE x NORTHERN BLVD | 96 | 1.3 | 57.2 |
| multi_location | 14 | CROSS BAY BLVD x N CHANNEL BRG | 81 | 1.1 | 58.3 |
| multi_location | 15 | BEACH CHANNEL DR x ROCKAWAY FREEWAY | 77 | 1.1 | 59.4 |

## 2. Categorized sample

Fixed seed 20261215, 100 rows per group (200 total), drawn after sorting by `collision_id`. Every row got a rule category; the rules are applied to all 15,167 rows, so the 'rule' columns are full-population counts. I then read all 200 sampled rows. 10 were re-labelled by hand (a wrong official name picked by the matcher; the reasons are in `diag_sample.csv`, column `hand_note`). The other rows were checked and the rule label kept. Extrapolated rows = sample share x group total, with a 95% Wilson interval. Hand labels are my judgement from the strings and the CSCL geometry, not an external source.

Rules, in the order applied:
1. data error: cross equals on, or a placeholder or empty string;
2. ramp / exit / collector-distributor: such a word is in the raw string;
3. highway service road / parallel roadway: a service-road word in the raw string or the matched name, or a highway keyword (`config.HIGHWAY_KEYWORDS`) in the raw or matched name (for `multi_location` with a nearest gap under 300 m, or a service-road word; highway names with larger gaps also go here);
4. same name in several places: `multi_location`, ordinary streets, gap over 1 km;
5. wrong or swapped name at source: `no_intersection`, ordinary streets, the two names share no borough or the closest approach is over 1 km;
6. added: street ends short of its cross street: `no_intersection`, ordinary streets, closest approach 30 m to 1 km, names share a borough;
7. added: meets twice a few hundred metres apart: `multi_location`, ordinary streets, gap 150 m to 1 km;
8. added, hand label only: wrong official name chosen by the matcher.

`renamed / removed street` cannot be isolated: the centerline is a current snapshot, so a street that was renamed or demapped after the crash looks like 'street ends short' or 'wrong name'. No sampled row could be confirmed as renamed or removed. The 2012-2016 crashes make up most of both groups (see the year table), so some share of the 'street ends short' rows is probably old geometry, but this cannot be measured here.

| group | category | rule_rows_all | rule_share_pct | sample_rows | sample_hand_rows | extrapolated_rows | extrapolated_low | extrapolated_high |
|---|---|---|---|---|---|---|---|---|
| no_intersection | highway service road / parallel roadway | 2,738 | 34.1 | 30 | 0 | 2,407 | 1,757 | 3,176 |
| no_intersection | ramp / exit / collector-distributor | 54 | 0.7 | 0 | 0 | 0 | 0 | 297 |
| no_intersection | wrong or swapped name at source | 942 | 11.7 | 8 | 0 | 642 | 330 | 1,203 |
| no_intersection | same name in several places | 0 | 0.0 | 0 | 0 | 0 | 0 | 297 |
| no_intersection | renamed / removed street | 0 | 0.0 | 0 | 0 | 0 | 0 | 297 |
| no_intersection | data error (cross = on, placeholder) | 0 | 0.0 | 0 | 0 | 0 | 0 | 297 |
| no_intersection | street ends short of its cross street | 4,289 | 53.5 | 52 | 0 | 4,172 | 3,395 | 4,937 |
| no_intersection | meets twice a few hundred metres apart | 0 | 0.0 | 0 | 0 | 0 | 0 | 297 |
| no_intersection | wrong official name chosen by the matcher | 0 | 0.0 | 10 | 10 | 802 | 443 | 1,399 |
| no_intersection | other | 0 | 0.0 | 0 | 0 | 0 | 0 | 297 |
| multi_location | highway service road / parallel roadway | 1,553 | 21.7 | 26 | 0 | 1,857 | 1,315 | 2,527 |
| multi_location | ramp / exit / collector-distributor | 36 | 0.5 | 0 | 0 | 0 | 0 | 264 |
| multi_location | wrong or swapped name at source | 0 | 0.0 | 0 | 0 | 0 | 0 | 264 |
| multi_location | same name in several places | 479 | 6.7 | 9 | 0 | 643 | 343 | 1,159 |
| multi_location | renamed / removed street | 0 | 0.0 | 0 | 0 | 0 | 0 | 264 |
| multi_location | data error (cross = on, placeholder) | 0 | 0.0 | 0 | 0 | 0 | 0 | 264 |
| multi_location | street ends short of its cross street | 0 | 0.0 | 0 | 0 | 0 | 0 | 264 |
| multi_location | meets twice a few hundred metres apart | 5,076 | 71.1 | 65 | 0 | 4,644 | 3,947 | 5,261 |
| multi_location | wrong official name chosen by the matcher | 0 | 0.0 | 0 | 0 | 0 | 0 | 264 |
| multi_location | other | 0 | 0.0 | 0 | 0 | 0 | 0 | 264 |

### Five examples per category

| group | category | how | on_street_name | cross_street_name | on_match | cross_match | closest_m | gap_min_m | hand_note |
|---|---|---|---|---|---|---|---|---|---|
| multi_location | highway service road / parallel roadway | rule | LITTLENECK PARKWAY | GRAND CENTRAL PARKWAY | LITTLENECK PKWY | GRAND CENTRAL PKWY |  | 258.0 |  |
| multi_location | highway service road / parallel roadway | rule | UNION TURNPIKE | GRAND CENTRAL PARKWAY | UNION TPKE | GRAND CENTRAL PKWY |  | 181.0 |  |
| multi_location | highway service road / parallel roadway | rule | BROOKLYN QUEENS EXPRESSWAY | 30 AVENUE | BROOKLYN QUEENS EXPY | 30 AVE |  | 242.0 |  |
| multi_location | highway service road / parallel roadway | rule | 30 AVENUE | BROOKLYN QUEENS EXPRESSWAY | 30 AVE | BROOKLYN QUEENS EXPY |  | 242.0 |  |
| multi_location | highway service road / parallel roadway | rule | CROSS BRONX EXPRESSWAY | BRUCKNER BOULEVARD | CROSS BRONX EXPY | BRUCKNER BLVD |  | 208.0 |  |
| no_intersection | ramp / exit / collector-distributor | population (rule) | EAST 38 STREET | QUEENS MIDTOWN TUNNEL ENTRANCE | E 38 ST | QUEENS MIDTOWN TUNL ENTRANCE | 78.0 |  |  |
| multi_location | ramp / exit / collector-distributor | population (rule) | EAST 37 STREET | QUEENS MIDTOWN TUNNEL EXIT | E 37 ST | QUEENS MIDTOWN TUNL EXIT |  | 297.0 |  |
| multi_location | ramp / exit / collector-distributor | population (rule) | QUEENS MIDTOWN TUNNEL EXIT | EAST 37 STREET | QUEENS MIDTOWN TUNL EXIT | E 37 ST |  | 297.0 |  |
| no_intersection | ramp / exit / collector-distributor | population (rule) | EAST 34 STREET | QUEENS MIDTOWN TUNNEL ENTRANCE | E 34 ST | QUEENS MIDTOWN TUNL ENTRANCE | 165.0 |  |  |
| no_intersection | ramp / exit / collector-distributor | population (rule) | FDR DRIVE ENTRANCE SB | EAST 14 STREET | FDR DR ENTRANCE SB | E 14 ST | 8810.0 |  |  |
| no_intersection | wrong or swapped name at source | rule | KINGSBRIDGE TERRACE | SUMMIT AVENUE | KINGSBRIDGE TER | SUMMIT AVE | 4188.0 |  |  |
| no_intersection | wrong or swapped name at source | rule | EAST 140 STREET | HARLEM RIVER DRIVE | E 140 ST | HARLEM RIVER DR | 300.0 |  |  |
| no_intersection | wrong or swapped name at source | rule | 59 STREET | CRESCENT STREET | 59 ST | CRESCENT ST | 1736.0 |  |  |
| no_intersection | wrong or swapped name at source | rule | RIVERDALE AVENUE | VERMONT AVENUE | RIVERDALE AVE | VERMONT AVE | 1958.0 |  |  |
| no_intersection | wrong or swapped name at source | rule | PROSPECT AVENUE | CHERRY AVENUE | PROSPECT AVE | CHERRY AVE | 5396.0 |  |  |
| multi_location | same name in several places | rule | VETERANS ROAD EAST | BLOOMINGDALE ROAD | VETERANS RD E | BLOOMINGDALE RD |  | 2152.0 |  |
| multi_location | same name in several places | rule | arthurkill road | veterans road west | ARTHUR KILL RD | VETERANS RD W |  | 4148.0 |  |
| multi_location | same name in several places | rule | 68 ROAD | YELLOWSTONE BOULEVARD | 68 RD | YELLOWSTONE BLVD |  | 1460.0 |  |
| multi_location | same name in several places | rule | 3 AVENUE | WASHINGTON AVENUE | 3 AVE | WASHINGTON AVE |  | 4344.0 |  |
| multi_location | same name in several places | rule | 51 AVENUE | CORONA AVENUE | 51 AVE | CORONA AVE |  | 2053.0 |  |
| no_intersection | street ends short of its cross street | rule | FLATBUSH AVENUE EXTENSION | states street | FLATBUSH AVE EXTENSION | STATE ST | 266.0 |  |  |
| no_intersection | street ends short of its cross street | rule | RICHMOND HILL ROAD | COUNTRY DRIVE SOUTH | RICHMOND HILL RD | COUNTRY DR S | 40.0 |  |  |
| no_intersection | street ends short of its cross street | rule | SHORE ROAD | PARK DRIVE | SHORE RD | PARK DR | 530.0 |  |  |
| no_intersection | street ends short of its cross street | rule | BROADWAY | WEST 119 STREET | BROADWAY | W 119 ST | 87.0 |  |  |
| no_intersection | street ends short of its cross street | rule | CENTER BOULEVARD | 46 ROAD | CENTER BLVD | 46 RD | 101.0 |  |  |
| multi_location | meets twice a few hundred metres apart | rule | BROOKVILLE BOULEVARD | ROCKAWAY BOULEVARD | BROOKVILLE BLVD | ROCKAWAY BLVD |  | 354.0 |  |
| multi_location | meets twice a few hundred metres apart | rule | WEST 158 STREET | RIVERSIDE DRIVE | W 158 ST | RIVERSIDE DR |  | 285.0 |  |
| multi_location | meets twice a few hundred metres apart | rule | FLATBUSH AVENUE | GRAND ARMY PLAZA | FLATBUSH AVE | GRAND ARMY PLZ |  | 313.0 |  |
| multi_location | meets twice a few hundred metres apart | rule | RICHMOND AVENUE | DRAPER PLACE | RICHMOND AVE | DRAPER PL |  | 284.0 |  |
| multi_location | meets twice a few hundred metres apart | rule | 65 STREET | 3 AVENUE | 65 ST | 3 AVE |  | 240.0 |  |
| no_intersection | wrong official name chosen by the matcher | hand | VANCORTLANDT PARK | SEDGWICK AVE | VAN CORTLANDT PARK PATH | SEDGWICK AVE | 2410.0 |  | VANCORTLANDT PARK matched VAN CORTLANDT PARK PATH, a park path |
| no_intersection | wrong official name chosen by the matcher | hand | EAST FORDHAM ROAD | FORDHAM PLAZA | E FORDHAM RD | FORDHAM PL | 1817.0 |  | FORDHAM PLAZA matched FORDHAM PL, a different street |
| no_intersection | wrong official name chosen by the matcher | hand | FORDHAM PLAZA | 3 AVENUE | FORDHAM PL | 3 AVE | 2050.0 |  | FORDHAM PLAZA matched FORDHAM PL, a different street |
| no_intersection | wrong official name chosen by the matcher | hand | BRIGHTON 3 STREET | BRIDGEWATER COURT | BRIGHTON 3 ST | BRIDGEWATER ST | 16178.0 |  | BRIDGEWATER COURT matched BRIDGEWATER ST (fuzzy, different street type) |
| no_intersection | wrong official name chosen by the matcher | hand | UNIVERSITY HEIGHTS BRIDGE | HARLEM RIVER | UNIVERSITY HEIGHTS BRG | HARLEM RIVER DR | 727.0 |  | cross string HARLEM RIVER is cut off; matched HARLEM RIVER DR |

## 3. What can be fixed, and how

What-if counts, in the full population. No rule is implemented. Each row is credited to the first rule that would place it, so counts do not overlap. A rule that adds a low-confidence point still has to be tested on `dev` and `era_dev`: how far is the point from the truth when the answer is known?

| group | rule | category | rows |
|---|---|---|---|
| no_intersection | R-parent: service road -> parent roadway, then intersect | highway service road / parallel roadway | 358 |
| no_intersection | R-parent: service road -> parent roadway, then intersect | ramp / exit / collector-distributor | 9 |
| no_intersection | R-near100: accept closest approach <= 100 m as a low-confidence point | highway service road / parallel roadway | 665 |
| no_intersection | R-near100: accept closest approach <= 100 m as a low-confidence point | ramp / exit / collector-distributor | 8 |
| no_intersection | R-near100: accept closest approach <= 100 m as a low-confidence point | street ends short of its cross street | 1,607 |
| no_intersection | R-near300: accept closest approach 100-300 m as a low-confidence point | highway service road / parallel roadway | 853 |
| no_intersection | R-near300: accept closest approach 100-300 m as a low-confidence point | ramp / exit / collector-distributor | 22 |
| no_intersection | R-near300: accept closest approach 100-300 m as a low-confidence point | wrong or swapped name at source | 6 |
| no_intersection | R-near300: accept closest approach 100-300 m as a low-confidence point | street ends short of its cross street | 1,502 |
| no_intersection | (no rule found) | highway service road / parallel roadway | 862 |
| no_intersection | (no rule found) | ramp / exit / collector-distributor | 15 |
| no_intersection | (no rule found) | wrong or swapped name at source | 936 |
| no_intersection | (no rule found) | street ends short of its cross street | 1,180 |
| multi_location | R-parent: service road -> parent roadway, then intersect | highway service road / parallel roadway | 3 |
| multi_location | R-midpoint: two clusters within 400 m -> midpoint, low confidence | highway service road / parallel roadway | 538 |
| multi_location | R-midpoint: two clusters within 400 m -> midpoint, low confidence | ramp / exit / collector-distributor | 32 |
| multi_location | R-midpoint: two clusters within 400 m -> midpoint, low confidence | meets twice a few hundred metres apart | 3,944 |
| multi_location | (no rule found) | highway service road / parallel roadway | 1,012 |
| multi_location | (no rule found) | ramp / exit / collector-distributor | 4 |
| multi_location | (no rule found) | same name in several places | 479 |
| multi_location | (no rule found) | meets twice a few hundred metres apart | 1,132 |

Verdicts:

| Category | Verdict | Rule or reason |
|---|---|---|
| highway service road / parallel roadway (`no_intersection`) | partly fixable by a rule | Replace a service-road name (`SVC RD`, `SERVICE RD`, `SR`) by its parent roadway (`CROSS BRONX EXPY SVC RD S` -> `CROSS BRONX EXPY`) and intersect again; rows the what-if resolves are in the first rule row above. The remainder are highway-to-highway interchanges and bridge approaches with no shared node; a low-confidence point at the closest approach (within 300 m) covers some of them. |
| highway service road / parallel roadway (`multi_location`) | partly fixable by a rule | Two roadways on each side of a highway meet the cross street at two points. If the two clusters are under 400 m apart, return their midpoint with a low-confidence flag (at most 200 m from either). Not a true location: only valid for finding the area. |
| ramp / exit / collector-distributor | not fixable | the raw string names a ramp that has no official name in the vocabulary, or the geometry has no shared node. A few rows only. |
| wrong or swapped name at source | not fixable by a rule; a name-choice model helps only where the matcher chose wrongly | Two names that share no borough or are over 1 km apart cannot be a real intersection; the source string is wrong. Fuzzy matches among them (share in the table) are the only place a reranker could change anything. |
| same name in several places | not fixable | Same two names truly meet in places over 1 km apart. Without a borough or an address there is no way to choose. Keep refusing to guess. |
| street ends short of its cross street | fixable by a rule (low confidence) | Accept the closest approach as a point when it is within 100 m (then 300 m) and no other pair competes; the pipeline already does this at 30 m (`NEAR_MISS_M`). Needs a dev test to set the radius. |
| meets twice a few hundred metres apart | partly fixable (low confidence) | The same midpoint rule as for highways; real choice between plaza arms or divided roads, so a point is only a neighbourhood. A short curated list of the top pairs (the table above) would fix the largest group but it is hand work. |
| wrong official name chosen by the matcher | fixable only by a name-choice model (or by two small rules) | Two small rules cover part of it: (a) an alias for `B Q E`, 50 raw rows in both groups; (b) do not choose a name containing `EXIT`, `RAMP` or `ENTRANCE` when the raw string has none, 13 rows. 45 rows are matched to a bare `E/N/S/W SERVICE RD` with no parent. The rest are a real name-choice problem. |
| data error | not fixable | none of 200 sampled rows; the rule fired on 0 rows in the full set. |
| renamed / removed street | unknown | Needs historical centerlines. |

### Headroom for a reranker

A name-choice model can only change rows where a fuzzy step chose the name: 7.3% of `no_intersection` rows (586) and 0.5% of `multi_location` rows. In the sample, 10 of 200 rows were visibly a wrong name pick. Most of the failures in both groups are geometric, not name choice.

Totals from the what-if (upper bounds, low-confidence points, not tested against truth): 5,030 of 8,023 `no_intersection` rows and 4,517 of 7,144 `multi_location` rows would receive a point or a flagged midpoint.
