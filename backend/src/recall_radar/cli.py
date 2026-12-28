"""Command line: `uv run recall-radar --help`

recall-radar seed ../research/api-exploration/data/samples   # load the saved API samples
recall-radar ingest cpsc --days 30                          # pull live data once
recall-radar extract --limit 50                             # LLM-fill recall_products
recall-radar match                                          # match all items to all recalls
recall-radar alerts                                         # email (or log) pending alerts
"""

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path

from recall_radar.alerts import send_pending
from recall_radar.config import get_settings
from recall_radar.db import SessionLocal
from recall_radar.extract.run import extract_pending
from recall_radar.ingest.run import ingest
from recall_radar.ingest.samples import load_samples
from recall_radar.log_config import configure_logging
from recall_radar.matching import rematch
from recall_radar.models import RecallSource


def main() -> None:
    parser = argparse.ArgumentParser(prog="recall-radar")
    sub = parser.add_subparsers(dest="command", required=True)

    seed = sub.add_parser("seed", help="Load saved sample payloads into the database")
    seed.add_argument("samples_dir", type=Path)

    pull = sub.add_parser("ingest", help="Pull recent recalls from one agency")
    pull.add_argument("source", choices=[s.value for s in RecallSource])
    pull.add_argument("--days", type=int, default=7)

    ext = sub.add_parser("extract", help="LLM-extract model/UPC/lot fields from pending recalls")
    ext.add_argument("--limit", type=int, default=50)

    sub.add_parser("match", help="Match every inventory item against all recalls")
    sub.add_parser("alerts", help="Send alerts for matches not alerted yet (logs without SMTP)")

    args = parser.parse_args()
    configure_logging(get_settings().log_level)

    with SessionLocal() as db:
        if args.command == "seed":
            result = load_samples(db, args.samples_dir)
            print(
                f"seeded: {result.new} new, {result.updated} updated, {result.unchanged} unchanged"
            )
        elif args.command == "ingest":
            end = datetime.now(UTC).date()
            run = ingest(db, RecallSource(args.source), end - timedelta(days=args.days), end)
            print(
                f"{args.source}: fetched {run.fetched}, {run.new_recalls} new, "
                f"{run.updated_recalls} updated, {run.errors} errors"
            )
        elif args.command == "extract":
            done, failed = extract_pending(db, limit=args.limit)
            print(f"extracted {done}, failed {failed}")
        elif args.command == "match":
            result = rematch(db)
            print(f"{result.items} items, {result.matches} matches, {result.new} new")
        elif args.command == "alerts":
            result = send_pending(db)
            print(f"alerted {result.sent}, failed {result.failed}")


if __name__ == "__main__":
    main()
