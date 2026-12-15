.PHONY: all ingest audit test train eval

all: ingest audit test eval

ingest:
	uv run python -m crash_geocoder ingest
	uv run python -m crash_geocoder ingest-centerline
	uv run python -m crash_geocoder ingest-lion

audit:
	uv run python -m crash_geocoder audit

test:
	uv run pytest -q

train:
	@echo "not implemented in phase 1"; exit 1

eval:
	uv run python -m crash_geocoder evaluate --final --force

# --- phase 3 diagnose (step 1) ---
.PHONY: diagnose
diagnose:
	uv run python -m crash_geocoder diagnose
# --- end phase 3 diagnose ---

# --- phase 3 stress (step 2) ---
.PHONY: stress
stress:
	uv run python -m crash_geocoder stress --stage measure
	uv run python -m crash_geocoder stress --stage run
	uv run python -m crash_geocoder stress --stage report
# --- end phase 3 stress ---

# --- phase 3 impact (step 3) ---
.PHONY: impact
impact:
	uv run python -m crash_geocoder impact
# --- end phase 3 impact ---
