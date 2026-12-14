# NYC Crash Geocoder

About 11% of rows in the NYC Open Data motor vehicle crash dataset have no usable
coordinates (missing, zero, or outside NYC), so every public crash map drops them. Many of
those rows still name an on-street and a cross-street. This project recovers locations from
those street names and measures whether adding the recovered crashes back changes which
places rank as most dangerous.

## Setup

```
uv sync
echo 'SOCRATA_APP_TOKEN=your-token' > .env   # .env is gitignored
```

## Make targets

- `make ingest` - pull crash data to `data/raw/` (not implemented yet)
- `make audit` - coordinate quality audit to `reports/` (not implemented yet)
- `make test` - run pytest
- `make train`, `make eval` - not implemented in phase 1
- `make all` - ingest, audit, test

## Method

Method section coming in later phases.

## License

MIT
