"""Command-line entry point."""

import argparse
import logging
import sys
from pathlib import Path

from crash_geocoder import config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crash_geocoder")
    sub = parser.add_subparsers(dest="command", required=True)
    ing = sub.add_parser("ingest", help="Bulk/incremental ingest")
    ing.add_argument("--limit-pages", type=int, default=None, help="smoke run: stop after N pages")
    ing.add_argument("--page-size", type=int, default=config.PAGE_SIZE)
    ing.add_argument("--full", action="store_true", help="force a new bulk batch")
    cl = sub.add_parser("ingest-centerline", help="Snapshot street centerlines")
    cl.add_argument("--page-size", type=int, default=config.PAGE_SIZE)
    sub.add_parser("ingest-lion", help="Download LION zip, build street-name table")
    au = sub.add_parser("audit", help="Coordinate audit")
    au.add_argument("--out", type=Path, default=None, help="write report here (preview; no CSVs)")
    ev = sub.add_parser("evaluate", help="Held-out evaluation (tuning run by default)")
    ev.add_argument("--splits", default=",".join(config.TUNING_SPLITS),
                    help="tuning splits, comma separated (test splits are refused)")
    ev.add_argument("--final", action="store_true",
                    help="test + era_test + invalid-row pass; writes reports/recovery_eval.md")
    ev.add_argument("--force", action="store_true", help="allow a repeat of --final")
    # --- phase 3 diagnose (step 1) ---
    sub.add_parser("diagnose", help="Phase 3: categorize never-meet and multi-location failures")
    # --- end phase 3 diagnose ---
    # --- phase 3 stress (step 2) ---
    st = sub.add_parser("stress", help="Phase 3: corrupt dev strings toward invalid-row messiness")
    st.add_argument("--stage", choices=("measure", "run", "report"), required=True)
    st.add_argument("--splits", default=",".join(config.TUNING_SPLITS),
                    help="tuning splits only; test splits are refused")
    st.add_argument("--out", type=Path, default=None, help="output directory for run tables")
    # --- end phase 3 stress ---
    # --- phase 3 impact (step 3) ---
    sub.add_parser("impact", help="Phase 3: top-25 ped/cyclist locations before vs after recovery")
    # --- end phase 3 impact ---
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs only; keep logs quiet

    if args.command == "ingest":
        from crash_geocoder import ingest

        kw = {"page_size": args.page_size, "limit_pages": args.limit_pages}
        if args.full or not ingest.has_completed_batch():
            ingest.bulk_crashes(**kw)
        else:
            ingest.incremental_crashes(**kw)
        return 0
    if args.command == "ingest-centerline":
        from crash_geocoder import ingest

        ingest.centerline_snapshot(page_size=args.page_size)
        return 0
    if args.command == "ingest-lion":
        from crash_geocoder import ingest

        ingest.lion_snapshot()
        return 0
    if args.command == "audit":
        from crash_geocoder import audit

        audit.run_audit(out=args.out)
        return 0
    if args.command == "evaluate":
        from crash_geocoder import evaluate

        try:
            if args.final:
                if args.splits != ",".join(config.TUNING_SPLITS):
                    print("--final fixes the splits to test,era_test; do not pass --splits",
                          file=sys.stderr)
                    return 2
                evaluate.run_final(force=args.force)
            else:
                evaluate.run_tuning([s for s in args.splits.split(",") if s])
        except (ValueError, FileExistsError) as e:
            print(f"evaluate: {e}", file=sys.stderr)
            return 2
        return 0
    # --- phase 3 diagnose (step 1) ---
    if args.command == "diagnose":
        from crash_geocoder import diagnose

        diagnose.run_diagnose()
        return 0
    # --- end phase 3 diagnose ---
    # --- phase 3 stress (step 2) ---
    if args.command == "stress":
        from crash_geocoder import stress

        try:
            stress.run_stress(args.stage, [x for x in args.splits.split(",") if x], args.out)
        except ValueError as e:
            print(f"stress: {e}", file=sys.stderr)
            return 2
        return 0
    # --- end phase 3 stress ---
    # --- phase 3 impact (step 3) ---
    if args.command == "impact":
        from crash_geocoder import impact

        impact.run_impact()
        return 0
    # --- end phase 3 impact ---
    print(f"{args.command}: not implemented yet", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
