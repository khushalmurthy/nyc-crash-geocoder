# Stress test: does messy street text justify a DeBERTa reranker?

- Splits used: dev and era_dev only. test and era_test were never loaded.
- Decision rule registered in commit `25bb17d` (`docs/phase3_decision_rule.md`), before any corrupted geocoding run. Later commits to that file (amendments): `04516d1`.
- Seed 20261216. Git commit of the code: `04516d1-dirty`.
- Baseline = name cleanup + rapidfuzz + CSCL and LION names + intersection, borough hidden for every row.

## Decision (applied mechanically)

**BUILD DeBERTa**

The registered rule says: build DeBERTa only if, at the `measured` level and with dev and era_dev pooled, placement falls by MORE than 2.0 points AND oracle headroom is at least 1.0 point. A failed match check blocks the decision.

| test | threshold | measured | met |
|---|---|---|---|
| match check (all features) | every feature passes | passed | True |
| placement drop, clean to measured | > 2.0 points | 3.65 points | True |
| oracle headroom (registered, literal) | >= 1.0 point | 3.66 points | True |
| oracle headroom, name-choice only (reported, not decisive) | >= 1.0 point | 2.85 points | True |

With the name-choice-only headroom the decision would be: BUILD DeBERTa.

## What the numbers say, in plain language

- Making dev and era_dev strings as messy as the real invalid rows lowers the share of rows placed within 200 m from 98.65% to 95.00% (a drop of 3.65 points), and to 91.46% at 2x.
- One feature explains almost all of that drop. Applied alone, missing suffix (a string such as `W 46` or `FLUSHING` for an official `W 46 ST` / `FLUSHING AVE`) costs 3.55 points. Typos alone cost 0.09 points, nicknames 0.00, and lowercase, extra spaces, punctuation and long suffixes cost 0.00 (cleanup already removes them).
- The missing-suffix cost comes almost entirely from the 2025 slice: 4.45 points on dev against 0.08 on era_dev. Missing suffix is rare in 2012-2016 invalid rows (0.04-0.10% of strings) and common in 2025 invalid rows (1.7% and 2.9%), but the 2025 figure rests on 10 and 16 strings (602 rows). See the sensitivity table: the drop is close to the 2.0-point line if the true 2025 rate is at the low end of its error bar.
- The registered headroom counts any failing row whose true name is among the top-5 candidates. Here that is nearly all missing-suffix rows: the right official name is on the candidate list but scores below the acceptance cutoff (e.g. `W 46` vs `W 46 ST` scores 72.7 against a cutoff of 85). Typos, the case a name reranker is built for, add only 0.09 points of name-choice headroom.
- A reranker that sees only the raw string and one candidate cannot choose between `SMITH ST` and `SMITH AVE` when both exist; only the geometry (which one meets the cross street) can. As a quick check, adding a suffix only when exactly one fits (a counterfactual run only inside this test, not a pipeline change) recovers 1.25 of the 3.55 points; the rest need a geometry-aware rule or a model that also sees the cross street.
- This is the mechanical result of the registered rule. The reading above is the evaluator's: the rule's headroom is an upper bound, and its two numbers are driven by one kind of string error that the table shows a rule can partly fix.

## 2a. How messy are the real invalid rows?

Invalid on+cross rows are compared with the matching held-out split: `dev` (2025, 50,274 rows) against invalid rows of 2025 (602 rows); `era_dev` (2012-2016, 13,124 rows) against invalid rows of 2012-2016 (98,314 rows). Neither slice was thin, so nothing was pooled. The 2025 slice is small, so its rates are noisy. Shares are of non-placeholder strings (a placeholder is blank or text such as `null`).

**dev** (held-out strings vs. invalid strings; count / denominator)

