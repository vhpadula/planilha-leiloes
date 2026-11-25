"""Fill valor m² / IPTU / condomínio for jobs already written (status 'gravado').

Re-uses the extraction saved in the jobs table (no re-scrape, no Claude call) and runs
only the QuintoAndar lookup. Only EMPTY cells are filled (hand-entered values are kept).

Dry-run by default. Use --apply to write (the writer makes a timestamped backup).

    python scripts/backfill_complement.py             # show what would be filled
    python scripts/backfill_complement.py --apply     # write it
    python scripts/backfill_complement.py --limit 3   # try a few first
"""
import argparse
import asyncio
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from openpyxl.utils import get_column_letter  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

from config.settings import LOCALE, USER_AGENT, load_settings  # noqa: E402
from core.complement import Complementer  # noqa: E402
from core.validator import parse_and_validate  # noqa: E402
from core.writer import Writer  # noqa: E402


async def run(apply: bool, limit: int | None) -> int:
    settings = load_settings()
    con = sqlite3.connect(settings.db_path)
    rows = con.execute(
        "SELECT url, json_result FROM jobs WHERE status = 'gravado' AND json_result IS NOT NULL ORDER BY id"
    ).fetchall()
    if limit:
        rows = rows[:limit]
    print(f"{len(rows)} written jobs")

    writer = Writer(settings)
    writer.open()
    filled_total = 0
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(locale=LOCALE, user_agent=USER_AGENT)
        comp = Complementer(settings, ctx)
        for i, (url, raw) in enumerate(rows, 1):
            data = parse_and_validate(raw)
            loc = writer.find_column(url)
            where = f"{loc[0]}!{get_column_letter(loc[1])}" if loc else "(not in sheet)"
            c = await comp.enrich(data.endereco, data.bairro, data.area_util, data.apartamento)
            print(f"\n[{i}/{len(rows)}] {where}  {data.endereco} — {data.bairro}")
            for f in ("valor_m2", "iptu", "condominio"):
                print(f"    {f:10} {getattr(c, f)!s:>12}   {c.sources.get(f)}")
            if apply and loc and any(getattr(c, f) is not None for f in ("valor_m2", "iptu", "condominio")):
                res = writer.write_imovel(data, c, url)
                kept = {k for k in res.skipped_fields if k in ("valor_m2", "iptu", "condominio")}
                n = sum(getattr(c, f) is not None for f in ("valor_m2", "iptu", "condominio")) - len(kept)
                filled_total += n
                if kept:
                    print(f"    kept existing: {', '.join(sorted(kept))}")
        await browser.close()

    if apply:
        print(f"\nFilled {filled_total} cells. Backup: {writer.backup_path.name}")
    else:
        print("\nDry run — nothing written. Re-run with --apply to fill the empty cells.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    return asyncio.run(run(args.apply, args.limit))


if __name__ == "__main__":
    sys.exit(main())
