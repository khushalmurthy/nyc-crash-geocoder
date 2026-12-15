# Phase 3 report: should we build a DeBERTa reranker?

Date: 2026-12-15. Branch: `phase3-investigation`. Phase 3 was an investigation; no model was built and no geocoding rules were changed.

Detailed reports: `reports/phase3_diagnosis.md` (step 1), `reports/stress_test.md` (step 2), `reports/impact.md` (step 3). Only the `dev` and `era_dev` splits were used; `test` and `era_test` were never loaded, and the phase 2 final-run files are unchanged (sha256 checked before and after).

## Recommendation

**Do not build the DeBERTa reranker now.** Build a geometry-aware suffix and candidate fallback first, then rerun the stress test.

This goes against the mechanical outcome of the decision rule registered before the run (commit `25bb17d`), which says BUILD. The project owner approved overriding it on 2026-12-15; the reasons are below and in the "Deviation" section of `docs/phase3_decision_rule.md`.

## 1. What the registered rule says

Rule: build DeBERTa only if, with `dev` and `era_dev` pooled and street names made as messy as real invalid rows (`measured` level), the share of rows placed within 200 m drops by more than 2.0 points, and the "oracle headroom" is at least 1.0 point. Oracle headroom is the share of rows where the baseline fails but the true street name is among the top 5 candidates for both streets.

| Level | Placed within 200 m (pooled) | Drop | Oracle headroom |
|---|---|---|---|
| clean | 98.65% | 0 | 0.94% |
| measured | 95.00% | 3.65 points | 3.66% |
| 2x (stress margin, reported only) | 91.46% | 7.19 points | 6.12% |

Both conditions hold, and all 28 feature match checks passed, so the rule says BUILD.

## 2. Why the recommendation differs

1. **One feature causes almost all of the drop.** Street names with no suffix (`W 46` instead of `W 46 ST`) cost 3.55 of the 3.65 points. Typos cost 0.09 points, nicknames 0.00, and lowercase, punctuation and long suffixes cost 0.00 because the existing cleanup handles them.
2. **A text-only reranker cannot fix that failure.** The right name is often in the top 5 but scores below the acceptance cutoff (`W 46` against `W 46 ST` scores 72.7). When several suffixes fit (`SMITH ST` or `SMITH AVE`), the text alone cannot choose; the street geometry can. A test-only rule that adds a suffix when exactly one fits recovers 1.25 of the 3.55 points without any model.
3. **The drop comes from the 2025 slice, not from the rows we want to recover.**

   | Split | Drop at `measured` | Oracle headroom |
   |---|---|---|
   | dev (2025) | 4.58 points | 4.47% |
   | era_dev (2012-2016) | 0.08 points | 0.57% |

   - The pooled figure gives 2025 about four times the weight of 2012-2016, because the dev split is larger (50,274 rows against 13,124).
   - Real invalid rows are the reverse: 602 come from 2025 and 98,314 from 2012-2016.
   - Weighted by where invalid rows actually are, the drop is about 0.11 points and the headroom about 0.59 points. Both are below the thresholds.
   - This reweighting was not part of the registered rule, so it is offered as evidence, not as the rule's outcome.
   - Invalid rows from 2017-2024 are covered by neither slice.
4. **The 2025 rates are noisy.** The 2025 missing-suffix rate rests on 10 on-street and 16 cross-street strings. Its 95% interval puts the pooled drop between about 2.2 and 6.1 points.
5. **The larger real losses are geometric.** The diagnosis (section 3) finds that most failures on real invalid rows are streets that end short of each other or meet twice. A name reranker can touch only the rows where the fuzzy step chose a name: about 7.3% of the never-meet rows and 0.5% of the multi-location rows.

**Process note.** The stress-test corrupter was changed once after the first run. Nicknames had been drawn from alternate names that do not exist at the crash location. The first run gave a 7.09-point drop and the corrected run 3.65; both say BUILD. An amendment to the rule file (`04516d1`) records this change and leaves the thresholds unchanged.

## 3. Diagnosis of real invalid rows with a blank borough

Counts below are estimates from a seeded sample of 100 rows per group, unless they were counted by rule over all rows.

**Never meet (`no_intersection`, 8,023 rows).** The median gap between the two streets is 228 m.

| Cause | Estimated rows |
|---|---|
| One street ends short of the cross street | about 4,200 (53%) |
| Highway service road or parallel roadway | about 2,400 (30%) |
| Matcher chose the wrong official name (hand-labelled) | about 800 (10%) |
| Wrong or swapped name at the source | about 640 (8%) |

**Several locations (`multi_location`, 7,144 rows).**
- 87% have two meeting points. The median distance between them is 313 m.
- About 4,600 rows (65%) meet twice a few hundred metres apart, about 1,900 (26%) are highway service roads, and about 640 (9%) are one street name used in several places.
- Only 312 distinct street pairs account for all of these rows, and the top 3 account for 34%.

No data errors were found (on-street equal to cross-street, or placeholder text). Renamed streets could not be separated out, because the street map is a current snapshot.

## 4. Impact on the most dangerous locations

Adding the recovered rows adds 8,425 pedestrian or cyclist injury crashes to 190,834 (+4.4%). For 2012-2016 the increase is +9.3%. Staten Island gains the most in relative terms: +13.7% overall and +30.4% in 2012-2016.

| Window | Locations in both top-25 lists | Kendall tau-b | Changes |
|---|---|---|---|
| All years, crashes | 24 | 0.908 | 1 location enters (AVE OF THE AMERICAS & W 42 ST); 4 tied at the cutoff leave |
| 2012-2016, crashes | 27 of 27 | 0.921 | none |
| All years, injured people | 23 | 0.873 | 2 enter, 2 leave |
| 2012-2016, injured people | 25 of 25 | 0.893 | none |

- Rank 1 does not change: AMSTERDAM AVE & W 125 ST.
- Removing low-confidence or fuzzy-matched recovered rows changes none of these results.
- **Conclusion:** the recovered crashes change the top-25 lists only at the margin, among locations a few crashes apart. They change borough totals more, especially in 2012-2016.
- **Caveats:** some intersections are split across several nodes, the 30 m snap radius was not tuned, and only resolved on+cross rows are added.

## 5. Next rule-based fixes, ranked by rows recovered

These are upper bounds on real invalid rows. They have no ground truth and some overlap. Each must be tested on `dev` and `era_dev` before it is adopted.

| Fix | Rows (upper bound) | Output |
|---|---|---|
| Two meeting points within 400 m: give their midpoint a low-confidence flag | 4,514 | area-level point |
| Accept the closest approach as a low-confidence point at 100 m or less | 2,280 | street-level point |
| Accept the closest approach at 100-300 m | 2,383 | weaker point; probably flag only |
| Raise `CLUSTER_M` from 150 to 200 m | 1,691 | mostly the same rows as the first fix |
| Map service roads to their parent highway | about 370 | street-level point |
| Add a suffix when exactly one official suffix fits the street geometry | 1.25 points on the dev stress test | street-level point |
| `B Q E` alias, and never pick a ramp or exit name unless the raw string has one | 63 | street-level point |

## 6. When to revisit DeBERTa

Rerun the stress test after the suffix fallback is in place. If oracle headroom still meets the registered thresholds, revisit DeBERTa, and also check the headroom weighted by where invalid rows actually are. Any reranker must then be scored against this rule-based baseline, as CLAUDE.md requires.
