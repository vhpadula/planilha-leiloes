# Requirements Document — extractor

## Introduction

`core/extractor.py` is the Claude API layer. It assembles the prompt from
`prompts/extractor.txt` + the scraped page text, calls the Anthropic API in either
**Batch** (default for lots > 10) or **synchronous** (single link / interactive) mode, and
returns the raw JSON string for each URL. It does not validate the JSON — that is
`validator`'s job — but it owns the one-shot retry at `temperature=0` when output is
unparseable.

## Requirements

### Requirement 1: Prompt assembly

**User Story:** As a developer, I want the prompt template kept in a file, so that the
lawyer/operator can tweak extraction wording without touching code.

#### Acceptance Criteria

1. THE extractor SHALL load the system prompt from `prompts/extractor.txt`.
2. WHEN building a request THE extractor SHALL substitute the page text into the `{PAGE_TEXT}` placeholder.
3. WHEN the page text is very long THE extractor SHALL truncate or otherwise bound it to stay within model context limits, logging that truncation occurred.

### Requirement 2: Synchronous extraction (single)

**User Story:** As an operator testing one link, I want an immediate result, so that I can
debug quickly.

#### Acceptance Criteria

1. WHEN called in sync mode with one page's text THE extractor SHALL call the Messages API with the configured model and return the raw JSON string.
2. THE extractor SHALL use `temperature=0` for deterministic extraction by default.
3. THE extractor SHALL NOT print or log the API key.

### Requirement 3: Batch extraction (lots)

**User Story:** As an operator running a monthly lot, I want 50%-cheaper batch processing,
so that costs stay near ~$5/mo for 500 imóveis.

#### Acceptance Criteria

1. WHEN called in batch mode with many pages THE extractor SHALL submit a Message Batches request, one entry per URL, each tagged with a stable `custom_id` mapping back to its job/URL.
2. WHEN the batch is submitted THE extractor SHALL return a batch handle/id that the orchestrator can poll.
3. WHEN the batch completes THE extractor SHALL map each result back to its originating URL via `custom_id`.
4. IF an individual entry in the batch errored THE extractor SHALL surface that per-entry error without failing the whole batch.

### Requirement 4: Invalid-output retry

**User Story:** As the orchestrator, I want one automatic retry on malformed output before
giving up, so that transient model formatting blips don't cost a manual review.

#### Acceptance Criteria

1. WHEN the returned text is not parseable as JSON (checked via the validator's parse step) THE extractor SHALL retry exactly once with `temperature=0`.
2. IF the retry also fails to produce parseable JSON THE extractor SHALL return the raw text and signal failure so the orchestrator routes the job to `revisão`.
3. THE single-retry policy SHALL apply to sync mode; batch entries that fail SHALL be routed to `revisão` (no per-entry batch retry in v1).

### Requirement 5: Output contract

**User Story:** As the validator/orchestrator, I want a predictable return shape.

#### Acceptance Criteria

1. THE extractor SHALL return, per URL, the raw JSON string plus a status flag (`ok`/`failed`).
2. THE extractor SHALL NOT mutate or partially parse the JSON beyond what's needed to decide retry.
