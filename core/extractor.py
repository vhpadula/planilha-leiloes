import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from config.settings import CLAUDE_MODEL, EXTRACT_EFFORT, EXTRACT_MAX_TOKENS, Settings
from core.validator import try_parse_json

logger = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "extractor.txt"
MAX_PAGE_CHARS: int = 100_000


def request_params(messages: list[dict]) -> dict:
    """Messages API params shared by the sync and batch paths."""
    return {
        "model": CLAUDE_MODEL,
        "max_tokens": EXTRACT_MAX_TOKENS,
        "output_config": {"effort": EXTRACT_EFFORT},
        "messages": messages,
    }


def response_text(content) -> str:
    """Text of the first text block. With thinking on, content[0] is usually a thinking block."""
    for block in content or []:
        if getattr(block, "type", None) == "text":
            return block.text
    return ""


@dataclass
class ExtractionResult:
    url: str
    raw_json: str | None
    status: Literal["ok", "failed"]
    error: str | None = None


class Extractor:
    def __init__(
        self,
        settings: Settings,
        client=None,
        prompt_path: Path | None = None,
    ) -> None:
        self._settings = settings

        if client is None:
            import anthropic

            client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        self._client = client

        path = prompt_path if prompt_path is not None else PROMPT_PATH
        if not path.exists():
            raise FileNotFoundError(f"Prompt file not found: {path}")
        self._template = path.read_text(encoding="utf-8")

        self._custom_id_to_url: dict[str, str] = {}

    def build_messages(self, page_text: str) -> list[dict]:
        if len(page_text) > MAX_PAGE_CHARS:
            logger.warning(
                "Page text truncated from %d to %d chars",
                len(page_text),
                MAX_PAGE_CHARS,
            )
            page_text = page_text[:MAX_PAGE_CHARS]
        prompt = self._template.replace("{PAGE_TEXT}", page_text)
        return [{"role": "user", "content": prompt}]

    async def extract_one(self, url: str, page_text: str) -> ExtractionResult:
        messages = self.build_messages(page_text)

        try:
            response = await self._client.messages.create(**request_params(messages))
            raw: str = response_text(response.content)
        except Exception as exc:
            return ExtractionResult(url=url, raw_json=None, status="failed", error=str(exc))

        if try_parse_json(raw) is not None:
            return ExtractionResult(url=url, raw_json=raw, status="ok")

        logger.warning("Non-JSON output for %s (stop_reason=%s), retrying once",
                       url, getattr(response, "stop_reason", None))
        try:
            response = await self._client.messages.create(**request_params(messages))
            raw = response_text(response.content)
        except Exception as exc:
            return ExtractionResult(url=url, raw_json=None, status="failed", error=str(exc))

        if try_parse_json(raw) is not None:
            return ExtractionResult(url=url, raw_json=raw, status="ok")

        return ExtractionResult(
            url=url,
            raw_json=raw,
            status="failed",
            error="non-JSON output after retry",
        )

    async def submit_batch(self, items: list[tuple[str, str]]) -> str:
        self._custom_id_to_url = {}
        requests = []
        for i, (url, page_text) in enumerate(items):
            custom_id = f"job-{i}"
            self._custom_id_to_url[custom_id] = url
            messages = self.build_messages(page_text)
            requests.append(
                {
                    "custom_id": custom_id,
                    "params": request_params(messages),
                }
            )
        batch = await self._client.messages.batches.create(requests=requests)
        return batch.id

    async def collect_batch(self, batch_id: str) -> list[ExtractionResult]:
        delay = 5
        while True:
            batch = await self._client.messages.batches.retrieve(batch_id)
            if batch.processing_status == "ended":
                break
            logger.info("Batch %s in progress, waiting %ds…", batch_id, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

        results: list[ExtractionResult] = []
        decoder = await self._client.messages.batches.results(batch_id)
        async for item in decoder:
            url = self._custom_id_to_url.get(item.custom_id, item.custom_id)
            if item.result.type == "succeeded":
                raw = response_text(item.result.message.content)
                results.append(ExtractionResult(url=url, raw_json=raw, status="ok"))
            else:
                error = str(getattr(item.result, "error", "batch entry failed"))
                results.append(
                    ExtractionResult(url=url, raw_json=None, status="failed", error=error)
                )

        return results
