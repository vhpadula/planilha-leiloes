import json
from datetime import date

import pytest

from core.validator import (
    ConfiancaModel,
    LeilaoData,
    LeilaoValidationError,
    low_confidence_fields,
    parse_and_validate,
    try_parse_json,
)

# ---- Fixtures ----

JUDICIAL_JSON = {
    "tipo": "judicial",
    "endereco": "Rua das Flores, 123",
    "apartamento": "101",
    "bairro": "Consolação",
    "area_util": "67.5",
    "matricula": "34496",
    "contribuinte": "009.070.0232-3",
    "data_2a_praca": "2026-05-20",
    "valor_2a_praca": "186354.83",
    "processo": "1047998-45.2017.8.26.0100",
    "banco": None,
    "confianca": {
        "endereco": "alta",
        "apartamento": "alta",
        "bairro": "media",
        "area_util": "alta",
        "matricula": "alta",
        "contribuinte": "alta",
        "data_2a_praca": "alta",
        "valor_2a_praca": "alta",
        "processo": "alta",
        "banco": "alta",
    },
}

EXTRAJUDICIAL_JSON = {
    "tipo": "extrajudicial",
    "endereco": "Avenida Paulista, 900",
    "apartamento": "52",
    "bairro": "Bela Vista",
    "area_util": 80,
    "matricula": None,
    "contribuinte": None,
    "data_2a_praca": "2026-06-15",
    "valor_2a_praca": 250000,
    "processo": None,
    "banco": "Banco Itaú",
    "confianca": {
        "endereco": "alta",
        "apartamento": "media",
        "bairro": "alta",
        "area_util": "alta",
        "matricula": "baixa",
        "contribuinte": "baixa",
        "data_2a_praca": "alta",
        "valor_2a_praca": "alta",
        "processo": "alta",
        "banco": "alta",
    },
}


def raw(obj: dict) -> str:
    return json.dumps(obj)


# ---- Task 2.1: try_parse_json ----

class TestTryParseJson:
    def test_clean_json_object(self):
        result = try_parse_json(raw(JUDICIAL_JSON))
        assert isinstance(result, dict)
        assert result["tipo"] == "judicial"

    def test_fenced_json_parses(self):
        fenced = f"```json\n{raw(JUDICIAL_JSON)}\n```"
        result = try_parse_json(fenced)
        assert isinstance(result, dict)

    def test_fenced_without_language_tag(self):
        fenced = f"```\n{raw(JUDICIAL_JSON)}\n```"
        result = try_parse_json(fenced)
        assert isinstance(result, dict)

    def test_prose_wrapped_json(self):
        prose = f"Aqui está o resultado:\n{raw(JUDICIAL_JSON)}\nEspero que ajude."
        result = try_parse_json(prose)
        assert isinstance(result, dict)
        assert result["tipo"] == "judicial"

    def test_pure_garbage_returns_none(self):
        assert try_parse_json("isso não é json nenhum") is None

    def test_empty_string_returns_none(self):
        assert try_parse_json("") is None

    def test_non_object_json_returns_none(self):
        assert try_parse_json("[1, 2, 3]") is None


# ---- Task 1 + 3.1: Pydantic models and coercions ----

class TestLeilaoDataHappyPath:
    def test_judicial_types(self):
        data = parse_and_validate(raw(JUDICIAL_JSON))
        assert isinstance(data.area_util, float)
        assert isinstance(data.data_2a_praca, date)
        assert isinstance(data.valor_2a_praca, float)
        assert data.tipo == "judicial"

    def test_extrajudicial_types(self):
        data = parse_and_validate(raw(EXTRAJUDICIAL_JSON))
        assert isinstance(data.area_util, float)
        assert isinstance(data.data_2a_praca, date)
        assert data.tipo == "extrajudicial"

    def test_date_parsed_correctly(self):
        data = parse_and_validate(raw(JUDICIAL_JSON))
        assert data.data_2a_praca == date(2026, 5, 20)

    def test_numeric_float_fields(self):
        data = parse_and_validate(raw(JUDICIAL_JSON))
        assert data.area_util == 67.5
        assert data.valor_2a_praca == 186354.83

    def test_integer_coerced_to_float(self):
        data = parse_and_validate(raw(EXTRAJUDICIAL_JSON))
        assert data.area_util == 80.0
        assert isinstance(data.area_util, float)

    def test_confianca_model_populated(self):
        data = parse_and_validate(raw(JUDICIAL_JSON))
        assert isinstance(data.confianca, ConfiancaModel)
        assert data.confianca.endereco == "alta"


