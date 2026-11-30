"""Tests for core/complement.py — fake browser serving QuintoAndar-shaped __NEXT_DATA__."""
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.complement import (
    ComplementData,
    Complementer,
    extract_next_data,
    normalize,
    price_per_m2,
    slugify,
    split_endereco,
)

QA = "https://www.quintoandar.com.br"
STREET_URL = f"{QA}/comprar/imovel/rua-guaianases-campos-eliseos-sao-paulo-sp-brasil"
BAIRRO_URL = f"{QA}/comprar/imovel/campos-eliseos-sao-paulo-sp-brasil/apartamento"


def page_html(initial_state: dict) -> str:
    data = {"props": {"pageProps": {"initialState": initial_state}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def search_html(houses: list[dict]) -> str:
    return page_html({"houses": {str(h["id"]): h for h in houses} | {"numberOfListingsViewed": 0}})


def detail_html(number: int, condo: float, iptu: float, area: float, iptu_type: str = "Normal") -> str:
    return page_html({"house": {"houseInfo": {
        "area": area, "condoPrice": condo, "iptu": iptu, "iptuType": iptu_type,
        "condominium": {"address": "Rua Guaianases", "number": number},
    }}})


def house(id_, price, area, street="Rua Guaianases", bairro="Campos Elíseos", type_="Apartamento"):
    return {"id": id_, "salePrice": price, "area": area, "type": type_,
            "address": {"address": street, "city": "São Paulo"}, "neighbourhood": bairro}


def fake_context(pages: dict[str, str]):
    """Browser context whose page serves html by url (unknown url -> empty page)."""
    page = MagicMock()
    state = {"url": None}
    page.visited = []

    async def goto(url, **_):
        state["url"] = url
        page.visited.append(url)

    page.goto = AsyncMock(side_effect=goto)
    page.content = AsyncMock(side_effect=lambda: pages.get(state["url"], "<html></html>"))
    page.close = AsyncMock()
    ctx = MagicMock()
    ctx.new_page = AsyncMock(return_value=page)
    return ctx, page


STREET_HOUSES = [
    house(1, 300_000, 50),   # 6000/m²
    house(2, 400_000, 50),   # 8000/m²
    house(3, 350_000, 50),   # 7000/m²
    house(4, 900_000, 60, street="Rua Outra"),        # other street: ignored
    house(5, 2_000_000, 100, type_="Casa"),            # house: ignored for apartments
]


# ---- pure helpers ----

class TestHelpers:
    @pytest.mark.parametrize("endereco,expected", [
        ("Rua Guaianases, 1003", ("Rua Guaianases", 1003)),
        ("Alameda Barão de Limeira, 1.250", ("Alameda Barão de Limeira", 1250)),
        ("Rua Roquete Pinto, nº 199", ("Rua Roquete Pinto", 199)),
        ("Rua Vieira de Morais, 637, 647 e 657", ("Rua Vieira de Morais", 637)),
        ("Avenida Angélica, 430 / Alameda Barros, 376", ("Avenida Angélica", 430)),
        ("Rua Sem Número", ("Rua Sem Número", None)),
    ])
    def test_split_endereco(self, endereco, expected):
        assert split_endereco(endereco) == expected

    def test_slugify_expands_abbreviations_and_accents(self):
        assert slugify("R. Dr. Rafael de Barros") == "rua-doutor-rafael-de-barros"
        assert slugify("Campos Elíseos") == "campos-eliseos"
        assert slugify("Al. Jaú") == "alameda-jau"

    def test_normalize_matches_abbreviated_and_full(self):
        assert normalize("R. Havaí") == normalize("Rua Havai")

    def test_extract_next_data(self):
        assert extract_next_data(page_html({"x": 1}))["props"]["pageProps"]["initialState"] == {"x": 1}
        assert extract_next_data("<html>no data</html>") is None

    def test_price_per_m2_filters(self):
        hs = [house(1, 300_000, 50), house(2, 0, 50), house(3, 100_000, 5), house(4, 1e6, 100, type_="Casa")]
        assert price_per_m2(hs, exclude_houses=True) == [6000.0]
        assert len(price_per_m2(hs, exclude_houses=False)) == 2


# ---- enrich ----

@pytest.mark.asyncio
class TestEnrich:
    async def test_street_median_and_same_building(self):
        ctx, page = fake_context({
            STREET_URL: search_html(STREET_HOUSES),
            f"{QA}/imovel/1/comprar": detail_html(number=67, condo=500, iptu=40, area=50),     # other building
            f"{QA}/imovel/2/comprar": detail_html(number=1003, condo=600, iptu=80, area=50),   # same building
        })
        r = await Complementer(MagicMock(), ctx).enrich("Rua Guaianases, 1003", "Campos Elíseos", 25, "124")
        assert r.valor_m2 == 7000.0
        assert "rua" in r.sources["valor_m2"]
        # same building, scaled by area 25/50
        assert r.condominio == 300.0
        assert r.iptu == 40.0
        assert "prédio" in r.sources["condominio"]
        page.close.assert_awaited()

    async def test_no_same_building_leaves_condo_iptu_blank(self):
        ctx, _ = fake_context({
            STREET_URL: search_html(STREET_HOUSES),
            f"{QA}/imovel/1/comprar": detail_html(number=67, condo=500, iptu=40, area=50),
        })
        r = await Complementer(MagicMock(), ctx).enrich("Rua Guaianases, 1003", "Campos Elíseos", 50, "1")
        assert r.valor_m2 == 7000.0
        assert r.condominio is None and r.iptu is None
        assert r.sources["condominio"] == "busca manual"

    async def test_few_street_listings_falls_back_to_bairro(self):
        ctx, page = fake_context({
            STREET_URL: search_html([house(1, 300_000, 50)]),
            BAIRRO_URL: search_html([
                house(11, 500_000, 50, street="Rua A"),
                house(12, 500_000, 50, street="Rua B"),
                house(13, 500_000, 50, street="Rua C"),
                house(14, 1, 50, street="Rua D", bairro="Bela Vista"),  # other bairro: ignored
            ]),
        })
        r = await Complementer(MagicMock(), ctx).enrich("Rua Guaianases, 1003", "Campos Elíseos", 50, "1")
        assert r.valor_m2 == 10000.0
        assert "bairro" in r.sources["valor_m2"]
        assert BAIRRO_URL in page.visited

    async def test_isento_iptu_is_zero_not_informed_is_blank(self):
        ctx, _ = fake_context({
            STREET_URL: search_html(STREET_HOUSES),
            f"{QA}/imovel/1/comprar": detail_html(number=1003, condo=500, iptu=0, area=50, iptu_type="Isento"),
        })
        r = await Complementer(MagicMock(), ctx).enrich("Rua Guaianases, 1003", "Campos Elíseos", 50, "1")
        assert r.iptu == 0.0

        ctx, _ = fake_context({
            STREET_URL: search_html(STREET_HOUSES),
            f"{QA}/imovel/1/comprar": detail_html(number=1003, condo=500, iptu=0, area=50, iptu_type="NaoExiste"),
        })
        r = await Complementer(MagicMock(), ctx).enrich("Rua Guaianases, 1003", "Campos Elíseos", 50, "1")
        assert r.iptu is None
        assert r.condominio == 500.0

    async def test_no_context_returns_blank(self):
        r = await Complementer(MagicMock(), None).enrich("Rua A, 1", "Consolação")
        assert isinstance(r, ComplementData)
        assert (r.valor_m2, r.iptu, r.condominio) == (None, None, None)

    async def test_page_errors_never_raise(self):
        ctx, page = fake_context({})
        page.goto = AsyncMock(side_effect=TimeoutError("boom"))
        r = await Complementer(MagicMock(), ctx).enrich("Rua A, 1", "Consolação", 50, "1")
        assert (r.valor_m2, r.iptu, r.condominio) == (None, None, None)

    async def test_new_page_failure_never_raises(self):
        ctx = MagicMock()
        ctx.new_page = AsyncMock(side_effect=RuntimeError("browser gone"))
        r = await Complementer(MagicMock(), ctx).enrich("Rua A, 1", "Consolação")
        assert r.valor_m2 is None


class TestSameName:
    @pytest.mark.parametrize("a,b", [
        ("Avenida Brigadeiro Luiz Antônio", "Avenida Brigadeiro Luís Antônio"),
        ("Rua Havaí", "R. Havai"),
        ("Chácara Santo Antônio", "Chacara Santo Antonio"),
    ])
    def test_variants_match(self, a, b):
        from core.complement import same_name
        assert same_name(a, b)

    @pytest.mark.parametrize("a,b", [
        ("Rua Guaianases", "Rua Outra"),
        ("Alameda Jaú", "Alameda Itu"),
        ("Bela Vista", "Vila Mariana"),
    ])
    def test_different_names_do_not_match(self, a, b):
        from core.complement import same_name
        assert not same_name(a, b)
