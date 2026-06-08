import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

from bs4 import BeautifulSoup
from playwright.async_api import TimeoutError as PlaywrightTimeout

from config.settings import COMPLEMENT_CASCADE, COMPLEMENT_TIMEOUT_S, Settings
from core.validator import try_parse_json

logger = logging.getLogger(__name__)

COMPLEMENT_PROMPT = (
    "Analise a listagem de imóveis para aluguel em {BAIRRO}, São Paulo.\n"
    "Retorne SOMENTE um JSON válido, sem explicações, sem markdown:\n"
    '{{"valor_m2": <preço médio aluguel por m², número ou null>,'
    ' "iptu": <IPTU mensal médio em R$, número ou null>,'
    ' "condominio": <condomínio mensal médio em R$, número ou null>}}\n\n'
    "Calcule valor_m2 = preço_aluguel / area_m2 quando não fornecido diretamente.\n"
    "Use os primeiros imóveis listados como referência. Null se não encontrar dados.\n\n"
    "Conteúdo da página:\n{PAGE_TEXT}"
)

MAX_COMPLEMENT_CHARS = 8_000


@dataclass
class ComplementData:
    valor_m2: Optional[float] = None
    iptu: Optional[float] = None
    condominio: Optional[float] = None
    sources: dict[str, str] = field(default_factory=dict)


# ---- Pure helpers ----


def _normalize_str(s: str) -> str:
    s = s.lower().strip()
    return "".join(
        c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn"
    )


