"""Tests for app/runner.py — the desktop app's run, with browser and Claude faked."""
import asyncio
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest

import app.runner as runner
from config.settings import FIRST_DATA_COL, ROW_MAP
from core.extractor import ExtractionResult
from core.scraper import PageResult
from tests.conftest import make_fixture_workbook
from tests.test_orchestrator import JUDICIAL_RAW

URL_NEW = "https://leilao.example/lote/1"
URL_DONE = "https://leilao.example/lote/2"
URL_GONE = "https://leilao.example/lote/3"


def _sheet(tmp_path: Path) -> Path:
    """Judiciais: D = new link, E = already filled (has bairro), F = removed auction."""
    path = make_fixture_workbook(tmp_path / "Leilões.xlsx")
    wb = openpyxl.load_workbook(path)
    ws = wb["Judiciais"]
    f = ROW_MAP["Judiciais"]["fields"]
    for i, url in enumerate((URL_NEW, URL_DONE, URL_GONE)):
        c = ws.cell(row=f["endereco"], column=FIRST_DATA_COL + i, value=f"Rua {i}")
        c.hyperlink = url
    ws.cell(row=f["bairro"], column=FIRST_DATA_COL + 1, value="Moema")
    wb.save(path)
    return path


class FakeScraper:
    fetched: list[str] = []

    def __init__(self, settings):
        self._context = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def fetch(self, url):
        FakeScraper.fetched.append(url)
        if url == URL_GONE:
            return PageResult(url=url, text=None, status="gone", block_reason="HTTP 404")
        return PageResult(url=url, text="pagina", status="ok")


class FakeExtractor:
    def __init__(self, settings):
        pass

    async def extract_one(self, url, text):
        return ExtractionResult(url=url, raw_json=JUDICIAL_RAW, status="ok")


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    FakeScraper.fetched = []
    monkeypatch.setattr(runner, "Scraper", FakeScraper)
    monkeypatch.setattr(runner, "Extractor", FakeExtractor)
    monkeypatch.setattr(runner, "app_dir", lambda: tmp_path / "appdata")
    (tmp_path / "appdata").mkdir()


class TestNomeSaida:
    def test_name_has_date_and_never_overwrites(self, tmp_path):
        when = datetime(2026, 11, 25, 14, 30)
        first = runner.nome_saida(Path("x/Leilões.xlsx"), tmp_path, when)
        assert first.name == "Leilões - preenchida 25-11-2026 14h30.xlsx"
        first.write_text("")
        second = runner.nome_saida(Path("x/Leilões.xlsx"), tmp_path, when)
        assert second.name == "Leilões - preenchida 25-11-2026 14h30 (2).xlsx"


class TestContarLinks:
    def test_counts_new_and_already_filled(self, tmp_path):
        assert runner.contar_links(_sheet(tmp_path)) == (2, 1)


class TestDescrever:
    @pytest.mark.parametrize("status,erro,esperado", [
        ("gravado", None, "Preenchido"),
        ("removido", "removido: HTTP 404", "encerrado"),
        ("revisão", "blocked: cloudflare challenge", "bloqueou"),
        ("revisão", "scrape failed: timeout", "não respondeu"),
        ("revisão", "no property data in page", "sem dados"),
        ("revisão", "extraction failed: AuthenticationError 401", "Chave"),
        ("erro", "something odd", "inesperado"),
    ])
    def test_wording(self, status, erro, esperado):
        assert esperado in runner.descrever(status, erro)


class TestProcessar:
    @pytest.mark.asyncio
    async def test_fills_a_copy_and_skips_filled_columns(self, tmp_path, fakes):
        entrada = _sheet(tmp_path)
        original = entrada.read_bytes()
        saida_dir = tmp_path / "saida"
        eventos = []

        r = await runner.processar(entrada, saida_dir, "sk-test", on_progress=eventos.append)

        assert entrada.read_bytes() == original            # original untouched
        assert r.saida.parent == saida_dir and r.saida.exists()
        assert sorted(FakeScraper.fetched) == [URL_NEW, URL_GONE]   # E already filled: skipped
        assert (r.total, r.preenchidos, r.removidos, r.revisar) == (2, 1, 1, [])
        assert r.ja_preenchidos == 1
        assert [e.done for e in eventos] == [1, 2] and {e.total for e in eventos} == {2}
        assert {e.status for e in eventos} == {"gravado", "removido"}

        ws = openpyxl.load_workbook(r.saida)["Judiciais"]
        bairro_row = ROW_MAP["Judiciais"]["fields"]["bairro"]
        assert ws.cell(row=bairro_row, column=FIRST_DATA_COL).value == "Consolação"
        assert ws.cell(row=bairro_row, column=FIRST_DATA_COL + 1).value == "Moema"
        assert not list(saida_dir.glob("leiloes_backup_*"))  # the copy is the backup

    @pytest.mark.asyncio
    async def test_nothing_to_do_still_saves_copy(self, tmp_path, fakes):
        entrada = make_fixture_workbook(tmp_path / "vazia.xlsx")
        r = await runner.processar(entrada, tmp_path / "out", "sk-test")
        assert r.total == 0 and r.saida.exists() and FakeScraper.fetched == []

    @pytest.mark.asyncio
    async def test_stop_keeps_what_was_saved(self, tmp_path, fakes, monkeypatch):
        entrada = _sheet(tmp_path)
        started = asyncio.Event()

        async def slow_fetch(self, url):
            started.set()
            await asyncio.sleep(3600)

        monkeypatch.setattr(FakeScraper, "fetch", slow_fetch)
        task = asyncio.create_task(runner.processar(entrada, tmp_path / "out", "sk-test"))
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        r = await asyncio.wait_for(task, 5)
        assert r.cancelado and r.saida.exists() and r.preenchidos == 0
        assert r.revisar == []   # interrupted jobs are not reported as problems
