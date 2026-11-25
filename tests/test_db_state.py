import asyncio
from pathlib import Path

import pytest
import pytest_asyncio

from db.state import EnqueueReport, IN_PROGRESS, Job, JobStore


# ---- Helpers ----

@pytest_asyncio.fixture
async def store(tmp_path: Path) -> JobStore:
    s = JobStore(tmp_path / "test.db")
    await s.init()
    yield s
    await s.close()


@pytest_asyncio.fixture
async def mem_store() -> JobStore:
    s = JobStore(":memory:")
    await s.init()
    yield s
    await s.close()


# ---- Task 2.1: init (idempotent) ----

class TestInit:
    @pytest.mark.asyncio
    async def test_init_creates_table(self, store: JobStore):
        jobs = await store.all_jobs()
        assert jobs == []

    @pytest.mark.asyncio
    async def test_init_twice_is_idempotent(self, tmp_path: Path):
        s = JobStore(tmp_path / "idem.db")
        await s.init()
        await s.enqueue(["https://example.com"])
        await s.init()  # second call — should not drop data
        jobs = await s.all_jobs()
        assert len(jobs) == 1
        await s.close()

    @pytest.mark.asyncio
    async def test_default_status_is_pendente(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        jobs = await store.all_jobs()
        assert jobs[0].status == "pendente"
        assert jobs[0].tentativas == 0


# ---- Task 3.1: enqueue with dedupe ----

class TestEnqueue:
    @pytest.mark.asyncio
    async def test_new_urls_added(self, store: JobStore):
        report = await store.enqueue(["https://a.com", "https://b.com"])
        assert report.added == 2
        assert report.skipped == 0

    @pytest.mark.asyncio
    async def test_duplicate_in_batch_counted_as_skipped(self, store: JobStore):
        report = await store.enqueue(["https://a.com", "https://a.com", "https://b.com"])
        assert report.added == 2
        assert report.skipped == 1

    @pytest.mark.asyncio
    async def test_reenqueue_existing_skipped(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        report = await store.enqueue(["https://a.com"])
        assert report.added == 0
        assert report.skipped == 1

    @pytest.mark.asyncio
    async def test_reenqueue_does_not_reset_status(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        jobs = await store.all_jobs()
        await store.set_status(jobs[0].id, "gravado")
        await store.enqueue(["https://a.com"])
        jobs2 = await store.all_jobs()
        assert jobs2[0].status == "gravado"

    @pytest.mark.asyncio
    async def test_returns_enqueue_report(self, store: JobStore):
        report = await store.enqueue(["https://x.com"])
        assert isinstance(report, EnqueueReport)


# ---- Task 4.1: fetch + query ----

class TestFetch:
    @pytest.mark.asyncio
    async def test_next_pending_returns_oldest(self, store: JobStore):
        await store.enqueue(["https://first.com", "https://second.com"])
        job = await store.next_pending()
        assert job is not None
        assert job.url == "https://first.com"

    @pytest.mark.asyncio
    async def test_next_pending_none_when_empty(self, store: JobStore):
        assert await store.next_pending() is None

    @pytest.mark.asyncio
    async def test_next_pending_skips_non_pendente(self, store: JobStore):
        await store.enqueue(["https://a.com", "https://b.com"])
        jobs = await store.all_jobs()
        await store.set_status(jobs[0].id, "gravado")
        job = await store.next_pending()
        assert job is not None
        assert job.url == "https://b.com"

    @pytest.mark.asyncio
    async def test_get_by_status(self, store: JobStore):
        await store.enqueue(["https://a.com", "https://b.com"])
        jobs = await store.all_jobs()
        await store.set_status(jobs[0].id, "gravado")
        gravados = await store.get_by_status("gravado")
        assert len(gravados) == 1
        assert gravados[0].url == "https://a.com"

    @pytest.mark.asyncio
    async def test_summary_counts(self, store: JobStore):
        await store.enqueue(["https://a.com", "https://b.com", "https://c.com"])
        jobs = await store.all_jobs()
        await store.set_status(jobs[0].id, "gravado")
        await store.set_status(jobs[1].id, "erro")
        s = await store.summary()
        assert s["pendente"] == 1
        assert s["gravado"] == 1
        assert s["erro"] == 1

    @pytest.mark.asyncio
    async def test_all_jobs_returns_job_dataclass(self, store: JobStore):
        await store.enqueue(["https://z.com"])
        jobs = await store.all_jobs()
        assert isinstance(jobs[0], Job)


# ---- Task 5.1: mutations (never delete) ----

class TestMutations:
    @pytest.mark.asyncio
    async def test_set_status_updates_updated_at(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        job_before = (await store.all_jobs())[0]
        await store.set_status(job_before.id, "extraindo")
        job_after = (await store.all_jobs())[0]
        assert job_after.status == "extraindo"
        # updated_at should be >= created_at
        assert job_after.updated_at >= job_before.created_at

    @pytest.mark.asyncio
    async def test_set_result_persists_json_and_aba(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        job = (await store.all_jobs())[0]
        await store.set_result(job.id, '{"tipo": "judicial"}', "Judiciais")
        job2 = (await store.all_jobs())[0]
        assert job2.json_result == '{"tipo": "judicial"}'
        assert job2.aba == "Judiciais"

    @pytest.mark.asyncio
    async def test_set_col_idx(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        job = (await store.all_jobs())[0]
        await store.set_col_idx(job.id, 5)
        job2 = (await store.all_jobs())[0]
        assert job2.col_idx == 5

    @pytest.mark.asyncio
    async def test_record_error_sets_status_and_increments(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        job = (await store.all_jobs())[0]
        await store.record_error(job.id, "timeout")
        job2 = (await store.all_jobs())[0]
        assert job2.status == "erro"
        assert job2.tentativas == 1
        assert job2.erro == "timeout"

    @pytest.mark.asyncio
    async def test_row_count_never_decreases(self, store: JobStore):
        await store.enqueue(["https://a.com", "https://b.com"])
        count_before = len(await store.all_jobs())
        job = (await store.all_jobs())[0]
        await store.record_error(job.id, "err")
        await store.set_status(job.id, "pendente")
        count_after = len(await store.all_jobs())
        assert count_after == count_before

    @pytest.mark.asyncio
    async def test_set_status_unknown_id_raises(self, store: JobStore):
        with pytest.raises(KeyError):
            await store.set_status(9999, "gravado")

    @pytest.mark.asyncio
    async def test_set_result_unknown_id_raises(self, store: JobStore):
        with pytest.raises(KeyError):
            await store.set_result(9999, "{}", "Judiciais")

    @pytest.mark.asyncio
    async def test_set_col_idx_unknown_id_raises(self, store: JobStore):
        with pytest.raises(KeyError):
            await store.set_col_idx(9999, 4)

    @pytest.mark.asyncio
    async def test_record_error_unknown_id_raises(self, store: JobStore):
        with pytest.raises(KeyError):
            await store.record_error(9999, "err")


# ---- Task 6.1: resume ----

class TestResume:
    @pytest.mark.asyncio
    async def test_reset_in_progress_returns_pendente(self, store: JobStore):
        await store.enqueue(["https://a.com", "https://b.com", "https://c.com"])
        jobs = await store.all_jobs()
        await store.set_status(jobs[0].id, "scraping")
        await store.set_status(jobs[1].id, "extraindo")
        count = await store.reset_in_progress()
        assert count == 2
        pending = await store.get_by_status("pendente")
        assert len(pending) == 3  # all three back to pendente

    @pytest.mark.asyncio
    async def test_reset_does_not_affect_gravado(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        jobs = await store.all_jobs()
        await store.set_status(jobs[0].id, "gravado")
        await store.reset_in_progress()
        job = (await store.all_jobs())[0]
        assert job.status == "gravado"

    @pytest.mark.asyncio
    async def test_durable_across_new_instance(self, tmp_path: Path):
        db = tmp_path / "dur.db"
        s1 = JobStore(db)
        await s1.init()
        await s1.enqueue(["https://a.com"])
        jobs = await s1.all_jobs()
        await s1.set_status(jobs[0].id, "scraping")
        await s1.close()

        s2 = JobStore(db)
        await s2.init()
        await s2.reset_in_progress()
        job = (await s2.all_jobs())[0]
        assert job.status == "pendente"
        await s2.close()


# ---- Task 6.2: concurrency safety ----

class TestConcurrency:
    @pytest.mark.asyncio
    async def test_concurrent_bump_attempt(self, store: JobStore):
        await store.enqueue(["https://a.com"])
        job = (await store.all_jobs())[0]
        N = 20
        await asyncio.gather(*[store.bump_attempt(job.id) for _ in range(N)])
        job2 = (await store.all_jobs())[0]
        assert job2.tentativas == N

    @pytest.mark.asyncio
    async def test_concurrent_set_status_different_jobs(self, store: JobStore):
        urls = [f"https://u{i}.com" for i in range(10)]
        await store.enqueue(urls)
        jobs = await store.all_jobs()
        await asyncio.gather(*[
            store.set_status(j.id, "scraping") for j in jobs
        ])
        scraping = await store.get_by_status("scraping")
        assert len(scraping) == 10


class TestCleanUrl:
    def test_clean_url_strips_wrapped_whitespace(self):
        from db.state import clean_url
        wrapped = "https://x.com/sale/detail?id=1&utm_source\n  =Leilao&utm_medium=Lin\n  k"
        assert clean_url(wrapped) == "https://x.com/sale/detail?id=1&utm_source=Leilao&utm_medium=Link"
        assert clean_url("  https://x.com/a  ") == "https://x.com/a"

    @pytest.mark.asyncio
    async def test_enqueue_dedups_wrapped_url(self, store: JobStore):
        await store.enqueue(["https://x.com/a?b=1"])
        report = await store.enqueue(["https://x.com/a?b\n  =1", "   "])
        assert report.added == 0
        assert len(await store.all_jobs()) == 1


@pytest.mark.asyncio
class TestRequeue:
    async def _setup(self, store: JobStore):
        await store.enqueue(["https://a/1", "https://b/2", "https://a/3"])
        jobs = {j.url: j for j in await store.all_jobs()}
        await store.record_error(jobs["https://a/1"].id, "navigation timed out")
        await store.set_status(jobs["https://a/1"].id, "revisão")
        await store.record_error(jobs["https://b/2"].id, "blocked: captcha")
        await store.set_status(jobs["https://b/2"].id, "revisão")
        await store.set_status(jobs["https://a/3"].id, "gravado")
        return jobs

    async def test_default_requeues_all_revisao(self, store: JobStore):
        await self._setup(store)
        assert await store.requeue() == 2
        st = {j.url: (j.status, j.erro) for j in await store.all_jobs()}
        assert st["https://a/1"] == ("pendente", None)
        assert st["https://a/3"][0] == "gravado"

    async def test_filters(self, store: JobStore):
        await self._setup(store)
        assert await store.requeue(error_contains="timed") == 1
        assert await store.requeue(status="gravado", url_contains="a/3") == 1