# ---- Task 3.1: Null normalization ----

class TestNullNormalization:
    def _make_judicial(self, **overrides) -> dict:
        obj = JUDICIAL_JSON.copy()
        obj.update(overrides)
        return obj

    def test_null_string_normalized(self):
        obj = self._make_judicial(matricula="null")
        data = parse_and_validate(json.dumps(obj))
        assert data.matricula is None

    def test_empty_string_normalized(self):
        obj = self._make_judicial(contribuinte="")
        data = parse_and_validate(json.dumps(obj))
        assert data.contribuinte is None

    def test_na_string_normalized(self):
        obj = self._make_judicial(apartamento="N/A")
        data = parse_and_validate(json.dumps(obj))
        assert data.apartamento is None

    def test_na_lowercase_normalized(self):
        obj = self._make_judicial(matricula="n/a")
        data = parse_and_validate(json.dumps(obj))
        assert data.matricula is None

    def test_none_value_stays_none(self):
        data = parse_and_validate(raw(JUDICIAL_JSON))
        assert data.banco is None


# ---- Task 3.1: Date coercion fallback ----

class TestDateCoercion:
    def test_iso_date_string(self):
        obj = {**JUDICIAL_JSON, "data_2a_praca": "2026-05-20"}
        data = parse_and_validate(json.dumps(obj))
        assert data.data_2a_praca == date(2026, 5, 20)

    def test_br_date_format_fallback(self):
        obj = {**JUDICIAL_JSON, "data_2a_praca": "20/05/2026"}
        data = parse_and_validate(json.dumps(obj))
        assert data.data_2a_praca == date(2026, 5, 20)

    def test_invalid_date_raises(self):
        obj = {**JUDICIAL_JSON, "data_2a_praca": "not-a-date"}
        with pytest.raises(LeilaoValidationError):
            parse_and_validate(json.dumps(obj))


# ---- Task 4: Cross-field rules ----

class TestCrossFieldRules:
    def test_judicial_without_processo_raises(self):
        obj = {**JUDICIAL_JSON, "processo": None}
        with pytest.raises(LeilaoValidationError, match="judicial requires processo"):
            parse_and_validate(json.dumps(obj))

    def test_judicial_with_banco_raises(self):
        obj = {**JUDICIAL_JSON, "banco": "Caixa"}
        with pytest.raises(LeilaoValidationError, match="judicial must not have banco"):
            parse_and_validate(json.dumps(obj))

    def test_extrajudicial_without_banco_is_accepted(self):
        # Relaxed in 86074d2: some sites name the bank nowhere (page or edital).
        obj = {**EXTRAJUDICIAL_JSON, "banco": None}
        data = parse_and_validate(json.dumps(obj))
        assert data.tipo == "extrajudicial"
        assert data.banco is None

    def test_extrajudicial_with_processo_raises(self):
        obj = {**EXTRAJUDICIAL_JSON, "processo": "1234-56.2020.8.26.0100"}
        with pytest.raises(LeilaoValidationError, match="extrajudicial must not have processo"):
            parse_and_validate(json.dumps(obj))


# ---- Task 5.1: parse_and_validate error routing ----

class TestParseAndValidateErrors:
    def test_no_json_raises_validation_error(self):
        with pytest.raises(LeilaoValidationError, match="no JSON object"):
            parse_and_validate("isto não é JSON")

    def test_never_raises_bare_json_decode_error(self):
        import json as _json
        try:
            parse_and_validate("não é json")
        except LeilaoValidationError:
            pass
        except _json.JSONDecodeError:
            pytest.fail("Should not raise JSONDecodeError directly")

    def test_missing_required_field_raises(self):
        obj = {**JUDICIAL_JSON}
        del obj["endereco"]
        with pytest.raises(LeilaoValidationError):
            parse_and_validate(json.dumps(obj))

    def test_bad_float_raises(self):
        obj = {**JUDICIAL_JSON, "area_util": "não-é-número"}
        with pytest.raises(LeilaoValidationError):
            parse_and_validate(json.dumps(obj))

    def test_fenced_input_parses_ok(self):
        fenced = f"```json\n{raw(JUDICIAL_JSON)}\n```"
        data = parse_and_validate(fenced)
        assert data.tipo == "judicial"

    def test_error_message_bounded(self):
        try:
            parse_and_validate("lixo")
        except LeilaoValidationError as exc:
            assert len(str(exc)) <= 500


