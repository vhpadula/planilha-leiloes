# Design — db-state

## Overview

`db/state.py` wraps an `aiosqlite` connection to the `jobs` table behind a small async API.
A single module-level connection (or a `JobStore` class holding one) serializes writes
through SQLite's own locking plus an `asyncio.Lock` for `tentativas` read-modify-write
safety. Rows are never deleted — only their `status`/result fields change — giving the
lawyer an auditable history and enabling crash-resume.

## Architecture

```mermaid
graph TD
    orch[orchestrator] -->|enqueue/next_pending/update| store[JobStore]
    cli[cli] -->|enqueue/summary| store
    store --> db[(SQLite: jobs)]
```

## Components and Interfaces

```python
from dataclasses import dataclass
from datetime import datetime

Status = Literal["pendente","scraping","extraindo","complementando","gravado","revisão","erro"]
IN_PROGRESS: set[str] = {"scraping","extraindo","complementando"}

@dataclass
class Job:
    id: int
    url: str
    aba: str | None
    col_idx: int | None
    status: Status
    tentativas: int
    json_result: str | None
    erro: str | None
    created_at: datetime
    updated_at: datetime

@dataclass
class EnqueueReport:
    added: int
    skipped: int

class JobStore:
    def __init__(self, db_path: Path): ...
    async def init(self) -> None: ...                       # CREATE TABLE IF NOT EXISTS
    async def enqueue(self, urls: list[str]) -> EnqueueReport
    async def next_pending(self) -> Job | None              # oldest status='pendente'
    async def get_by_status(self, status: Status) -> list[Job]
    async def all_jobs(self) -> list[Job]
    async def summary(self) -> dict[Status, int]            # counts grouped by status
    async def set_status(self, job_id: int, status: Status) -> None
    async def set_result(self, job_id: int, json_result: str, aba: str | None) -> None
    async def set_col_idx(self, job_id: int, col_idx: int) -> None
    async def record_error(self, job_id: int, erro: str) -> None   # status='erro', tentativas+=1
    async def bump_attempt(self, job_id: int) -> int               # tentativas+=1, returns new count
    async def reset_in_progress(self) -> int    # on startup: in-progress → 'pendente' for resume
    async def close(self) -> None
```

- **Inputs:** `db_path` (from `Settings.db_path`); urls; job ids; status strings.
- **Outputs:** `Job`, `EnqueueReport`, summary dict, attempt counts.
- **Dependencies:** `aiosqlite`, `config-settings` (for default path only). No other internal module.

## Data Models

The `jobs` table is exactly the DDL in `Architecture.md` (lines 213–226): `id` PK
autoincrement, `url` UNIQUE NOT NULL, `aba`, `col_idx`, `status` default `pendente`,
`tentativas` default 0, `json_result`, `erro`, `created_at`, `updated_at`. Every write sets
`updated_at = CURRENT_TIMESTAMP`.

## Error Handling

| Scenario                              | Behavior                                                            |
|---------------------------------------|---------------------------------------------------------------------|
| `enqueue` of an existing URL          | `INSERT ... ON CONFLICT(url) DO NOTHING`; counts as skipped         |
| Concurrent `bump_attempt` on same job | guarded by `asyncio.Lock` → no lost increment                       |
| Update of nonexistent `job_id`        | raise `KeyError`-style error (programming bug, surfaced not swallowed)|
| DB file locked (rare)                 | rely on aiosqlite/SQLite busy timeout; surface after timeout        |
| Delete requested                      | **not supported** — no delete method exists                          |

## Testing Strategy

- Run all tests against `db_path=":memory:"` or a `tmp_path` file — no shared state.
- **Unit:** `init()` twice is idempotent; second call doesn't error.
- **Unit:** `enqueue(["a","a","b"])` → `added=2, skipped=1`; re-`enqueue(["a"])` → `added=0`.
- **Unit:** `next_pending()` returns oldest pendente; returns `None` when none.
- **Unit:** `record_error` sets `status='erro'` and increments `tentativas`.
- **Unit:** no method deletes rows (assert row count never decreases across a sequence).
- **Unit (resume):** set a job to `scraping`, call `reset_in_progress()`, assert it's `pendente`.
- **Concurrency:** fire N concurrent `bump_attempt` on one job; assert final count == N.
