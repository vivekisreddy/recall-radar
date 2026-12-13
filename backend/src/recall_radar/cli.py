"""Command line: `uv run recall-radar --help`

recall-radar seed ../research/api-exploration/data/samples   load the saved API samples
recall-radar ingest cpsc --days 30                          pull recent data once
recall-radar backfill fda                                   load full history, by year
recall-radar backfill nhtsa --file FLAT_RCL_POST_2010.zip   load NHTSA's bulk file
recall-radar extract --dry-run                              what extraction would cost
recall-radar extract --extractor regex                      free baseline pass
recall-radar extract --limit 200                            Claude, synchronous
recall-radar extract --batch submit | --batch collect ID    Claude, Message Batches (1/2 price)
recall-radar eval --extractor regex                         score against the golden set
recall-radar stats                                          counts for the Structuring gate
"""

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from recall_radar.config import get_settings
from recall_radar.db import SessionLocal
from recall_radar.ingest.run import ingest
from recall_radar.ingest.samples import load_samples
from recall_radar.log_config import configure_logging
from recall_radar.models import RecallSource


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="recall-radar")
    sub = parser.add_subparsers(dest="command", required=True)

    seed = sub.add_parser("seed", help="Load saved sample payloads into the database")
    seed.add_argument("samples_dir", type=Path)

    pull = sub.add_parser("ingest", help="Pull recent recalls from one agency")
    pull.add_argument("source", choices=[s.value for s in RecallSource])
    pull.add_argument("--days", type=int, default=7)
    pull.add_argument("--file", type=Path, help="nhtsa only: local FLAT_RCL zip/txt")

    back = sub.add_parser("backfill", help="Load an agency's full history (yearly windows)")
    back.add_argument("source", choices=[s.value for s in RecallSource])
    back.add_argument("--since", type=int, help="first year (default: earliest available)")
    back.add_argument("--no-resume", action="store_true", help="redo windows already loaded")
    back.add_argument("--file", type=Path, help="nhtsa only: local FLAT_RCL zip/txt")
    back.add_argument(
        "--inspect", action="store_true", help="nhtsa only: print 3 parsed rows and stop"
    )

    ext = sub.add_parser("extract", help="Structure recalls that haven't been extracted yet")
    ext.add_argument("--extractor", choices=["claude", "regex"], default="claude")
    ext.add_argument("--source", choices=["cpsc", "fda"], action="append")
    ext.add_argument("--limit", type=int)
    ext.add_argument("--model", help="Claude model id (default: EXTRACTION_MODEL setting)")
    ext.add_argument("--dry-run", action="store_true", help="count and estimate cost only")
    ext.add_argument("--batch", choices=["submit", "collect"], help="use Message Batches")
    ext.add_argument("batch_ids", nargs="*", help="batch ids for --batch collect")

    ev = sub.add_parser("eval", help="Score an extractor on the hand-labeled golden set")
    ev.add_argument("--extractor", choices=["claude", "regex"], default="regex")
    ev.add_argument("--model", help="Claude model id (default: EXTRACTION_MODEL setting)")
    ev.add_argument("--save", action="store_true", help="record the result in eval_runs")
    ev.add_argument("--report", type=Path, help="write the full JSON report here")

    sub.add_parser("stats", help="Recalls per source and the Structuring gate")
    return parser


def _claude(model: str | None):
    from recall_radar.extract.llm import ClaudeExtractor

    settings = get_settings()
    if not settings.anthropic_api_key:
        sys.exit("ANTHROPIC_API_KEY is not set. Add it to .env (never commit it) and retry.")
    return ClaudeExtractor(model or settings.extraction_model, api_key=settings.anthropic_api_key)


def _sources(names: list[str] | None) -> tuple[RecallSource, ...]:
    from recall_radar.extract.run import EXTRACTABLE

    return tuple(RecallSource(n) for n in names) if names else EXTRACTABLE


def _cmd_backfill(db, args) -> None:
    from recall_radar.ingest.backfill import backfill
    from recall_radar.sources import nhtsa_flat

    source = RecallSource(args.source)
    if args.inspect:
        if source is not RecallSource.nhtsa or not args.file:
            sys.exit("--inspect needs: backfill nhtsa --file PATH")
        for i, row in enumerate(nhtsa_flat.rows(args.file)):
            print(json.dumps(row, indent=1)[:1500])
            if i == 2:
                return
    result = backfill(
        db, source, since_year=args.since, resume=not args.no_resume, nhtsa_file=args.file
    )
    print(
        f"\n{source.value}: {result.windows} windows run, {result.skipped} skipped (done), "
        f"fetched {result.fetched:,}, {result.new:,} new, {result.updated:,} updated"
    )
    if result.failed:
        print("failed windows (re-run the same command to retry just these):")
        for f in result.failed:
            print("  ", f)
        sys.exit(1)


