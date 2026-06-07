# Design — orchestrator

## Overview

`core/orchestrator.py` wires `db-state`, `scraper`, `extractor`, `validator`, `complement`,
and `writer` into the end-to-end pipeline. It owns concurrency (bounded `asyncio.Semaphore`),
the retry/backoff schedule, failure routing, resume logic, tqdm progress, and the
batch-vs-sync decision. The `Writer` is guarded by a single `asyncio.Lock` so workbook writes
are serialized. Every collaborator is injected via the constructor so the orchestrator is
testable with mocks.

## Architecture

```mermaid
graph TD
    start[run] --> resume[reset_in_progress; skip gravado]
    resume --> mode{queue>10 & --batch?}
    mode -- yes --> batch[batch pipeline]
    mode -- no --> sync[sync per-job pipeline]
    subgraph per-job
      scr[scrape] --> ext[extract] --> val[validate] --> comp[complement] --> wr[write+save]
    end
    batch --> per-job
    sync --> per-job
    per-job -->|fail| route[failure routing → revisão/erro/retry]
    per-job -->|ok| done[status=gravado]
```

## Components and Interfaces

```python
@dataclass
class RunReport:
    gravado: int
    revisao: int
    erro: int
    total: int

class Orchestrator:
    def __init__(
        self,
        settings: Settings,
        store: JobStore,
        scraper: Scraper,
        extractor: Extractor,
        complementer: Complementer,
        writer: Writer,
    ): ...

    async def build_queue_from_file(self, path: Path) -> EnqueueReport: ...
    async def build_queue_from_spreadsheet(self) -> EnqueueReport: ...

    async def run(self, *, batch: bool) -> RunReport:
        """reset_in_progress(); pick pending jobs; choose batch vs sync by size+flag;
        drive each job through the pipeline with bounded concurrency and tqdm."""

    async def run_single(self, url: str) -> Job:
        """Sync path for `run --url`: enqueue-if-needed → pipeline → return final Job."""

    async def _process_job(self, job: Job) -> None:
        """scrape→extract→validate→complement→write with status updates and routing.
        Catches all exceptions → status='erro'; never propagates."""

    async def _with_retry(self, coro_factory, attempts: int) -> ...:
        """Apply RETRY_BACKOFF_S between attempts for retryable failures."""

# Module-level write lock guarding the single Writer
_write_lock: asyncio.Lock
```

- **Inputs:** injected collaborators; `batch: bool`; `url: str`.
- **Outputs:** `RunReport`, final `Job`; side effects via collaborators (DB rows, xlsx cells).
- **Dependencies:** all six core/db modules, `tqdm`, `asyncio`, `config-settings`.

## Data Models

No new persisted models — it composes the others. Job status is the state machine:
`pendente → scraping → extraindo → complementando → gravado`, with `revisão`/`erro` as
terminal off-ramps. `RunReport` is the end-of-run summary surfaced to the CLI.

## Error Handling (failure routing table)

| Failure                         | Routing                                                          |
|---------------------------------|------------------------------------------------------------------|
| Scrape `timeout`/`error`        | retry `5→15→60s` up to `MAX_ATTEMPTS`, then `status='revisão'`    |
| Scrape `blocked` (CAPTCHA)      | `status='revisão'` immediately, **no retry**                     |
| Extraction `failed` (post temp-0 retry) | `status='revisão'`                                       |
| Validation `LeilaoValidationError` | `status='revisão'`, persist `erro` message                    |
| Complement failure              | proceed to write with blank complement cells (never blocks)      |
| Write `CellOccupied`/`StructureMismatch`/IO | `status='erro'`, persist message, **continue** next job |
| Unexpected exception anywhere   | caught in `_process_job` → `status='erro'`; run continues        |
| Exit                            | `writer.save()` + `writer.close()` + `store.close()` in `finally` |

## Testing Strategy

- **All collaborators mocked** — no browser, API, DB file, or xlsx in orchestrator tests.
- **Happy path:** mocks return ok at each stage → job ends `gravado`; statuses transitioned in order.
- **Block routing:** scraper mock returns `status='blocked'` → job `revisão`, extractor never called.
- **Retry:** scraper mock returns `timeout` twice then `ok` → succeeds within `MAX_ATTEMPTS`; assert backoff invoked (patch sleep).
- **Validation fail:** validator raises → job `revisão` with message persisted.
- **Complement degrades:** complementer raises/returns blanks → write still happens, job `gravado`.
- **Fault isolation:** one job's `_process_job` raises → that job `erro`, the next job still processed.
- **Resume:** a `gravado` job is skipped; an in-progress job is reset and reprocessed.
- **Write serialization:** assert the write lock is held during `write_imovel` (no concurrent writes).
- **Mode select:** queue of 12 + `batch=True` → batch path; `run_single` → sync path.