def parse_brl(s: str) -> Optional[float]:
    if not s or not isinstance(s, str):
        return None
    cleaned = re.sub(r"[R$\s]", "", s.strip())
    if not cleaned or cleaned in ("—", "-", "–"):
        return None
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    else:
        cleaned = cleaned.replace(".", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _safe_float(v: object) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return None


def _clean_page(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "head"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(separator=" ")).strip()


def _make_result(
    source: str,
    valor_m2: Optional[float],
    iptu: Optional[float],
    condominio: Optional[float],
) -> Optional["ComplementData"]:
    sources: dict[str, str] = {}
    data = ComplementData()
    if valor_m2 is not None:
        data.valor_m2 = valor_m2
        sources["valor_m2"] = source
    if iptu is not None:
        data.iptu = iptu
        sources["iptu"] = source
    if condominio is not None:
        data.condominio = condominio
        sources["condominio"] = source
    data.sources = sources
    return data if sources else None


async def _claude_extract(
    client, bairro: str, text: str, source: str
) -> Optional[ComplementData]:
    prompt = COMPLEMENT_PROMPT.format(BAIRRO=bairro, PAGE_TEXT=text[:MAX_COMPLEMENT_CHARS])
    try:
        response = await client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=200,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = response.content[0].text
        obj = try_parse_json(raw)
        if not isinstance(obj, dict):
            return None
        return _make_result(
            source,
            _safe_float(obj.get("valor_m2")),
            _safe_float(obj.get("iptu")),
            _safe_float(obj.get("condominio")),
        )
    except Exception as exc:
        logger.debug("Claude complement extract failed (%s): %s", source, exc)
        return None


# ---- Source adapters ----


class QuintoAndarAdapter:
    name = "quintoandar"

    def __init__(self, client=None) -> None:
        self._client = client

    async def search(self, page, endereco: str, bairro: str) -> Optional[ComplementData]:
        if page is None or self._client is None:
            return None
        bairro_slug = re.sub(r"\s+", "-", _normalize_str(bairro))
        url = f"https://www.quintoandar.com.br/alugar/imovel/{bairro_slug}-sao-paulo-sp-brasil/"
        try:
            await page.goto(url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="networkidle")
            html = await page.content()
        except Exception:
            return None
        text = _clean_page(html)
        if len(text) < 300:
            return None
        return await _claude_extract(self._client, bairro, text, self.name)


class VivaRealAdapter:
    name = "vivareal"

    def __init__(self, client=None) -> None:
        self._client = client

    async def search(self, page, endereco: str, bairro: str) -> Optional[ComplementData]:
        if page is None or self._client is None:
            return None
        bairro_slug = re.sub(r"\s+", "-", _normalize_str(bairro))
        url = f"https://www.vivareal.com.br/aluguel/sp/sao-paulo/{bairro_slug}/"
        try:
            await page.goto(url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="networkidle")
            html = await page.content()
        except Exception:
            return None
        text = _clean_page(html)
        if len(text) < 300:
            return None
        return await _claude_extract(self._client, bairro, text, self.name)


class OLXAdapter:
    name = "olx"

    def __init__(self, client=None) -> None:
        self._client = client

    async def search(self, page, endereco: str, bairro: str) -> Optional[ComplementData]:
        if page is None or self._client is None:
            return None
        bairro_slug = re.sub(r"\s+", "-", _normalize_str(bairro))
        url = f"https://www.olx.com.br/imoveis/aluguel/{bairro_slug}/"
        try:
            await page.goto(url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="networkidle")
            html = await page.content()
        except Exception:
            return None
        text = _clean_page(html)
        if len(text) < 300:
            return None
        return await _claude_extract(self._client, bairro, text, self.name)


class PrefeituraSpAdapter:
    name = "prefeitura_sp"

    async def search(self, page, endereco: str, bairro: str) -> Optional[ComplementData]:
        if page is None:
            return None
        encoded = re.sub(r"\s+", "+", endereco.strip())
        url = f"https://www.prefeitura.sp.gov.br/cidade/secretarias/financas/servicos/iptu/?q={encoded}"
        try:
            await page.goto(url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="domcontentloaded")
            html = await page.content()
        except Exception:
            return None
        soup = BeautifulSoup(html, "html.parser")
        iptu_el = soup.find(class_="valor-iptu")
        if not iptu_el:
            return None
        annual = parse_brl(iptu_el.get_text(strip=True))
        if annual is None:
            return None
        monthly_iptu = round(annual / 12, 2)
        return ComplementData(iptu=monthly_iptu, sources={"iptu": self.name})


_ALL_FIELDS: frozenset[str] = frozenset({"valor_m2", "iptu", "condominio"})
_PREFEITURA_FIELDS: frozenset[str] = frozenset({"iptu"})


class Complementer:
    def __init__(
        self,
        settings: Settings,
        browser_context=None,
        client=None,
        adapters: Optional[dict] = None,
    ) -> None:
        self._settings = settings
        self._context = browser_context

        if client is None:
            import anthropic
            client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        self._client = client

        if adapters is not None:
            self._adapters = adapters
        else:
            self._adapters: dict = {
                "quintoandar": QuintoAndarAdapter(client),
                "vivareal": VivaRealAdapter(client),
                "olx": OLXAdapter(client),
                "prefeitura_sp": PrefeituraSpAdapter(),
            }

    def set_context(self, context) -> None:
        self._context = context

    async def enrich(self, endereco: str, bairro: str) -> ComplementData:
        """Walk the cascade; fill fields per-source; degrade unfound to 'busca manual'."""
        result = ComplementData()
        filled: set[str] = set()

        page = None
        try:
            if self._context is not None:
                try:
                    page = await self._context.new_page()
                except Exception:
                    pass

            for source_name in COMPLEMENT_CASCADE:
                if filled >= _ALL_FIELDS:
                    break

                adapter = self._adapters.get(source_name)
                if adapter is None:
                    continue

                available_fields = (
                    _PREFEITURA_FIELDS if source_name == "prefeitura_sp" else _ALL_FIELDS
                )
                if not (available_fields - filled):
                    continue

                try:
                    candidate = await adapter.search(page, endereco, bairro)
                except Exception:
                    candidate = None

                if candidate is None:
                    continue

                for f in available_fields - filled:
                    val = getattr(candidate, f, None)
                    if val is not None:
                        setattr(result, f, val)
                        result.sources[f] = source_name
                        filled.add(f)

        finally:
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass

        for f in _ALL_FIELDS - filled:
            result.sources[f] = "busca manual"

        return result