def _cmd_extract(db, args) -> None:
    from recall_radar.extract import pricing
    from recall_radar.extract.run import (
        RegexExtractor,
        collect_batch,
        count_pending,
        extract_pending,
        pending_query,
        submit_batches,
    )
    from recall_radar.extract.text import source_text

    settings = get_settings()
    sources = _sources(args.source)
    model = args.model or settings.extraction_model

    if args.dry_run:
        pending = db.scalars(pending_query(sources, args.limit)).all()
        sizes = [len(source_text(r.source, r.raw)) for r in pending]
        print(f"pending: {count_pending(db, sources):,} recalls ({len(sizes):,} selected)")
        for batch in (False, True):
            est = pricing.estimate(model, sizes, batch=batch)
            mode = "batch" if batch else "standard"
            if est["usd"] is None:
                print(f"  {model}: no price on file; see platform.claude.com pricing")
                break
            print(f"  {model} {mode}: ~${est['usd']} ({est['input_tokens']:,} input tokens)")
        print("Estimates only; check the real bill at platform.claude.com.")
        return

    if args.batch:
        import anthropic

        if not settings.anthropic_api_key:
            sys.exit("ANTHROPIC_API_KEY is not set. Add it to .env (never commit it) and retry.")
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        if args.batch == "submit":
            ids = submit_batches(db, client, model, sources=sources, limit=args.limit)
            print("submitted batches (results within 24h, usually much sooner):")
            for i in ids:
                print("  ", i)
            print("collect with: recall-radar extract --batch collect " + " ".join(ids))
            return
        for batch_id in args.batch_ids:
            res = collect_batch(db, client, batch_id, model)
            if isinstance(res, str):
                print(f"{batch_id}: still {res}; try again later")
                continue
            cost = pricing.cost(model, res.usage.input_tokens, res.usage.output_tokens, batch=True)
            print(
                f"{batch_id}: {res.recalls:,} recalls, {res.products:,} product rows, "
                f"{res.dropped_identifiers} ungrounded identifiers dropped, "
                f"{len(res.errors)} errors, ~${cost:.2f}"
            )
        return

    extractor = RegexExtractor() if args.extractor == "regex" else _claude(args.model)
    res = extract_pending(db, extractor, sources=sources, limit=args.limit)
    cost = pricing.cost(extractor.name, res.usage.input_tokens, res.usage.output_tokens)
    print(
        f"{extractor.name}: {res.recalls:,} recalls, {res.products:,} product rows, "
        f"{res.dropped_identifiers} ungrounded identifiers dropped, {len(res.errors)} errors"
        + (f", ~${cost:.2f}" if cost else "")
    )
    for e in res.errors[:10]:
        print("  ", e)


def _cmd_eval(db, args) -> None:
    from recall_radar.evals import extraction
    from recall_radar.extract.run import RegexExtractor
    from recall_radar.models import EvalRun

    extractor = RegexExtractor() if args.extractor == "regex" else _claude(args.model)
    report = extraction.run(extractor)
    print(extraction.format_report(report))
    if args.report:
        args.report.write_text(json.dumps(report.as_dict(), indent=2))
        print(f"full report: {args.report}")
    if args.save:
        db.add(
            EvalRun(
                pipeline_version=extractor.name,
                dataset_version=extraction.GOLDEN.stem,
                extraction_acc=report.totals()["all"].f1,
                p95_latency_ms=int(report.p95_latency_ms),
            )
        )
        db.commit()


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    configure_logging(get_settings().log_level)

    with SessionLocal() as db:
        if args.command == "seed":
            result = load_samples(db, args.samples_dir)
            print(
                f"seeded: {result.new} new, {result.updated} updated, {result.unchanged} unchanged"
            )
        elif args.command == "ingest":
            end = datetime.now(UTC).date()
            run = ingest(
                db,
                RecallSource(args.source),
                end - timedelta(days=args.days),
                end,
                nhtsa_file=args.file,
            )
            print(
                f"{args.source}: fetched {run.fetched}, {run.new_recalls} new, "
                f"{run.updated_recalls} updated, {run.errors} errors"
            )
            if run.errors:
                print("  ", run.notes)
        elif args.command == "backfill":
            _cmd_backfill(db, args)
        elif args.command == "extract":
            _cmd_extract(db, args)
        elif args.command == "eval":
            _cmd_eval(db, args)
        elif args.command == "stats":
            from recall_radar.ingest.stats import collect, format_stats

            print(format_stats(collect(db)))


if __name__ == "__main__":
    main()
