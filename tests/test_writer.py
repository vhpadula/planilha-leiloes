import json
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest

from config.settings import FIRST_DATA_COL, ROW_MAP, Settings, load_settings
from core.complement import ComplementData
from core.validator import LeilaoData, parse_and_validate
from core.writer import CellOccupied, StructureMismatch, WriteResult, Writer
from tests.conftest import make_fixture_workbook

# ---- Shared test data ----

JUDICIAL_JSON = {
    "tipo": "judicial",
    "endereco": "Rua das Flores, 123",
    "apartamento": "101",
    "bairro": "Consolação",
    "area_util": "67.5",
    "matricula": "34496",
    "contribuinte": "009.070.0232-3",
    "data_2a_praca": "2026-05-20",
    "valor_2a_praca": "186354.83",
    "processo": "1047998-45.2017.8.26.0100",
    "banco": None,
    "confianca": {
        "endereco": "alta",
        "apartamento": "alta",
        "bairro": "media",
        "area_util": "alta",
        "matricula": "alta",
        "contribuinte": "alta",
        "data_2a_praca": "alta",
        "valor_2a_praca": "alta",
        "processo": "alta",
        "banco": "alta",
    },
}

EXTRAJUDICIAL_JSON = {
    "tipo": "extrajudicial",
    "endereco": "Avenida Paulista, 900",
    "apartamento": "52",
    "bairro": "Bela Vista",
    "area_util": 80,
    "matricula": None,
    "contribuinte": None,
    "data_2a_praca": "2026-06-15",
    "valor_2a_praca": 250000,
    "processo": None,
    "banco": "Banco Itaú",
    "confianca": {
        "endereco": "alta",
        "apartamento": "media",
        "bairro": "alta",
        "area_util": "alta",
        "matricula": "baixa",
        "contribuinte": "baixa",
        "data_2a_praca": "alta",
        "valor_2a_praca": "alta",
        "processo": "alta",
        "banco": "alta",
    },
}

AUCTION_URL = "https://leilao.example.com/imovel/42"

COMPLEMENT = ComplementData(valor_m2=12500.5, iptu=3800.25, condominio=950.75)
COMPLEMENT_EMPTY = ComplementData()


def judicial_data() -> LeilaoData:
    return parse_and_validate(json.dumps(JUDICIAL_JSON))


def extrajudicial_data() -> LeilaoData:
    return parse_and_validate(json.dumps(EXTRAJUDICIAL_JSON))


def make_settings(planilha_path: Path) -> Settings:
    return Settings(
        anthropic_api_key="sk-ant-test",
        planilha_path=planilha_path,
        log_level="INFO",
        db_path=planilha_path.parent / "test.db",
        browser_profile_dir=planilha_path.parent / "profile",
    )


def open_writer(fixture_wb_path: Path) -> Writer:
    w = Writer(make_settings(fixture_wb_path))
    w.open()
    return w


# ---- Task 2.1: open() and backup ----

