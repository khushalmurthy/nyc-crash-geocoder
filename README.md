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

- `make ingest` - pull crash data, the NYC street centerline (CSCL) and LION street names to
  `data/raw/`
- `make audit` - coordinate quality audit to `reports/audit.md`
- `make test` - run pytest
- `make eval` - held-out evaluation of the street-name geocoder to `reports/recovery_eval.md`
- `make train` - not implemented yet (phase 3)
- `make all` - ingest, audit, test, eval

## Method

The goal is to place a crash on the map when the record has no coordinates but does say
where it happened, for example "on FLATBUSH AVENUE at TILLARY STREET".

1. **Clean up the street names.** Crash records spell the same street many ways
   ("WEST 46 STREET", "W 46TH ST", "west 46 st"). A set of written rules turns each name into
   one standard form, the same form used for the city's official street list. Each rule is
   tested on real examples from the data.
2. **Find the official street.** The cleaned name is looked up in the city's official street
   list (the Street Centerline, plus the alternate names in the city's LION file, such as
   "6 AVENUE" for Manhattan's Avenue of the Americas). If there is no exact match, a
   spelling-similarity score picks close matches, but a close match may never change a
   number ("10 ST" is not "110 ST") or a direction ("EAST" is not "WEST"). A short,
   hand-checked list covers common nicknames that no official list contains.
3. **Find where the two streets meet.** The two matched streets are intersected on the street
   map. Most crash records with no coordinates also have no borough, so the search covers the
   whole city.
4. **Refuse to guess.** Some street pairs meet in more than one place: "BROADWAY and MYRTLE
   AVENUE" exist in more than one borough, and some curved streets cross the same street
   twice. When that happens the crash is marked "ambiguous" and is not placed, rather than
   being put at one of the possible spots. Nearby meeting points (for example the two sides of
   a divided road) count as one place.
5. **Check the method honestly.** Crashes that do have coordinates are used as an exam: their
   coordinates are hidden, the method places them from the street names alone, and the
   result is compared with the hidden point. The exam uses the most recent year and a fixed
   sample from 2012-2016 (the years most unplaced crashes come from). It is taken once, after
   all settings were chosen on separate practice data. The borough is also hidden during the
   exam, because most real unplaced crashes have no borough.

One caution about the exam: the official coordinates were most likely produced by the city's
own geocoder from the same street names. So the exam measures agreement with the city's
geocoder, not distance to where the crash truly happened. See `reports/recovery_eval.md` for
the results, the failure cases, and the limitations.

## License

MIT
