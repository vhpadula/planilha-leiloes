import asyncio
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from config.settings import CLAUDE_MODEL, EXTRACT_EFFORT, load_settings
from core.extractor import MAX_PAGE_CHARS, ExtractionResult, Extractor

# ---- Fixtures ----

VALID_JSON = (
    '{"tipo":"judicial","endereco":"Rua A, 1","apartamento":null,"bairro":"Centro",'
    '"area_util":60,"matricula":null,"contribuinte":null,"data_2a_praca":"2026-05-20",'
    '"valor_2a_praca":100000,"processo":"1234-56.2020.8.26.0100","banco":null,'
    '"confianca":{"endereco":"alta","apartamento":"alta","bairro":"alta",'
    '"area_util":"alta","matricula":"alta","contribuinte":"alta",'
    '"data_2a_praca":"alta","valor_2a_praca":"alta","processo":"alta","banco":"alta"}}'
)


@pytest.fixture
def settings():
    return load_settings(
        {"ANTHROPIC_API_KEY": "sk-ant-test-key-12345", "PLANILHA_PATH": "/tmp/test.xlsx"}
    )


@pytest.fixture
def prompt_file(tmp_path: Path) -> Path:
    p = tmp_path / "extractor.txt"
    p.write_text("System: Extract.\n\n{PAGE_TEXT}")
    return p


def _content(text: str) -> list:
    """Like a real response with thinking on: a thinking block first, then the text."""
    thinking = MagicMock(type="thinking", thinking="")
    del thinking.text  # a thinking block has no .text
    return [thinking, MagicMock(type="text", text=text)]


def _make_response(text: str):
    resp = MagicMock()
    resp.content = _content(text)
    resp.stop_reason = "end_turn"
    return resp


def _make_batch(batch_id: str, processing_status: str = "ended"):
    b = MagicMock()
    b.id = batch_id
    b.processing_status = processing_status
    return b


def _make_succeeded_item(custom_id: str, text: str):
    item = MagicMock()
    item.custom_id = custom_id
    item.result = MagicMock()
    item.result.type = "succeeded"
    item.result.message = MagicMock()
    item.result.message.content = _content(text)
    return item


def _make_errored_item(custom_id: str, error_str: str = "API error"):
    item = MagicMock()
    item.custom_id = custom_id
    item.result = MagicMock()
    item.result.type = "errored"
    err = MagicMock()
    err.__str__ = lambda self: error_str
    item.result.error = err
    return item


def _make_mock_client():
    client = MagicMock()
    client.messages = MagicMock()
    client.messages.create = AsyncMock()
    client.messages.batches = MagicMock()
    client.messages.batches.create = AsyncMock()
    client.messages.batches.retrieve = AsyncMock()
    client.messages.batches.results = AsyncMock()
    return client


def _results_side_effect(items: list):
    """Return a coroutine side_effect that yields items as an async iterable."""

    async def _fake(batch_id, **kwargs):
        async def _gen():
            for item in items:
                yield item

        return _gen()

    return _fake


@pytest.fixture
def mock_client():
    return _make_mock_client()


@pytest.fixture
def extractor(settings, prompt_file, mock_client):
    return Extractor(settings, client=mock_client, prompt_path=prompt_file)


# ---- Task 1 + 2.1: prompt assembly ----

class TestBuildMessages:
    def test_substitutes_page_text(self, extractor):
        msgs = extractor.build_messages("hello world")
        assert "hello world" in msgs[0]["content"]
        assert "{PAGE_TEXT}" not in msgs[0]["content"]

    def test_returns_user_role(self, extractor):
        msgs = extractor.build_messages("text")
        assert msgs[0]["role"] == "user"

    def test_no_truncation_within_limit(self, extractor):
        text = "x" * (MAX_PAGE_CHARS - 1)
        msgs = extractor.build_messages(text)
        assert text in msgs[0]["content"]

    def test_truncates_long_text(self, extractor):
        text = "y" * (MAX_PAGE_CHARS + 500)
        msgs = extractor.build_messages(text)
        content = msgs[0]["content"]
        # The truncated text should appear (first MAX_PAGE_CHARS chars)
        assert "y" * MAX_PAGE_CHARS in content
        # The original over-length text should not appear in full
        assert len(content) < len(text) + 200  # template overhead is small

    def test_truncation_emits_warning(self, extractor, caplog):
        text = "z" * (MAX_PAGE_CHARS + 1)
        with caplog.at_level(logging.WARNING, logger="core.extractor"):
            extractor.build_messages(text)
        assert "truncated" in caplog.text.lower()

    def test_missing_prompt_file_raises(self, settings, mock_client, tmp_path):
        missing = tmp_path / "nonexistent.txt"
        with pytest.raises(FileNotFoundError, match="Prompt file not found"):
            Extractor(settings, client=mock_client, prompt_path=missing)


