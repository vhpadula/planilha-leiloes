"""Tests for core/orchestrator.py — all collaborators mocked, no browser/API/DB/xlsx."""
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

import openpyxl
import pytest

from config.settings import BATCH_THRESHOLD, FIRST_DATA_COL, MAX_ATTEMPTS, RETRY_BACKOFF_S, ROW_MAP, Settings
from core.complement import ComplementData
from core.extractor import ExtractionResult
from core.orchestrator import Orchestrator, RunReport
from core.scraper import PageResult
from core.validator import LeilaoValidationError
from core.writer import CellOccupied, WriteResult
from db.state import EnqueueReport, Job
from tests.conftest import make_fixture_workbook

# ---- Shared fixtures ----

JUDICIAL_RAW = json.dumps({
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
        "endereco": "alta", "apartamento": "alta", "bairro": "alta",
        "area_util": "alta", "matricula": "alta", "contribuinte": "alta",
        "data_2a_praca": "alta", "valor_2a_praca": "alta",
        "processo": "alta", "banco": "alta",
    },
})

PAGE_OK = PageResult(url="https://example.com", text="page text", status="ok")
PAGE_BLOCKED = PageResult(url="https://example.com", text=None, status="blocked", block_reason="captcha")
PAGE_TIMEOUT = PageResult(url="https://example.com", text=None, status="timeout", error="timed out")
EXT_OK = ExtractionResult(url="https://example.com", raw_json=JUDICIAL_RAW, status="ok")
EXT_FAILED = ExtractionResult(url="https://example.com", raw_json=None, status="failed", error="no json")
WRITE_RESULT = WriteResult(aba="Judiciais", col_idx=FIRST_DATA_COL, flagged_fields=[])
COMPLEMENT_OK = ComplementData(valor_m2=12000.0, iptu=500.0, condominio=800.0)


def make_job(
    job_id: int = 1,
    url: str = "https://example.com",
    status: str = "pendente",
    aba: str | None = None,
    col_idx: int | None = None,
) -> Job:
    return Job(
        id=job_id,
        url=url,
        aba=aba,
        col_idx=col_idx,
        status=status,
        tentativas=0,
        json_result=None,
        erro=None,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )


def make_settings(tmp_path: Path | None = None) -> Settings:
    planilha_path = (tmp_path / "test.xlsx") if tmp_path else Path("/tmp/test.xlsx")
    return Settings(
        anthropic_api_key="sk-ant-test",
        planilha_path=planilha_path,
        log_level="INFO",
        db_path=planilha_path.parent / "test.db",
        browser_profile_dir=planilha_path.parent / "profile",
    )


def make_store() -> MagicMock:
    store = MagicMock()
    store.init = AsyncMock()
    store.close = AsyncMock()
    store.enqueue = AsyncMock(return_value=EnqueueReport(added=1, skipped=0))
    store.get_by_status = AsyncMock(return_value=[])
    store.all_jobs = AsyncMock(return_value=[])
    store.summary = AsyncMock(return_value={"gravado": 0, "revisão": 0, "erro": 0})
    store.set_status = AsyncMock()
    store.set_result = AsyncMock()
    store.set_col_idx = AsyncMock()
    store.record_error = AsyncMock()
    store.bump_attempt = AsyncMock(return_value=1)
    store.reset_in_progress = AsyncMock(return_value=0)
    store.next_pending = AsyncMock(return_value=None)
    return store


def make_writer() -> MagicMock:
    writer = MagicMock()
    writer.open = MagicMock()
    writer.save = MagicMock()
    writer.close = MagicMock()
    writer.write_imovel = MagicMock(return_value=WRITE_RESULT)
    return writer


