# Requirements Document — db-state

## Introduction

`db/state.py` is the persistent job queue backed by SQLite via `aiosqlite`. It is the
durability layer that lets the orchestrator resume an interrupted run without
reprocessing already-written imóveis, and it doubles as an auditable history for the
lawyer. It owns the `jobs` table and exposes an async API; it never deletes rows — only
transitions status.

## Requirements

### Requirement 1: Schema initialization (idempotent)

**User Story:** As the orchestrator, I want the DB ready on first use, so that a fresh
checkout works with no manual setup.

#### Acceptance Criteria

1. WHEN `init()` is called THE module SHALL create the `jobs` table if it does not exist, matching the schema in `Architecture.md`.
2. WHEN `init()` is called and the table already exists THE module SHALL NOT error or drop data.
3. THE `jobs` table SHALL enforce `url` UNIQUE NOT NULL and default `status = 'pendente'`, `tentativas = 0`.

### Requirement 2: Enqueue links with dedupe

**User Story:** As an operator, I want to feed the same link list twice without creating
duplicate jobs, so that re-running `queue` is safe.

#### Acceptance Criteria

1. WHEN a URL is enqueued AND it is not already present THE module SHALL insert a new row with status `pendente`.
2. WHEN a URL is enqueued AND it already exists THE module SHALL leave the existing row unchanged (no duplicate, no status reset).
3. WHEN a batch of URLs is enqueued THE module SHALL report how many were newly added vs skipped.

### Requirement 3: Fetch next pending work

**User Story:** As the orchestrator, I want to pull the next job to process, so that I can
drive the pipeline.

#### Acceptance Criteria

1. WHEN `next_pending()` is called THE module SHALL return the oldest job whose status is `pendente` (or `None` if none remain).
2. WHEN a job is claimed for processing THE module SHALL be able to set an in-progress status (`scraping`/`extraindo`/`complementando`).
3. THE module SHALL allow querying all jobs filtered by status.

### Requirement 4: Update status and result fields (never delete)

**User Story:** As the lawyer, I want a permanent audit trail, so that I can see what
happened to each link.

#### Acceptance Criteria

1. WHEN a job's status is updated THE module SHALL also bump `updated_at`.
2. WHEN a job completes extraction THE module SHALL persist `json_result`, `aba`, and (after write) `col_idx`.
3. WHEN a job fails THE module SHALL persist `erro` and increment `tentativas`.
4. THE module SHALL NEVER DELETE a job row; status transitions only.
5. THE valid statuses SHALL be exactly: `pendente`, `scraping`, `extraindo`, `complementando`, `gravado`, `revisão`, `erro`.

### Requirement 5: Status summary and resume

**User Story:** As an operator, I want `status` to show counts, and I want an interrupted
run to resume, so that I trust the tool with large batches.

#### Acceptance Criteria

1. WHEN `summary()` is called THE module SHALL return counts grouped by status.
2. WHEN the process restarts THE module SHALL still expose jobs in their last-persisted status (durable across restarts).
3. WHERE a job was left mid-flight (e.g. `scraping`) on a prior run THE module SHALL allow the orchestrator to re-select it as work to redo.

### Requirement 6: Concurrency safety

**User Story:** As the orchestrator running async tasks, I want safe concurrent access.

#### Acceptance Criteria

1. WHEN multiple async tasks update different jobs concurrently THE module SHALL not corrupt the DB or lose writes.
2. THE module SHALL serialize or otherwise guard writes such that `tentativas` increments are not lost under concurrency.