# ---- Task 5.2: low_confidence_fields ----

class TestLowConfidenceFields:
    def test_returns_baixa_non_null_fields(self):
        # EXTRAJUDICIAL_JSON has matricula and contribuinte as "baixa" but both are None
        data = parse_and_validate(raw(EXTRAJUDICIAL_JSON))
        result = low_confidence_fields(data)
        # Both null → should not appear even though confianca is baixa
        assert "matricula" not in result
        assert "contribuinte" not in result

    def test_baixa_present_field_included(self):
        obj = {
            **JUDICIAL_JSON,
            "confianca": {
                **JUDICIAL_JSON["confianca"],
                "endereco": "baixa",
            },
        }
        data = parse_and_validate(json.dumps(obj))
        result = low_confidence_fields(data)
        assert "endereco" in result

    def test_alta_field_not_included(self):
        data = parse_and_validate(raw(JUDICIAL_JSON))
        result = low_confidence_fields(data)
        assert "endereco" not in result

    def test_returns_set(self):
        data = parse_and_validate(raw(JUDICIAL_JSON))
        assert isinstance(low_confidence_fields(data), set)

    def test_all_baixa_all_present(self):
        obj = {**JUDICIAL_JSON}
        # Set all confiança to baixa
        obj["confianca"] = {k: "baixa" for k in JUDICIAL_JSON["confianca"]}
        data = parse_and_validate(json.dumps(obj))
        result = low_confidence_fields(data)
        # All fields present in judicial (banco is None → excluded)
        assert "endereco" in result
        assert "processo" in result
        assert "banco" not in result  # banco is None for judicial


class TestNormalization:
    @pytest.mark.parametrize("raw,expected", [
        ("R. Dr. Rafael de Barros, 174", "Rua Doutor Rafael de Barros, 174"),
        ("Av. Brig. Luís Antônio, 388", "Avenida Brigadeiro Luís Antônio, 388"),
        ("Al. Jaú, 527", "Alameda Jaú, 527"),
        ("R Bela Cintra, 188", "Rua Bela Cintra, 188"),
        ("Rua Cel. Melo de Oliveira, 58", "Rua Coronel Melo de Oliveira, 58"),
        ("Alameda Barão de Limeira, 1.250", "Alameda Barão de Limeira, 1.250"),
        ("Rua Pe. João Manoel, 1229", "Rua Padre João Manoel, 1229"),
        ("Rua Doutor Arnaldo, 10", "Rua Doutor Arnaldo, 10"),
        ("Rua Sen. Cesar Lacerda de Vergueiro, 418", "Rua Senador Cesar Lacerda de Vergueiro, 418"),
    ])
    def test_expand_address(self, raw, expected):
        from core.validator import expand_address
        assert expand_address(raw) == expected

    @pytest.mark.parametrize("raw,expected", [
        ("40.802", "40802"), ("499.887", "499887"), ("6712", "6712"), ("1.234.567", "1234567"),
        ("86.250 (Apto 21), 86.251 (Vaga 7)", "86.250 (Apto 21), 86.251 (Vaga 7)"),
        ("21.987 (apto) / 22.037 (box)", "21.987 (apto) / 22.037 (box)"),
    ])
    def test_normalize_matricula(self, raw, expected):
        from core.validator import normalize_matricula
        assert normalize_matricula(raw) == expected


class TestOptionalArea:
    def test_missing_area_is_accepted(self):
        import json
        from core.validator import parse_and_validate
        obj = {**JUDICIAL_JSON, "area_util": None}
        data = parse_and_validate(json.dumps(obj))
        assert data.area_util is None
        assert data.endereco
