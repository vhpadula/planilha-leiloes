# Implementation Plan — complement

> Build order: **#7**. Depends on config. Adapters tested with saved portal HTML; cascade
> tested with stubbed adapters. No live portals in tests.

- [ ] 1. Define the result type and pure helpers (test-first)
  - Create `core/complement.py`; define `ComplementData` dataclass and the `SourceAdapter` protocol
  - [ ] 1.1 Write `parse_brl(s) -> float | None` and `bairro_matches(candidate, expected) -> bool` with tests
    - `parse_brl("R$ 1.234,56") == 1234.56`; `parse_brl("—") is None`; `bairro_matches("Consolação","consolacao") is True`; mismatch False
    - _Requirements: 2.1, 2.2, 3.1, 3.2_

- [ ] 2. Implement the source adapters
  - [ ] 2.1 Write QuintoAndar, VivaReal, OLX adapters (uniform `search`) and tests against `tests/fixtures/portals/*.html`
    - Each returns partial `ComplementData` only when bairro matches, else `None`; respects `COMPLEMENT_TIMEOUT_S`; returns `None` on block/timeout
    - _Requirements: 1.1, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2_
  - [ ] 2.2 Write the Prefeitura SP adapter (IPTU only) and test
    - Contributes only `iptu`; never `valor_m2`/`condominio`
    - _Requirements: 1.4, 3.1_

- [ ] 3. Implement the cascade
  - [ ] 3.1 Write `Complementer.enrich(endereco, bairro) -> ComplementData` and tests with stubbed adapters
    - Walk `COMPLEMENT_CASCADE`; stop per-field once filled; unfound fields → `sources[field]="busca manual"`; a throwing adapter is swallowed and `enrich` still returns a value (never raises)
    - _Requirements: 1.2, 1.3, 3.2, 4.3, 5.1, 5.2_