def make_orchestrator(
    settings: Settings | None = None,
    store: MagicMock | None = None,
    scraper: MagicMock | None = None,
    extractor: MagicMock | None = None,
    complementer: MagicMock | None = None,
    writer: MagicMock | None = None,
    tmp_path: Path | None = None,
) -> tuple["Orchestrator", MagicMock, MagicMock, MagicMock, MagicMock, MagicMock]:
    s = settings or make_settings(tmp_path)
    st = store or make_store()
    sc = scraper or MagicMock(fetch=AsyncMock(return_value=PAGE_OK))
    ex = extractor or MagicMock(
        extract_one=AsyncMock(return_value=EXT_OK),
        submit_batch=AsyncMock(return_value="batch-123"),
        collect_batch=AsyncMock(return_value=[EXT_OK]),
    )
    co = complementer or MagicMock(enrich=AsyncMock(return_value=COMPLEMENT_OK))
    wr = writer or make_writer()
    orch = Orchestrator(s, st, sc, ex, co, wr)
    return orch, st, sc, ex, co, wr


# ---- Task 2.1: build_queue_from_file ----

class TestBuildQueueFromFile:
    @pytest.mark.asyncio
    async def test_enqueues_all_non_empty_lines(self, tmp_path: Path) -> None:
        f = tmp_path / "links.txt"
        f.write_text("https://a.com\nhttps://b.com\nhttps://c.com\n")
        orch, store, *_ = make_orchestrator()
        await orch.build_queue_from_file(f)
        store.enqueue.assert_called_once_with(
            ["https://a.com", "https://b.com", "https://c.com"]
        )

    @pytest.mark.asyncio
    async def test_skips_empty_lines(self, tmp_path: Path) -> None:
        f = tmp_path / "links.txt"
        f.write_text("https://a.com\n\n   \nhttps://b.com\n")
        orch, store, *_ = make_orchestrator()
        await orch.build_queue_from_file(f)
        store.enqueue.assert_called_once_with(["https://a.com", "https://b.com"])

    @pytest.mark.asyncio
    async def test_returns_enqueue_report(self, tmp_path: Path) -> None:
        f = tmp_path / "links.txt"
        f.write_text("https://a.com\n")
        store = make_store()
        store.enqueue = AsyncMock(return_value=EnqueueReport(added=1, skipped=0))
        orch, store, *_ = make_orchestrator(store=store)
        report = await orch.build_queue_from_file(f)
        assert report.added == 1
        assert report.skipped == 0

    @pytest.mark.asyncio
    async def test_empty_file_enqueues_nothing(self, tmp_path: Path) -> None:
        f = tmp_path / "links.txt"
        f.write_text("\n\n")
        orch, store, *_ = make_orchestrator()
        await orch.build_queue_from_file(f)
        store.enqueue.assert_called_once_with([])


# ---- Task 2.1: build_queue_from_spreadsheet ----

class TestBuildQueueFromSpreadsheet:
    @pytest.mark.asyncio
    async def test_reads_hyperlinks_from_both_sheets(self, tmp_path: Path) -> None:
        path = make_fixture_workbook(tmp_path / "test.xlsx")
        wb = openpyxl.load_workbook(path)
        judicial_url = "https://judicial.com/1"
        extra_url = "https://extra.com/2"
        # Write values + hyperlinks to the endereco rows
        ws_j = wb["Judiciais"]
        cell_j = ws_j.cell(row=ROW_MAP["Judiciais"]["fields"]["endereco"], column=FIRST_DATA_COL)
        cell_j.value = "Rua A, 1"
        cell_j.hyperlink = judicial_url
        ws_e = wb["Extrajudiciais"]
        cell_e = ws_e.cell(row=ROW_MAP["Extrajudiciais"]["fields"]["endereco"], column=FIRST_DATA_COL)
        cell_e.value = "Rua B, 2"
        cell_e.hyperlink = extra_url
        wb.save(path)

        settings = make_settings(tmp_path)
        orch, store, *_ = make_orchestrator(settings=settings)
        await orch.build_queue_from_spreadsheet()

        called_urls = store.enqueue.call_args[0][0]
        assert judicial_url in called_urls
        assert extra_url in called_urls

    @pytest.mark.asyncio
    async def test_missing_planilha_returns_zero(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path)  # planilha file doesn't exist
        orch, store, *_ = make_orchestrator(settings=settings)
        report = await orch.build_queue_from_spreadsheet()
        assert report.added == 0
        assert report.skipped == 0
        store.enqueue.assert_not_called()

    @pytest.mark.asyncio
    async def test_cells_without_hyperlinks_are_ignored(self, tmp_path: Path) -> None:
        path = make_fixture_workbook(tmp_path / "test.xlsx")
        wb = openpyxl.load_workbook(path)
        ws = wb["Judiciais"]
        # Write value but no hyperlink
        ws.cell(
            row=ROW_MAP["Judiciais"]["fields"]["endereco"], column=FIRST_DATA_COL, value="Rua A, 1"
        )
        wb.save(path)

        settings = make_settings(tmp_path)
        orch, store, *_ = make_orchestrator(settings=settings)
        await orch.build_queue_from_spreadsheet()
        assert store.enqueue.call_args[0][0] == []