# ---- Task 3.1: synchronous extraction ----

class TestExtractOne:
    @pytest.mark.asyncio
    async def test_ok_returns_raw_json(self, extractor, mock_client):
        mock_client.messages.create.return_value = _make_response(VALID_JSON)

        result = await extractor.extract_one("http://example.com", "page text")

        assert result.status == "ok"
        assert result.raw_json == VALID_JSON
        assert result.url == "http://example.com"
        assert result.error is None

    @pytest.mark.asyncio
    async def test_retry_on_non_json_then_ok(self, extractor, mock_client):
        mock_client.messages.create.side_effect = [
            _make_response("Sorry, I cannot extract this."),
            _make_response(VALID_JSON),
        ]

        result = await extractor.extract_one("http://example.com", "page text")

        assert result.status == "ok"
        assert result.raw_json == VALID_JSON
        assert mock_client.messages.create.call_count == 2

    @pytest.mark.asyncio
    async def test_fail_after_two_non_json_responses(self, extractor, mock_client):
        mock_client.messages.create.side_effect = [
            _make_response("not json at all"),
            _make_response("still not json"),
        ]

        result = await extractor.extract_one("http://example.com", "page text")

        assert result.status == "failed"
        assert mock_client.messages.create.call_count == 2  # no third call

    @pytest.mark.asyncio
    async def test_api_exception_returns_failed(self, extractor, mock_client):
        mock_client.messages.create.side_effect = RuntimeError("network error")

        result = await extractor.extract_one("http://example.com", "page text")

        assert result.status == "failed"
        assert result.raw_json is None
        assert "network error" in result.error

    @pytest.mark.asyncio
    async def test_api_key_not_in_logs(self, extractor, mock_client, settings, caplog):
        mock_client.messages.create.side_effect = Exception("auth failure")
        with caplog.at_level(logging.DEBUG):
            await extractor.extract_one("http://example.com", "page text")
        assert settings.anthropic_api_key not in caplog.text

    @pytest.mark.asyncio
    async def test_no_sampling_params_and_effort_set(self, extractor, mock_client):
        # Sonnet 5.5 rejects temperature/top_p/top_k (HTTP 400); depth is set by effort.
        mock_client.messages.create.return_value = _make_response(VALID_JSON)
        await extractor.extract_one("http://example.com", "text")

        _, kwargs = mock_client.messages.create.call_args
        assert not {"temperature", "top_p", "top_k"} & set(kwargs)
        assert kwargs["output_config"] == {"effort": EXTRACT_EFFORT}
        assert kwargs["max_tokens"] >= 4096  # thinking tokens count against it

    @pytest.mark.asyncio
    async def test_reads_text_block_after_thinking_block(self, extractor, mock_client):
        mock_client.messages.create.return_value = _make_response(VALID_JSON)
        result = await extractor.extract_one("http://example.com", "text")
        assert result.status == "ok"
        assert result.raw_json == VALID_JSON

    @pytest.mark.asyncio
    async def test_calls_configured_model(self, extractor, mock_client):
        mock_client.messages.create.return_value = _make_response(VALID_JSON)
        await extractor.extract_one("http://example.com", "text")

        _, kwargs = mock_client.messages.create.call_args
        assert kwargs["model"] == CLAUDE_MODEL


# ---- Task 4.1: batch submission ----

class TestSubmitBatch:
    @pytest.mark.asyncio
    async def test_returns_batch_id(self, extractor, mock_client):
        mock_client.messages.batches.create.return_value = _make_batch("msgbatch-abc123")

        batch_id = await extractor.submit_batch(
            [("http://a.com", "text a"), ("http://b.com", "text b")]
        )

        assert batch_id == "msgbatch-abc123"

    @pytest.mark.asyncio
    async def test_builds_one_request_per_item(self, extractor, mock_client):
        mock_client.messages.batches.create.return_value = _make_batch("b1")

        await extractor.submit_batch(
            [("http://a.com", "text a"), ("http://b.com", "text b")]
        )

        _, kwargs = mock_client.messages.batches.create.call_args
        assert len(kwargs["requests"]) == 2

    @pytest.mark.asyncio
    async def test_custom_ids_are_stable_and_sequential(self, extractor, mock_client):
        mock_client.messages.batches.create.return_value = _make_batch("b1")

        await extractor.submit_batch(
            [("http://a.com", "text a"), ("http://b.com", "text b")]
        )

        _, kwargs = mock_client.messages.batches.create.call_args
        ids = [r["custom_id"] for r in kwargs["requests"]]
        assert ids == ["job-0", "job-1"]

    @pytest.mark.asyncio
    async def test_requests_include_model_and_messages(self, extractor, mock_client):
        mock_client.messages.batches.create.return_value = _make_batch("b1")

        await extractor.submit_batch([("http://a.com", "text")])

        _, kwargs = mock_client.messages.batches.create.call_args
        req = kwargs["requests"][0]
        assert req["params"]["model"] == CLAUDE_MODEL
        assert "temperature" not in req["params"]
        assert req["params"]["output_config"] == {"effort": EXTRACT_EFFORT}
        assert isinstance(req["params"]["messages"], list)
        assert len(req["params"]["messages"]) == 1


