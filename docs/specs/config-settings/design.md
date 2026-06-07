# Design — config-settings

## Overview

`config/settings.py` exposes a frozen `Settings` object built from environment variables
plus hard-coded layout constants. Env loading lives behind `load_settings()` so tests can
inject a fake environment instead of mutating the real one. The spreadsheet layout
(`ROW_MAP`, `FIRST_DATA_COL`) and tunables are module-level constants — they never change at
runtime and are the single source of truth.

**Key decision:** layout constants are plain module constants (importable directly), while
*environment-derived* values go through `load_settings()` so failure is testable and
explicit. This separates "facts about the spreadsheet" (static) from "facts about this
machine" (dynamic).

## Architecture

```mermaid
graph TD
    env[os.environ] --> load[load_settings]
    load --> S[Settings frozen dataclass]
    const[module constants: ROW_MAP, FIRST_DATA_COL, tunables] --> consumers
    S --> consumers[all other modules]
```

## Components and Interfaces

```python
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

# ---- Static layout (module constants) ----
class AbaConfig(TypedDict):
    start_data_row: int
    max_write_row: int
    fields: dict[str, int]

ROW_MAP: dict[str, AbaConfig]          # "Judiciais" | "Extrajudiciais"
FIRST_DATA_COL: int = 4                # column D

# ---- Tunables (module constants) ----
CLAUDE_MODEL: str = "claude-sonnet-4-6"
BATCH_THRESHOLD: int = 10              # queue size > 10 → batch
EXTRACT_TEMPERATURE: float = 0.0
RETRY_BACKOFF_S: tuple[int, ...] = (5, 15, 60)
MAX_ATTEMPTS: int = 4
USER_AGENT: str
VIEWPORT: dict[str, int] = {"width": 1366, "height": 768}
LOCALE: str = "pt-BR"
TIMEZONE_ID: str = "America/Sao_Paulo"
DELAY_MIN_S: float = 2.5
DELAY_MAX_S: float = 6.0
SCRAPE_TIMEOUT_S: int = 30
COMPLEMENT_CASCADE: tuple[str, ...] = ("quintoandar", "vivareal", "olx", "prefeitura_sp")
COMPLEMENT_TIMEOUT_S: int = 15
LOW_CONFIDENCE_COLOR: str = "FFFF00"
MAX_CONCURRENCY: int = 3

# ---- Environment-derived (frozen) ----
@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str            # required; never logged
    planilha_path: Path               # default ./Possíveis_Leilões.xlsx
    log_level: str                    # default INFO
    db_path: Path                     # default ./leiloes.db
    browser_profile_dir: Path         # default ./browser_profile

class ConfigError(RuntimeError): ...

def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Read env (defaults to os.environ). Raise ConfigError listing any missing
    required var. No file/network/browser side effects."""
```

- **Inputs:** optional `env` mapping (for tests); otherwise `os.environ`.
- **Outputs:** frozen `Settings`; module-level constants.
- **Dependencies:** stdlib only (`os`, `pathlib`, `dataclasses`). No internal imports.

## Data Models

`ROW_MAP` is reproduced verbatim from `Architecture.md` lines 126–167. `AbaConfig` is a
`TypedDict` so static checkers catch a typo'd field key.

## Error Handling

| Scenario                          | Behavior                                                        |
|-----------------------------------|----------------------------------------------------------------|
| `ANTHROPIC_API_KEY` missing       | `ConfigError("Missing required env var: ANTHROPIC_API_KEY")`   |
| `PLANILHA_PATH` unset             | default to `./Possíveis_Leilões.xlsx` (no existence check here)|
| Invalid `LOG_LEVEL`               | fall back to `INFO` (warn once)                                |
| API key accidentally interpolated | never include key in any `__repr__`/log (Settings repr redacts)|

## Testing Strategy

- **Unit:** `load_settings({})` raises `ConfigError` naming `ANTHROPIC_API_KEY`.
- **Unit:** `load_settings({"ANTHROPIC_API_KEY": "x"})` yields defaults for the rest.
- **Unit:** `repr(settings)` and any log line do **not** contain the key value.
- **Unit:** `ROW_MAP` invariants — every `fields` row ≤ `max_write_row`; `Judiciais.max_write_row == 16`, `Extrajudiciais.max_write_row == 15`; `FIRST_DATA_COL == 4`.
- No network/file/browser access in any test.
