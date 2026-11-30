import asyncio
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import openpyxl
from tqdm import tqdm

from config.settings import (
    BATCH_THRESHOLD,
    FIRST_DATA_COL,
    MAX_ATTEMPTS,
    MAX_CONCURRENCY,
    RETRY_BACKOFF_S,
    ROW_MAP,
    Settings,
)
from core.complement import ComplementData, Complementer
from core.extractor import Extractor
from core.scraper import PageResult, Scraper
from core.validator import LeilaoValidationError, parse_and_validate
from core.writer import CellOccupied, StructureMismatch, Writer
from db.state import clean_url, EnqueueReport, Job, JobStore

logger = logging.getLogger(__name__)


def validation_reason(raw_json: str | None, exc: Exception) -> str:
    """Short, readable reason for a failed extraction."""
    from core.validator import try_parse_json

    obj = try_parse_json(raw_json or "") or {}
    if not any(obj.get(k) for k in ("tipo", "endereco", "bairro")):
        return "no property data in page (see .cache/pages/)"
    return f"validation: {exc}"


@dataclass
class Progress:
    """One finished job, reported to the optional on_progress callback (used by the GUI)."""
    url: str
    status: str          # final job status: gravado | revisão | removido | erro
    erro: str | None
    done: int
    total: int


ProgressCallback = Callable[[Progress], None]


def _bar(total: int, desc: str):
    # A windowed app (PyInstaller --windowed) has no stderr: tqdm would crash writing to None.
    return tqdm(total=total, desc=desc, unit="leilão", disable=sys.stderr is None)


@dataclass
class RunReport:
    gravado: int
    revisao: int
    erro: int
    total: int
    removido: int = 0