| feature | on held-out | on invalid | cross held-out | cross invalid |
|---|---|---|---|---|
| lowercase | 0.04% (18/50,274) | 32.06% (193/602) | 0.04% (19/50,274) | 34.13% (186/545) |
| extra whitespace | 0.00% (0/50,274) | 0.00% (0/602) | 0.00% (0/50,274) | 0.00% (0/545) |
| punctuation | 0.06% (28/50,274) | 2.33% (14/602) | 0.05% (25/50,274) | 2.39% (13/545) |
| long suffix (share of suffixed strings) | 3.07% (1,446/47,171) | 37.33% (168/450) | 2.71% (1,274/46,987) | 41.20% (178/432) |
| nickname / alternate name | 0.01% (6/50,274) | 3.16% (19/602) | 0.37% (186/50,274) | 2.75% (15/545) |
| missing suffix | 0.00% (1/50,274) | 1.66% (10/602) | 0.00% (0/50,274) | 2.94% (16/545) |
| typo | 0.11% (55/50,274) | 7.48% (45/602) | 0.13% (65/50,274) | 10.46% (57/545) |
| exact official name (not injected) | 99.83% (50,189/50,274) | 78.57% (473/602) | 99.42% (49,982/50,274) | 74.31% (405/545) |
| unmatched (not injected) | 0.05% (23/50,274) | 9.14% (55/602) | 0.08% (41/50,274) | 9.54% (52/545) |
| placeholder text (not injected) | 0.00% (0/50,274) | 0.00% (0/602) | 0.00% (0/50,274) | 9.47% (57/602) |

**era_dev** (held-out strings vs. invalid strings; count / denominator)

| feature | on held-out | on invalid | cross held-out | cross invalid |
|---|---|---|---|---|
| lowercase | 0.02% (3/13,124) | 0.93% (918/98,312) | 0.02% (2/13,124) | 0.91% (890/98,308) |
| extra whitespace | 0.00% (0/13,124) | 0.01% (6/98,312) | 0.00% (0/13,124) | 0.01% (7/98,308) |
| punctuation | 0.00% (0/13,124) | 0.09% (90/98,312) | 0.00% (0/13,124) | 0.07% (65/98,308) |
| long suffix (share of suffixed strings) | 99.99% (12,398/12,399) | 99.15% (88,525/89,287) | 99.99% (12,342/12,343) | 99.39% (89,508/90,056) |
| nickname / alternate name | 1.43% (188/13,124) | 3.32% (3,260/98,312) | 1.43% (188/13,124) | 4.01% (3,941/98,308) |
| missing suffix | 0.00% (0/13,124) | 0.04% (36/98,312) | 0.01% (1/13,124) | 0.10% (94/98,308) |
| typo | 0.00% (0/13,124) | 0.21% (207/98,312) | 0.00% (0/13,124) | 0.25% (248/98,308) |
| exact official name (not injected) | 98.54% (12,933/13,124) | 96.00% (94,376/98,312) | 98.48% (12,925/13,124) | 95.22% (93,610/98,308) |
| unmatched (not injected) | 0.02% (3/13,124) | 0.44% (433/98,312) | 0.08% (10/13,124) | 0.42% (415/98,308) |
| placeholder text (not injected) | 0.00% (0/13,124) | 0.00% (2/98,314) | 0.00% (0/13,124) | 0.01% (6/98,314) |

Typo edit operations in the invalid rows (strings the fuzzy step accepted; official name to raw string, so `insert` means an extra letter):

| split | 1 edit | 2 edits | 3+ edits | insert | delete | substitute | transpose | typo strings |
|---|---|---|---|---|---|---|---|---|
| dev | 46.1% | 20.6% | 33.3% | 68.8% | 22.5% | 6.2% | 2.5% | 102 |
| era_dev | 51.4% | 10.3% | 38.2% | 38.9% | 37.7% | 19.7% | 3.7% | 455 |

**Bias note.** The typo rate counts only strings the fuzzy step accepted, so it undercounts. A second estimate: 100 seeded `no_candidate` invalid strings (of 3,096 such strings, all years) were labeled by hand. 14 of 100 are misspellings or spacing slips of a real street name (for example `aveune`, `sttreet`, `avunue`, `67avenue`, `express way`, `reverand`, `degan`, `est 42 street`). The other 86 are ramps and exits, highway and route names missing from the street file, house-number addresses, place names and text such as `dead end`. Adding that share of the unmatched strings to the measured typo rate raises it by about 1.3 points for 2025 and about 0.06 points for 2012-2016. The stress test uses the measured, lower rate; the `2x` level covers the gap for 2025.

What the real missing-suffix strings look like (invalid rows, both streets):

| split (invalid slice) | missing-suffix strings | bare numbers (`13`) | exactly one suffix fits | several suffixes fit (`SMITH` = ST or AVE) |
|---|---|---|---|---|
| dev | 26 | 11 | 17 | 9 |
| era_dev | 130 | 39 | 59 | 71 |

## 2c. Did the corruption reproduce the invalid rows?

Each feature of the corrupted dev / era_dev strings is compared with the invalid-row rate above, using the same measurement code. Pass = within the larger of 0.5 points and 2 standard errors. `exempt` = the invalid rate is not above the held-out rate, so the rule applies nothing.

