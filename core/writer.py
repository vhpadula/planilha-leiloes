import re
import shutil
import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import openpyxl
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter

from config.settings import FIRST_DATA_COL, LOW_CONFIDENCE_COLOR, ROW_MAP, Settings
from core.complement import ComplementData
from core.validator import LeilaoData, low_confidence_fields

# Maps each aba + row to the human-readable column-C label (drift guard).
_COL_C_LABELS: dict[str, dict[int, str]] = {
    "Judiciais": {
        3:  "Endereço",
        4:  "Apartamento",
        5:  "Bairro",
        6:  "Área (útil)",
        7:  "Matrícula",
        8:  "Contribuinte",
        10: "Data 2ª Praça",
        11: "Valor em 2ª Praça",
        13: "Processo",
        14: "Valor m2 (5º andar)",
        15: "IPTU",
        16: "Condomínio",
    },
    "Extrajudiciais": {
        2:  "Endereço",
        3:  "Apartamento",
        4:  "Bairro",
        5:  "Área (útil)",
        6:  "Matrícula",
        7:  "Contribuinte",
        9:  "Data 2ª Praça",
        10: "Valor em 2ª Praça",
        12: "Banco",
        13: "Valor m2 (5º andar)",
        14: "IPTU",
        15: "Condomínio",
    },
}

logger = logging.getLogger(__name__)

_COMPLEMENT_FIELDS = frozenset({"valor_m2", "iptu", "condominio"})
_FLOAT_FIELDS = frozenset({"area_util", "valor_2a_praca", "valor_m2", "iptu", "condominio"})
# Written as a whole number when the text is only digits without a leading zero
# ("40802", "124"); otherwise kept as text ("901A", "06", "86.250 / 86.251").
_INT_FIELDS = frozenset({"matricula", "apartamento"})
_PLAIN_INT = re.compile(r"^[1-9]\d{0,11}$")


def _to_cell(field_key: str, value: object) -> object:
    """Value as written to the sheet."""
    if field_key in _FLOAT_FIELDS:
        return float(value)
    if field_key in _INT_FIELDS and isinstance(value, str) and _PLAIN_INT.match(value.strip()):
        return int(value.strip())
    return value


@dataclass
class WriteResult:
    aba: str
    col_idx: int
    flagged_fields: list[str]
    # True when the URL was already in the sheet and its existing column was filled in.
    matched_existing: bool = False
    # Fields left untouched because the cell already had a value: {field: (existing, extracted)}.
    skipped_fields: dict[str, tuple[object, object]] = field(default_factory=dict)


@dataclass
class FieldChange:
    field: str
    cell: str          # e.g. "G10"
    old: object        # value currently in the cell
    new: object        # value from the new extraction
    action: str        # "update" | "fill" | "kept_hand" | "same"


@dataclass
class RefreshResult:
    aba: str
    col_idx: int
    changes: list[FieldChange]

    @property
    def applied(self) -> list[FieldChange]:
        return [c for c in self.changes if c.action in ("update", "fill")]