class Orchestrator:
    def __init__(
        self,
        settings: Settings,
        store: JobStore,
        scraper: Scraper,
        extractor: Extractor,
        complementer: Complementer,
        writer: Writer,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        self._settings = settings
        self._on_progress = on_progress
        self._done = 0
        self._total = 0
        self._store = store
        self._scraper = scraper
        self._extractor = extractor
        self._complementer = complementer
        self._writer = writer
        self._write_lock = asyncio.Lock()

    # ---- Queue construction ----

    async def build_queue_from_file(self, path: Path) -> EnqueueReport:
        urls = [
            line.strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        return await self._store.enqueue(urls)

    async def build_queue_from_spreadsheet(self, *, only_unfilled: bool = False) -> EnqueueReport:
        """Queue every hyperlinked endereço. only_unfilled: skip columns whose bairro is
        already filled (the pipeline always writes bairro, so those were processed before)."""
        planilha_path = self._settings.planilha_path
        if not planilha_path.exists():
            return EnqueueReport(added=0, skipped=0)
        wb = openpyxl.load_workbook(planilha_path)
        urls: list[str] = []
        for aba, cfg in ROW_MAP.items():
            if aba not in wb.sheetnames:
                continue
            ws = wb[aba]
            endereco_row = cfg["fields"]["endereco"]
            col = FIRST_DATA_COL
            while True:
                cell = ws.cell(row=endereco_row, column=col)
                if cell.value is None:
                    break
                if cell.hyperlink and cell.hyperlink.target:
                    bairro = ws.cell(row=cfg["fields"]["bairro"], column=col).value
                    if not (only_unfilled and bairro not in (None, "")):
                        urls.append(cell.hyperlink.target)
                col += 1
        return await self._store.enqueue(urls)

    # ---- Retry ----

    async def _with_retry(self, factory, attempts: int) -> PageResult:
        last: PageResult | None = None
        for i in range(attempts):
            result: PageResult = await factory()
            if result.status not in ("timeout", "error"):
                return result
            last = result
            if i < attempts - 1:
                delay = RETRY_BACKOFF_S[min(i, len(RETRY_BACKOFF_S) - 1)]
                logger.info(
                    "Attempt %d/%d failed (%s), retrying in %ds",
                    i + 1, attempts, result.status, delay,
                )
                await asyncio.sleep(delay)
        return last  # type: ignore[return-value]

    # ---- Diagnostics ----

    def _save_page(self, job: Job, text: str | None, raw_json: str | None) -> None:
        """Keep what Claude saw for a failed extraction, for inspection. Never raises."""
        try:
            folder = Path(self._settings.db_path).parent / ".cache" / "pages"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{job.id}.txt").write_text(
                f"URL: {job.url}\n\n=== Claude JSON ===\n{raw_json}\n\n=== Page text ===\n{text or ''}",
                encoding="utf-8",
            )
        except Exception as exc:
            logger.debug("could not save page for job %s: %s", job.id, exc)

    # ---- Progress ----

    async def _report(self, job: Job) -> None:
        """Tell the callback a job finished. Never raises (a UI bug must not stop the run)."""
        self._done += 1
        if self._on_progress is None:
            return
        try:
            final = await self._store.get(job.id)
            self._on_progress(Progress(
                url=job.url,
                status=final.status if final else "erro",
                erro=final.erro if final else None,
                done=self._done,
                total=self._total,
            ))
        except Exception as exc:
            logger.debug("progress callback failed: %s", exc)

    # ---- Per-job pipeline ----

    async def _process_job(self, job: Job) -> None:
        try:
            # Scrape (retry on timeout/error; blocked = immediate revisão)
            await self._store.set_status(job.id, "scraping")
            page_result = await self._with_retry(
                lambda: self._scraper.fetch(job.url), MAX_ATTEMPTS
            )

            if page_result.status == "gone":
                logger.warning("Auction page gone: %s (%s)", job.url, page_result.block_reason)
                await self._store.record_error(job.id, f"removido: {page_result.block_reason}")
                await self._store.set_status(job.id, "removido")
                return

            if page_result.status == "blocked":
                logger.warning("Blocked: %s reason=%s", job.url, page_result.block_reason)
                await self._store.record_error(job.id, f"blocked: {page_result.block_reason}")
                await self._store.set_status(job.id, "revisão")
                return

            if page_result.status in ("timeout", "error"):
                reason = page_result.error or page_result.status
                logger.warning("Scrape retries exhausted for %s: %s", job.url, reason)
                await self._store.record_error(job.id, f"scrape failed: {reason}")
                await self._store.set_status(job.id, "revisão")
                return

            # Extract (extractor handles its own single temp=0 retry)
            await self._store.set_status(job.id, "extraindo")
            ext_result = await self._extractor.extract_one(job.url, page_result.text)

            if ext_result.status == "failed":
                logger.warning("Extraction failed %s: %s", job.url, ext_result.error)
                self._save_page(job, page_result.text, ext_result.raw_json)
                await self._store.record_error(job.id, f"extraction failed: {ext_result.error}")
                await self._store.set_status(job.id, "revisão")
                return

            # Validate
            try:
                data = parse_and_validate(ext_result.raw_json)
            except LeilaoValidationError as exc:
                logger.warning("Validation error %s: %s", job.url, exc)
                self._save_page(job, page_result.text, ext_result.raw_json)
                await self._store.record_error(job.id, validation_reason(ext_result.raw_json, exc))
                await self._store.set_status(job.id, "revisão")
                return

            aba = "Judiciais" if data.tipo == "judicial" else "Extrajudiciais"
            await self._store.set_result(job.id, ext_result.raw_json, aba)

            # Complement (degrade to blank on any failure — never blocks pipeline)
            await self._store.set_status(job.id, "complementando")
            try:
                complement = await self._complementer.enrich(
                    data.endereco, data.bairro, data.area_util, data.apartamento
                )
            except Exception as exc:
                logger.warning("Complement failed for %s, using blank: %s", job.url, exc)
                complement = ComplementData()

            # Write (serialized via lock to prevent xlsx corruption)
            try:
                async with self._write_lock:
                    result = self._writer.write_imovel(data, complement, job.url)
                await self._store.set_col_idx(job.id, result.col_idx, result.aba)
                await self._store.set_status(job.id, "gravado")
            except (CellOccupied, StructureMismatch, OSError) as exc:
                logger.error("Write failed for %s: %s", job.url, exc)
                await self._store.record_error(job.id, str(exc))

        except Exception as exc:
            logger.exception("Unexpected error processing %s", job.url)
            try:
                await self._store.record_error(job.id, str(exc))
            except Exception:
                pass

    # ---- Run modes ----

    async def _run_sync(self, jobs: list[Job]) -> None:
        if not jobs:
            return
        sem = asyncio.Semaphore(MAX_CONCURRENCY)

        async def bounded(job: Job) -> None:
            async with sem:
                await self._process_job(job)

        async def tracked(job: Job) -> None:
            await bounded(job)
            await self._report(job)

        tasks = [asyncio.create_task(tracked(j)) for j in jobs]
        try:
            with _bar(len(jobs), "Processando leilões") as pbar:
                for done in asyncio.as_completed(tasks):
                    await done
                    pbar.update(1)
        except asyncio.CancelledError:
            # Stop button: stop every job before the caller saves the workbook.
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    async def _run_batch(self, jobs: list[Job]) -> None:
        if not jobs:
            return
        sem = asyncio.Semaphore(MAX_CONCURRENCY)

        # Phase 1: scrape all concurrently (with per-URL retry)
        async def scrape_one(job: Job) -> tuple[Job, PageResult]:
            async with sem:
                await self._store.set_status(job.id, "scraping")
                pr = await self._with_retry(
                    lambda: self._scraper.fetch(job.url), MAX_ATTEMPTS
                )
                return job, pr

        scraped: list[tuple[Job, PageResult]] = []
        tasks = [asyncio.create_task(scrape_one(j)) for j in jobs]
        with _bar(len(jobs), "Scraping (batch)") as pbar:
            for done in asyncio.as_completed(tasks):
                pair = await done
                scraped.append(pair)
                pbar.update(1)

        # Route scrape failures; collect ok pages for batch extraction
        batch_items: list[tuple[str, str]] = []
        batch_jobs: list[Job] = []
        for job, pr in scraped:
            if pr.status == "gone":
                await self._store.record_error(job.id, f"removido: {pr.block_reason}")
                await self._store.set_status(job.id, "removido")
            elif pr.status == "blocked":
                await self._store.record_error(job.id, f"blocked: {pr.block_reason}")
                await self._store.set_status(job.id, "revisão")
            elif pr.status in ("timeout", "error"):
                reason = pr.error or pr.status
                await self._store.record_error(job.id, f"scrape failed: {reason}")
                await self._store.set_status(job.id, "revisão")
            else:
                batch_items.append((job.url, pr.text))
                batch_jobs.append(job)

        if not batch_items:
            return

        # Phase 2: submit batch to Claude API
        for job in batch_jobs:
            await self._store.set_status(job.id, "extraindo")

        batch_id = await self._extractor.submit_batch(batch_items)
        logger.info("Batch submitted: %s (%d items)", batch_id, len(batch_items))
        extraction_results = await self._extractor.collect_batch(batch_id)

        # Phase 3: validate + complement + write each result as it arrives
        url_to_job = {j.url: j for j in batch_jobs}
        url_to_text = dict(batch_items)
        with _bar(len(extraction_results), "Finalizando (batch)") as pbar:
            for ext_result in extraction_results:
                job = url_to_job.get(ext_result.url)
                if job is None:
                    pbar.update(1)
                    continue
                try:
                    if ext_result.status == "failed":
                        self._save_page(job, url_to_text.get(job.url), ext_result.raw_json)
                        await self._store.record_error(job.id, f"extraction failed: {ext_result.error}")
                        await self._store.set_status(job.id, "revisão")
                        continue

                    try:
                        data = parse_and_validate(ext_result.raw_json)
                    except LeilaoValidationError as exc:
                        self._save_page(job, url_to_text.get(job.url), ext_result.raw_json)
                        await self._store.record_error(job.id, validation_reason(ext_result.raw_json, exc))
                        await self._store.set_status(job.id, "revisão")
                        continue

                    aba = "Judiciais" if data.tipo == "judicial" else "Extrajudiciais"
                    await self._store.set_result(job.id, ext_result.raw_json, aba)
                    await self._store.set_status(job.id, "complementando")

                    try:
                        complement = await self._complementer.enrich(
                            data.endereco, data.bairro, data.area_util, data.apartamento
                        )
                    except Exception:
                        complement = ComplementData()

                    try:
                        async with self._write_lock:
                            result = self._writer.write_imovel(data, complement, job.url)
                        await self._store.set_col_idx(job.id, result.col_idx, result.aba)
                        await self._store.set_status(job.id, "gravado")
                    except Exception as exc:
                        await self._store.record_error(job.id, str(exc))

                except Exception as exc:
                    logger.exception("Unexpected batch finalize error for %s", job.url)
                    try:
                        await self._store.record_error(job.id, str(exc))
                    except Exception:
                        pass
                finally:
                    pbar.update(1)

    async def run(self, *, batch: bool, backup: bool = True) -> RunReport:
        async with self._scraper:
            self._complementer.set_context(self._scraper._context)
            try:
                await self._store.reset_in_progress()
                pending = await self._store.get_by_status("pendente")
                total = len(pending)
                self._done, self._total = 0, total

                self._writer.open(backup=backup)

                use_batch = batch and total > BATCH_THRESHOLD
                if use_batch:
                    await self._run_batch(pending)
                else:
                    await self._run_sync(pending)

                summary = await self._store.summary()
                return RunReport(
                    gravado=summary.get("gravado", 0),
                    revisao=summary.get("revisão", 0),
                    erro=summary.get("erro", 0),
                    total=total,
                    removido=summary.get("removido", 0),
                )
            finally:
                try:
                    self._writer.save()
                except Exception:
                    pass
                self._writer.close()
                await self._store.close()

    async def run_single(self, url: str) -> Job:
        url = clean_url(url)
        await self._store.enqueue([url])

        all_jobs = await self._store.all_jobs()
        job = next((j for j in all_jobs if j.url == url), None)
        if job is None:
            raise ValueError(f"No job found for url: {url}")

        if job.status == "gravado":
            return job

        # Reset if stuck in an in-progress state from a prior interrupted run
        if job.status in ("scraping", "extraindo", "complementando"):
            await self._store.set_status(job.id, "pendente")
            all_jobs = await self._store.all_jobs()
            job = next((j for j in all_jobs if j.url == url), job)

        self._writer.open()
        async with self._scraper:
            try:
                await self._process_job(job)
            finally:
                try:
                    self._writer.save()
                except Exception:
                    pass
                self._writer.close()

        all_jobs = await self._store.all_jobs()
        return next((j for j in all_jobs if j.url == url), job)
