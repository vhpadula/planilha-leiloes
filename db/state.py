import re
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import aiosqlite

Status = Literal[
    "pendente",
    "scraping",
    "extraindo",
    "complementando",
    "gravado",
    "revisão",
    "removido",   # auction page no longer exists (404 / lot removed); not retried by default
    "erro",
]

IN_PROGRESS: set[str] = {"scraping", "extraindo", "complementando"}

_DDL = """
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    url         TEXT NOT NULL UNIQUE,
    aba         TEXT,
    col_idx     INTEGER,
    status      TEXT DEFAULT 'pendente',
    tentativas  INTEGER DEFAULT 0,
    json_result TEXT,
    erro        TEXT,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);
"""


def clean_url(url: str) -> str:
    """URLs never contain whitespace; a terminal-wrapped paste does ("...?a=1<newline>  &b=2")."""
    return re.sub(r"\s+", "", url or "")


@dataclass
class Job:
    id: int
    url: str
    aba: str | None
    col_idx: int | None
    status: str
    tentativas: int
    json_result: str | None
    erro: str | None
    created_at: datetime
    updated_at: datetime


@dataclass
class EnqueueReport:
    added: int
    skipped: int


def _row_to_job(row: aiosqlite.Row) -> Job:
    def _dt(val: str | None) -> datetime:
        if val is None:
            return datetime.now(timezone.utc).replace(tzinfo=None)
        try:
            return datetime.fromisoformat(val)
        except ValueError:
            return datetime.now(timezone.utc).replace(tzinfo=None)

    return Job(
        id=row["id"],
        url=row["url"],
        aba=row["aba"],
        col_idx=row["col_idx"],
        status=row["status"],
        tentativas=row["tentativas"],
        json_result=row["json_result"],
        erro=row["erro"],
        created_at=_dt(row["created_at"]),
        updated_at=_dt(row["updated_at"]),
    )


class JobStore:
    def __init__(self, db_path: Path | str) -> None:
        self._db_path = str(db_path)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def init(self) -> None:
        self._conn = await aiosqlite.connect(self._db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute(_DDL)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _require(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("JobStore not initialised — call await store.init() first")
        return self._conn

    async def enqueue(self, urls: list[str]) -> EnqueueReport:
        conn = self._require()
        seen: set[str] = set()
        added = 0
        skipped = 0
        for url in map(clean_url, urls):
            if not url:
                continue
            if url in seen:
                skipped += 1
                continue
            seen.add(url)
            cursor = await conn.execute(
                "INSERT OR IGNORE INTO jobs (url) VALUES (?)", (url,)
            )
            if cursor.rowcount == 1:
                added += 1
            else:
                skipped += 1
        await conn.commit()
        return EnqueueReport(added=added, skipped=skipped)

    async def next_pending(self) -> Job | None:
        conn = self._require()
        cursor = await conn.execute(
            "SELECT * FROM jobs WHERE status = 'pendente' ORDER BY id ASC LIMIT 1"
        )
        row = await cursor.fetchone()
        return _row_to_job(row) if row else None

    async def get(self, job_id: int) -> Job | None:
        conn = self._require()
        cursor = await conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,))
        row = await cursor.fetchone()
        return _row_to_job(row) if row else None

    async def get_by_status(self, status: Status) -> list[Job]:
        conn = self._require()
        cursor = await conn.execute(
            "SELECT * FROM jobs WHERE status = ? ORDER BY id ASC", (status,)
        )
        rows = await cursor.fetchall()
        return [_row_to_job(r) for r in rows]

    async def all_jobs(self) -> list[Job]:
        conn = self._require()
        cursor = await conn.execute("SELECT * FROM jobs ORDER BY id ASC")
        rows = await cursor.fetchall()
        return [_row_to_job(r) for r in rows]

    async def summary(self) -> dict[str, int]:
        conn = self._require()
        cursor = await conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM jobs GROUP BY status"
        )
        rows = await cursor.fetchall()
        return {r["status"]: r["cnt"] for r in rows}

    async def set_status(self, job_id: int, status: Status) -> None:
        conn = self._require()
        cursor = await conn.execute(
            "UPDATE jobs SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (status, job_id),
        )
        await conn.commit()
        if cursor.rowcount == 0:
            raise KeyError(f"No job with id={job_id}")

    async def set_result(self, job_id: int, json_result: str, aba: str | None) -> None:
        conn = self._require()
        cursor = await conn.execute(
            "UPDATE jobs SET json_result = ?, aba = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (json_result, aba, job_id),
        )
        await conn.commit()
        if cursor.rowcount == 0:
            raise KeyError(f"No job with id={job_id}")

    async def set_col_idx(self, job_id: int, col_idx: int, aba: str | None = None) -> None:
        conn = self._require()
        cursor = await conn.execute(
            "UPDATE jobs SET col_idx = ?, aba = COALESCE(?, aba), "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (col_idx, aba, job_id),
        )
        await conn.commit()
        if cursor.rowcount == 0:
            raise KeyError(f"No job with id={job_id}")

    async def record_error(self, job_id: int, erro: str) -> None:
        async with self._lock:
            conn = self._require()
            cursor = await conn.execute(
                """UPDATE jobs
                   SET status = 'erro',
                       erro = ?,
                       tentativas = tentativas + 1,
                       updated_at = CURRENT_TIMESTAMP
                   WHERE id = ?""",
                (erro, job_id),
            )
            await conn.commit()
        if cursor.rowcount == 0:
            raise KeyError(f"No job with id={job_id}")

    async def bump_attempt(self, job_id: int) -> int:
        async with self._lock:
            conn = self._require()
            cursor = await conn.execute(
                """UPDATE jobs
                   SET tentativas = tentativas + 1,
                       updated_at = CURRENT_TIMESTAMP
                   WHERE id = ?""",
                (job_id,),
            )
            await conn.commit()
            if cursor.rowcount == 0:
                raise KeyError(f"No job with id={job_id}")
            cursor2 = await conn.execute(
                "SELECT tentativas FROM jobs WHERE id = ?", (job_id,)
            )
            row = await cursor2.fetchone()
        return row["tentativas"]

    async def requeue(
        self,
        status: str = "revisão",
        error_contains: str | None = None,
        url_contains: str | None = None,
    ) -> int:
        """Put jobs back to 'pendente' (clearing the error) so the next run retries them."""
        conn = self._require()
        sql = "UPDATE jobs SET status = 'pendente', erro = NULL, updated_at = CURRENT_TIMESTAMP WHERE 1=1"
        params: list[str] = []
        if status != "all":
            sql += " AND status = ?"
            params.append(status)
        if error_contains:
            sql += " AND erro LIKE ?"
            params.append(f"%{error_contains}%")
        if url_contains:
            sql += " AND url LIKE ?"
            params.append(f"%{url_contains}%")
        cursor = await conn.execute(sql, params)
        await conn.commit()
        return cursor.rowcount

    async def reset_in_progress(self) -> int:
        conn = self._require()
        placeholders = ",".join("?" * len(IN_PROGRESS))
        cursor = await conn.execute(
            f"UPDATE jobs SET status = 'pendente', updated_at = CURRENT_TIMESTAMP "
            f"WHERE status IN ({placeholders})",
            tuple(IN_PROGRESS),
        )
        await conn.commit()
        return cursor.rowcount
