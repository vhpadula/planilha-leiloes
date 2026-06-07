# Requirements Document — orchestrator

## Introduction

`core/orchestrator.py` is the conductor. It builds the work queue, drives each link through
scrape → extract → validate → complement → write, controls async concurrency, applies the
retry/backoff schedule, routes failures per the failure-type table, resumes from SQLite,
shows tqdm progress, and decides Batch vs synchronous by queue size. Its prime directive:
**one bad leilão never aborts the whole run.**

## Requirements

### Requirement 1: Queue construction

**User Story:** As an operator, I want to populate the queue from a links file or from the
spreadsheet's existing column links, so that I can start a run.

#### Acceptance Criteria

1. WHEN given a links file THE orchestrator SHALL enqueue each non-empty line via `db-state` (dedup applies).
2. THE orchestrator SHALL be able to read existing auction links from the spreadsheet's data columns to seed the queue.
3. WHEN the queue is built THE orchestrator SHALL report how many jobs are pending.

### Requirement 2: Pipeline per job

**User Story:** As the lawyer, I want each link fully processed end to end.

#### Acceptance Criteria

1. FOR each pending job THE orchestrator SHALL run, in order: scrape → extract → validate → complement → write, updating the job status at each stage (`scraping`/`extraindo`/`complementando`/`gravado`).
2. WHEN a stage returns a non-`ok` outcome THE orchestrator SHALL apply the failure-routing rules (Req 4) instead of proceeding.
3. WHEN write succeeds THE orchestrator SHALL set status `gravado` and persist `col_idx`.

### Requirement 3: Concurrency and respectful pacing

**User Story:** As an operator, I want parallelism that's fast but not abusive.

#### Acceptance Criteria

1. THE orchestrator SHALL bound concurrency (asyncio) to a configured limit.
2. THE orchestrator SHALL ensure all workbook writes are serialized (single writer / async lock) to avoid xlsx corruption.
3. THE orchestrator SHALL honor the scraper's humanized delays (no aggressive same-host bursts).

### Requirement 4: Retry, backoff, and failure routing

**User Story:** As the lawyer, I want transient failures retried and hard failures parked
for review, so that the run maximizes good data without looping forever.

#### Acceptance Criteria

1. WHEN a retryable failure occurs (e.g. scrape timeout) THE orchestrator SHALL retry per the schedule `5s → 15s → 60s`, up to `MAX_ATTEMPTS` (4), then set status `revisão`.
2. WHEN a CAPTCHA/block is detected THE orchestrator SHALL set status `revisão` immediately with no retry.
3. WHEN extraction JSON is invalid THE orchestrator SHALL allow the extractor's single `temperature=0` retry, then `revisão`.
4. WHEN complement fails THE orchestrator SHALL still write the core fields, leaving complement cells blank.
5. WHEN a write fails THE orchestrator SHALL log the error and set status `erro` without losing already-extracted data, then continue to the next job.

### Requirement 5: Resume from persisted state

**User Story:** As an operator, I want to stop and restart without reprocessing finished
imóveis.

#### Acceptance Criteria

1. WHEN a run starts THE orchestrator SHALL skip jobs already in status `gravado`.
2. WHEN a run was interrupted THE orchestrator SHALL re-pick jobs left in an in-progress status and redo them safely (no duplicate column written for an already-`gravado` job).

### Requirement 6: Progress display

**User Story:** As an operator, I want live progress in the terminal.

#### Acceptance Criteria

1. WHILE processing THE orchestrator SHALL display a tqdm progress bar over the pending jobs.
2. THE progress display SHALL reflect completions, reviews, and errors as they happen.

### Requirement 7: Batch vs synchronous mode

**User Story:** As an operator, I want batch for monthly lots and sync for single-link tests.

#### Acceptance Criteria

1. WHEN the pending queue size exceeds the configured threshold (>10) AND batch mode is requested THE orchestrator SHALL use the extractor's Batch path.
2. WHEN running a single URL (`run --url`) THE orchestrator SHALL use synchronous extraction.
3. WHEN using batch THE orchestrator SHALL poll batch status and process results as they complete, persisting partial progress.

### Requirement 8: Fault isolation

**User Story:** As the lawyer, I want one broken link to never sink the whole batch.

#### Acceptance Criteria

1. WHEN any single job raises an unexpected exception THE orchestrator SHALL catch it, mark that job `erro` with the message, and continue with remaining jobs.
2. THE orchestrator SHALL never leave the workbook open/unsaved on exit.
