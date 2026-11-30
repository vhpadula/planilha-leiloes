"""Re-extract links already written to the sheet and update stale cells.

For every job with status 'gravado': scrape the page again (real Chrome profile, like
`main.py run`), extract with the current prompt, and compare with the sheet. A cell is
changed only when it still holds exactly what the script wrote last time, so anything
typed or corrected by hand is kept. Empty cells are filled; nothing is ever blanked.
Rows m²/IPTU/condomínio are not touched (see scripts/backfill_complement.py).

A dry run scrapes and calls Claude, then saves the new extractions to
.cache/refresh.json; --apply reuses them (no second scrape/Claude call) unless
--rescrape is given.

    python scripts/refresh_rows.py --limit 3          # dry run on a few links
    python scripts/refresh_rows.py                    # dry run on all written links
    python scripts/refresh_rows.py --apply            # write (timestamped backup first)
    python scripts/refresh_rows.py --only taba --apply
    python scripts/refresh_rows.py --reformat [--apply]   # formatting only, no scraping

Close Chrome on Windows first (the scraper uses your profile) and close Excel before --apply.
"""
import argparse
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from config.settings import load_settings  # noqa: E402
from core.extractor import Extractor  # noqa: E402
from core.scraper import Scraper  # noqa: E402
from core.validator import parse_and_validate  # noqa: E402
from core.writer import Writer  # noqa: E402

CACHE = ROOT / ".cache" / "refresh.json"
SYMBOL = {"update": "~", "fill": "+", "kept_hand": "≠"}


def _load_cache() -> dict[str, str]:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict[str, str]) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


async def _extract_all(settings, jobs, cache, rescrape: bool) -> None:
    """Fill `cache[url] = raw_json` for jobs missing from it (or all, with rescrape)."""
    todo = [url for url, _ in jobs if rescrape or url not in cache]
    if not todo:
        return
    print(f"Scraping + extracting {len(todo)} links (Chrome will open)...")
    extractor = Extractor(settings)
    async with Scraper(settings) as scraper:
        for i, url in enumerate(todo, 1):
            page = await scraper.fetch(url)
            if page.status != "ok" or not page.text:
                print(f"  [{i}/{len(todo)}] {page.status}: {page.block_reason or page.error}  {url[:70]}")
                continue
            res = await extractor.extract_one(url, page.text)
            if res.status != "ok" or not res.raw_json:
                print(f"  [{i}/{len(todo)}] extraction failed: {res.error}  {url[:70]}")
                continue
            cache[url] = res.raw_json
            _save_cache(cache)  # keep progress if interrupted
            print(f"  [{i}/{len(todo)}] ok  {url[:70]}")


async def run(args) -> int:
    settings = load_settings()
    con = sqlite3.connect(settings.db_path)
    jobs = con.execute(
        "SELECT url, json_result FROM jobs WHERE status = 'gravado' AND json_result IS NOT NULL ORDER BY id"
    ).fetchall()
    if args.only:
        jobs = [j for j in jobs if args.only.lower() in j[0].lower()]
    if args.limit:
        jobs = jobs[: args.limit]
    print(f"{len(jobs)} written links selected")

    if args.reformat:
        # No scraping: re-apply the current formatting to the saved extraction.
        cache = {url: raw for url, raw in jobs}
    else:
        cache = _load_cache()
        await _extract_all(settings, jobs, cache, args.rescrape)

    writer = Writer(settings)
    writer.open(backup=args.apply)
    totals = {"update": 0, "fill": 0, "kept_hand": 0}
    for url, old_raw in jobs:
        if url not in cache:
            continue
        try:
            old, new = parse_and_validate(old_raw), parse_and_validate(cache[url])
        except Exception as exc:
            print(f"\n{url[:80]}\n    skipped: new extraction invalid ({str(exc).splitlines()[0]})")
            continue
        res = writer.refresh_imovel(old, new, url, dry_run=not args.apply, old_raw=json.loads(old_raw))
        if res is None:
            print(f"\n{url[:80]}\n    skipped: link not found in the sheet")
            continue
        shown = [c for c in res.changes if c.action != "same"]
        if not shown:
            continue
        print(f"\n{res.aba}  {new.endereco}  ({url[:60]})")
        for c in shown:
            totals[c.action] += 1
            note = "  (kept: differs from what the script wrote)" if c.action == "kept_hand" else ""
            print(f"    {SYMBOL[c.action]} {c.cell:5} {c.field:15} {c.old!r} -> {c.new!r}{note}")
        if args.apply and not args.reformat:
            con.execute("UPDATE jobs SET json_result = ?, updated_at = CURRENT_TIMESTAMP WHERE url = ?",
                        (cache[url], url))
            con.commit()

    print(f"\n{totals['update']} updated (~), {totals['fill']} filled (+), "
          f"{totals['kept_hand']} hand values kept (≠)")
    if args.apply:
        print(f"Saved. Backup: {writer.backup_path.name}")
    else:
        print("Dry run — nothing written. Re-run with --apply (uses the saved extractions).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the changes")
    ap.add_argument("--limit", type=int, help="only the first N written links")
    ap.add_argument("--only", metavar="TEXT", help="only links whose URL contains TEXT (e.g. taba)")
    ap.add_argument("--rescrape", action="store_true", help="ignore saved extractions and scrape again")
    ap.add_argument("--reformat", action="store_true",
                    help="no scraping: only re-apply current formatting (matrícula/apto as numbers, "
                         "expanded address abbreviations) to cells the script wrote")
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
