# Implementation Plan — config-settings

> Build order: **#1** (foundation; no internal deps). Pure + env loading, fully unit-testable.

- [ ] 1. Scaffold the config package and freeze the spreadsheet layout
  - Create `config/__init__.py` and `config/settings.py`
  - Define `AbaConfig` `TypedDict` (`start_data_row`, `max_write_row`, `fields`)
  - Copy `ROW_MAP` and `FIRST_DATA_COL = 4` verbatim from `Architecture.md` (the single source of truth)
  - _Requirements: 1.1, 1.2, 1.3, 1.4_

- [ ] 2. Add tunable constants
  - Add `CLAUDE_MODEL`, `BATCH_THRESHOLD`, `EXTRACT_TEMPERATURE`, `RETRY_BACKOFF_S`, `MAX_ATTEMPTS`
  - Add anti-bot tunables: `USER_AGENT`, `VIEWPORT`, `LOCALE`, `TIMEZONE_ID`, `DELAY_MIN_S`, `DELAY_MAX_S`, `SCRAPE_TIMEOUT_S`
  - Add `COMPLEMENT_CASCADE`, `COMPLEMENT_TIMEOUT_S`, `LOW_CONFIDENCE_COLOR`, `MAX_CONCURRENCY`
  - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7_

- [ ] 3. Implement env loading with fail-fast
  - [ ] 3.1 Define `Settings` frozen dataclass and a `__repr__`/`__str__` that redacts `anthropic_api_key`
    - Fields: `anthropic_api_key`, `planilha_path`, `log_level`, `db_path`, `browser_profile_dir`
    - _Requirements: 2.4_
  - [ ] 3.2 Implement `load_settings(env=None)` and `ConfigError`
    - Read from passed `env` or `os.environ`; apply defaults for `PLANILHA_PATH`, `LOG_LEVEL`, db path, profile dir
    - Raise `ConfigError` naming the variable when `ANTHROPIC_API_KEY` is missing; no file/network/browser side effects; no existence check on the planilha
    - _Requirements: 2.1, 2.2, 2.3, 2.5, 4.1, 4.2_

- [ ] 4. Write unit tests (no env mutation, no I/O)
  - [ ] 4.1 Test `load_settings({})` raises `ConfigError` mentioning `ANTHROPIC_API_KEY`; `load_settings({"ANTHROPIC_API_KEY":"x"})` yields the documented defaults
    - Assert `repr(settings)` and a captured log line never contain the key value
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 4.1_
  - [ ] 4.2 Test `ROW_MAP` invariants
    - Every `fields` row ≤ that aba's `max_write_row`; `Judiciais.max_write_row == 16`, `Extrajudiciais.max_write_row == 15`; `FIRST_DATA_COL == 4`
    - _Requirements: 1.1, 1.3, 1.4_
