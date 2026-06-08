# Implementation Plan — orchestrator

> Build order: **#8**. Depends on all six collaborators — every one is injected and mocked
> in tests. No browser/API/DB-file/xlsx in orchestrator unit tests.

- [x] 1. Scaffold the orchestrator with dependency injection
  - Create `core/orchestrator.py`; define `RunReport` and `Orchestrator.__init__(settings, store, scraper, extractor, complementer, writer)`
  - Create the module-level `_write_lock = asyncio.Lock()`
  - _Requirements: 3.1, 3.2_

- [x] 2. Implement queue construction
  - [x] 2.1 Write `build_queue_from_file(path)` and `build_queue_from_spreadsheet()` with tests (mocked store/workbook)
    - File: one URL per non-empty line → `store.enqueue`; spreadsheet: read existing column links; report pending count
    - _Requirements: 1.1, 1.2, 1.3_

- [x] 3. Implement the per-job pipeline with status transitions
  - [x] 3.1 Write `_process_job(job)` driving scrape→extract→validate→complement→write with tests
    - Set `scraping`/`extraindo`/`complementando`/`gravado` at each stage; on success persist `col_idx` and set `gravado`; hold `_write_lock` around `write_imovel`
    - _Requirements: 2.1, 2.3, 3.2_

- [x] 4. Implement retry + failure routing
  - [x] 4.1 Write `_with_retry(factory, attempts)` (patchable sleep) and a backoff test
    - Apply `RETRY_BACKOFF_S` (5→15→60) up to `MAX_ATTEMPTS`
    - _Requirements: 4.1_
  - [x] 4.2 Wire the routing table into `_process_job` with tests per branch
    - `blocked` → `revisão` immediately (extractor never called); scrape `timeout` → retry then `revisão`; extraction `failed` → `revisão`; `LeilaoValidationError` → `revisão` with message; complement failure → write with blank cells, job `gravado`; write error → `erro` + continue; any unexpected exception → caught → `erro`, run continues
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 8.1_

- [x] 5. Implement resume + concurrency + progress
  - [x] 5.1 Write `run(batch)` with `reset_in_progress`, skip-`gravado`, bounded `Semaphore`, tqdm, and tests
    - `gravado` jobs skipped; in-progress jobs reset+reprocessed without duplicate columns; concurrency bounded by `MAX_CONCURRENCY`; assert `_write_lock` held during writes
    - _Requirements: 3.1, 3.2, 5.1, 5.2, 6.1, 6.2, 8.2_
  - [x] 5.2 Implement batch-vs-sync selection and `run_single(url)` with tests
    - Queue > `BATCH_THRESHOLD` and `batch=True` → extractor batch path (poll + process as results complete, persist partial); `run_single` uses sync extraction and returns the final `Job`
    - _Requirements: 7.1, 7.2, 7.3_
  - [x] 5.3 Ensure clean shutdown
    - `finally`: `writer.save()` + `writer.close()` + `store.close()`; return `RunReport`
    - _Requirements: 8.2_
