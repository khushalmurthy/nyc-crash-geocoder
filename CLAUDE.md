# NYC Crash Geocoder

Recover locations for NYC motor vehicle crashes that are missing latitude/longitude, using the street names already in each record. Publish the recovered data and measure whether adding these crashes back changes which places rank as most dangerous.

## Why this exists

About 11% of rows in the NYC crash dataset have no usable coordinates (null, 0, or outside NYC). Every public crash map drops them. Many of those rows still name an on-street and cross-street. If the missing rows cluster in certain boroughs or road types (highways, bridges), existing hotspot rankings are biased. This project quantifies that and fixes what it can.

## Data sources

- **Crashes**: NYC Open Data "Motor Vehicle Collisions - Crashes", dataset id `h9gi-nx95`.
  - SODA3 query endpoint: `https://data.cityofnewyork.us/api/v3/views/h9gi-nx95/query.json` (POST, SoQL in the body). SODA3 requires an app token in the `X-App-Token` header.
  - SODA2 endpoint `https://data.cityofnewyork.us/resource/h9gi-nx95.json` is still supported and accepts `$where`, `$order`, `$limit`, `$offset`.
  - Read the app token from the `SOCRATA_APP_TOKEN` env var. Never hard-code or commit it.
  - Check the column schema from the dataset's metadata before writing transforms. Do not assume column names.
- **Street geometry**: NYC Street Centerline (CSCL), dataset id `inkn-q76z`. Fallback/reference: LION (`2v4z-66xt`, DCP).
- The original NSDC notebook used a manual CSV export dated 2025-03-30. Raw API pulls replace it.

## Pipeline

1. `ingest`: bulk pull, then incremental pulls. Store raw Parquet in `data/raw/` (append-only batches), query with DuckDB.
   - Incremental re-pulls rows with `crash_date >= (max stored crash_date - 30 days)`. `:updated_at` was checked and rejected as the primary filter: Socrata only tracks real row edits for some update methods, and a full replace re-stamps every row (h9gi-nx95 was fully replaced on 2026-10-29). Each pull still records max `:updated_at` in `data/raw/_manifest.json`. See `docs/socrata_notes.md` section D.
   - Dedupe on `collision_id`, keeping the newest version (`:updated_at`, then batch time).
   - Edits to crashes older than the lookback are missed, so run `ingest --full` periodically. A full refresh supersedes earlier batches, so rows deleted upstream drop out.
2. `audit`: count missing/invalid coordinates overall and by borough, year, and presence of street-name fields.
3. `normalize`: rule-based street-name cleanup (abbreviations, directionals, ordinals, bridge/expressway variants).
4. `candidates`: for each raw street string, generate top-k official CSCL street names with rapidfuzz.
5. `rerank`: a small cross-encoder picks the correct candidate (see Model).
6. `resolve`: intersect the chosen on-street and cross-street centerlines (within the borough when known) to get coordinates.
7. `evaluate`: held-out evaluation (see Evaluation). Writes `reports/`.

## Model

- Use **DeBERTa-v3-small as a cross-encoder reranker**: input `(raw street string, candidate official name)`, output a match score. This is a closed-set choice, so a ranking model fits better than a generative one.
- Training labels come for free: for rows WITH coordinates, snap the point to the nearest CSCL segments to get the true official street names, then pair them with the raw strings.
- Do NOT use a generative/reasoning model (e.g. DeepSeek-R1-Distill) in the main path. It is slower on CPU, produces long reasoning traces, and can output street names that don't exist. A generative fallback may be tested later only if its output is constrained to the candidate list, and only if it beats the reranker on the eval set.
- Every model step must report results against the rapidfuzz-only baseline.

## Evaluation (non-negotiable)

- Hide coordinates on a held-out sample of rows that have them, recover from street names alone, and report: match rate, median distance error, % within 50 m and 200 m, broken down by borough.
- Split by time (train on earlier years, test on the most recent year) so the model is not tested on streets it memorized from the same period.
- Report failure categories with examples.
- Never report a metric on data the model trained on.

## Conventions

- Python 3.11+, `src/crash_geocoder/` package layout, `pyproject.toml`, `pytest` in `tests/`.
- DuckDB + Parquet for data. pandas only for small frames. No `iterrows` on large data.
- Geospatial: geopandas/shapely, projected CRS EPSG:2263 (NY State Plane, feet) for distances; store output coordinates in EPSG:4326.
- `make ingest | audit | train | eval | all`. `make all` must reproduce everything from scratch.
- Config constants (bounds, k, thresholds) live in one config module.
- `data/` and model weights are gitignored. Publish recovered data as a release artifact, not in git.
- License: MIT. README must explain the method in plain English for non-technical readers.

## Rules for Claude

- Do not invent dataset ids, column names, or API behavior. Check the metadata or docs first.
- Do not claim an improvement without a number from `evaluate`.
- Keep changes small and tested. Run `pytest` before saying a step is done.
- Use the subagents in `.claude/agents/` for their areas; the evaluator must stay independent of training code.