Result at `measured`: 28 of 28 feature checks passed (2 of them exempt); none failed. No exempt feature is more than the tolerance away from the invalid rate.

| split | street | feature | held-out | invalid | corrupted | gap (points) | tolerance (points) | result |
|---|---|---|---|---|---|---|---|---|
| dev | cross | long suffix (share of suffixed strings) | 2.71% | 41.20% | 41.57% | +0.36 | 4.76 | pass |
| dev | cross | lowercase | 0.04% | 34.13% | 33.82% | -0.30 | 4.08 | pass |
| dev | cross | missing suffix | 0.00% | 2.94% | 3.16% | +0.22 | 1.45 | pass |
| dev | cross | nickname / alternate name | 0.37% | 2.75% | 2.74% | -0.01 | 1.41 | pass |
| dev | cross | punctuation | 0.05% | 2.39% | 2.56% | +0.18 | 1.31 | pass |
| dev | cross | typo | 0.13% | 10.46% | 10.51% | +0.05 | 2.64 | pass |
| dev | cross | extra whitespace | 0.00% | 0.00% | 0.00% | +0.00 | 0.50 | exempt |
| dev | on | long suffix (share of suffixed strings) | 3.07% | 37.33% | 37.25% | -0.08 | 4.58 | pass |
| dev | on | lowercase | 0.04% | 32.06% | 31.84% | -0.22 | 3.83 | pass |
| dev | on | missing suffix | 0.00% | 1.66% | 1.70% | +0.04 | 1.05 | pass |
| dev | on | nickname / alternate name | 0.01% | 3.16% | 3.32% | +0.16 | 1.43 | pass |
| dev | on | punctuation | 0.06% | 2.33% | 2.51% | +0.19 | 1.24 | pass |
| dev | on | typo | 0.11% | 7.48% | 7.35% | -0.12 | 2.16 | pass |
| dev | on | extra whitespace | 0.00% | 0.00% | 0.00% | +0.00 | 0.50 | exempt |
| era_dev | cross | long suffix (share of suffixed strings) | 99.99% | 99.39% | 99.32% | -0.08 | 0.50 | pass |
| era_dev | cross | lowercase | 0.02% | 0.91% | 1.10% | +0.20 | 0.50 | pass |
| era_dev | cross | missing suffix | 0.01% | 0.10% | 0.05% | -0.05 | 0.50 | pass |
| era_dev | cross | nickname / alternate name | 1.43% | 4.01% | 4.31% | +0.30 | 0.50 | pass |
| era_dev | cross | punctuation | 0.00% | 0.07% | 0.21% | +0.15 | 0.50 | pass |
| era_dev | cross | typo | 0.00% | 0.25% | 0.27% | +0.01 | 0.50 | pass |
| era_dev | cross | extra whitespace | 0.00% | 0.01% | 0.01% | +0.00 | 0.50 | pass |
| era_dev | on | long suffix (share of suffixed strings) | 99.99% | 99.15% | 99.05% | -0.09 | 0.50 | pass |
| era_dev | on | lowercase | 0.02% | 0.93% | 1.02% | +0.09 | 0.50 | pass |
| era_dev | on | missing suffix | 0.00% | 0.04% | 0.04% | +0.00 | 0.50 | pass |
| era_dev | on | nickname / alternate name | 1.43% | 3.32% | 3.25% | -0.06 | 0.50 | pass |
| era_dev | on | punctuation | 0.00% | 0.09% | 0.21% | +0.11 | 0.50 | pass |
| era_dev | on | typo | 0.00% | 0.21% | 0.25% | +0.04 | 0.50 | pass |
| era_dev | on | extra whitespace | 0.00% | 0.01% | 0.00% | -0.01 | 0.50 | pass |

At `2x` (target = held-out rate + twice the gap), 28 of 28 checks match their target (reported only).

Strings changed (of 63,398 rows per field): measured: on 30,564, cross 33,294; 2x: on 46,566, cross 48,440. Most are case and suffix-style changes, which name cleanup removes.

## Results: placement under corruption (borough hidden)

Placed = resolved AND within 200 m of the official point, as a share of all rows. Oracle headroom = rows not placed whose true official name is in the top-5 candidates of both streets (registered definition); the name-choice column also requires the baseline's chosen name to be wrong for at least one street.

Dev and era_dev pooled:

