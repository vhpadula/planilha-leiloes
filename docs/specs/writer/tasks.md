# Implementation Plan — writer

> Build order: **#4**. Depends on config + validator/complement types. Tested entirely
> against a generated `tmp_path` workbook — never the real `Possíveis_Leilões.xlsx`.

- [ ] 1. Build a test fixture workbook helper
  - In `tests/`, write a helper that creates a minimal `.xlsx` with the correct column-C labels for both abas and dummy formula rows below `max_write_row`
  - _Requirements: 3.4 (enables all writer tests)_

- [ ] 2. Define types and implement open + backup
  - Create `core/writer.py`; define `WriteResult`, `StructureMismatch`, `CellOccupied`
  - [ ] 2.1 Write `open()` and a test
    - `load_workbook`; create `leiloes_backup_YYYYMMDD.xlsx` once; raise `FileNotFoundError` if the planilha is absent; original unchanged until first `save`
    - _Requirements: 1.1, 1.2, 1.3_

- [ ] 3. Implement structure guard + column selection
  - [ ] 3.1 Write `verify_structure(aba)` and a drift test
    - Assert each `ROW_MAP` label sits in column C at its row; corrupt one label → `StructureMismatch`
    - _Requirements: 3.4_
  - [ ] 3.2 Write `next_empty_column(aba) -> int` and a test
    - Returns lowest col ≥ D whose data rows are empty; pre-filling D forces E
    - _Requirements: 2.2, 2.3_

- [ ] 4. Implement `write_imovel` (the golden path)
  - [ ] 4.1 Write field-writing within bounds + typing + nulls, with a golden test
    - Map fields via `ROW_MAP[aba]["fields"]`; skip non-applicable keys (`processo`/`banco`); never write a row > `max_write_row`; numbers as `float`, date as `date`, `None` → blank cell; reload file and assert values/types; snapshot formula rows to prove they're untouched
    - _Requirements: 2.1, 3.1, 3.2, 3.3, 4.1, 4.2, 4.3_
  - [ ] 4.2 Add hyperlink + low-confidence highlight, with tests
    - Endereço cell text = logradouro, hyperlink = auction URL; fill `FFFF00` for fields in `low_confidence_fields(data)`; existing fills on other cells untouched
    - _Requirements: 5.1, 6.1, 6.2_
  - [ ] 4.3 Add the no-overwrite guard + save policy, with tests
    - Occupied target cell with `overwrite=False` → `CellOccupied`; `write_imovel` calls `save()` before returning; existing formatting preserved on non-written cells; return `WriteResult{aba,col_idx,flagged_fields}`
    - _Requirements: 7.1, 7.2, 7.3, 7.4_
