.PHONY: all ingest audit test train eval

all: ingest audit test

ingest:
	uv run python -m crash_geocoder ingest
	uv run python -m crash_geocoder ingest-centerline

audit:
	uv run python -m crash_geocoder audit

test:
	uv run pytest -q

train:
	@echo "not implemented in phase 1"; exit 1

eval:
	@echo "not implemented in phase 1"; exit 1
