import argparse
import asyncio
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from config.settings import ConfigError, Settings, load_settings
from core.complement import Complementer
from core.extractor import Extractor
from core.orchestrator import Orchestrator, RunReport
from core.scraper import Scraper
from core.writer import Writer
from db.state import EnqueueReport, JobStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="leiloes",
        description="Automação de dados de leilões imobiliários",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    q = sub.add_parser("queue", help="Load links into the queue")
    q.add_argument("--links", metavar="FILE", help="File with one URL per line (default: read from PLANILHA_PATH)")

    r = sub.add_parser("run", help="Process pending jobs")
    mode = r.add_mutually_exclusive_group(required=True)
    mode.add_argument("--batch", action="store_true", help="Process all pending jobs in batch mode")
    mode.add_argument("--url", metavar="URL", help="Process a single URL synchronously")

    sub.add_parser("status", help="Show queue status summary")

    rq = sub.add_parser(
        "requeue",
        help="Put jobs back in the queue (default: all in 'revisão')",
        description="Examples: requeue | requeue --error timed | requeue --url 56713 --status gravado",
    )
    rq.add_argument("--status", default="revisão",
                    help="which jobs: revisão (default), gravado, erro, or all")
    rq.add_argument("--error", metavar="TEXT", help="only jobs whose error contains TEXT")
    rq.add_argument("--url", metavar="TEXT", help="only jobs whose URL contains TEXT")

    return parser


async def cmd_queue(orch: Orchestrator, links: Path | None) -> int:
    if links is not None:
        if not links.exists():
            print(f"Error: links file not found: {links}", file=sys.stderr)
            return 1
        report: EnqueueReport = await orch.build_queue_from_file(links)
    else:
        report = await orch.build_queue_from_spreadsheet()
    print(f"Queue updated: {report.added} added, {report.skipped} already present")
    return 0


async def cmd_run(orch: Orchestrator, *, batch: bool, url: str | None) -> int:
    if url is not None:
        job = await orch.run_single(url)
        print(f"Status: {job.status}")
        if job.json_result:
            print(f"Result: {job.json_result}")
        if job.erro:
            print(f"Error: {job.erro}", file=sys.stderr)
    else:
        report: RunReport = await orch.run(batch=batch)
        print(
            f"Done — gravado: {report.gravado}, revisão: {report.revisao}, "
            f"erro: {report.erro}, total: {report.total}"
        )
    return 0


async def cmd_requeue(store: JobStore, *, status: str, error: str | None, url: str | None) -> int:
    n = await store.requeue(status=status, error_contains=error, url_contains=url)
    print(f"{n} job(s) back in the queue. Run: python main.py run --batch")
    return 0


async def cmd_status(store: JobStore) -> int:
    summary = await store.summary()
    if not summary:
        print("Queue is empty.")
        return 0
    for status, count in sorted(summary.items()):
        print(f"  {status}: {count}")
    return 0


def _wire_deps(settings: Settings) -> tuple[JobStore, Orchestrator]:
    store = JobStore(settings.db_path)
    scraper = Scraper(settings)
    extractor = Extractor(settings)
    complementer = Complementer(settings)
    writer = Writer(settings)
    orch = Orchestrator(settings, store, scraper, extractor, complementer, writer)
    return store, orch


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    store, orch = _wire_deps(settings)

    async def _run() -> int:
        await store.init()
        try:
            if args.command == "queue":
                return await cmd_queue(orch, Path(args.links) if args.links else None)
            elif args.command == "run":
                return await cmd_run(orch, batch=args.batch, url=args.url)
            elif args.command == "requeue":
                return await cmd_requeue(store, status=args.status, error=args.error, url=args.url)
            else:  # status
                return await cmd_status(store)
        finally:
            await store.close()

    return asyncio.run(_run())


if __name__ == "__main__":
    sys.exit(main())
