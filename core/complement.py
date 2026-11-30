"""Market data for an imóvel from QuintoAndar: valor m² (sale), condomínio and IPTU.

QuintoAndar pages are server-rendered Next.js; every page embeds its data as JSON in
<script id="__NEXT_DATA__">. We read that JSON directly (no LLM needed):

* valor_m2   — median sale price / area of listings on the same street
               (/comprar/imovel/<rua>-<bairro>-sao-paulo-sp-brasil). If the street has
               too few listings, falls back to the bairro's apartments.
* condominio — from a listing in the SAME BUILDING (listing page exposes
* iptu         condominium.number), scaled to the auctioned unit's area. Left blank
               when no listing in the building is found: wrong data is worse than none.

Never raises to the orchestrator: any failure degrades to blank fields.
"""
import difflib
import json
import logging
import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Optional

from config.settings import COMPLEMENT_TIMEOUT_S, Settings

logger = logging.getLogger(__name__)

QA_BASE = "https://www.quintoandar.com.br"
MIN_COMPARABLES = 3      # listings needed for a street-level valor_m2
MAX_DETAIL_PAGES = 6     # listing pages opened looking for the same building
MIN_AREA_M2 = 12         # ignore listings with missing/absurd area

_HOUSE_TYPES = {"casa", "casacondominio", "sobrado"}

# Street-name abbreviations seen in auction pages → QuintoAndar's spelled-out slugs.
_ABBREV = {
    "r": "rua", "av": "avenida", "al": "alameda", "pca": "praca", "pc": "praca",
    "tv": "travessa", "trav": "travessa", "est": "estrada", "rod": "rodovia",
    "lgo": "largo", "lg": "largo", "vl": "vila", "jd": "jardim", "pq": "parque",
    "dr": "doutor", "dra": "doutora", "prof": "professor", "profa": "professora",
    "eng": "engenheiro", "cel": "coronel", "gal": "general", "gen": "general",
    "brig": "brigadeiro", "cons": "conselheiro", "des": "desembargador",
    "min": "ministro", "pres": "presidente", "sen": "senador", "dep": "deputado",
    "cap": "capitao", "maj": "major", "ten": "tenente", "mal": "marechal",
    "pe": "padre", "fr": "frei", "s": "sao", "sta": "santa", "sto": "santo",
    "n": "nossa", "sra": "senhora",
}


@dataclass
class ComplementData:
    valor_m2: Optional[float] = None
    iptu: Optional[float] = None
    condominio: Optional[float] = None
    sources: dict[str, str] = field(default_factory=dict)


# ---- Pure helpers ----


def _strip_accents(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn"
    )


def normalize(s: str) -> str:
    """lowercase, no accents, abbreviations expanded, single spaces."""
    tokens = re.split(r"[^a-z0-9]+", _strip_accents(s.lower()))
    return " ".join(_ABBREV.get(t, t) for t in tokens if t)


def slugify(s: str) -> str:
    return normalize(s).replace(" ", "-")


def split_endereco(endereco: str) -> tuple[str, Optional[int]]:
    """'Alameda Barão de Limeira, 1.250' -> ('Alameda Barão de Limeira', 1250).

    Takes the first address when several are given ('A, 1 / B, 2'), and the first
    number when several are given ('Rua X, 637, 647 e 657').
    """
    first = endereco.split("/")[0].strip()
    m = re.match(r"^(.*?)[,\s]+(?:n[º°o.]*\s*)?(\d[\d.]*)\b", first, re.IGNORECASE)
    if not m:
        return first.rstrip(", "), None
    street = m.group(1).strip().rstrip(",")
    try:
        number = int(m.group(2).replace(".", ""))
    except ValueError:
        number = None
    return street, number


def extract_next_data(html: str) -> Optional[dict]:
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def _initial_state(data: Optional[dict]) -> dict:
    try:
        return data["props"]["pageProps"]["initialState"] or {}
    except (KeyError, TypeError):
        return {}


def listings_from_search(data: Optional[dict]) -> list[dict]:
    """House objects embedded in a /comprar/imovel/... search page."""
    houses = _initial_state(data).get("houses") or {}
    if not isinstance(houses, dict):
        return []
    return [h for h in houses.values() if isinstance(h, dict) and "salePrice" in h]


def house_info(data: Optional[dict]) -> dict:
    """houseInfo of a /imovel/<id>/comprar listing page."""
    return (_initial_state(data).get("house") or {}).get("houseInfo") or {}


def price_per_m2(listings: list[dict], *, exclude_houses: bool) -> list[float]:
    out = []
    for h in listings:
        price, area = h.get("salePrice") or 0, h.get("area") or 0
        if price <= 0 or area < MIN_AREA_M2:
            continue
        if exclude_houses and str(h.get("type", "")).lower() in _HOUSE_TYPES:
            continue
        out.append(price / area)
    return out


