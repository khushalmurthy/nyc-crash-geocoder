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