# ---- Task 4.1: _with_retry ----

class TestWithRetry:
    @pytest.mark.asyncio
    async def test_ok_result_returns_immediately_no_sleep(self) -> None:
        orch, *_ = make_orchestrator()
        calls = 0

        async def factory():
            nonlocal calls
            calls += 1
            return PAGE_OK

        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            result = await orch._with_retry(factory, MAX_ATTEMPTS)

        assert result.status == "ok"
        assert calls == 1
        mock_sleep.assert_not_called()

    @pytest.mark.asyncio
    async def test_retries_on_timeout_until_ok(self) -> None:
        orch, *_ = make_orchestrator()
        responses = [PAGE_TIMEOUT, PAGE_TIMEOUT, PAGE_OK]
        idx = 0

        async def factory():
            nonlocal idx
            r = responses[idx]
            idx += 1
            return r

        with patch("asyncio.sleep", new_callable=AsyncMock):
            result = await orch._with_retry(factory, MAX_ATTEMPTS)

        assert result.status == "ok"
        assert idx == 3

    @pytest.mark.asyncio
    async def test_blocked_returned_without_retry(self) -> None:
        orch, *_ = make_orchestrator()
        calls = 0

        async def factory():
            nonlocal calls
            calls += 1
            return PAGE_BLOCKED

        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            result = await orch._with_retry(factory, MAX_ATTEMPTS)

        assert result.status == "blocked"
        assert calls == 1
        mock_sleep.assert_not_called()

    @pytest.mark.asyncio
    async def test_exhausts_all_attempts_returns_last(self) -> None:
        orch, *_ = make_orchestrator()
        call_count = 0

        async def factory():
            nonlocal call_count
            call_count += 1
            return PAGE_TIMEOUT

        with patch("asyncio.sleep", new_callable=AsyncMock):
            result = await orch._with_retry(factory, MAX_ATTEMPTS)

        assert result.status == "timeout"
        assert call_count == MAX_ATTEMPTS

    @pytest.mark.asyncio
    async def test_backoff_delays_match_retry_schedule(self) -> None:
        orch, *_ = make_orchestrator()

        async def factory():
            return PAGE_TIMEOUT

        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            await orch._with_retry(factory, MAX_ATTEMPTS)

        delays = [c.args[0] for c in mock_sleep.call_args_list]
        expected = list(RETRY_BACKOFF_S[: MAX_ATTEMPTS - 1])
        assert delays == expected


# ---- Task 3.1 + 4.2: _process_job ----