| level | rows | placed (200 m) | drop vs clean (points) | oracle headroom | headroom, name choice |
|---|---|---|---|---|---|
| clean | 63,398 | 98.65% | 0.00 | 0.94% | 0.01% |
| measured | 63,398 | 95.00% | 3.65 | 3.66% | 2.85% |
| 2x | 63,398 | 91.46% | 7.19 | 6.12% | 5.39% |

Per split (rates of all rows):

| split | level | rows | resolved | ambiguous | within 50 m | within 200 m (placed) | drop (points) | median error (m) | oracle headroom | headroom, name choice |
|---|---|---|---|---|---|---|---|---|---|---|
| dev | clean | 50,274 | 98.61% | 1.10% | 97.05% | 98.59% | 0.00 | 1.0 | 1.04% | 0.01% |
| dev | measured | 50,274 | 94.03% | 1.03% | 92.54% | 94.00% | 4.58 | 1.0 | 4.47% | 3.58% |
| dev | 2x | 50,274 | 89.61% | 0.98% | 88.19% | 89.58% | 9.01 | 1.0 | 7.55% | 6.74% |
| era_dev | clean | 13,124 | 99.25% | 0.55% | 98.13% | 98.91% | 0.00 | 1.0 | 0.56% | 0.01% |
| era_dev | measured | 13,124 | 99.17% | 0.54% | 98.05% | 98.83% | 0.08 | 1.0 | 0.57% | 0.08% |
| era_dev | 2x | 13,124 | 99.02% | 0.53% | 97.92% | 98.69% | 0.22 | 1.0 | 0.66% | 0.18% |

Per true borough (the borough of the street nearest the official point), placed within 200 m and 50 m, median error among resolved rows, and oracle headroom:

| split | borough | rows | 200 m clean / measured / 2x | 50 m clean / measured / 2x | median error m (clean / measured) | headroom measured / 2x |
|---|---|---|---|---|---|---|
| dev | MANHATTAN | 8,642 | 99.1% / 94.8% / 90.7% | 99.0% / 94.6% / 90.5% | 1.0 / 1.0 | 3.6% / 6.6% |
| dev | BRONX | 7,148 | 98.3% / 93.5% / 89.3% | 94.7% / 90.0% / 86.0% | 1.0 / 1.0 | 5.5% / 9.1% |
| dev | BROOKLYN | 16,788 | 99.0% / 94.4% / 89.7% | 98.0% / 93.4% / 88.9% | 1.0 / 1.0 | 4.6% / 7.8% |
| dev | QUEENS | 14,917 | 98.1% / 93.5% / 89.0% | 96.1% / 91.6% / 87.1% | 1.1 / 1.1 | 4.2% / 6.8% |
| dev | STATEN ISLAND | 2,779 | 97.7% / 93.3% / 89.1% | 96.7% / 92.4% / 88.2% | 1.0 / 1.0 | 5.4% / 9.1% |
| era_dev | MANHATTAN | 3,416 | 99.0% / 98.9% / 98.7% | 98.3% / 98.2% / 98.0% | 1.0 / 1.0 | 0.5% / 0.6% |
| era_dev | BRONX | 1,645 | 98.8% / 98.7% / 98.5% | 97.4% / 97.2% / 97.0% | 1.0 / 1.0 | 0.4% / 0.5% |
| era_dev | BROOKLYN | 3,947 | 98.9% / 98.9% / 98.8% | 98.6% / 98.5% / 98.4% | 1.0 / 1.0 | 0.7% / 0.7% |
| era_dev | QUEENS | 3,486 | 98.7% / 98.7% / 98.6% | 97.7% / 97.6% / 97.6% | 1.0 / 1.0 | 0.7% / 0.8% |
| era_dev | STATEN ISLAND | 630 | 99.7% / 99.7% / 99.5% | 98.7% / 98.7% / 98.7% | 1.0 / 1.0 | 0.0% / 0.0% |

## Failure categories (counts, all boroughs)

Categories come from `evaluate.categorize` (one per failing row; `ambiguous_intersection` is an abstention, not a wrong point).

| category | dev clean | dev measured | dev 2x | era_dev clean | era_dev measured | era_dev 2x |
|---|---|---|---|---|---|---|
| ok | 49,563 | 47,259 | 45,034 | 12,981 | 12,971 | 12,952 |
| same_street | 0 | 0 | 0 | 0 | 0 | 0 |
| ambiguous_intersection | 552 | 516 | 494 | 72 | 71 | 70 |
| highway_ramp | 65 | 145 | 213 | 12 | 13 | 13 |
| wrong_borough | 1 | 0 | 1 | 4 | 4 | 4 |
| far | 1 | 3 | 8 | 36 | 36 | 36 |
| no_intersection | 55 | 241 | 413 | 12 | 14 | 18 |
| missing_alias | 29 | 415 | 793 | 6 | 7 | 11 |
| typo_unmatched | 8 | 1,695 | 3,318 | 1 | 8 | 20 |
| not_attempted | 0 | 0 | 0 | 0 | 0 | 0 |

