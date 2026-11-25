import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

# ---- Static spreadsheet layout ----

class AbaConfig(TypedDict):
    start_data_row: int
    max_write_row: int
    fields: dict[str, int]

ROW_MAP: dict[str, AbaConfig] = {
    "Judiciais": {
        "start_data_row": 3,
        "max_write_row": 16,
        "fields": {
            "endereco":       3,
            "apartamento":    4,
            "bairro":         5,
            "area_util":      6,
            "matricula":      7,
            "contribuinte":   8,
            # row 9 = blank
            "data_2a_praca":  10,
            "valor_2a_praca": 11,
            # row 12 = blank
            "processo":       13,
            "valor_m2":       14,
            "iptu":           15,
            "condominio":     16,
        },
    },
    "Extrajudiciais": {
        "start_data_row": 2,
        "max_write_row": 15,
        "fields": {
            "endereco":       2,
            "apartamento":    3,
            "bairro":         4,
            "area_util":      5,
            "matricula":      6,
            "contribuinte":   7,
            # row 8 = blank
            "data_2a_praca":  9,
            "valor_2a_praca": 10,
            # row 11 = blank
            "banco":          12,
            "valor_m2":       13,
            "iptu":           14,
            "condominio":     15,
        },
    },
}

FIRST_DATA_COL: int = 4  # column D

# ---- Tunable constants ----

CLAUDE_MODEL: str = "claude-sonnet-5-5"
BATCH_THRESHOLD: int = 10
# Sonnet 5.5 rejects sampling params (temperature/top_p/top_k) and always thinks
# adaptively; effort is the depth control (low | medium | high | xhigh | max).
EXTRACT_EFFORT: str = "medium"
# Thinking tokens count against max_tokens, so leave room beyond the ~400-token JSON.
EXTRACT_MAX_TOKENS: int = 16000
RETRY_BACKOFF_S: tuple[int, ...] = (5, 15, 60)
MAX_ATTEMPTS: int = 4

USER_AGENT: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
HEADLESS: bool = False
VIEWPORT: dict[str, int] = {"width": 1366, "height": 768}
LOCALE: str = "pt-BR"
TIMEZONE_ID: str = "America/Sao_Paulo"
DELAY_MIN_S: float = 2.5
DELAY_MAX_S: float = 6.0
SCRAPE_TIMEOUT_S: int = 30   # max wait for the HTML document itself
LOAD_WAIT_S: int = 10        # then up to this for the "load" event (not required)
IDLE_WAIT_S: int = 5         # then up to this for network idle (not required; live sites never idle)
SETTLE_MAX_S: int = 8        # then poll until the page text stops changing

COMPLEMENT_TIMEOUT_S: int = 15
LOW_CONFIDENCE_COLOR: str = "FFFF00"
MAX_CONCURRENCY: int = 3

# ---- Environment-derived settings ----


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str
    planilha_path: Path
    log_level: str
    db_path: Path
    browser_profile_dir: Path

    def __repr__(self) -> str:
        return (
            f"Settings("
            f"anthropic_api_key=***REDACTED***, "
            f"planilha_path={self.planilha_path!r}, "
            f"log_level={self.log_level!r}, "
            f"db_path={self.db_path!r}, "
            f"browser_profile_dir={self.browser_profile_dir!r}"
            f")"
        )

    __str__ = __repr__


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Read env vars (defaults to os.environ). Raises ConfigError when required
    vars are missing. No file, network, or browser side effects."""
    source = env if env is not None else os.environ

    api_key = source.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise ConfigError("Missing required env var: ANTHROPIC_API_KEY")

    planilha_raw = source.get("PLANILHA_PATH", "./Possíveis_Leilões.xlsx")
    log_level = source.get("LOG_LEVEL", "INFO")
    db_raw = source.get("DB_PATH", "./leiloes.db")
    profile_raw = source.get("BROWSER_PROFILE_DIR", "./browser_profile")

    return Settings(
        anthropic_api_key=api_key,
        planilha_path=Path(planilha_raw),
        log_level=log_level,
        db_path=Path(db_raw),
        browser_profile_dir=Path(profile_raw),
    )