class TestProcessJob:
    @pytest.mark.asyncio
    async def test_happy_path_ends_gravado(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        with patch("asyncio.sleep", new_callable=AsyncMock):
            await orch._process_job(job)

        store.set_status.assert_any_call(job.id, "gravado")

    @pytest.mark.asyncio
    async def test_status_transitions_in_order(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        with patch("asyncio.sleep", new_callable=AsyncMock):
            await orch._process_job(job)

        status_calls = [c.args for c in store.set_status.call_args_list]
        assert (job.id, "scraping") in status_calls
        assert (job.id, "extraindo") in status_calls
        assert (job.id, "complementando") in status_calls
        assert (job.id, "gravado") in status_calls
        # Order check
        statuses = [c[1] for c in status_calls]
        idx = statuses.index
        assert idx("scraping") < idx("extraindo") < idx("complementando") < idx("gravado")

    @pytest.mark.asyncio
    async def test_blocked_sets_revisao_no_extraction(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, *_ = make_orchestrator(tmp_path=tmp_path)
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_BLOCKED)

        await orch._process_job(job)

        store.set_status.assert_any_call(job.id, "revisão")
        extractor.extract_one.assert_not_called()

    @pytest.mark.asyncio
    async def test_gone_sets_removido_no_extraction_no_retry(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, *_ = make_orchestrator(tmp_path=tmp_path)
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PageResult(
            url=job.url, text=None, status="gone", block_reason="HTTP 404"))

        await orch._process_job(job)

        store.set_status.assert_any_call(job.id, "removido")
        store.record_error.assert_any_call(job.id, "removido: HTTP 404")
        extractor.extract_one.assert_not_called()
        assert scraper.fetch.await_count == 1

    @pytest.mark.asyncio
    async def test_blocked_no_retry(self, tmp_path: Path) -> None:
        orch, _, scraper, *_ = make_orchestrator(tmp_path=tmp_path)
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_BLOCKED)

        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            await orch._process_job(job)

        mock_sleep.assert_not_called()
        assert scraper.fetch.call_count == 1

    @pytest.mark.asyncio
    async def test_timeout_retries_then_revisao(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, *_ = make_orchestrator(tmp_path=tmp_path)
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_TIMEOUT)

        with patch("asyncio.sleep", new_callable=AsyncMock):
            await orch._process_job(job)

        assert scraper.fetch.call_count == MAX_ATTEMPTS
        store.set_status.assert_any_call(job.id, "revisão")
        extractor.extract_one.assert_not_called()

    @pytest.mark.asyncio
    async def test_extraction_failed_sets_revisao(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, *_ = make_orchestrator(tmp_path=tmp_path)
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_FAILED)

        await orch._process_job(job)

        store.set_status.assert_any_call(job.id, "revisão")

    @pytest.mark.asyncio
    async def test_validation_error_sets_revisao(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, *_ = make_orchestrator(tmp_path=tmp_path)
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(
            return_value=ExtractionResult(
                url=job.url, raw_json='{"invalid": true}', status="ok"
            )
        )

        await orch._process_job(job)

        store.set_status.assert_any_call(job.id, "revisão")

    @pytest.mark.asyncio
    async def test_complement_failure_still_writes(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(side_effect=RuntimeError("portal down"))
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        await orch._process_job(job)

        writer.write_imovel.assert_called_once()
        store.set_status.assert_any_call(job.id, "gravado")

    @pytest.mark.asyncio
    async def test_complement_failure_passes_empty_complement(self, tmp_path: Path) -> None:
        orch, _, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(side_effect=RuntimeError("portal down"))
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        await orch._process_job(job)

        # The complement argument passed to write_imovel should be blank ComplementData
        _, complement_arg, _ = writer.write_imovel.call_args.args
        assert isinstance(complement_arg, ComplementData)
        assert complement_arg.valor_m2 is None

    @pytest.mark.asyncio
    async def test_write_error_sets_erro_continues(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(side_effect=CellOccupied("col D occupied"))

        await orch._process_job(job)

        store.record_error.assert_called_once()
        assert "gravado" not in [c.args[1] for c in store.set_status.call_args_list]

    @pytest.mark.asyncio
    async def test_unexpected_exception_sets_erro(self, tmp_path: Path) -> None:
        orch, store, scraper, *_ = make_orchestrator(tmp_path=tmp_path)
        job = make_job(1)
        scraper.fetch = AsyncMock(side_effect=Exception("unexpected boom"))

        await orch._process_job(job)

        store.record_error.assert_called_once()
        error_msg = store.record_error.call_args.args[1]
        assert "unexpected boom" in error_msg

    @pytest.mark.asyncio
    async def test_set_result_called_with_aba_judicial(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        await orch._process_job(job)

        store.set_result.assert_called_once()
        _, aba_arg = store.set_result.call_args.args[1], store.set_result.call_args.args[2]
        assert aba_arg == "Judiciais"

    @pytest.mark.asyncio
    async def test_write_lock_held_during_write(self, tmp_path: Path) -> None:
        orch, _, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1)
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)

        lock_was_held = []

        def tracking_write(*args, **kwargs):
            lock_was_held.append(orch._write_lock.locked())
            return WRITE_RESULT

        writer.write_imovel = tracking_write

        await orch._process_job(job)

        assert lock_was_held == [True]


# ---- Task 5.1: run — resume + concurrency ----

class TestRun:
    @pytest.mark.asyncio
    async def test_resets_in_progress_at_start(self, tmp_path: Path) -> None:
        orch, store, *_ = make_orchestrator(tmp_path=tmp_path)
        store.get_by_status = AsyncMock(return_value=[])
        store.summary = AsyncMock(return_value={})

        await orch.run(batch=False)

        store.reset_in_progress.assert_called_once()

    @pytest.mark.asyncio
    async def test_skips_gravado_jobs(self, tmp_path: Path) -> None:
        # Gravado jobs are never in get_by_status("pendente"), so an empty pending
        # list and a pre-existing gravado job should yield total=0
        orch, store, _, extractor, *_ = make_orchestrator(tmp_path=tmp_path)
        store.get_by_status = AsyncMock(return_value=[])
        store.summary = AsyncMock(return_value={"gravado": 1})

        report = await orch.run(batch=False)

        extractor.extract_one.assert_not_called()
        assert report.gravado == 1
        assert report.total == 0

    @pytest.mark.asyncio
    async def test_returns_run_report_with_counts(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1)
        store.get_by_status = AsyncMock(return_value=[job])
        store.summary = AsyncMock(return_value={"gravado": 1, "revisão": 0, "erro": 0})
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        report = await orch.run(batch=False)

        assert isinstance(report, RunReport)
        assert report.gravado == 1
        assert report.total == 1

    @pytest.mark.asyncio
    async def test_closes_writer_and_store_in_finally(self, tmp_path: Path) -> None:
        orch, store, *_, writer = make_orchestrator(tmp_path=tmp_path)
        store.get_by_status = AsyncMock(return_value=[])
        store.summary = AsyncMock(return_value={})

        await orch.run(batch=False)

        writer.save.assert_called_once()
        writer.close.assert_called_once()
        store.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_closes_store_even_when_run_raises(self, tmp_path: Path) -> None:
        orch, store, *_ = make_orchestrator(tmp_path=tmp_path)
        store.reset_in_progress = AsyncMock(side_effect=RuntimeError("db error"))
        store.summary = AsyncMock(return_value={})

        with pytest.raises(RuntimeError):
            await orch.run(batch=False)

        store.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_sync_mode_selected_when_batch_false(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        jobs = [make_job(i) for i in range(1, 4)]
        store.get_by_status = AsyncMock(return_value=jobs)
        store.summary = AsyncMock(return_value={})
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        await orch.run(batch=False)

        extractor.extract_one.assert_called()
        extractor.submit_batch.assert_not_called()

    @pytest.mark.asyncio
    async def test_batch_mode_selected_when_queue_exceeds_threshold(
        self, tmp_path: Path
    ) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        jobs = [make_job(i, f"https://example.com/{i}") for i in range(1, BATCH_THRESHOLD + 2)]
        store.get_by_status = AsyncMock(return_value=jobs)
        store.summary = AsyncMock(return_value={})
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.submit_batch = AsyncMock(return_value="batch-abc")
        extractor.collect_batch = AsyncMock(
            return_value=[
                ExtractionResult(url=j.url, raw_json=JUDICIAL_RAW, status="ok")
                for j in jobs
            ]
        )
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        await orch.run(batch=True)

        extractor.submit_batch.assert_called_once()
        extractor.collect_batch.assert_called_once_with("batch-abc")

    @pytest.mark.asyncio
    async def test_sync_mode_used_when_batch_but_queue_at_threshold(
        self, tmp_path: Path
    ) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        # Exactly BATCH_THRESHOLD jobs — should use sync (requires > threshold)
        jobs = [make_job(i, f"https://example.com/{i}") for i in range(1, BATCH_THRESHOLD + 1)]
        store.get_by_status = AsyncMock(return_value=jobs)
        store.summary = AsyncMock(return_value={})
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        await orch.run(batch=True)

        extractor.submit_batch.assert_not_called()

    @pytest.mark.asyncio
    async def test_fault_isolation_one_job_error_rest_continue(
        self, tmp_path: Path
    ) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job1 = make_job(1, "https://bad.com")
        job2 = make_job(2, "https://good.com")
        store.get_by_status = AsyncMock(return_value=[job1, job2])
        store.summary = AsyncMock(return_value={"gravado": 1, "erro": 1})

        call_count = 0

        async def mixed_fetch(url):
            nonlocal call_count
            call_count += 1
            if "bad" in url:
                raise RuntimeError("total disaster")
            return PAGE_OK

        scraper.fetch = mixed_fetch
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WriteResult("Judiciais", 5, []))

        report = await orch.run(batch=False)

        # Both jobs processed; bad one → erro, good one → gravado
        assert call_count == 2
        store.record_error.assert_called()


# ---- Task 5.2: run_single ----

class TestRunSingle:
    @pytest.mark.asyncio
    async def test_already_gravado_returns_immediately(self, tmp_path: Path) -> None:
        orch, store, _, extractor, *_ = make_orchestrator(tmp_path=tmp_path)
        job = make_job(1, status="gravado")
        store.enqueue = AsyncMock(return_value=EnqueueReport(added=0, skipped=1))
        store.all_jobs = AsyncMock(return_value=[job])

        result = await orch.run_single(job.url)

        assert result.status == "gravado"
        extractor.extract_one.assert_not_called()

    @pytest.mark.asyncio
    async def test_processes_pending_job_sync(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1, status="pendente")
        store.enqueue = AsyncMock(return_value=EnqueueReport(added=1, skipped=0))
        finished_job = make_job(1, status="gravado")
        store.all_jobs = AsyncMock(side_effect=[
            [job],        # first call inside run_single
            [finished_job],  # after _process_job
        ])
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        result = await orch.run_single(job.url)

        extractor.submit_batch.assert_not_called()
        assert result.status == "gravado"

    @pytest.mark.asyncio
    async def test_resets_in_progress_before_processing(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job_in_progress = make_job(1, status="scraping")
        job_pending = make_job(1, status="pendente")
        job_gravado = make_job(1, status="gravado")
        store.enqueue = AsyncMock(return_value=EnqueueReport(added=0, skipped=1))
        store.all_jobs = AsyncMock(
            side_effect=[[job_in_progress], [job_pending], [job_gravado]]
        )
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        await orch.run_single(job_in_progress.url)

        store.set_status.assert_any_call(1, "pendente")

    @pytest.mark.asyncio
    async def test_closes_writer_after_single_run(self, tmp_path: Path) -> None:
        orch, store, scraper, extractor, complementer, writer = make_orchestrator(
            tmp_path=tmp_path
        )
        job = make_job(1, status="pendente")
        finished_job = make_job(1, status="gravado")
        store.enqueue = AsyncMock(return_value=EnqueueReport(added=1, skipped=0))
        store.all_jobs = AsyncMock(side_effect=[[job], [finished_job]])
        scraper.fetch = AsyncMock(return_value=PAGE_OK)
        extractor.extract_one = AsyncMock(return_value=EXT_OK)
        complementer.enrich = AsyncMock(return_value=COMPLEMENT_OK)
        writer.write_imovel = MagicMock(return_value=WRITE_RESULT)

        await orch.run_single(job.url)

        writer.save.assert_called()
        writer.close.assert_called()


class TestDiagnostics:
    def test_validation_reason_empty_extraction(self) -> None:
        from core.orchestrator import validation_reason
        raw = '{"tipo": null, "endereco": null, "bairro": null}'
        assert validation_reason(raw, ValueError("x")).startswith("no property data in page")

    def test_validation_reason_partial_keeps_detail(self) -> None:
        from core.orchestrator import validation_reason
        raw = '{"tipo": "judicial", "endereco": "Rua A, 1", "bairro": null}'
        assert validation_reason(raw, ValueError("bairro missing")) == "validation: bairro missing"

    def test_save_page_writes_file(self, tmp_path: Path) -> None:
        orch, *_ = make_orchestrator(tmp_path=tmp_path)
        orch._settings = MagicMock(db_path=tmp_path / "leiloes.db")
        job = make_job(7)
        orch._save_page(job, "texto da página", '{"tipo": null}')
        content = (tmp_path / ".cache" / "pages" / "7.txt").read_text(encoding="utf-8")
        assert job.url in content and "texto da página" in content and '"tipo": null' in content
