# Design — complement

## Overview

`core/complement.py` enriches an imóvel with `valor_m2`, `iptu`, `condominio` via a Playwright
search cascade. Each source is a small adapter with a uniform signature; `enrich()` walks the
configured cascade, accepts a candidate only if its bairro matches, and degrades any unfound
field to blank + `"busca manual"`. It never raises to the orchestrator.

## Architecture

```mermaid
graph TD
    inp[endereco + bairro] --> qa[QuintoAndar adapter]
    qa -->|miss/blocked/timeout| vr[VivaReal adapter]
    vr -->|miss| olx[OLX adapter]
    olx -->|miss| pref[Prefeitura SP: IPTU only]
    pref -->|miss| blank[busca manual]
    qa & vr & olx --> bairro{bairro matches?}
    bairro -- no --> next[continue cascade]
    bairro -- yes --> take[take provided fields]
```

## Components and Interfaces

```python
from dataclasses import dataclass, field

@dataclass
class ComplementData:
    valor_m2: float | None = None
    iptu: float | None = None
    condominio: float | None = None
    # per-field provenance: source name or "busca manual"
    sources: dict[str, str] = field(default_factory=dict)

# Uniform adapter signature
class SourceAdapter(Protocol):
    name: str
    async def search(self, page, endereco: str, bairro: str) -> ComplementData | None:
        """Return partial ComplementData if a bairro-matching listing was found, else None.
        Must respect COMPLEMENT_TIMEOUT_S and return None on block/timeout."""

class Complementer:
    def __init__(self, settings: Settings, scraper_context=None): ...
    async def enrich(self, endereco: str, bairro: str) -> ComplementData:
        """Walk COMPLEMENT_CASCADE; merge fields from the first matching source(s);
        Prefeitura SP only contributes iptu. Unfound fields → 'busca manual'.
        Never raises."""

# Pure helpers (unit-testable)
def bairro_matches(candidate: str, expected: str) -> bool:   # accent/case-insensitive
def parse_brl(s: str) -> float | None                        # "R$ 1.234,56" -> 1234.56
```

- **Inputs:** `endereco: str`, `bairro: str` (from validated `LeilaoData`); `Settings`.
- **Outputs:** `ComplementData` (all fields optional).
- **Dependencies:** `playwright`, `beautifulsoup4`, `config-settings`. May reuse a browser context.

## Data Models

`ComplementData` mirrors the three writer rows (`valor_m2`, `iptu`, `condominio`). `sources`
records where each number came from (auditable, and tells the writer nothing more than "blank
vs filled"). Fields stay `None` until a matching source fills them.

## Error Handling

| Scenario                          | Behavior                                            |
|-----------------------------------|-----------------------------------------------------|
| Source times out (>15 s)          | abandon source, continue cascade                    |
| Source blocked/CAPTCHA            | continue cascade (no retry)                         |
| Listing found but bairro mismatch | reject candidate, continue cascade                  |
| Field absent on accepted listing  | leave `None`, try next source for that field        |
| All sources exhausted             | unfound fields → `sources[field] = "busca manual"`  |
| Any unexpected exception          | swallow per-source; `enrich` always returns a value |

## Testing Strategy

- **Unit (pure):** `parse_brl("R$ 1.234,56") == 1234.56`; `parse_brl("—") is None`.
- **Unit (pure):** `bairro_matches("Consolação", "consolacao") is True`; mismatch is False.
- **Unit (adapter, fixtures):** feed each adapter a saved listing HTML → returns expected `ComplementData`; feed a wrong-bairro fixture → returns `None`.
- **Unit (cascade):** stub adapters so #1 returns `None`, #2 returns `valor_m2` only → `enrich` continues and fills the rest as `"busca manual"`.
- **Unit (never raises):** an adapter that throws → `enrich` still returns a `ComplementData`.
- No live portal calls; all HTML from `tests/fixtures/portals/*.html`.
