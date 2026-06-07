# Design — scraper

## Overview

`core/scraper.py` owns a persistent Playwright Chromium context and fetches one URL at a
time into clean text. The public surface is a `Scraper` async context manager (so the
browser is opened once and reused) with a `fetch(url) -> PageResult` method. Block/CAPTCHA
detection is a pure function over the HTML/text so it can be unit-tested against saved
fixtures without a browser.

## Architecture

```mermaid
graph TD
    url --> nav[page.goto + wait]
    nav --> html[page.content]
    html --> detect{block/captcha?}
    detect -- yes --> blocked[PageResult status=blocked]
    detect -- no --> clean[BeautifulSoup strip scripts/styles + collapse ws]
    clean --> ok[PageResult status=ok, text]
    nav -. timeout .-> to[PageResult status=timeout]
    nav -. exception .-> errr[PageResult status=error]
```

## Components and Interfaces

```python
from dataclasses import dataclass
from typing import Literal

PageStatus = Literal["ok", "blocked", "timeout", "error"]

@dataclass
class PageResult:
    url: str
    text: str | None
    status: PageStatus
    block_reason: str | None = None
    error: str | None = None

class Scraper:
    def __init__(self, settings: Settings): ...
    async def __aenter__(self) -> "Scraper":   # launch_persistent_context
    async def __aexit__(self, *exc) -> None:    # close context
    async def fetch(self, url: str) -> PageResult:
        """Navigate, detect blocks, return clean text. Never raises; always
        returns a PageResult. Applies a humanized delay before navigating."""

# Pure helpers (unit-testable without a browser)
def clean_html(html: str) -> str:
    """BeautifulSoup: drop script/style/nav/footer noise; collapse whitespace."""

def detect_block(html: str, text: str) -> str | None:
    """Return a block_reason if CAPTCHA/access-denied markers are present, else None."""

BLOCK_MARKERS: tuple[str, ...]   # e.g. "captcha", "acesso negado", "verifique que você é humano", cf-challenge ids
```

- **Inputs:** `url: str`; `Settings` (profile dir, UA, viewport, locale, tz, timeout, delays).
- **Outputs:** `PageResult`.
- **Dependencies:** `playwright` (async), `beautifulsoup4`, `config-settings`. System tool: `playwright install chromium`.

## Data Models

`PageResult` is the scraper→extractor contract. `status="ok"` guarantees `text` is non-empty;
any other status means the orchestrator routes by status (timeout→retry, blocked→revisão).

## Error Handling

| Scenario                       | `status`   | Notes                                          |
|--------------------------------|------------|------------------------------------------------|
| CAPTCHA / access denied        | `blocked`  | `block_reason` set; **no retry** by caller     |
| Navigation timeout             | `timeout`  | retryable by orchestrator backoff              |
| DNS / connection / JS crash    | `error`    | `error` message set; retryable                 |
| Empty body after load          | `error`    | treated as a soft failure, retryable           |
| Always                         | —          | page/route closed in `finally`; never leaks    |

## Testing Strategy

- **Unit (pure, no browser):** `clean_html(fixture_html)` strips `<script>`/`<style>` and collapses whitespace; assert known content survives and markup doesn't.
- **Unit (pure):** `detect_block` returns a reason for a saved CAPTCHA-page fixture and `None` for a normal auction-page fixture.
- **Integration (mocked Playwright):** monkeypatch the `page` object so `goto` raises `TimeoutError` → `PageResult.status == "timeout"`; `page.content()` returns fixture HTML → `status == "ok"` with cleaned text.
- **No live site is ever hit in tests** — all HTML comes from `tests/fixtures/pages/*.html`.
- Collect 2–3 real auction-page fixtures (saved manually) to harden `clean_html`/`detect_block`.
