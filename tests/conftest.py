from pathlib import Path

import openpyxl
import pytest

from config.settings import ROW_MAP

# Column C labels exactly as they appear in the real spreadsheet
_LABEL_TEXT: dict[str, dict[int, str]] = {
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


def make_fixture_workbook(path: Path) -> Path:
    """Build a minimal .xlsx with correct col-C labels and dummy formula rows below max_write_row."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    for aba, labels in _LABEL_TEXT.items():
        ws = wb.create_sheet(aba)
        for row, label in labels.items():
            ws.cell(row=row, column=3, value=label)
        max_row = ROW_MAP[aba]["max_write_row"]
        for r in range(max_row + 1, max_row + 5):
            ws.cell(row=r, column=3, value=f"=SUM(D{r}:Z{r})")

    wb.save(path)
    return path


@pytest.fixture
def fixture_wb_path(tmp_path: Path) -> Path:
    return make_fixture_workbook(tmp_path / "test_leiloes.xlsx")