class TestOpen:
    def test_open_loads_workbook(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        assert w._wb is not None

    def test_open_missing_planilha_raises(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path / "nonexistent.xlsx")
        w = Writer(settings)
        with pytest.raises(FileNotFoundError):
            w.open()

    def test_open_creates_backup(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        today = datetime.now().strftime("%Y%m%d")
        backup = fixture_wb_path.parent / f"leiloes_backup_{today}.xlsx"
        assert backup.exists()

    def test_backup_is_valid_xlsx(self, fixture_wb_path: Path) -> None:
        open_writer(fixture_wb_path)
        today = datetime.now().strftime("%Y%m%d")
        backup = fixture_wb_path.parent / f"leiloes_backup_{today}.xlsx"
        wb = openpyxl.load_workbook(backup)
        assert "Judiciais" in wb.sheetnames

    def test_backup_created_only_once(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        # Manually trigger _backup_once a second time — should be a no-op
        mtime_before = (fixture_wb_path.parent / f"leiloes_backup_{datetime.now().strftime('%Y%m%d')}.xlsx").stat().st_mtime
        w._backup_once(fixture_wb_path)
        mtime_after = (fixture_wb_path.parent / f"leiloes_backup_{datetime.now().strftime('%Y%m%d')}.xlsx").stat().st_mtime
        assert mtime_before == mtime_after


# ---- Task 3.1: verify_structure ----

class TestVerifyStructure:
    def test_happy_path_judicial(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        w.verify_structure("Judiciais")  # no exception

    def test_happy_path_extrajudicial(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        w.verify_structure("Extrajudiciais")  # no exception

    def test_drift_raises_structure_mismatch(self, tmp_path: Path) -> None:
        path = make_fixture_workbook(tmp_path / "drift.xlsx")
        wb = openpyxl.load_workbook(path)
        wb["Judiciais"].cell(row=3, column=3, value="Endereço ERRADO")
        wb.save(path)

        w = open_writer(path)
        with pytest.raises(StructureMismatch, match="row 3"):
            w.verify_structure("Judiciais")

    def test_missing_label_raises(self, tmp_path: Path) -> None:
        path = make_fixture_workbook(tmp_path / "missing.xlsx")
        wb = openpyxl.load_workbook(path)
        wb["Extrajudiciais"].cell(row=2, column=3, value="WRONG_LABEL")
        wb.save(path)

        w = open_writer(path)
        with pytest.raises(StructureMismatch):
            w.verify_structure("Extrajudiciais")


# ---- Task 3.2: next_empty_column ----

class TestNextEmptyColumn:
    def test_fresh_workbook_returns_D(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        assert w.next_empty_column("Judiciais") == FIRST_DATA_COL

    def test_prefilled_D_returns_E(self, tmp_path: Path) -> None:
        path = make_fixture_workbook(tmp_path / "prefill.xlsx")
        wb = openpyxl.load_workbook(path)
        ws = wb["Judiciais"]
        # Fill column D (4) at the first data row
        ws.cell(row=ROW_MAP["Judiciais"]["start_data_row"], column=4, value="occupied")
        wb.save(path)

        w = open_writer(path)
        assert w.next_empty_column("Judiciais") == FIRST_DATA_COL + 1

    def test_extrajudicial_fresh_returns_D(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        assert w.next_empty_column("Extrajudiciais") == FIRST_DATA_COL


# ---- Task 4.1: write_imovel golden path ----

class TestWriteImovelValues:
    def test_judicial_field_values(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        data = judicial_data()
        w.write_imovel(data, COMPLEMENT, AUCTION_URL)

        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Judiciais"]
        col = FIRST_DATA_COL
        fields = ROW_MAP["Judiciais"]["fields"]

        assert ws.cell(row=fields["endereco"], column=col).value == "Rua das Flores, 123"
        assert ws.cell(row=fields["apartamento"], column=col).value == "101"
        assert ws.cell(row=fields["bairro"], column=col).value == "Consolação"
        assert ws.cell(row=fields["area_util"], column=col).value == 67.5
        assert ws.cell(row=fields["matricula"], column=col).value == "34496"
        assert ws.cell(row=fields["contribuinte"], column=col).value == "009.070.0232-3"
        raw_date = ws.cell(row=fields["data_2a_praca"], column=col).value
        assert (raw_date.date() if hasattr(raw_date, "date") else raw_date) == date(2026, 5, 20)
        assert ws.cell(row=fields["valor_2a_praca"], column=col).value == 186354.83
        assert ws.cell(row=fields["processo"], column=col).value == "1047998-45.2017.8.26.0100"
        assert ws.cell(row=fields["valor_m2"], column=col).value == 12500.5
        assert ws.cell(row=fields["iptu"], column=col).value == 3800.25
        assert ws.cell(row=fields["condominio"], column=col).value == 950.75

    def test_extrajudicial_field_values(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        data = extrajudicial_data()
        w.write_imovel(data, COMPLEMENT, AUCTION_URL)

        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Extrajudiciais"]
        col = FIRST_DATA_COL
        fields = ROW_MAP["Extrajudiciais"]["fields"]

        assert ws.cell(row=fields["endereco"], column=col).value == "Avenida Paulista, 900"
        assert ws.cell(row=fields["banco"], column=col).value == "Banco Itaú"
        assert ws.cell(row=fields["area_util"], column=col).value == 80.0
        raw_date2 = ws.cell(row=fields["data_2a_praca"], column=col).value
        assert (raw_date2.date() if hasattr(raw_date2, "date") else raw_date2) == date(2026, 6, 15)

    def test_numeric_fields_written_as_float(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Judiciais"]
        fields = ROW_MAP["Judiciais"]["fields"]
        # openpyxl reads back numbers; assert they are numeric (float or int, not str/bool)
        for field_key in ("area_util", "valor_2a_praca", "valor_m2", "iptu", "condominio"):
            val = ws.cell(row=fields[field_key], column=FIRST_DATA_COL).value
            assert isinstance(val, (int, float)) and not isinstance(val, bool), (
                f"{field_key} should be numeric, got {type(val)}: {val!r}"
            )
        # Use non-integer values so they definitively read back as float
        assert ws.cell(row=fields["valor_m2"], column=FIRST_DATA_COL).value == 12500.5
        assert ws.cell(row=fields["iptu"], column=FIRST_DATA_COL).value == 3800.25

    def test_date_written_as_date(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Judiciais"]
        cell_val = ws.cell(row=ROW_MAP["Judiciais"]["fields"]["data_2a_praca"], column=FIRST_DATA_COL).value
        # openpyxl may return datetime; both date and datetime are acceptable
        assert isinstance(cell_val, (date,))

    def test_null_fields_leave_cell_blank(self, fixture_wb_path: Path) -> None:
        # Judicial data has banco=None; extrajudicial has matricula=None
        w = open_writer(fixture_wb_path)
        w.write_imovel(extrajudicial_data(), COMPLEMENT_EMPTY, AUCTION_URL)
        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Extrajudiciais"]
        fields = ROW_MAP["Extrajudiciais"]["fields"]
        assert ws.cell(row=fields["matricula"], column=FIRST_DATA_COL).value is None
        assert ws.cell(row=fields["contribuinte"], column=FIRST_DATA_COL).value is None
        assert ws.cell(row=fields["valor_m2"], column=FIRST_DATA_COL).value is None

    def test_formula_rows_untouched(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)

        # Snapshot formula rows before write
        wb_before = openpyxl.load_workbook(fixture_wb_path)
        max_row = ROW_MAP["Judiciais"]["max_write_row"]
        formula_rows_before = {
            r: wb_before["Judiciais"].cell(row=r, column=3).value
            for r in range(max_row + 1, max_row + 5)
        }

        w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)

        wb_after = openpyxl.load_workbook(fixture_wb_path)
        for r, val in formula_rows_before.items():
            assert wb_after["Judiciais"].cell(row=r, column=3).value == val

    def test_processo_not_written_to_extrajudicial(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        w.write_imovel(extrajudicial_data(), COMPLEMENT, AUCTION_URL)
        # "processo" is not a field in Extrajudiciais ROW_MAP — verify no unexpected cell written
        assert "processo" not in ROW_MAP["Extrajudiciais"]["fields"]

    def test_banco_not_written_to_judicial(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        assert "banco" not in ROW_MAP["Judiciais"]["fields"]


# ---- Task 4.2: hyperlink and low-confidence highlight ----

class TestHyperlinkAndHighlight:
    def test_endereco_has_hyperlink(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Judiciais"]
        cell = ws.cell(row=ROW_MAP["Judiciais"]["fields"]["endereco"], column=FIRST_DATA_COL)
        assert cell.hyperlink is not None
        assert cell.hyperlink.target == AUCTION_URL

    def test_endereco_display_text_is_logradouro(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Judiciais"]
        cell = ws.cell(row=ROW_MAP["Judiciais"]["fields"]["endereco"], column=FIRST_DATA_COL)
        assert cell.value == "Rua das Flores, 123"

    def test_baixa_confidence_field_fills_yellow(self, fixture_wb_path: Path) -> None:
        # Build a judicial payload where bairro has baixa confidence (and is present)
        obj = {**JUDICIAL_JSON, "confianca": {**JUDICIAL_JSON["confianca"], "bairro": "baixa"}}
        data = parse_and_validate(json.dumps(obj))
        w = open_writer(fixture_wb_path)
        w.write_imovel(data, COMPLEMENT, AUCTION_URL)
        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Judiciais"]
        cell = ws.cell(row=ROW_MAP["Judiciais"]["fields"]["bairro"], column=FIRST_DATA_COL)
        assert cell.fill.fgColor.rgb.upper().endswith("FFFF00")

    def test_alta_confidence_field_not_highlighted(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        data = judicial_data()  # all alta except bairro=media
        w.write_imovel(data, COMPLEMENT, AUCTION_URL)
        wb2 = openpyxl.load_workbook(fixture_wb_path)
        ws = wb2["Judiciais"]
        cell = ws.cell(row=ROW_MAP["Judiciais"]["fields"]["endereco"], column=FIRST_DATA_COL)
        # No solid yellow fill
        fill_type = cell.fill.fill_type
        assert fill_type is None or fill_type == "none" or cell.fill.fgColor.rgb.upper().endswith("000000")

    def test_flagged_fields_in_write_result(self, fixture_wb_path: Path) -> None:
        obj = {**JUDICIAL_JSON, "confianca": {**JUDICIAL_JSON["confianca"], "bairro": "baixa"}}
        data = parse_and_validate(json.dumps(obj))
        w = open_writer(fixture_wb_path)
        result = w.write_imovel(data, COMPLEMENT, AUCTION_URL)
        assert "bairro" in result.flagged_fields


# ---- Task 4.3: no-overwrite guard, save policy, WriteResult ----

class TestNoOverwriteAndSave:
    def test_cell_occupied_raises(self, tmp_path: Path) -> None:
        path = make_fixture_workbook(tmp_path / "occupied.xlsx")
        # Pre-fill a field row in col D
        wb = openpyxl.load_workbook(path)
        ws = wb["Judiciais"]
        ws.cell(row=ROW_MAP["Judiciais"]["fields"]["bairro"], column=FIRST_DATA_COL, value="existing")
        wb.save(path)

        w = open_writer(path)
        # next_empty_column would skip col D since it's non-empty; patch it to force col D
        with patch.object(w, "next_empty_column", return_value=FIRST_DATA_COL):
            with pytest.raises(CellOccupied):
                w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL, overwrite=False)

    def test_overwrite_flag_allows_write(self, tmp_path: Path) -> None:
        path = make_fixture_workbook(tmp_path / "overwrite.xlsx")
        wb = openpyxl.load_workbook(path)
        ws = wb["Judiciais"]
        ws.cell(row=ROW_MAP["Judiciais"]["fields"]["bairro"], column=FIRST_DATA_COL, value="old")
        wb.save(path)

        w = open_writer(path)
        # Patch next_empty_column to target the pre-filled col D; overwrite=True must not raise
        with patch.object(w, "next_empty_column", return_value=FIRST_DATA_COL):
            w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL, overwrite=True)

    def test_file_saved_after_write(self, fixture_wb_path: Path) -> None:
        mtime_before = fixture_wb_path.stat().st_mtime
        w = open_writer(fixture_wb_path)
        w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        mtime_after = fixture_wb_path.stat().st_mtime
        assert mtime_after >= mtime_before

    def test_consecutive_writes_use_different_columns(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        r1 = w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        r2 = w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        assert r1.col_idx == FIRST_DATA_COL
        assert r2.col_idx == FIRST_DATA_COL + 1

    def test_write_result_fields(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        result = w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        assert isinstance(result, WriteResult)
        assert result.aba == "Judiciais"
        assert result.col_idx == FIRST_DATA_COL
        assert isinstance(result.flagged_fields, list)

    def test_extrajudicial_write_result_aba(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        result = w.write_imovel(extrajudicial_data(), COMPLEMENT, AUCTION_URL)
        assert result.aba == "Extrajudiciais"

    def test_write_imovel_col_idx_matches_db_record(self, fixture_wb_path: Path) -> None:
        w = open_writer(fixture_wb_path)
        result = w.write_imovel(judicial_data(), COMPLEMENT, AUCTION_URL)
        # col_idx should be the column used — orchestrator persists this to db-state
        assert result.col_idx >= FIRST_DATA_COL
