"""Merge duplicate columns (same auction link) back into the leftmost column.

Earlier versions of the writer appended a new column for every processed link,
even when the link was already in the sheet. This script, for each link that
appears in more than one column (in either aba):

  * copies values from the duplicate into the leftmost column's EMPTY cells
    (hand-entered values are never overwritten — differences are reported);
  * clears the duplicate column's script rows (value, hyperlink, yellow fill).
    Formula rows below max_write_row are never touched.

Dry-run by default. Use --apply to write (a timestamped backup is made first).

    python scripts/merge_duplicates.py            # report only
    python scripts/merge_duplicates.py --apply    # merge and save
"""
import argparse
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

import openpyxl
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

from config.settings import FIRST_DATA_COL, LOW_CONFIDENCE_COLOR, ROW_MAP  # noqa: E402


def _is_yellow(cell) -> bool:
    rgb = cell.fill.fgColor.rgb if cell.fill and cell.fill.fgColor else None
    return isinstance(rgb, str) and rgb.upper().endswith(LOW_CONFIDENCE_COLOR.upper())


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 0.005
    return str(a).strip() == str(b).strip()


def _columns_by_url(wb):
    """url -> list of (aba, col) in sheet order (Judiciais first, then left to right)."""
    out: dict[str, list[tuple[str, int]]] = {}
    for aba, cfg in ROW_MAP.items():
        ws = wb[aba]
        row = cfg["fields"]["endereco"]
        for col in range(FIRST_DATA_COL, ws.max_column + 1):
            h = ws.cell(row=row, column=col).hyperlink
            if h is not None and h.target:
                out.setdefault(re.sub(r"\s+", "", h.target), []).append((aba, col))
    return out


def merge(path: Path, apply: bool) -> int:
    wb = openpyxl.load_workbook(path)
    # Lowest column index (across abas) is the original: appended columns land to the right.
    groups = {
        u: sorted(locs, key=lambda loc: loc[1])
        for u, locs in _columns_by_url(wb).items()
        if len(locs) > 1
    }
    if not groups:
        print("No duplicate links found.")
        return 0

    filled = conflicts = cleared = 0
    for url, locs in groups.items():
        (t_aba, t_col), dups = locs[0], locs[1:]
        t_ws, t_fields = wb[t_aba], ROW_MAP[t_aba]["fields"]
        planned: dict[str, object] = {}  # target fields filled so far (also tracks dry runs)
        print(f"\n{t_aba}!{get_column_letter(t_col)}  <- "
              + ", ".join(f"{a}!{get_column_letter(c)}" for a, c in dups)
              + f"\n  {url[:90]}")
        for d_aba, d_col in dups:
            d_ws, d_cfg = wb[d_aba], ROW_MAP[d_aba]
            # The writer always fills bairro (the validator requires it). A duplicate without
            # bairro was typed by hand (e.g. a second scenario for the same lot): leave it alone.
            if d_ws.cell(row=d_cfg["fields"]["bairro"], column=d_col).value is None:
                print(f"    skip {d_aba}!{get_column_letter(d_col)}: no bairro, looks hand-entered")
                continue
            for fname, d_row in d_cfg["fields"].items():
                src = d_ws.cell(row=d_row, column=d_col)
                if src.value is None or fname not in t_fields:
                    continue
                dst = t_ws.cell(row=t_fields[fname], column=t_col)
                current = dst.value if dst.value is not None else planned.get(fname)
                if current is None:
                    planned[fname] = src.value
                    print(f"    + {fname:15} {src.value!r}")
                    filled += 1
                    if apply:
                        dst.value = src.value
                        if dst.number_format == "General" and src.number_format != "General":
                            dst.number_format = src.number_format
                        if _is_yellow(src):
                            dst.fill = PatternFill(fill_type="solid", fgColor=LOW_CONFIDENCE_COLOR)
                elif not _same(current, src.value):
                    print(f"    ≠ {fname:15} kept {current!r}  (duplicate had {src.value!r})")
                    conflicts += 1
            # clear the duplicate column's script rows only
            for r in range(d_cfg["start_data_row"], d_cfg["max_write_row"] + 1):
                c = d_ws.cell(row=r, column=d_col)
                if apply:
                    c.value = None
                    c.hyperlink = None
                    if _is_yellow(c):
                        c.fill = PatternFill(fill_type=None)
            cleared += 1

    print(f"\n{len(groups)} links duplicated, {cleared} duplicate columns, "
          f"{filled} empty cells filled, {conflicts} differences kept as-is.")
    if not apply:
        print("Dry run — nothing changed. Re-run with --apply to merge.")
        return 0

    backup = path.parent / f"leiloes_backup_{datetime.now():%Y%m%d_%H%M%S}_pre_merge.xlsx"
    shutil.copy2(path, backup)
    wb.save(path)
    print(f"Saved {path} (backup: {backup.name})")
    return 0


def main() -> int:
    import os

    load_dotenv()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    p.add_argument("--planilha", default=os.environ.get("PLANILHA_PATH", "./Possíveis_Leilões.xlsx"))
    args = p.parse_args()
    return merge(Path(args.planilha), args.apply)


if __name__ == "__main__":
    sys.exit(main())
