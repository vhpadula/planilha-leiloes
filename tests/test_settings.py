from pathlib import Path
import pytest

from config.settings import (
    FIRST_DATA_COL,
    ROW_MAP,
    ConfigError,
    Settings,
    load_settings,
)


# ---- Task 4.1: env loading ----

def test_missing_api_key_raises():
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        load_settings({})


def test_minimal_env_yields_defaults():
    s = load_settings({"ANTHROPIC_API_KEY": "test-key"})
    assert s.anthropic_api_key == "test-key"
    assert str(s.planilha_path) == "Possíveis_Leilões.xlsx"
    assert s.log_level == "INFO"
    assert str(s.db_path) == "leiloes.db"
    assert str(s.browser_profile_dir) == "browser_profile"


def test_env_overrides_defaults():
    s = load_settings({
        "ANTHROPIC_API_KEY": "key-abc",
        "PLANILHA_PATH": "/data/sheet.xlsx",
        "LOG_LEVEL": "DEBUG",
        "DB_PATH": "/data/state.db",
        "BROWSER_PROFILE_DIR": "/data/profile",
    })
    assert s.planilha_path == Path("/data/sheet.xlsx")
    assert s.log_level == "DEBUG"
    assert s.db_path == Path("/data/state.db")
    assert s.browser_profile_dir == Path("/data/profile")


def test_repr_redacts_api_key():
    s = load_settings({"ANTHROPIC_API_KEY": "super-secret-key"})
    r = repr(s)
    assert "super-secret-key" not in r
    assert "REDACTED" in r


def test_str_redacts_api_key():
    s = load_settings({"ANTHROPIC_API_KEY": "super-secret-key"})
    assert "super-secret-key" not in str(s)


def test_settings_is_frozen():
    s = load_settings({"ANTHROPIC_API_KEY": "x"})
    with pytest.raises((AttributeError, TypeError)):
        s.log_level = "DEBUG"  # type: ignore[misc]


# ---- Task 4.2: ROW_MAP invariants ----

def test_first_data_col():
    assert FIRST_DATA_COL == 4


def test_judiciais_max_write_row():
    assert ROW_MAP["Judiciais"]["max_write_row"] == 16


def test_extrajudiciais_max_write_row():
    assert ROW_MAP["Extrajudiciais"]["max_write_row"] == 15


def test_all_field_rows_within_max_write_row():
    for aba, cfg in ROW_MAP.items():
        limit = cfg["max_write_row"]
        for field, row in cfg["fields"].items():
            assert row <= limit, (
                f"{aba}.{field} row {row} exceeds max_write_row {limit}"
            )


def test_judiciais_required_fields():
    fields = ROW_MAP["Judiciais"]["fields"]
    for key in ("endereco", "data_2a_praca", "valor_2a_praca", "processo",
                "valor_m2", "iptu", "condominio"):
        assert key in fields, f"Missing field '{key}' in Judiciais"


def test_extrajudiciais_required_fields():
    fields = ROW_MAP["Extrajudiciais"]["fields"]
    for key in ("endereco", "data_2a_praca", "valor_2a_praca", "banco",
                "valor_m2", "iptu", "condominio"):
        assert key in fields, f"Missing field '{key}' in Extrajudiciais"


def test_both_abas_present():
    assert "Judiciais" in ROW_MAP
    assert "Extrajudiciais" in ROW_MAP
