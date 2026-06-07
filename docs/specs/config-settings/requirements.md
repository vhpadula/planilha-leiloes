# Requirements Document — config-settings

## Introduction

`config/settings.py` is the single source of truth for the whole system. It loads and
validates environment variables, exposes the fixed spreadsheet layout (`ROW_MAP`,
`FIRST_DATA_COL`), and centralizes every tunable constant (retry schedule, timeouts,
model name, humanized-delay bounds, portal cascade order, highlight color). Every other
module imports from here; nothing here imports from another module. Misconfiguration must
fail fast and loud, before any scraping or API spend happens.

## Requirements

### Requirement 1: Spreadsheet layout source of truth

**User Story:** As a developer of `writer`, I want the row/column map in one place, so that
a spreadsheet structure change is a one-line edit and never sprinkled across modules.

#### Acceptance Criteria

1. WHERE a module needs a field's row number THE config module SHALL expose `ROW_MAP` keyed by aba name (`"Judiciais"`, `"Extrajudiciais"`) exactly as defined in `Architecture.md`.
2. THE config module SHALL expose `FIRST_DATA_COL = 4` (column D) as the first imóvel column.
3. WHERE an aba is defined THE `ROW_MAP` entry SHALL include `start_data_row`, `max_write_row`, and a `fields` dict mapping field key → row number.
4. THE config module SHALL NOT contain any row number for fields below `max_write_row` (16 for Judiciais, 15 for Extrajudiciais).

### Requirement 2: Environment variable loading and validation

**User Story:** As an operator, I want the script to refuse to start when required config is
missing, so that I don't waste a batch run or get a half-written spreadsheet.

#### Acceptance Criteria

1. WHEN the module is imported AND `ANTHROPIC_API_KEY` is unset THE config module SHALL raise a clear configuration error naming the missing variable.
2. THE config module SHALL read `PLANILHA_PATH` (default `./Possíveis_Leilões.xlsx`) and expose it as a resolved path.
3. THE config module SHALL read `LOG_LEVEL` (default `INFO`) and expose it.
4. IF `ANTHROPIC_API_KEY` is present THE config module SHALL NOT log, print, or otherwise expose its value.
5. WHEN `PLANILHA_PATH` is read THE config module SHALL NOT require the file to exist at import time (it may be created/validated later by `writer`).

### Requirement 3: Centralized tunable constants

**User Story:** As a developer, I want all magic numbers in one place, so that tuning
anti-bot behavior or retry timing doesn't mean hunting through modules.

#### Acceptance Criteria

1. THE config module SHALL expose the Claude model id (`claude-sonnet-4-6`).
2. THE config module SHALL expose the retry backoff schedule (`[5, 15, 60]` seconds) and `MAX_ATTEMPTS = 4`.
3. THE config module SHALL expose humanized-delay bounds (`2.5`–`6.0` s) and per-step complement timeout (`15` s) and scraping timeout.
4. THE config module SHALL expose the low-confidence highlight color (`FFFF00`).
5. THE config module SHALL expose the complement cascade order (`["quintoandar", "vivareal", "olx", "prefeitura_sp"]`).
6. THE config module SHALL expose the SQLite DB path and the Playwright persistent-profile dir.
7. THE config module SHALL expose the batch-vs-sync threshold (queue size `> 10` → batch).

### Requirement 4: Fail-fast and import safety

**User Story:** As an operator, I want configuration errors surfaced immediately and clearly.

#### Acceptance Criteria

1. WHEN a required variable is missing THE config module SHALL raise before any network, file, or browser resource is touched.
2. THE config module SHALL be importable without side effects beyond reading env vars (no file writes, no network).
