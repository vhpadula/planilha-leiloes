# Implementation Plan — extractor

> Build order: **#6**. Depends on config + `validator.try_parse_json`. The Anthropic client
> is injected and fully mocked in tests — no real API calls.

- [ ] 1. Author the prompt template and result type
  - Create `prompts/extractor.txt` with the standard prompt from `CLAUDE.md` including the `{PAGE_TEXT}` placeholder
  - Create `core/extractor.py`; define `ExtractionResult` dataclass and `MAX_PAGE_CHARS`
  - _Requirements: 1.1, 5.1_

- [ ] 2. Implement prompt assembly
  - [ ] 2.1 Write `Extractor.__init__(settings, client=None)` and `build_messages(page_text)` with tests
    - Load template once; substitute `{PAGE_TEXT}`; truncate to `MAX_PAGE_CHARS` and log when truncated; raise at construction if the prompt file is missing
    - _Requirements: 1.1, 1.2, 1.3_

- [ ] 3. Implement synchronous extraction with one-shot retry
  - [ ] 3.1 Write `extract_one(url, page_text) -> ExtractionResult` and tests with a mocked client
    - Call Messages API at `temp=0`; if `validator.try_parse_json` is `None`, retry exactly once at `temp=0`; tests cover ok / retry-then-ok / fail-twice (no third call); assert API key never logged
    - _Requirements: 2.1, 2.2, 2.3, 4.1, 4.2, 5.1, 5.2_

- [ ] 4. Implement batch extraction
  - [ ] 4.1 Write `submit_batch(items) -> batch_id` and tests
    - Build one batch entry per `(url, page_text)` with stable `custom_id`; return the batch id
    - _Requirements: 3.1, 3.2_
  - [ ] 4.2 Write `collect_batch(batch_id) -> list[ExtractionResult]` and tests
    - Poll until `ended`; map results back to URLs by `custom_id` (out-of-order safe); per-entry error → that URL `failed`, others `ok`
    - _Requirements: 3.3, 3.4, 4.3, 5.1_
