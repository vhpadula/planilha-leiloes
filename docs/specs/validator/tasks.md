# Implementation Plan — validator

> Build order: **#2** (pure, no I/O). Freezes the `LeilaoData` contract every downstream
> consumer codes against. Fastest test suite — run first in CI.

- [ ] 1. Define the Pydantic models
  - Create `core/__init__.py` and `core/validator.py`
  - Define `ConfiancaModel` and `LeilaoData` exactly per `design.md` (types: `area_util:float`, `valor_2a_praca:float`, `data_2a_praca:date`, optionals `str|None`, `tipo` literal)
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6_

- [ ] 2. Implement tolerant JSON extraction
  - [ ] 2.1 Write `try_parse_json(raw) -> dict | None` and its tests first
    - Strip ```` ```json ```` fences / leading-trailing prose; return first `{...}` object or `None`
    - Tests: clean object parses; fenced object parses; prose-wrapped parses; pure garbage → `None`
    - _Requirements: 2.1, 2.2, 2.3_

- [ ] 3. Implement coercion + normalization validators
  - [ ] 3.1 Add field validators (and tests) for null-normalization and number/date coercion
    - `"" | "null" | "N/A" | "n/a"` → `None` on optionals; numeric strings → `float` (strip stray `R$`/spaces); `YYYY-MM-DD` (and `dd/mm/YYYY` fallback via dateutil) → `date`
    - _Requirements: 3.1, 3.2, 3.3, 3.4_

- [ ] 4. Implement cross-field rules and the unified error type
  - [ ] 4.1 Define `LeilaoValidationError` (bounded, secret-free message)
    - _Requirements: 6.1, 6.2_
  - [ ] 4.2 Add a model validator enforcing tipo↔processo/banco, with tests
    - judicial requires `processo` and forbids `banco`; extrajudicial requires `banco` and forbids `processo`; violations raise `LeilaoValidationError`
    - _Requirements: 4.1, 4.2, 4.3_

- [ ] 5. Implement the public entry points
  - [ ] 5.1 Write `parse_and_validate(raw) -> LeilaoData` wrapping parse → coerce → model → rules, funneling every failure into `LeilaoValidationError`
    - Tests: happy-path fixture yields correct types; missing-field / bad-number / no-JSON each raise `LeilaoValidationError` (never bare `JSONDecodeError`)
    - _Requirements: 2.3, 3.4, 6.1, 6.2_
  - [ ] 5.2 Write `low_confidence_fields(data) -> set[str]` and tests
    - Returns only present (non-null) fields whose confidence is `"baixa"`
    - _Requirements: 5.1, 5.2_
