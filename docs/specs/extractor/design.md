# Design — extractor

## Overview

`core/extractor.py` is the Anthropic API boundary. It loads the system prompt from
`prompts/extractor.txt`, builds one request per page, and runs either synchronously
(`extract_one`) or via the Message Batches API (`extract_batch` + `collect_batch`). It
returns raw JSON strings keyed by URL; validation is delegated to `validator`. The only
intelligence here is the **one-shot temp-0 retry** in sync mode when the output isn't
parseable JSON (decided via `validator.try_parse_json`).

## Architecture

```mermaid
graph TD
    txt[prompts/extractor.txt] --> build[build_messages page_text]
    build --> mode{mode}
    mode -- sync --> one[messages.create temp=0]
    one --> chk{try_parse_json ok?}
    chk -- no --> retry[retry once temp=0]
    chk -- yes --> res1[ExtractionResult ok]
    retry --> res2[ok or failed]
    mode -- batch --> sub[messages.batches.create custom_id=url]
    sub --> handle[batch_id]
    handle --> poll[poll until ended] --> map[map results by custom_id]
```

## Components and Interfaces

```python
from dataclasses import dataclass
from typing import Literal

@dataclass
class ExtractionResult:
    url: str
    raw_json: str | None            # model text (possibly fenced); None if no content
    status: Literal["ok", "failed"]
    error: str | None = None

class Extractor:
    def __init__(self, settings: Settings, client=None):  # client injectable for tests
        ...
    def build_messages(self, page_text: str) -> list[dict]:
        """Load prompt template, substitute {PAGE_TEXT}, bound length."""

    async def extract_one(self, url: str, page_text: str) -> ExtractionResult:
        """Sync Messages API at temp=0. One retry if try_parse_json() is None."""

    async def submit_batch(self, items: list[tuple[str, str]]) -> str:
        """items = [(url, page_text)]. custom_id = stable hash/index of url.
        Returns batch_id."""

    async def collect_batch(self, batch_id: str) -> list[ExtractionResult]:
        """Poll until the batch ended; map each result back to its url via custom_id.
        Per-entry API errors → ExtractionResult(status='failed')."""

PROMPT_PATH = "prompts/extractor.txt"
MAX_PAGE_CHARS: int   # truncation bound for {PAGE_TEXT}
```

- **Inputs:** `(url, page_text)` from scraper output; `Settings` (model, key, temperature).
- **Outputs:** `ExtractionResult` (sync) or `list[ExtractionResult]` (batch); `batch_id`.
- **Dependencies:** `anthropic`, `config-settings`, `validator.try_parse_json`. Env var: `ANTHROPIC_API_KEY`.

## Data Models

`ExtractionResult.raw_json` is intentionally a **string** (not parsed) — the validator owns
parsing so there's exactly one parser in the system. `custom_id` is the join key for batch:
`custom_id = f"job-{index}"` recorded alongside the URL so `collect_batch` can reassemble.

## Error Handling

| Scenario                              | Behavior                                                        |
|---------------------------------------|----------------------------------------------------------------|
| Page text too long                    | truncate to `MAX_PAGE_CHARS`, log a warning, proceed           |
| Sync output not parseable JSON        | retry once at `temp=0`; still bad → `status='failed'`          |
| API rate limit / 5xx (sync)           | surface as `failed` with error; orchestrator applies backoff   |
| Batch entry errored                   | that entry → `failed`; the rest of the batch is unaffected     |
| Batch still running                   | `collect_batch` polls with backoff until `ended`               |
| Missing prompt file                   | raise at construction (clear message)                          |
| API key                               | never logged; read only via `Settings`                         |

## Testing Strategy

- **Mock the Anthropic client entirely** — no real API calls in tests.
- **Unit:** `build_messages` substitutes `{PAGE_TEXT}` and truncates over-long input.
- **Unit (sync ok):** mocked client returns valid JSON text → `status='ok'`, `raw_json` set.
- **Unit (sync retry):** mocked client returns prose first, valid JSON on second call → exactly one retry, final `status='ok'`.
- **Unit (sync fail):** mocked client returns garbage twice → `status='failed'`, no third call.
- **Unit (batch map):** fake batch results out of order with `custom_id`s → `collect_batch` reassembles to the right URLs; one errored entry → that URL `failed`, others `ok`.
- Assert the API key is never present in any log record captured during tests.
