# Requirements Document — writer

## Introduction

`core/writer.py` writes a validated imóvel into the existing `.xlsx` using openpyxl,
respecting the fixed `ROW_MAP`. It is the most safety-critical module: it must never
overwrite the formula rows below each aba's `max_write_row`, must back up the file before
writing, must add a hyperlink on the endereço cell, highlight low-confidence fields yellow,
and save after each imóvel so a later crash can't lose earlier work.

## Requirements

### Requirement 1: Open existing workbook and back up

**User Story:** As the lawyer, I want my original spreadsheet preserved, so that a bug can't
destroy months of data.

#### Acceptance Criteria

1. WHEN the writer first opens the workbook THE writer SHALL create a backup copy named `leiloes_backup_YYYYMMDD.xlsx` before any write.
2. THE writer SHALL load the existing workbook (not create a new one) and preserve all existing sheets, cells, and formatting.
3. IF `PLANILHA_PATH` does not exist THE writer SHALL fail with a clear error (it does not invent a spreadsheet).

### Requirement 2: Aba detection and column selection

**User Story:** As the orchestrator, I want each imóvel placed in the right aba and a fresh
column, so that nothing is overwritten.

#### Acceptance Criteria

1. WHEN `tipo == "judicial"` THE writer SHALL target the `Judiciais` sheet; WHEN `extrajudicial`, the `Extrajudiciais` sheet.
2. WHEN placing a new imóvel THE writer SHALL select the next empty column at/after `FIRST_DATA_COL` (D), scanning the sheet's data rows.
3. THE writer SHALL return/persist the chosen `col_idx` so `db-state` can record it.

### Requirement 3: Field writing within bounds

**User Story:** As the lawyer, I want my automatic formulas (rows 17+/16+) untouched.

#### Acceptance Criteria

1. WHEN writing fields THE writer SHALL use only the rows in `ROW_MAP[aba]["fields"]`.
2. THE writer SHALL NEVER write to any row greater than `max_write_row` for that aba (16 Judiciais / 15 Extrajudiciais).
3. WHERE a field key does not apply to the aba (e.g. `processo` on Extrajudiciais, `banco` on Judiciais) THE writer SHALL skip it.
4. BEFORE writing THE writer SHALL assert the expected label is present in column C for that aba (structure sanity check); on mismatch → raise rather than write to the wrong row.

### Requirement 4: Cell value typing and nulls

**User Story:** As the lawyer, I want numbers as numbers and dates as dates, so that the
sheet's formulas and sorting work.

#### Acceptance Criteria

1. WHEN writing `area_util`, `valor_2a_praca`, `valor_m2`, `iptu`, `condominio` THE writer SHALL write `float`, not string.
2. WHEN writing `data_2a_praca` THE writer SHALL write a `datetime.date`.
3. WHEN a field is `None` THE writer SHALL leave the cell blank (never `"null"`/`"N/A"`).

### Requirement 5: Hyperlink on endereço

**User Story:** As the lawyer, I want to click the address to open the auction page.

#### Acceptance Criteria

1. WHEN writing the endereço cell THE writer SHALL set the display text to the logradouro and attach the auction URL as the cell hyperlink.

### Requirement 6: Low-confidence highlighting

**User Story:** As the lawyer, I want uncertain fields flagged, so that I know what to
double-check.

#### Acceptance Criteria

1. WHEN a present field has confidence `"baixa"` THE writer SHALL fill that field's cell with `FFFF00` (yellow).
2. THE writer SHALL NOT remove or alter existing fills on cells it is not flagging.

### Requirement 7: No-overwrite and save policy

**User Story:** As the lawyer, I want existing values protected and progress saved per item.

#### Acceptance Criteria

1. WHEN a target cell already has a value THE writer SHALL NOT overwrite it unless an explicit confirm/overwrite flag is set.
2. WHEN an imóvel finishes writing THE writer SHALL save the workbook (`wb.save`) before returning.
3. WHEN a write error occurs THE writer SHALL surface it without discarding data already extracted for that job (the orchestrator decides routing).
4. THE writer SHALL preserve existing cell formatting on cells it does not explicitly restyle.