Five examples per category at `measured` (seed 20261216), borough hidden:

**dev / ambiguous_intersection**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 2986c7d92551c6d41a5fb73a7eb26fc5 | KINGS HWY) | foster avenue | ambiguous | multi_location | KINGS HWY | FOSTER AVE | n/a |
| 6a0589bacbc1c5af95eae666e064cebf | FOREST PARK DRIVE | jackie robinson pkwy | ambiguous | multi_location | FOREST PARK DR | JACKIE ROBINSON PKWY | n/a |
| 7acead9bc7c92ee99799cd169745972b | HAMILTON AVENUE | GOWANSU EXPY | ambiguous | multi_location | HAMILTON AVE | GOWANUS EXPY | n/a |
| a43b1d66fac8abc2402507b36467790f | VAN WYCK EXPRESSWAY NB EXIT 10 | Union turnpike | ambiguous | multi_location | VAN WYCK EXPY NB EXIT 10 | UNION TPKE | n/a |
| d78f9dd252c76c2626b66d69c0b5287b | Rpring st | Medford Road | ambiguous | multi_location | SPRING ST | MEDFORD RD | n/a |

**dev / far**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 2cc8deae303eb1a9ac8e687c25247075 | DET D ALLEN WAY | MAMON ST | resolved |  | DET D ALLEN WAY | MACON ST | 411 |
| 604263e4074d520c403ec48c22a370f7 | borden avenue | 495 RTE WEST | resolved |  | BORDEN AVE | 495 RTE W | 2765 |
| c44aa8285bec2fe6c547279784469508 | HUTCHINSON RVR PY NB EN BRUCKNER | bruckner boulevard | resolved |  | HUTCHINSON RVR PKWY NB EN BRUCKNER | BRUCKNER BLVD | 223 |

**dev / highway_ramp**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 08734f874429ee922312ae33f86ce6e3 | KINGS HWY | Farragut | no_candidate |  | KINGS HWY |  | n/a |
| 7a58ad063cdf2f882394e1ac0bec2756 | BAY PKWY | 78 | no_candidate |  | BAY PKWY |  | n/a |
| 9ad9eb7ecf6981f09558da52da83102e | RIVERSIDE DRIVE | GW BRIDGE BIKE AND PEDESTRIAN PA | no_candidate |  | RIVERSIDE DR |  | n/a |
| a4399e453868ed282713fca9ebb2454e | BRUCKNER EXPY | HUNTS POINT | no_candidate |  | BRUCKNER EXPY |  | n/a |
| b3e0d165bd9fcd71379914e0d5666bd1 | 43 St | QUEENS MIDTOWN EXPY | no_intersection |  | 43 ST | QUEENS MIDTOWN EXPY | n/a |

**dev / missing_alias**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 05ff7643f148f681407a8da92f99121d | 44 STREET | 13 | no_candidate |  | 44 ST |  | n/a |
| 3b70eb5b608b4165f7265402a5918a58 | 96 ST | 25 | no_candidate |  | 96 ST |  | n/a |
| 6b5b17bab68c539ede8994d132bce33f | 65 | QUEENS BOULEVARD | no_candidate |  |  | QUEENS BLVD | n/a |
| 8e5fb8c7ae9958ccb0235339857707cd | 50 ST | 43 | no_candidate |  | 50 ST |  | n/a |
| b1917ebe612916c351cda953f9bc07b6 | co-op city boulevard | DEAD END | no_candidate |  | CO OP CITY BLVD |  | n/a |

**dev / no_intersection**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 383f1fdbed0ff431831f642cd8fcc68e | BARRETTO ST | LAFAYETTE | no_intersection |  | BARRETTO ST | LAFAYETTE ST | n/a |
| 4ea11e397db267a778c19098f31c6741 | Willoughby | VANDERBILT AVENUE | no_intersection |  | WILLOUGHBY ST | VANDERBILT AVE | n/a |
| 69399db0a723ab19668a23d7fa87c395 | SEAGIRT AVE | crest rd | no_intersection |  | SEAGIRT AVE | CREST RD | n/a |
| bae69319df38bebf2756c28018b4a788 | Van Wyck Ep Nb En Rockaway Bl | FOCH BOULEVARD | no_intersection |  | VAN WYCK EP NB EN ROCKAWAY BLVD | FOCH BLVD | n/a |
| be00f5137e5113484639d05d25ca7d84 | AVENU S | E- 3 STREET | no_intersection |  | AVE U S | E 3 ST | n/a |

