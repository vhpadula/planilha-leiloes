# Implementation Plan — scraper

> Build order: **#5**. Depends on config. Pure helpers tested with saved HTML; the browser
> path tested with a mocked Playwright `page`. No live sites in tests.

- [ ] 1. Define the result contract
  - Create `core/scraper.py`; define `PageResult` dataclass and `PageStatus` literal
  - _Requirements: 5.1, 5.2_

- [ ] 2. Implement pure HTML helpers (test-first)
  - [ ] 2.1 Write `clean_html(html) -> str` and tests against `tests/fixtures/pages/*.html`
    - Drop `<script>`/`<style>`/nav/footer; collapse whitespace; assert content survives, markup doesn't
    - _Requirements: 1.2, 1.3, 1.4_
  - [ ] 2.2 Write `detect_block(html, text) -> str | None` + `BLOCK_MARKERS` and tests
    - Returns a reason for a saved CAPTCHA/access-denied fixture; `None` for a normal auction fixture
    - _Requirements: 3.1, 3.3_

- [ ] 3. Implement the Scraper context manager
  - [ ] 3.1 Write `__init__`, `__aenter__` (launch_persistent_context with profile/UA/viewport/locale/tz), `__aexit__`
    - Pull all settings from config; no aggressive parallelism
    - _Requirements: 2.1, 2.2, 2.4_

- [ ] 4. Implement `fetch()` with routing and never-raise guarantee
  - [ ] 4.1 Write `fetch(url) -> PageResult` and tests with a mocked `page`
    - Apply humanized delay before navigating; on success → clean text + `status='ok'`; CAPTCHA → `blocked` + reason (no self-retry); timeout → `timeout`; other exception → `error`; always close the page in `finally`; never raises
    - _Requirements: 1.1, 2.3, 3.1, 3.2, 4.1, 4.2, 4.3, 5.1, 5.2_

- [ ] 5. Add real-page fixtures
  - Save 2–3 real auction pages + 1 CAPTCHA page under `tests/fixtures/pages/` and harden `clean_html`/`detect_block` against them
  - _Requirements: 1.2, 3.1, 3.3_
