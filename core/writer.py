import shutil
from dataclasses import dataclass
from datetime import datetime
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

_COMPLEMENT_FIELDS = frozenset({"valor_m2", "iptu", "condominio"})
_FLOAT_FIELDS = frozenset({"area_util", "valor_2a_praca", "valor_m2", "iptu", "condominio"})


@dataclass
class WriteResult:
    aba: str
    col_idx: int
    flagged_fields: list[str]


class StructureMismatch(RuntimeError):
    pass


class CellOccupied(RuntimeError):
    pass


class Writer:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._wb: openpyxl.Workbook | None = None
        self._backed_up = False

    def open(self) -> None:
        path = self._settings.planilha_path
        if not path.exists():
            raise FileNotFoundError(f"Planilha not found: {path}")
        self._wb = openpyxl.load_workbook(path)
        self._backup_once(path)

    def _backup_once(self, path: Path) -> None:
        if self._backed_up:
            return
        today = datetime.now().strftime("%Y%m%d")
        backup_path = path.parent / f"leiloes_backup_{today}.xlsx"
        shutil.copy2(path, backup_path)
        self._backed_up = True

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

        aba = "Judiciais" if data.tipo == "judicial" else "Extrajudiciais"
        self.verify_structure(aba)
        col = self.next_empty_column(aba)
        ws = self._wb[aba]
        max_row = ROW_MAP[aba]["max_write_row"]
        fields_map = ROW_MAP[aba]["fields"]
        low_conf = low_confidence_fields(data)
        yellow = PatternFill(fill_type="solid", fgColor=LOW_CONFIDENCE_COLOR)
        flagged: list[str] = []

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
                raise CellOccupied(
                    f"Cell {get_column_letter(col)}{row} in '{aba}' is already occupied"
                )

            cell.value = float(value) if field_key in _FLOAT_FIELDS else value

            if field_key == "endereco":
                cell.hyperlink = url

            if field_key in low_conf:
                cell.fill = yellow
                flagged.append(field_key)

        self.save()
        return WriteResult(aba=aba, col_idx=col, flagged_fields=flagged)

    def save(self) -> None:
        if self._wb is None:
            raise RuntimeError("Writer not opened")
        self._wb.save(self._settings.planilha_path)

    def close(self) -> None:
        self._wb = None
