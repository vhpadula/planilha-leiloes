# Requirements Document — complement

## Introduction

`core/complement.py` enriches an imóvel with market data not present on the auction page:
valor m² (5º andar), IPTU mensal, and condomínio mensal. It searches a fallback cascade —
QuintoAndar → VivaReal → OLX → Prefeitura SP (IPTU only) → blank — using Playwright, with a
per-step timeout. Wrong data is worse than no data, so a result is only accepted when the
bairro matches; otherwise the cascade continues or the cell is left blank for manual fill.

## Requirements

### Requirement 1: Fallback cascade

**User Story:** As the writer, I want a best-effort enrichment with graceful degradation, so
that one blocked portal doesn't lose the other fields.

#### Acceptance Criteria

1. WHEN enriching an address THE module SHALL try sources in the configured order: QuintoAndar → VivaReal → OLX → Prefeitura SP.
2. WHEN a source returns acceptable data THE module SHALL stop the cascade for the fields that source provided.
3. WHEN all sources fail for a field THE module SHALL leave that field empty and mark it `"busca manual"`.
4. WHERE Prefeitura SP is consulted THE module SHALL only attempt to obtain IPTU from it.

### Requirement 2: Bairro validation (avoid wrong listing)

**User Story:** As the lawyer, I want enrichment data to actually be for the right
neighborhood, so that I don't get a m² price from the wrong area.

#### Acceptance Criteria

1. WHEN a candidate listing is found THE module SHALL verify its bairro matches the imóvel's bairro (case/accents-insensitive) before accepting its numbers.
2. IF the bairro does not match THE module SHALL reject that candidate and continue the cascade.

### Requirement 3: Field extraction

**User Story:** As the writer, I want the three numeric fields normalized.

#### Acceptance Criteria

1. THE module SHALL extract `valor_m2`, `iptu`, and `condominio` as numbers (BR currency normalized: `R$ 1.234,56` → `1234.56`).
2. WHEN a field is not found on an accepted listing THE module SHALL return `None` for that field (not zero, not string).

### Requirement 4: Timeout and block handling per step

**User Story:** As the orchestrator, I want bounded enrichment time, so that one slow portal
doesn't stall the whole run.

#### Acceptance Criteria

1. WHEN a source exceeds the configured per-step timeout (15 s) THE module SHALL abandon that source and move to the next.
2. WHEN a source is blocked/CAPTCHA THE module SHALL move to the next source (no retry).
3. THE module SHALL never raise out to the orchestrator for a complement failure; missing data degrades to blank.

### Requirement 5: Output contract

**User Story:** As the writer, I want a predictable, optional-field result.

#### Acceptance Criteria

1. THE module SHALL return a `ComplementData` with optional `valor_m2`, `iptu`, `condominio` and a per-field `source` (or `"busca manual"`).
2. THE result SHALL be safe to write directly: `None` fields become blank cells.