**dev / typo_unmatched**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 0d4af9ecd3d38ff93720d5503d59b555 | Crescevnt ae | HUGHES | no_candidate |  | CRESCENT AVE |  | n/a |
| 629f4e36261d6f1a763fcd57136fc3db | 184 | 90 AVE | no_candidate |  |  | 90 AVE | n/a |
| 6a4ea938223996af4f8f04279b5f0f25 | PARSONS | 38 AVE | no_candidate |  |  | 38 AVE | n/a |
| 7ee4fb23e8d4177d5957b50165b7013c | FLUSHING | ADELPHI ST | no_candidate |  |  | ADELPHI ST | n/a |
| bed3a524794ae4ea6761855e59a4b167 | ATLANTIC | HOYT ST | no_candidate |  |  | HOYT ST | n/a |

**era_dev / ambiguous_intersection**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 0ed368eb3b38034aee52c89047a28264 | MYRTLE AVENUE | B'WAY | ambiguous | multi_borough | MYRTLE AVE | BWAY | n/a |
| 903521818ca40ed64791b2a79b84e3cf | MYRTLE AVENUE | CENTRAL AVENUE | ambiguous | multi_borough | MYRTLE AVE | CENTRAL AVE | n/a |
| c40f6111dff396b97c11cbb117e80523 | AVENUE C | EAST 5 STREET | ambiguous | multi_borough | AVE C | E 5 ST | n/a |
| d834022164deeafa31ae1129ce4ed987 | PARKSIDE PLACE | WEBSTER AVENUE | ambiguous | multi_location | PARKSIDE PL | WEBSTER AVE | n/a |
| f0ea47ec9a4b06d94198b9004139ee35 | 4 AVENUE | 3 STREET | ambiguous | multi_borough | 4 AVE | 3 ST | n/a |

**era_dev / far**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 24dbeebb5dbd78c97a38fc04038817cc | 87 AVENUE | 256 STREET | resolved |  | 87 AVE | 256 ST | 285 |
| 2cdc088399337d12d66f03bf7b587fa6 | 8 STREET | 7 AVENUE | resolved |  | 8 ST | 7 AVE | 3587 |
| 656164ec33d6582513f27c864d025cd9 | WEST 225 STREET | EXTERIOR STREET | resolved |  | W 225 ST | EXTERIOR ST | 369 |
| bb6677c18b9eed29753b93ce26718420 | IRVING AVENUE | GROVE STREET | resolved |  | IRVING AVE | GROVE ST | 237 |
| bc3f479e93c71e346338eed7e4e18816 | BROWN PLACE | EAST 135 STREET | resolved |  | BROWN PL | E 135 ST | 548 |

**era_dev / highway_ramp**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 398efc7c4f99dbe87d69f1a57cb277ce | CROSS BRONX EXPRESSWAY | NOBLE AVENUE | no_intersection |  | CROSS BRONX EXPY | NOBLE AVE | n/a |
| 4bdf7f0eed755a2531b3e9aa7a2d6040 | BRUCKNER BOULEVARD | WILLIS AVENUE BRIDGE APPROACH | no_candidate |  | BRUCKNER BLVD |  | n/a |
| 691818e15b1f713d17d7e3d2504917bf | WEST 41 STREET | LINCOLN TUNNEL APPROACH | no_candidate |  | W 41 ST |  | n/a |
| 84cc3adb4804540454df36140dbdcdb4 | FRANCIS LEWIS BOULEVARD | GRAND CENTRAL PARKWAY | resolved |  | FRANCIS LEWIS BLVD | GRAND CENTRAL PKWY | 698 |
| df88ed15af76005d9890bd666593c190 | CROES AVENUE | CROSS BRONX EXPRESSWAY | no_intersection |  | CROES AVE | CROSS BRONX EXPY | n/a |