def _cell_key(field_key: str, value: object) -> object:
    """Comparable form of a value as the writer stores it / openpyxl reads it back."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if field_key in _FLOAT_FIELDS:
        try:
            return round(float(value), 2)
        except (TypeError, ValueError):
            pass
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


class StructureMismatch(RuntimeError):
    pass


class CellOccupied(RuntimeError):
    pass


class Writer:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._wb: openpyxl.Workbook | None = None
        self._backed_up = False
        # url -> (aba, col) of the leftmost column whose endereço links to that url
        self._url_index: dict[str, tuple[str, int]] = {}

    def open(self, *, backup: bool = True) -> None:
        path = self._settings.planilha_path
        if not path.exists():
            raise FileNotFoundError(f"Planilha not found: {path}")
        self._wb = openpyxl.load_workbook(path)
        if backup:
            self._backup_once(path)
        self._build_url_index()

    def _backup_once(self, path: Path) -> None:
        if self._backed_up:
            return
        # One backup per run (timestamped) so a later run never overwrites an earlier backup.
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = path.parent / f"leiloes_backup_{stamp}.xlsx"
        shutil.copy2(path, backup_path)
        self.backup_path = backup_path
        self._backed_up = True

    @staticmethod
    def _norm_url(url: str) -> str:
        return re.sub(r"\s+", "", url)

    def _build_url_index(self) -> None:
        """Index every endereço hyperlink in both abas.

        On duplicates the lowest column index wins (across abas): appended columns always
        land to the right, so the leftmost one is the original, hand-entered column.
        """
        assert self._wb is not None
        self._url_index = {}
        for aba, cfg in ROW_MAP.items():
            if aba not in self._wb.sheetnames:
                continue
            ws = self._wb[aba]
            row = cfg["fields"]["endereco"]
            for col in range(FIRST_DATA_COL, ws.max_column + 1):
                cell = ws.cell(row=row, column=col)
                if cell.hyperlink is not None and cell.hyperlink.target:
                    key = self._norm_url(cell.hyperlink.target)
                    prev = self._url_index.get(key)
                    if prev is None or col < prev[1]:
                        self._url_index[key] = (aba, col)

    def find_column(self, url: str) -> tuple[str, int] | None:
        """Return (aba, col) of the existing column for this auction url, if any."""
        return self._url_index.get(self._norm_url(url))

    def verify_structure(self, aba: str) -> None:
        if self._wb is None:
            raise RuntimeError("Writer not opened")
        ws = self._wb[aba]
        for row, expected_label in _COL_C_LABELS[aba].items():
            actual = ws.cell(row=row, column=3).value
            actual_str = str(actual).strip() if actual is not None else ""
            if actual_str != expected_label:
                raise StructureMismatch(
                    f"Aba '{aba}' row {row} col C: expected {expected_label!r}, got {actual_str!r}"
                )

    def next_empty_column(self, aba: str) -> int:
        if self._wb is None:
            raise RuntimeError("Writer not opened")
        ws = self._wb[aba]
        cfg = ROW_MAP[aba]
        start_row = cfg["start_data_row"]
        max_row = cfg["max_write_row"]
        col = FIRST_DATA_COL
        while True:
            if all(ws.cell(row=r, column=col).value is None for r in range(start_row, max_row + 1)):
                return col
            col += 1

    def write_imovel(
        self,
        data: LeilaoData,
        complement: ComplementData,
        url: str,
        *,
        overwrite: bool = False,
    ) -> WriteResult:
        if self._wb is None:
            raise RuntimeError("Writer not opened")

        existing = self.find_column(url)
        if existing is not None:
            # The link is already in the sheet (usually typed by hand): fill that column,
            # in whichever aba it lives, and only its empty cells.
            aba, col = existing
        else:
            aba = "Judiciais" if data.tipo == "judicial" else "Extrajudiciais"
        self.verify_structure(aba)
        if existing is None:
            col = self.next_empty_column(aba)
        ws = self._wb[aba]
        max_row = ROW_MAP[aba]["max_write_row"]
        fields_map = ROW_MAP[aba]["fields"]
        low_conf = low_confidence_fields(data)
        yellow = PatternFill(fill_type="solid", fgColor=LOW_CONFIDENCE_COLOR)
        flagged: list[str] = []
        skipped: dict[str, tuple[object, object]] = {}

        for field_key, row in fields_map.items():
            assert row <= max_row, f"ROW_MAP has row {row} > max_write_row {max_row}"

            value = (
                getattr(complement, field_key, None)
                if field_key in _COMPLEMENT_FIELDS
                else getattr(data, field_key, None)
            )
            if value is None:
                continue

            cell = ws.cell(row=row, column=col)

            if not overwrite and cell.value is not None:
                if existing is None:
                    raise CellOccupied(
                        f"Cell {get_column_letter(col)}{row} in '{aba}' is already occupied"
                    )
                skipped[field_key] = (cell.value, value)
                continue

            cell.value = _to_cell(field_key, value)

            if field_key == "endereco":
                cell.hyperlink = url

            if field_key in low_conf:
                cell.fill = yellow
                flagged.append(field_key)

        if existing is None:
            self._url_index[self._norm_url(url)] = (aba, col)

        for f, (old, new) in skipped.items():
            if _cell_key(f, old) != _cell_key(f, new):
                logger.info(
                    "%s!%s%d kept existing %s=%r (extracted %r)",
                    aba, get_column_letter(col), fields_map[f], f, old, new,
                )

        self.save()
        return WriteResult(
            aba=aba,
            col_idx=col,
            flagged_fields=flagged,
            matched_existing=existing is not None,
            skipped_fields=skipped,
        )

    def refresh_imovel(
        self,
        old: LeilaoData,
        new: LeilaoData,
        url: str,
        *,
        dry_run: bool = False,
        old_raw: dict | None = None,
    ) -> RefreshResult | None:
        """Update a column already written for `url` with a newer extraction.

        A cell is replaced only when it still holds exactly what the script wrote
        before (== `old`, or the un-normalized `old_raw` JSON values written by older
        versions), so hand-entered or hand-corrected values are never touched.
        A cell with the right value in the wrong form (text "124" vs number 124) is
        rewritten. Empty cells are filled. Complement rows are not handled.
        Returns None when the url is not in the sheet.
        """
        if self._wb is None:
            raise RuntimeError("Writer not opened")
        loc = self.find_column(url)
        if loc is None:
            return None
        aba, col = loc
        self.verify_structure(aba)
        ws = self._wb[aba]
        low_conf = low_confidence_fields(new)
        yellow = PatternFill(fill_type="solid", fgColor=LOW_CONFIDENCE_COLOR)
        changes: list[FieldChange] = []

        for field_key, row in ROW_MAP[aba]["fields"].items():
            if field_key in _COMPLEMENT_FIELDS:
                continue
            new_v = getattr(new, field_key, None)
            if new_v is None:
                continue  # never blank a cell because the new extraction missed it
            cell = ws.cell(row=row, column=col)
            cur = _cell_key(field_key, cell.value)
            new_k = _cell_key(field_key, new_v)
            ref = f"{get_column_letter(col)}{row}"
            target = _to_cell(field_key, new_v)
            same_type = type(cell.value) is type(target) or field_key not in _INT_FIELDS
            if cur == new_k and same_type:
                changes.append(FieldChange(field_key, ref, cell.value, new_v, "same"))
                continue
            script_values = {_cell_key(field_key, getattr(old, field_key, None))}
            if old_raw is not None:
                script_values.add(_cell_key(field_key, old_raw.get(field_key)))
            script_values.discard(None)
            if cur is None:
                action = "fill"
            elif cur == new_k or cur in script_values:
                action = "update"
            else:
                changes.append(FieldChange(field_key, ref, cell.value, new_v, "kept_hand"))
                continue
            changes.append(FieldChange(field_key, ref, cell.value, new_v, action))
            if dry_run:
                continue
            cell.value = _to_cell(field_key, new_v)
            if field_key == "endereco" and cell.hyperlink is None:
                cell.hyperlink = url
            if field_key in low_conf:
                cell.fill = yellow
            elif cell.fill is not None and str(cell.fill.fgColor.rgb).upper().endswith(LOW_CONFIDENCE_COLOR):
                cell.fill = PatternFill(fill_type=None)

        result = RefreshResult(aba=aba, col_idx=col, changes=changes)
        if result.applied and not dry_run:
            self.save()
        return result

    def save(self) -> None:
        if self._wb is None:
            raise RuntimeError("Writer not opened")
        self._wb.save(self._settings.planilha_path)

    def close(self) -> None:
        self._wb = None