# ---- Task 4.2: batch collection ----

class TestCollectBatch:
    @pytest.mark.asyncio
    async def test_maps_results_to_urls(self, extractor, mock_client):
        extractor._custom_id_to_url = {
            "job-0": "http://a.com",
            "job-1": "http://b.com",
        }
        mock_client.messages.batches.retrieve.return_value = _make_batch("b1")
        # Results arrive out of order
        items = [
            _make_succeeded_item("job-1", VALID_JSON),
            _make_succeeded_item("job-0", VALID_JSON),
        ]
        mock_client.messages.batches.results.side_effect = _results_side_effect(items)

        results = await extractor.collect_batch("b1")

        urls = {r.url for r in results}
        assert urls == {"http://a.com", "http://b.com"}
        assert all(r.status == "ok" for r in results)

    @pytest.mark.asyncio
    async def test_entry_error_marks_that_url_failed(self, extractor, mock_client):
        extractor._custom_id_to_url = {
            "job-0": "http://a.com",
            "job-1": "http://b.com",
        }
        mock_client.messages.batches.retrieve.return_value = _make_batch("b1")
        items = [
            _make_succeeded_item("job-0", VALID_JSON),
            _make_errored_item("job-1"),
        ]
        mock_client.messages.batches.results.side_effect = _results_side_effect(items)

        results = await extractor.collect_batch("b1")

        by_url = {r.url: r for r in results}
        assert by_url["http://a.com"].status == "ok"
        assert by_url["http://b.com"].status == "failed"
        assert by_url["http://b.com"].raw_json is None

    @pytest.mark.asyncio
    async def test_polls_until_processing_status_ended(
        self, extractor, mock_client, monkeypatch
    ):
        extractor._custom_id_to_url = {"job-0": "http://a.com"}
        mock_client.messages.batches.retrieve.side_effect = [
            _make_batch("b1", "in_progress"),
            _make_batch("b1", "in_progress"),
            _make_batch("b1", "ended"),
        ]
        items = [_make_succeeded_item("job-0", VALID_JSON)]
        mock_client.messages.batches.results.side_effect = _results_side_effect(items)

        sleep_calls: list[float] = []

        async def fake_sleep(delay: float) -> None:
            sleep_calls.append(delay)

        monkeypatch.setattr(asyncio, "sleep", fake_sleep)

        results = await extractor.collect_batch("b1")

        assert mock_client.messages.batches.retrieve.call_count == 3
        assert len(sleep_calls) == 2
        assert results[0].status == "ok"

    @pytest.mark.asyncio
    async def test_delay_doubles_on_each_poll(self, extractor, mock_client, monkeypatch):
        extractor._custom_id_to_url = {"job-0": "http://a.com"}
        mock_client.messages.batches.retrieve.side_effect = [
            _make_batch("b1", "in_progress"),
            _make_batch("b1", "in_progress"),
            _make_batch("b1", "in_progress"),
            _make_batch("b1", "ended"),
        ]
        items = [_make_succeeded_item("job-0", VALID_JSON)]
        mock_client.messages.batches.results.side_effect = _results_side_effect(items)

        sleep_calls: list[float] = []

        async def fake_sleep(delay: float) -> None:
            sleep_calls.append(delay)

        monkeypatch.setattr(asyncio, "sleep", fake_sleep)
        await extractor.collect_batch("b1")

        assert sleep_calls == [5, 10, 20]

    @pytest.mark.asyncio
    async def test_unknown_custom_id_falls_back_to_custom_id(
        self, extractor, mock_client
    ):
        extractor._custom_id_to_url = {}  # empty map
        mock_client.messages.batches.retrieve.return_value = _make_batch("b1")
        items = [_make_succeeded_item("job-0", VALID_JSON)]
        mock_client.messages.batches.results.side_effect = _results_side_effect(items)

        results = await extractor.collect_batch("b1")

        assert results[0].url == "job-0"  # falls back to custom_id