**era_dev / missing_alias**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 0ce4d85babfe4925d013e6bef6ef5d57 | EAST 23 STREET | ASSER LEVY PLACE | no_candidate |  | E 23 ST |  | n/a |
| 3834df27a6bb66bbb90f8a2ccb16de7e | 7 | WEST 121 STREET | no_candidate |  |  | W 121 ST | n/a |
| 488467339e4574441731ed59c7cfd53a | SHORE ROAD | CITY LINE | no_candidate |  | SHORE RD |  | n/a |
| 6e150c043d3cf484f1c90cf6679c5096 | WEST 23 STREET | HIGHLAND VIEW AVENUE | no_candidate |  | W 23 ST |  | n/a |
| ce008789944fd0b9464dd7b16adb1e26 | EMPIRE AVENUE | CITY LINE | no_candidate |  | EMPIRE AVE |  | n/a |

**era_dev / no_intersection**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 11aaafe246adc35ef3e30432baa17541 | EAST 161 STREET | GRANT AVENUE | no_intersection |  | E 161 ST | GRANT AVE | n/a |
| 1284f6f3ed9dc37485332a3af0e13d13 | ROSEDALE AVENUE | EAST TREMONT AVENUE | no_intersection |  | ROSEDALE AVE | E TREMONT AVE | n/a |
| 38ad5120deda0db6fd5ca3f334fb43cd | NEWELL STREET | East Gunhill Road | no_intersection |  | NEWELL ST | E GUNHILL RD | n/a |
| 657ab0b7e09133917ad45f4cf7847e5f | FLATBUSH AVENUE EXTENSION | 4 AVENUE | no_intersection |  | FLATBUSH AVE EXTENSION | 4 AVE | n/a |
| fdab63baf236c13c1ba03d2bd5fee4cc | NEWELL STREET | GUN HILL ROAD | no_intersection |  | NEWELL ST | GUN HILL RD | n/a |

**era_dev / typo_unmatched**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 0ba8040b5b5c00c938d409e204a9f3da | OCEAN AVENUE | LINCOLN | no_candidate |  | OCEAN AVE |  | n/a |
| 308d91408bf40b5d4247de7a4f318861 | NORTHERN | BOWNE STREET | no_candidate |  |  | BOWNE ST | n/a |
| 62646d424efe1a9425bc6574e1d3895a | WESTCHESTER AVENUE | BRONX RIVER | no_candidate |  | WESTCHESTER AVE |  | n/a |
| 745d126001021fbceaf946bf1de6f57d | JAMAICA | 217 STREET | no_candidate |  |  | 217 ST | n/a |
| ed93486bbb263bc68c26b76f43c9b056 | HERKIMER | BROOKLYN AVENUE | no_candidate |  |  | BROOKLYN AVE | n/a |

**era_dev / wrong_borough**

| collision_id | on_street_name | cross_street_name | status | reason | on_match | cross_match | err_m |
|---|---|---|---|---|---|---|---|
| 2f2311fe174a72ea02a51219b31b1f22 | UNIVERSITY AVENUE | WEST 166 STREET | resolved |  | UNIVERSITY AVE | W 166 ST | 18637 |
| 330dbd3efb165a6740befac1fb797dc0 | FLUSHING AVENUE | HALL STREET | resolved |  | FLUSHING AVE | HALL ST | 3992 |
| 4e1a4e2c97a101853971a79d28f610af | FLUSHING AVENUE | CUMBERLAND STREET | resolved |  | FLUSHING AVE | CUMBERLAND ST | 3377 |
| 644733ece01bb016bf302a31b46d5e0d | 2 AVENUE | EAST 36 STREET | resolved |  | 2 AVE | E 36 ST | 2213 |

## What drives the drop (ablation, level measured)

Added after the decision rule was registered; it explains the result and does not enter the rule. Each row corrupts ONE feature toward its invalid-row rate and leaves the rest clean.

| corrupted | placed (200 m) | drop (points) | oracle headroom | headroom, name choice |
|---|---|---|---|---|
| nothing (clean) | 98.65% | 0.00 | 0.94% | 0.01% |
| only lowercase | 98.65% | 0.00 | 0.94% | 0.01% |
| only whitespace | 98.65% | 0.00 | 0.94% | 0.01% |
| only punct | 98.65% | 0.00 | 0.94% | 0.01% |
| only long | 98.65% | 0.00 | 0.94% | 0.01% |
| only nickname | 98.66% | -0.00 | 0.87% | 0.01% |
| only missing_suffix | 95.11% | 3.55 | 3.72% | 2.84% |
| only typo | 98.56% | 0.09 | 1.02% | 0.09% |

