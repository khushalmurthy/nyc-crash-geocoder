# Progress

Last updated: 2026-12-15. Covers phase 1 (ingest + audit), phase 2 (rule-based geocoding baseline) and phase 3 (investigation).
This file did not exist before the end of phase 2. Earlier planning relied on CLAUDE.md and `reports/audit.md`.

## Status

| Phase | Scope | Branch | State |
|---|---|---|---|
| 1 | Ingest crashes and street centerline; missing-coordinate audit | `phase1-ingest-audit` | Merged into `main` (PR #1, 2026-12-14) |
| 2 | Normalize street names, fuzzy candidates, intersection resolution, held-out evaluation | `phase2-rule-baseline` | Merged into `main` (PR #2, 2026-12-14) |
| 3 | Investigation: failure diagnosis, stress test, impact analysis | `phase3-investigation` | Done; see `reports/phase3_report.md`. No model built |

Tests: 284 passed, 2 skipped (network tests) at the end of phase 2; 330 passed, 2 skipped at the end of phase 3.

## Phase 1: ingest and audit

### What was built

- `ingest`: bulk pull of `h9gi-nx95` over SODA3 with keyset paging, stored as raw string Parquet in append-only batches under `data/raw/crashes/`. Each batch has a checkpoint (it can resume) and a row-count check against the live count.
- Incremental pulls re-read `crash_date >= max stored - 30 days`, and `ingest --full` forces a new bulk batch. The `:updated_at` filter was rejected; see `docs/socrata_notes.md` section D.
- `db.connect()`: DuckDB views `crashes_raw` and `crashes`. The `crashes` view is typed and deduped on `collision_id`, keeping the newest `:updated_at`, then the newest batch.
- `ingest-centerline`: a snapshot of CSCL (`inkn-q76z`), 122,360 segments.
- `audit`: `reports/audit.md` and `reports/audit_tables/`.

### Audit numbers (data pulled 2026-12-14)

- 2,312,589 crashes (one per `collision_id`), dated 2012-07-01 to 2026-12-11.
- **249,624 (10.8%) have no usable coordinates.**
  - null: 240,820.
  - zero: 8,653.
  - Outside the NYC bounding box: 151. The box is the CSCL extent.
- 146,077 invalid crashes (58.5% of invalid) name both an on-street and a cross-street. These are the rows phase 2 targets.
- Other invalid rows:
  - 31,858 (12.8%) hold only an address in `off_street_name`; these are not geocoded yet.
  - 41,346 (16.6%) have an on-street only.
  - 30,035 (12.0%) name no street at all.
- **81.6% of invalid crashes have a blank borough**, versus 22.9% of valid ones.
  - In 2012-2015, only 17 of 553,388 rows with a named borough lack coordinates.
  - This suggests the borough is filled in from the location. Matching therefore usually cannot be restricted to one borough.
- The invalid share drops over time: 15.9% in 2012-2016, 7.7% in 2017-2024, 3.1% in 2025-2026.
- Invalid rows hold 469 recorded deaths. They have more fatal crashes (1.79 vs 1.53 per 1,000) and fewer pedestrian or cyclist injury crashes than valid rows.
- 20.2% of invalid rows have a highway-style word in the on-street, versus 9.1% of valid rows. This is a keyword proxy.
- Valid points lie a median 0.5 m from a CSCL segment. Only 7 of 200,000 sampled lie more than 200 m away.

## Phase 2: rule-based geocoding baseline

### What was built

| Module | Role |
|---|---|
| `splits.py` | Fixed evaluation splits over valid-coordinate rows: `test` (2026), `dev` (2025), `era_test` / `era_dev` (fixed `md5(collision_id)` buckets 0-1 / 2-3 of 2012-2016), and `train_pool`. Phase 3 must not train on any of the first four. |
| `normalize.py` | Rule-based cleanup to one canonical form. The same rules apply to crash strings and official names. A small curated alias table records the source of every entry. |
| `candidates.py` | Builds a name-to-segments table from CSCL names plus LION primary and alternate names. Matching tries an exact lookup first, then `rapidfuzz` (`fuzz.ratio`). A fuzzy match must keep the raw string's digits and direction tokens. Top-k candidates are kept citywide and per borough. |
| `resolve.py` | `geocode(rows, fuzzy=True)` takes no coordinates. It finds candidate points for every accepted name pair, citywide or within a known borough, and clusters them at 150 m. One cluster resolves. More than one is reported as `ambiguous` (`multi_borough`, `multi_location`, `multi_name`) with no point. |
| `evaluate.py` | Builds input without coordinates and joins the truth afterward. Evaluates 2 conditions (borough recorded, borough hidden) and 3 methods. Covers failure categories, an ambiguity audit, format shift, and invalid-row counts. Tuning runs write only to `data/interim/eval/`. `--final` writes `reports/recovery_eval.md` and is guarded to run once. |
| `ingest.py` (`ingest-lion`) | Downloads LION (`2v4z-66xt`, a zipped file geodatabase), verifies size and sha256, refuses unsafe zip paths, and keeps one row per (segment, name). |

Commands: `make ingest`, `make audit`, `make test`, `make eval`, `make all`.

### Headline results (final run, once, commit `c2948a3`; `reports/recovery_eval.md`)

Borough hidden for every row, because 77% of real invalid on+cross rows have no borough. "Baseline" means normalization + rapidfuzz + CSCL and LION names + intersection.

| Split | Rows | Resolved | Ambiguous | No match | Median error | Within 200 m (of resolved) | Within 200 m (of all) | Borough inferred right |
|---|---|---|---|---|---|---|---|---|
| test (2026, partial) | 42,547 | 98.4% | 1.3% | 0.3% | 1.0 m | 99.97% | 98.4% | 100.0% |
| era_test (2012-2016 holdout) | 13,044 | 99.4% | 0.4% | 0.2% | 1.0 m | 99.7% | 99.1% | 99.95% |

- **Borough recorded instead of hidden:**
  - test: 98.7% resolved, 0.9% ambiguous.
  - era_test: 99.6% resolved, 0.1% ambiguous.
  Hiding the borough costs little on held-out rows.
- **Other methods, borough hidden, resolved:**
  - `cscl_only` (LION names off): test 98.0%, era_test 95.8%.
  - `exact_only` (no fuzzy step): test 98.2%, era_test 99.4%.
- **Ambiguity audit, test:** on ambiguous rows, guessing the largest cluster would have been more than 200 m off 36.4% of the time. Refusing to guess avoids those errors.
- **Ground-truth caveat:** the official coordinates were likely produced by the city's own geocoder from the same street names. Distance error measures agreement with that geocoder, not with the true crash location.
- **Format shift:** held-out strings are cleaner than invalid ones (0.0-0.1% lowercase vs 5.0%). Held-out numbers are an upper bound for the rows we want to recover.

### Real invalid on+cross rows (146,077; no ground truth, counts only)

Run with the borough as recorded and the baseline method. These are not accuracy figures.

| Borough field | Rows | Resolved | Ambiguous `multi_location` | Ambiguous `multi_borough` | No intersection | No candidate (incl. in borough) | Same street |
|---|---|---|---|---|---|---|---|
| blank | 112,587 | 93,665 (83.2%) | 7,144 (6.3%) | 133 (0.1%) | 8,023 (7.1%) | 3,007 (2.7%) | 607 (0.5%) |
| present | 33,490 | 31,690 (94.6%) | 47 (0.1%) | 0 | 420 (1.3%) | 1,251 (3.7%) | 82 (0.2%) |

In total 125,355 of 146,077 rows (85.8%) got a point. The missing borough itself rarely causes ambiguity (`multi_borough` is 0.1%). Most ambiguity comes from street pairs that meet in several places within one borough.

### LION finding

- **Why LION was pulled.** CSCL has one name per segment and no alternate names. The first tuning run tripped the planned LION gate: `era_dev`, borough as recorded, 1.53% of rows > 1%.
  - The main cause was names that depend on location. `6 AVENUE` is `AVE OF THE AMERICAS` in Manhattan, but `6 AVE` in Brooklyn and Queens.
  - A single citywide alias cannot express that. Per-segment alternate names can.
- **How it attaches.** LION is a 46 MB zipped file geodatabase (version 26c), not a SODA table. Its names attach to CSCL segments by `PhysicalID` = `physicalid`:
  - 99.75% of LION segments that have a PhysicalID join;
  - 99.64% of CSCL segments are covered;
  - borough codes agree on 99.989%.
- **Effect** (borough hidden, final splits): resolved goes from 95.8% to 99.4% on era_test and from 98.0% to 98.4% on test.
- **Curated aliases retired.** 46 of the curated aliases became redundant and were retired to `src/crash_geocoder/data/street_aliases_retired.csv`, with their sources kept. A curated alias is applied before lookup, so it would override LION's location-specific names. 12 active aliases remain, all from invalid rows.
- **Extra filters dropped.** Three extra LION filters were tried and dropped, because on dev they cost accuracy once the join bug below was fixed:
  - limiting crowded alternate lists;
  - dropping segments that list their own name;
  - dropping alternates that match a nearby namesake.

### The join bug and its fix

- **Symptom.** After the first LION ingest, segments carried alternates belonging to other streets. `W 27 ST` carried 46, including `WEST 212 STREET` and `DONGAN PLACE`. `WEST 30 STREET` attached to 37 unrelated segments. On dev, 2,197 previously resolved rows became ambiguous.
- **Cause.** LION `Join_ID` comes in two kinds:
  - 13-character street IDs, which map one-to-one to a street;
  - 15-character special-address IDs (`SpecAddr` set), which are shared by up to 63 unrelated streets. Their `altnames` rows describe the special-address group, not the segment's street.
  The padding strip was correct; the shared IDs were the problem.
- **Fix** (`11232a0`): alternates attach only to rows with a blank `SpecAddr`. A regression test uses the real ID pattern.
  - Alternate rows fell from 760,584 to 730,855.
  - `W 27 ST` now has 0 alternates. `6 AVENUE`, `I 678` and `WEST SIDE HIGHWAY` are kept.

### Departures from the plan

- **LION gate wording.** The gate rule said "dev rows". It was applied to both tuning splits; on `dev` alone it was 0.44-0.45%. The report states this.
- **LION format.** LION was a file blob rather than a table, and the download was approved. `LION_COLUMNS` is not in `schema.py`, because the blob has no Socrata column metadata.
- **Nodes and crossings.** At-grade nodes and grade-separated crossings are collected together. The plan's wording used crossings only when no node existed, which would hide real ambiguity.
- **Splits module.** The splits live in their own module, `splits.py`, which the evaluator and the normalizer share, instead of inside `evaluate.py`.
- **No `geocode` command.** The invalid-row pass runs inside `evaluate --final`, with results in `data/interim/eval/`.
- **Tuning changes,** on dev and era_dev only:
  - `CLUSTER_M` raised from 100 to 150 m;
  - a direction guard on fuzzy matches;
  - consistent `EXTENSION` / `RDWY` / `EB`-`WB`-`NB`-`SB` spellings.
- **Evaluator additions:** a `cscl_only` method; borough-line rows count as the right borough when the truth borough is among the chosen intersection's boroughs; and a note on resolved rows more than 1 km off (17 on era_test, 5 on test), which look like bad official points.
- **Determinism check.** It was done with two identical tuning runs rather than by re-running the test set.
- **Ignore rule.** The `.gitignore` rule `data/` also matched `src/crash_geocoder/data/`. It is now `/data/`.

## Open questions

1. **7.1% "never meet" on real invalid rows with a blank borough** (8,023 rows, `no_intersection`), versus about 0.1% on held-out rows. Not investigated.
   - Candidate causes:
     - pairs recorded wrongly at the source;
     - highway or service-road names whose geometry never comes within `NEAR_MISS_M` (30 m) of the cross street;
     - streets renamed or removed since the crash.
   - Next step: a categorized sample of these rows and a distance-to-nearest-approach distribution.
2. **6.3% `multi_location` on real invalid rows with a blank borough** (7,144 rows), versus 1.3% ambiguous on test.
   - A likely cause, not yet checked, is highways whose service roads on both sides carry the parent name (e.g. `HORACE HARDING EXPY`) and meet a cross street at two points more than 150 m apart.
   - Next step: the gap distribution between clusters for these rows, and the share involving highway names. Then decide whether a highway-specific rule is justified, tested on dev only.
3. **Is DeBERTa needed?** Once LION names are in, the fuzzy step adds about nothing: `exact_only` vs baseline is 0.0 points on era_test and +0.2 on test.
   - A reranker chooses among fuzzy candidates, so its headroom on held-out data is at most the no-match share (0.2-0.3%) plus `multi_name` ambiguity (0 rows on both final splits).
   - On real invalid rows, the name-level failures are 4,258 `no_candidate` / `no_candidate_in_borough` rows (2.9%). Many have no official name at all (`NULL`, collector-distributor roads, `ELLINGTON PKWY`), so a reranker could not fix them.
   - The larger losses (questions 1 and 2) are geometric, not about choosing a name.
   - A reranker could only be measured on invalid rows with a hand-labeled sample, because held-out rows leave almost no room.
   - Decision needed: keep phase 3 as planned in CLAUDE.md, or redirect it to questions 1 and 2 and to the impact analysis.

## Phase 3: investigation (2026-12-15)

Commands: `make diagnose`, `make stress`, `make impact`. Reports: `reports/phase3_diagnosis.md`, `reports/stress_test.md`, `reports/impact.md`, summary `reports/phase3_report.md`. Only dev and era_dev were used.

- **Open questions 1 and 2 answered.** Most never-meet rows are streets that end short of each other (about 53%) or highway service roads (about 30%). Most multi-location rows are pairs that meet twice a few hundred metres apart (about 65%). Only 312 street pairs cause all multi-location rows.
- **Open question 3: the registered rule says BUILD, the report recommends not yet.**
  - The rule (commit `25bb17d`) is met at the `measured` level: a 3.65-point drop and 3.66 points of oracle headroom, pooled.
  - However, 3.55 of the 3.65 points come from missing suffixes in the 2025 slice, which rests on 602 invalid rows. The era_dev drop is 0.08 points.
  - Weighted by where invalid rows are, the drop is about 0.11 points.
  - The recommended next step is a geometry-aware suffix fallback, followed by a rerun of the stress test. The owner decides.
- **Impact:** recovered rows add 8,425 pedestrian or cyclist injury crashes (+4.4%). The top-25 lists change only at the margin (all-years overlap 24, Kendall tau-b 0.908; 2012-2016 unchanged).
- **Corrupter change.** The corrupter was changed once after the first run (location-valid nicknames only), recorded in `04516d1`. Both runs give BUILD.

- **Decision (owner, 2026-12-15):** the BUILD outcome is overridden openly. See the "Deviation" section of `docs/phase3_decision_rule.md`. DeBERTa is not built now.

### Next phase and open questions after phase 3

1. Next phase: a geometry-aware suffix fallback.
   - Before any rerun, commit a new decision rule weighted by where invalid rows are.
   - Add a 2017-2024 tuning slice carved from `train_pool`, permanently excluded from any future training.
2. Which of the rule-based fixes in `reports/phase3_report.md` section 5 to test first, on dev and era_dev only.
3. Invalid rows from 2017-2024 are covered by neither stress slice. The new tuning slice (item 1) addresses this.
