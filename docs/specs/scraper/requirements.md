# Requirements Document — scraper

## Introduction

`core/scraper.py` uses Playwright (Chromium, persistent context) to open an auction URL,
render JavaScript, and return clean page text for the extractor. It is responsible for
anti-bot hygiene (persistent profile, real user-agent/locale, humanized delays) and for
**detecting** blocks/CAPTCHAs so the orchestrator can route those to `revisão` without
retrying. It does not interpret content — only fetches and cleans it.

## Requirements

### Requirement 1: Render and extract clean text

**User Story:** As the extractor, I want clean, readable page text, so that the prompt isn't
polluted with scripts/markup.

#### Acceptance Criteria

1. WHEN given a URL THE scraper SHALL open it in a JS-rendering browser context and wait for content to load.
2. WHEN the page is loaded THE scraper SHALL return text with `<script>`/`<style>`/markup stripped (via BeautifulSoup).
3. THE scraper SHALL collapse excessive whitespace so the returned text is compact.
4. THE returned text SHALL preserve human-readable content order (address, values, process number, etc.).

### Requirement 2: Anti-bot configuration

**User Story:** As an operator, I want respectful, human-like scraping, so that sites are
less likely to block us and we stay ethical.

#### Acceptance Criteria

1. THE scraper SHALL launch a **persistent** Chromium context using the profile dir from config.
2. THE scraper SHALL set viewport, `user_agent`, `locale="pt-BR"`, and `timezone_id="America/Sao_Paulo"` per `Architecture.md`.
3. WHEN fetching pages in sequence THE scraper SHALL apply a randomized humanized delay within the configured bounds.
4. THE scraper SHALL NOT issue aggressive parallel requests to the same host.

### Requirement 3: Block / CAPTCHA detection (no retry)

**User Story:** As the orchestrator, I want blocked pages flagged distinctly from transient
errors, so that I send them to `revisão` instead of wasting retries.

#### Acceptance Criteria

1. WHEN the page shows a CAPTCHA or an access-denied/block indicator THE scraper SHALL return a result whose status indicates a block, with a `block_reason`.
2. WHEN a block is detected THE scraper SHALL NOT itself retry.
3. THE block-detection SHALL key off recognizable signals (e.g. known CAPTCHA markers, "acesso negado", HTTP 403 patterns) defined in a maintainable list.

### Requirement 4: Timeout and transient-error handling

**User Story:** As the orchestrator, I want timeouts surfaced as retryable, so that the
backoff schedule can apply.

#### Acceptance Criteria

1. WHEN a navigation exceeds the configured scraping timeout THE scraper SHALL return a result whose status indicates a (retryable) timeout.
2. WHEN any unexpected exception occurs THE scraper SHALL return a structured error result rather than letting the exception abort the orchestrator.
3. THE scraper SHALL always close/release the page it opened, even on failure.

### Requirement 5: Structured result contract

**User Story:** As the extractor and orchestrator, I want a predictable return shape.

#### Acceptance Criteria

1. THE scraper SHALL return a `PageResult` containing at least: `url`, `text` (str or None), `status` (`ok`/`blocked`/`timeout`/`error`), and `block_reason` (str or None).
2. WHEN status is not `ok` THE `text` MAY be `None` and the orchestrator SHALL rely on `status` to decide routing.
