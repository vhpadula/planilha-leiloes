import asyncio
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional, Protocol

from bs4 import BeautifulSoup
from playwright.async_api import TimeoutError as PlaywrightTimeout

from config.settings import COMPLEMENT_CASCADE, COMPLEMENT_TIMEOUT_S, Settings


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


def bairro_matches(candidate: str, expected: str) -> bool:
    """Case/accent-insensitive bairro equality check."""
    return _normalize_str(candidate) == _normalize_str(expected)


def parse_brl(s: str) -> Optional[float]:
    """Parse a Brazilian currency string to float.

    Handles 'R$ 1.234,56' -> 1234.56. Returns None on empty/placeholder input.
    """
    if not s or not isinstance(s, str):
        return None
    cleaned = re.sub(r"[R$\s]", "", s.strip())
    if not cleaned or cleaned in ("—", "-", "–"):
        return None
    if "," in cleaned:
        # BR format: period = thousands separator, comma = decimal
        cleaned = cleaned.replace(".", "").replace(",", ".")
    else:
        # no decimal present: any periods are thousands separators
        cleaned = cleaned.replace(".", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_number(s: str) -> Optional[float]:
    """Extract the first number from a BR-formatted string (e.g. '67 m²', '67,5 m²')."""
    if not s:
        return None
    normalized = s.replace(".", "").replace(",", ".")
    m = re.search(r"\d+(?:\.\d+)?", normalized)
    if not m:
        return None
    try:
        return float(m.group())
    except ValueError:
        return None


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


# ---- Source adapters ----


class SourceAdapter(Protocol):
    name: str

    async def search(
        self, page, endereco: str, bairro: str
    ) -> Optional[ComplementData]: ...


class QuintoAndarAdapter:
    name = "quintoandar"

    async def search(
        self, page, endereco: str, bairro: str
    ) -> Optional[ComplementData]:
        if page is None:
            return None
        bairro_slug = re.sub(r"\s+", "-", _normalize_str(bairro))
        url = f"https://www.quintoandar.com.br/alugar/imovel/{bairro_slug}-sao-paulo-sp-brasil/"
        try:
            await page.goto(
                url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="domcontentloaded"
            )
            html = await page.content()
        except Exception:
            return None

        soup = BeautifulSoup(html, "html.parser")
        card = soup.find("div", class_="listing-card")
        if not card:
            return None

        bairro_el = card.find(class_="listing-card__neighborhood")
        if not bairro_el:
            return None

        found_bairro = bairro_el.get_text(strip=True).split(",")[0].strip()
        if not bairro_matches(found_bairro, bairro):
            return None

        area_el = card.find(class_="listing-card__area")
        price_el = card.find(class_="listing-card__price")
        area = _parse_number(area_el.get_text(strip=True)) if area_el else None
        price = parse_brl(price_el.get_text(strip=True)) if price_el else None
        valor_m2 = round(price / area, 2) if (price and area and area > 0) else None

        iptu = None
        condominio = None
        details = card.find(class_="listing-card__details")
        if details:
            for span in details.find_all("span"):
                text = span.get_text(strip=True)
                if "IPTU" in text:
                    iptu = parse_brl(re.sub(r"IPTU:?\s*", "", text))
                elif re.search(r"Condom[íi]nio", text):
                    condominio = parse_brl(re.sub(r"Condom[íi]nio:?\s*", "", text))

        return _make_result(self.name, valor_m2, iptu, condominio)


class VivaRealAdapter:
    name = "vivareal"

    async def search(
        self, page, endereco: str, bairro: str
    ) -> Optional[ComplementData]:
        if page is None:
            return None
        bairro_slug = re.sub(r"\s+", "-", _normalize_str(bairro))
        url = f"https://www.vivareal.com.br/aluguel/sp/sao-paulo/{bairro_slug}/"
        try:
            await page.goto(
                url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="domcontentloaded"
            )
            html = await page.content()
        except Exception:
            return None

        soup = BeautifulSoup(html, "html.parser")
        card = soup.find("article", class_="property-card")
        if not card:
            return None

        addr_el = card.find(class_="property-card__address")
        if not addr_el:
            return None

        found_bairro = addr_el.get_text(strip=True).split(",")[0].strip()
        if not bairro_matches(found_bairro, bairro):
            return None

        price_el = card.find(class_="property-card__price")
        area_el = card.find(class_="property-card__detail-area")
        condo_el = card.find(class_="property-card__amenities-item--condo")
        iptu_el = card.find(class_="property-card__amenities-item--iptu")

        price = parse_brl(price_el.get_text(strip=True)) if price_el else None
        area = _parse_number(area_el.get_text(strip=True)) if area_el else None
        valor_m2 = round(price / area, 2) if (price and area and area > 0) else None
        iptu = parse_brl(iptu_el.get_text(strip=True)) if iptu_el else None
        condominio = parse_brl(condo_el.get_text(strip=True)) if condo_el else None

        return _make_result(self.name, valor_m2, iptu, condominio)


class OLXAdapter:
    name = "olx"

    async def search(
        self, page, endereco: str, bairro: str
    ) -> Optional[ComplementData]:
        if page is None:
            return None
        bairro_slug = re.sub(r"\s+", "-", _normalize_str(bairro))
        url = f"https://www.olx.com.br/imoveis/aluguel/{bairro_slug}/"
        try:
            await page.goto(
                url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="domcontentloaded"
            )
            html = await page.content()
        except Exception:
            return None

        soup = BeautifulSoup(html, "html.parser")
        card = soup.find("div", class_="ad-card")
        if not card:
            return None

        loc_el = card.find(class_="ad-card__location")
        if not loc_el:
            return None

        found_bairro = loc_el.get_text(strip=True).split(",")[0].strip()
        if not bairro_matches(found_bairro, bairro):
            return None

        price_el = card.find(class_="ad-card__price")
        area_el = card.find(class_="ad-card__detail-area")
        condo_el = card.find(class_="ad-card__detail-condo")
        iptu_el = card.find(class_="ad-card__detail-iptu")

        price = parse_brl(price_el.get_text(strip=True)) if price_el else None
        area = _parse_number(area_el.get_text(strip=True)) if area_el else None
        valor_m2 = round(price / area, 2) if (price and area and area > 0) else None
        iptu = parse_brl(iptu_el.get_text(strip=True)) if iptu_el else None
        condominio = parse_brl(condo_el.get_text(strip=True)) if condo_el else None

        return _make_result(self.name, valor_m2, iptu, condominio)


class PrefeituraSpAdapter:
    name = "prefeitura_sp"

    async def search(
        self, page, endereco: str, bairro: str
    ) -> Optional[ComplementData]:
        if page is None:
            return None
        # Prefeitura SP IPTU lookup by encoded address
        encoded = re.sub(r"\s+", "+", endereco.strip())
        url = f"https://www.prefeitura.sp.gov.br/cidade/secretarias/financas/servicos/iptu/?q={encoded}"
        try:
            await page.goto(
                url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="domcontentloaded"
            )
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


_ADAPTERS: dict[str, object] = {
    "quintoandar": QuintoAndarAdapter(),
    "vivareal": VivaRealAdapter(),
    "olx": OLXAdapter(),
    "prefeitura_sp": PrefeituraSpAdapter(),
}

_ALL_FIELDS: frozenset[str] = frozenset({"valor_m2", "iptu", "condominio"})
_PREFEITURA_FIELDS: frozenset[str] = frozenset({"iptu"})


class Complementer:
    def __init__(
        self,
        settings: Settings,
        browser_context=None,
        adapters: Optional[dict] = None,
    ) -> None:
        self._settings = settings
        self._context = browser_context
        self._adapters: dict = adapters if adapters is not None else _ADAPTERS

    async def enrich(self, endereco: str, bairro: str) -> ComplementData:
        """Walk the cascade; fill fields per-source; degrade unfound to 'busca manual'.

        Never raises.
        """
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

                # Prefeitura SP only provides iptu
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
