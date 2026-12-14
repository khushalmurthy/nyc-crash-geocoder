"""Command-line entry point."""

import argparse
import logging
import sys

from crash_geocoder import config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crash_geocoder")
    sub = parser.add_subparsers(dest="command", required=True)
    ing = sub.add_parser("ingest", help="Bulk/incremental ingest")
    ing.add_argument("--limit-pages", type=int, default=None, help="smoke run: stop after N pages")
    ing.add_argument("--page-size", type=int, default=config.PAGE_SIZE)
    sub.add_parser("audit", help="Coordinate audit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs only; keep logs quiet

    if args.command == "ingest":
        from crash_geocoder import ingest

        if args.limit_pages is None and ingest.has_completed_batch():
            print("incremental not implemented yet (Step 4)")
            return 1
        ingest.bulk_crashes(page_size=args.page_size, limit_pages=args.limit_pages)
        return 0
    print(f"{args.command}: not implemented yet", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
