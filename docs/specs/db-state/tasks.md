# Implementation Plan — db-state

> Build order: **#3**. Depends on config (db path only). Tested against `:memory:`/`tmp_path`.

- [ ] 1. Define data types and schema
  - Create `db/__init__.py` and `db/state.py`
  - Define `Job` dataclass, `EnqueueReport`, `Status` literal, `IN_PROGRESS` set
  - Embed the `jobs` DDL verbatim from `Architecture.md`
  - _Requirements: 1.3, 4.5_

- [ ] 2. Implement connection + idempotent init
  - [ ] 2.1 Write `JobStore.__init__`, `init()`, `close()` and tests
    - `init()` runs `CREATE TABLE IF NOT EXISTS`; calling twice is a no-op that preserves data
    - Tests use an in-memory/temp DB
    - _Requirements: 1.1, 1.2, 1.3_

- [ ] 3. Implement enqueue with dedupe
  - [ ] 3.1 Write `enqueue(urls) -> EnqueueReport` (INSERT … ON CONFLICT(url) DO NOTHING) and tests
    - `enqueue(["a","a","b"])` → added 2 / skipped 1; re-enqueue `["a"]` → added 0, existing row unchanged
    - _Requirements: 2.1, 2.2, 2.3_

- [ ] 4. Implement fetch + query methods
  - [ ] 4.1 Write `next_pending()`, `get_by_status()`, `all_jobs()`, `summary()` and tests
    - `next_pending` returns oldest `pendente` or `None`; `summary` returns counts grouped by status
    - _Requirements: 3.1, 3.3, 5.1_

- [ ] 5. Implement status/result mutations (never delete)
  - [ ] 5.1 Write `set_status`, `set_result`, `set_col_idx`, `record_error`, `bump_attempt` and tests
    - Every write bumps `updated_at`; `record_error` sets `status='erro'` and increments `tentativas`; assert no method ever deletes a row (row count is monotonic)
    - _Requirements: 3.2, 4.1, 4.2, 4.3, 4.4, 4.5_

- [ ] 6. Implement resume + concurrency safety
  - [ ] 6.1 Write `reset_in_progress()` and a resume test
    - A job left in `scraping` becomes `pendente` after `reset_in_progress()`; durable across a new `JobStore` over the same file
    - _Requirements: 5.2, 5.3_
  - [ ] 6.2 Guard `bump_attempt` with an `asyncio.Lock`; add a concurrency test
    - Fire N concurrent `bump_attempt` on one job → final `tentativas == N` (no lost increments)
    - _Requirements: 6.1, 6.2_