def _street_of(h: dict) -> str:
    addr = h.get("address")
    if isinstance(addr, dict):
        return addr.get("address") or addr.get("street") or ""
    return str(addr or "")


def same_name(a: str, b: str, threshold: float = 0.85) -> bool:
    """Street/bairro names match despite spelling variants (Luiz/Luís, Havai/Havaí, R./Rua)."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return False
    return na == nb or difflib.SequenceMatcher(None, na, nb).ratio() >= threshold


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def _iptu_value(info: dict) -> Optional[float]:
    v = _num(info.get("iptu"))
    if v and v > 0:
        return v
    if str(info.get("iptuType", "")).lower() == "isento":
        return 0.0
    return None  # 0 with "NaoExiste"/unknown means "not informed", not "zero"


# ---- Complementer ----


class Complementer:
    def __init__(self, settings: Settings, browser_context=None) -> None:
        self._settings = settings
        self._context = browser_context

    def set_context(self, context) -> None:
        self._context = context

    async def _fetch_next_data(self, page, url: str) -> Optional[dict]:
        try:
            await page.goto(url, timeout=COMPLEMENT_TIMEOUT_S * 1000, wait_until="domcontentloaded")
            return extract_next_data(await page.content())
        except Exception as exc:
            logger.debug("QuintoAndar fetch failed %s: %s", url, exc)
            return None

    async def enrich(
        self,
        endereco: str,
        bairro: str,
        area_util: Optional[float] = None,
        apartamento: Optional[str] = None,
    ) -> ComplementData:
        """Best effort; never raises. Unfound fields stay None (source 'busca manual')."""
        result = ComplementData()
        page = None
        try:
            if self._context is None or not endereco or not bairro:
                return result
            page = await self._context.new_page()
            await self._enrich(page, result, endereco, bairro, area_util, apartamento)
        except Exception as exc:
            logger.warning("Complement failed for %r: %s", endereco, exc)
        finally:
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass
            for f in ("valor_m2", "iptu", "condominio"):
                result.sources.setdefault(f, "busca manual")
        return result

    async def _enrich(self, page, result, endereco, bairro, area_util, apartamento) -> None:
        street, number = split_endereco(endereco)
        exclude_houses = bool(apartamento)
        bairro_slug = slugify(bairro)

        # 1. Same-street listings (only keep ones really on this street).
        url = f"{QA_BASE}/comprar/imovel/{slugify(street)}-{bairro_slug}-sao-paulo-sp-brasil"
        street_listings = [
            h for h in listings_from_search(await self._fetch_next_data(page, url))
            if same_name(_street_of(h), street)
        ]
        logger.debug("QA street %s: %d listings on %r", url, len(street_listings), street)
        ppm = price_per_m2(street_listings, exclude_houses=exclude_houses)
        if len(ppm) >= MIN_COMPARABLES:
            result.valor_m2 = round(statistics.median(ppm), 2)
            result.sources["valor_m2"] = f"quintoandar rua ({len(ppm)} anúncios)"
        else:
            # 2. Fallback: the bairro's apartments (or all types for a house).
            suffix = "/apartamento" if exclude_houses else ""
            url_b = f"{QA_BASE}/comprar/imovel/{bairro_slug}-sao-paulo-sp-brasil{suffix}"
            listings = [
                h for h in listings_from_search(await self._fetch_next_data(page, url_b))
                if same_name(str(h.get("neighbourhood", "")), bairro)
            ]
            logger.debug("QA bairro %s: %d listings in %r", url_b, len(listings), bairro)
            ppm_b = price_per_m2(listings, exclude_houses=exclude_houses)
            if len(ppm_b) >= MIN_COMPARABLES:
                result.valor_m2 = round(statistics.median(ppm_b), 2)
                result.sources["valor_m2"] = f"quintoandar bairro ({len(ppm_b)} anúncios)"

        # 3. Same building → condomínio and IPTU.
        if number is None or not street_listings:
            return
        candidates = sorted(
            street_listings,
            key=lambda h: abs((h.get("area") or 0) - (area_util or 0)) if area_util else 0,
        )[:MAX_DETAIL_PAGES]
        for h in candidates:
            info = house_info(await self._fetch_next_data(page, f"{QA_BASE}/imovel/{h.get('id')}/comprar"))
            condo_bldg = info.get("condominium") or {}
            if _num(condo_bldg.get("number")) != number:
                continue
            l_area = _num(info.get("area")) or _num(h.get("area"))
            scale = (area_util / l_area) if area_util and l_area else 1.0
            condo = _num(info.get("condoPrice"))
            iptu = _iptu_value(info)
            src = f"quintoandar prédio (anúncio {h.get('id')}, {l_area:g} m²)" if l_area else "quintoandar prédio"
            if condo:
                result.condominio = round(condo * scale, 2)
                result.sources["condominio"] = src
            if iptu is not None:
                result.iptu = round(iptu * scale, 2)
                result.sources["iptu"] = src
            return