Why rows that are not placed fail, at `measured` and `2x` (cause = what is wrong with the row's two strings; `clean strings` means both are official names, so the failure is ambiguity or geometry):

| cause | clean: not placed (of which headroom) | measured: not placed (of which headroom) | 2x: not placed (of which headroom) |
|---|---|---|---|
| clean strings | 721 (582) | 511 (396) | 370 (277) |
| missing_suffix | 2 (1) | 2,291 (1,753) | 4,486 (3,306) |
| nickname | 36 (0) | 83 (2) | 108 (4) |
| typo | 20 (10) | 221 (166) | 397 (291) |
| unmatched | 74 (4) | 62 (3) | 51 (2) |

Counterfactual (evaluation only, not a pipeline change): at `measured`, append a short suffix to a missing-suffix string when exactly one suffix gives an official name.

| run | placed (200 m) | oracle headroom |
|---|---|---|
| clean | 98.65% | 0.94% |
| measured | 95.00% | 3.66% |
| measured + unique suffix completion | 96.25% | 2.46% |

## How sure is the 2025 missing-suffix rate?

| field | strings | rate | 95% interval (Wilson) |
|---|---|---|---|
| on | 10 of 602 | 1.66% | 0.90% to 3.03% |
| cross | 16 of 545 | 2.94% | 1.82% to 4.72% |

The missing-suffix part of the drop (3.55 points) scales about linearly with the rate. At the ends of the intervals the total drop would be roughly 2.2 to 6.1 points, against the 2.0-point line. The mechanical decision uses the point estimate and is reported as such; the interval says the 2025 evidence is thin, not that the rule was misapplied.

## Reproducibility and safety checks

- Two runs with the same seed (`stress/` and `stress_repeat/`): all 14 run tables are byte-identical.
- `data/interim/eval/final_run.json` sha1 a2dfc32314459ccea6cce4caff7e97c9af7c97e1; recorded before step 2: a2dfc32314459ccea6cce4caff7e97c9af7c97e1: unchanged.
- `stress` (every stage) calls `evaluate.check_tuning_splits` first and raises for `test` and `era_test`; `tests/test_stress.py` checks this.

## Amendment: first corrupter run and what changed

The first run used the corrupter as registered: a nickname was any LION alternate-only name of the true street in the true borough. That is wrong where the alternate covers only part of a street: the crash is on a stretch that does not carry the alternate, and the baseline then finds no intersection. 3 to 4 points of the first run's drop were this artifact. The corrupter now takes alternates only from segments within 40 m of the true point (valid where the crash happened). The change was made after seeing results, so both are shown. The decision did not change.

| run | placed, measured | drop (points) | oracle headroom | decision |
|---|---|---|---|---|
| first (registered corrupter) | 91.56% | 7.09 | 3.67% | BUILD DeBERTa |
| current | 95.00% | 3.65 | 3.66% | BUILD DeBERTa |

First-run tables: `data/interim/phase3/stress_v1_borough_alts/`.

## Limitations

- The coordinates on valid rows were likely produced by the city's own geocoder from the same street names. Distance error therefore measures agreement with the official geocoder, not with the true crash location.
- Only corruptions the baseline can in principle fix are injected. Unmatched strings (ramps, route names missing from the street file, addresses), placeholders such as `null` (9.5% of 2025 invalid cross-streets) and wrong cross streets are not injected, so the drop understates what real invalid rows cost, while the headroom applies only to the part tested.
- Features are drawn independently, so combinations (a lowercase typo with a missing suffix) occur at the product of their rates, not at their real joint rate.
- The 0.5-point match tolerance is looser than the rate itself for features under 1% (all of era_dev): for example punctuation in era_dev is 0.21% corrupted against 0.09% invalid and still passes. The nickname names come from LION spellings, which sometimes carry periods and apostrophes, so that feature also moves the punctuation rate slightly.
- The 2025 invalid slice has 602 rows; its rates, and so the dev-split corruption, are noisy. The era_dev slice is large but its messiness is low.
- Oracle headroom is an upper bound for a reranker: it counts rows whose top-5 list holds the true name even when only geometry can pick it. Candidate names that are LION alternates are compared with CSCL names, so nickname rows can be undercounted.
- Corruptions are applied to rows the baseline already resolves in the clean run, so the clean rows that fail anyway (about 1.3%) stay in every level.
- A typo is kept only if the baseline's own fuzzy step accepts it, matching how the typo rate was measured; misspellings the fuzzy step rejects are covered by the hand-label estimate and the 2x level, not injected.

