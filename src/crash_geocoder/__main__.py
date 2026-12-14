"""Command-line entry point."""

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crash_geocoder")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("ingest", help="Bulk/incremental ingest")
    sub.add_parser("audit", help="Coordinate audit")
    args = parser.parse_args(argv)
    print(f"{args.command}: not implemented yet", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
