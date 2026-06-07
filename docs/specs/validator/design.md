# Design — validator

## Overview

`core/validator.py` is pure (no I/O). It exposes the Pydantic models (`LeilaoData`,
`ConfiancaModel`), a tolerant `parse_and_validate(raw: str) -> LeilaoData` entry point, and a
`low_confidence_fields(data) -> set[str]` helper. All failure modes funnel into one
exception type, `LeilaoValidationError`, whose message is safe to persist in SQLite `erro`.

## Architecture

```mermaid
graph TD
    raw[raw JSON str from extractor] --> strip[strip markdown/prose -> JSON obj]
    strip --> coerce[field coercion: float/date/null-normalize]
    coerce --> model[Pydantic LeilaoData]
    model --> rules[cross-field rules: tipo↔processo/banco]
    rules --> ok[LeilaoData]
    strip -. fail .-> err[LeilaoValidationError]
    model -. fail .-> err
    rules -. fail .-> err
```

## Components and Interfaces

```python
from pydantic import BaseModel
from typing import Literal, Optional
from datetime import date

Confianca = Literal["alta", "media", "baixa"]

class ConfiancaModel(BaseModel):
    endereco: Confianca
    apartamento: Confianca
    bairro: Confianca
    area_util: Confianca
    matricula: Confianca
    contribuinte: Confianca
    data_2a_praca: Confianca
    valor_2a_praca: Confianca
    processo: Confianca
    banco: Confianca

class LeilaoData(BaseModel):
    tipo: Literal["judicial", "extrajudicial"]
    endereco: str
    apartamento: Optional[str]
    bairro: str
    area_util: float
    matricula: Optional[str]
    contribuinte: Optional[str]
    data_2a_praca: date
    valor_2a_praca: float
    processo: Optional[str]
    banco: Optional[str]
    confianca: ConfiancaModel

class LeilaoValidationError(ValueError):
    """Single failure type. .message is bounded & secret-free."""

def parse_and_validate(raw: str) -> LeilaoData:
    """Strip fences/prose → json.loads → coerce → LeilaoData → cross-field rules.
    Raises LeilaoValidationError on any failure."""

def try_parse_json(raw: str) -> dict | None:
    """Best-effort extraction of the first JSON object; None if none found.
    Used by extractor to decide the temp-0 retry without full validation."""

def low_confidence_fields(data: LeilaoData) -> set[str]:
    """Names of present (non-null) fields whose confianca == 'baixa'."""
```

- **Inputs:** `raw: str` (model output).
- **Outputs:** `LeilaoData`; `set[str]`; or raises `LeilaoValidationError`.
- **Dependencies:** `pydantic`, `python-dateutil` (date parsing), stdlib `json`/`re`. No internal module imports (keeps it pure & contract-defining).

## Data Models

Matches `Architecture.md` lines 176–206 exactly. Pydantic v2 field validators handle:
- **Null normalization:** a `field_validator` maps `"" | "null" | "N/A" | "n/a"` → `None` for optional fields.
- **Number coercion:** `area_util`/`valor_2a_praca` accept str or number; strip stray `R$`/spaces if present (defense in depth — extractor should already strip).
- **Date coercion:** `data_2a_praca` accepts `YYYY-MM-DD` (and is robust to `dd/mm/YYYY` via dateutil as a fallback).

## Error Handling

| Scenario                                  | Behavior                                              |
|-------------------------------------------|-------------------------------------------------------|
| Input has markdown fences / prose         | extract first `{...}` block, then parse               |
| No JSON object found                      | `LeilaoValidationError("no JSON object in output")`   |
| Missing required field                    | `LeilaoValidationError` listing the field(s)          |
| `tipo=judicial` but `processo` is null     | `LeilaoValidationError("judicial requires processo")` |
| `tipo=extrajudicial` but `banco` is null   | `LeilaoValidationError("extrajudicial requires banco")`|
| `area_util` not coercible to float        | `LeilaoValidationError`                                |
| Message length                            | truncated to a safe bound before raising              |

## Testing Strategy

- **Unit (happy path):** a fixture JSON string → `LeilaoData` with correct types (`isinstance(data.area_util, float)`, `isinstance(data.data_2a_praca, date)`).
- **Unit (fences):** input wrapped in ```` ```json ... ``` ```` parses fine.
- **Unit (null forms):** `"null"`, `""`, `"N/A"` → `None` on optional fields.
- **Unit (cross-field):** judicial w/o processo raises; extrajudicial w/o banco raises.
- **Unit (garbage):** non-JSON input raises `LeilaoValidationError`, not `JSONDecodeError`.
- **Unit (confidence):** `low_confidence_fields` returns exactly the `baixa` non-null fields.
- **Property:** message never contains a key-like secret; length ≤ bound.
- Zero external dependencies → fastest test suite; run first in CI.
