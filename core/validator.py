import json
import re
from datetime import date
from typing import Literal, Optional

from dateutil import parser as dateutil_parser
from pydantic import BaseModel, field_validator, model_validator

# ---- Types ----

Confianca = Literal["alta", "media", "baixa"]

_NULL_SENTINELS = {"", "null", "n/a", "none"}

_MAX_ERROR_LEN = 500


class LeilaoValidationError(ValueError):
    """Single failure type raised by parse_and_validate. Message is bounded and secret-free."""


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
    apartamento: Optional[str] = None
    bairro: str
    area_util: float
    matricula: Optional[str] = None
    contribuinte: Optional[str] = None
    data_2a_praca: Optional[date] = None
    valor_2a_praca: Optional[float] = None
    processo: Optional[str] = None
    banco: Optional[str] = None
    confianca: ConfiancaModel

    @field_validator("apartamento", "matricula", "contribuinte", "processo", "banco", mode="before")
    @classmethod
    def _normalize_null(cls, v: object) -> Optional[str]:
        if v is None:
            return None
        if isinstance(v, str) and v.strip().lower() in _NULL_SENTINELS:
            return None
        return v

    @field_validator("area_util", "valor_2a_praca", mode="before")
    @classmethod
    def _coerce_float(cls, v: object) -> Optional[float]:
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            s = re.sub(r"[R$\s]", "", v).strip()
            if not s or s.lower() in _NULL_SENTINELS:
                return None
            # BR format: has both dot (thousands) and comma (decimal) → 1.234,56
            if "," in s and "." in s:
                s = s.replace(".", "").replace(",", ".")
            # BR format: only comma as decimal separator → 67,5
            elif "," in s and "." not in s:
                s = s.replace(",", ".")
            try:
                return float(s)
            except ValueError:
                pass
        raise ValueError(f"cannot coerce {v!r} to float")

    @field_validator("data_2a_praca", mode="before")
    @classmethod
    def _coerce_date(cls, v: object) -> Optional[date]:
        if v is None:
            return None
        if isinstance(v, date):
            return v
        if isinstance(v, str):
            try:
                # Prefer explicit ISO format first
                return date.fromisoformat(v.strip())
            except ValueError:
                pass
            try:
                return dateutil_parser.parse(v.strip(), dayfirst=True).date()
            except Exception:
                pass
        raise ValueError(f"cannot coerce {v!r} to date")

    @model_validator(mode="after")
    def _cross_field_rules(self) -> "LeilaoData":
        if self.tipo == "judicial":
            if not self.processo:
                raise ValueError("judicial requires processo")
            if self.banco is not None:
                raise ValueError("judicial must not have banco")
        else:
            if not self.banco:
                raise ValueError("extrajudicial requires banco")
            if self.processo is not None:
                raise ValueError("extrajudicial must not have processo")
        return self


# ---- Helpers ----

def try_parse_json(raw: str) -> dict | None:
    """Best-effort extraction of the first JSON object from raw string. Returns None if none found."""
    if not raw:
        return None

    # Strip markdown fences
    fenced = re.sub(r"```(?:json)?\s*", "", raw)

    # Find the first {...} block (handles leading/trailing prose)
    match = re.search(r"\{[\s\S]*\}", fenced)
    if not match:
        return None

    try:
        obj = json.loads(match.group())
        if isinstance(obj, dict):
            return obj
    except (json.JSONDecodeError, ValueError):
        pass
    return None


def parse_and_validate(raw: str) -> LeilaoData:
    """Strip fences/prose → parse JSON → coerce types → validate rules.

    Raises LeilaoValidationError on any failure (never a bare JSONDecodeError).
    """
    obj = try_parse_json(raw)
    if obj is None:
        raise LeilaoValidationError("no JSON object in output")

    try:
        return LeilaoData.model_validate(obj)
    except Exception as exc:
        msg = str(exc)[:_MAX_ERROR_LEN]
        raise LeilaoValidationError(msg) from exc


def low_confidence_fields(data: LeilaoData) -> set[str]:
    """Names of present (non-null) fields whose confianca == 'baixa'."""
    confianca = data.confianca.model_dump()
    result: set[str] = set()
    for field, level in confianca.items():
        if level == "baixa":
            value = getattr(data, field, None)
            if value is not None:
                result.add(field)
    return result
