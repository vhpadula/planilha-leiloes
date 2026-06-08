"""Tests for core/complement.py — no live portals, no live browser."""
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.complement import (
    ComplementData,
    Complementer,
    OLXAdapter,
    PrefeituraSpAdapter,
    QuintoAndarAdapter,
    VivaRealAdapter,
    bairro_matches,
    parse_brl,
)

FIXTURES = Path(__file__).parent / "fixtures" / "portals"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def make_page(html: str = "") -> MagicMock:
    page = MagicMock()
    page.goto = AsyncMock()
    page.content = AsyncMock(return_value=html)
    page.close = AsyncMock()
    return page


def make_settings() -> MagicMock:
    s = MagicMock()
    s.browser_profile_dir = "/tmp/test_profile"
    return s


# ---- Task 1.1: parse_brl ----


class TestParseBrl:
    def test_full_br_format(self):
        assert parse_brl("R$ 1.234,56") == 1234.56

    def test_no_cents(self):
        assert parse_brl("R$ 800") == 800.0

    def test_thousands_only(self):
        assert parse_brl("R$ 2.500") == 2500.0

    def test_em_dash_returns_none(self):
        assert parse_brl("—") is None

    def test_hyphen_returns_none(self):
        assert parse_brl("-") is None

    def test_en_dash_returns_none(self):
        assert parse_brl("–") is None

    def test_empty_string_returns_none(self):
        assert parse_brl("") is None

    def test_none_input_returns_none(self):
        assert parse_brl(None) is None  # type: ignore[arg-type]

    def test_plain_number(self):
        assert parse_brl("600") == 600.0

    def test_comma_decimal(self):
        assert parse_brl("186.354,83") == 186354.83

    def test_small_value_with_comma(self):
        assert parse_brl("150,00") == 150.0


# ---- Task 1.1: bairro_matches ----


class TestBairroMatches:
    def test_exact_match(self):
        assert bairro_matches("Consolação", "Consolação") is True

    def test_accent_insensitive(self):
        assert bairro_matches("Consolação", "consolacao") is True

    def test_case_insensitive(self):
        assert bairro_matches("CONSOLAÇÃO", "consolação") is True

    def test_mismatch(self):
        assert bairro_matches("Pinheiros", "Consolação") is False

    def test_empty_strings(self):
        assert bairro_matches("", "") is True

    def test_partial_does_not_match(self):
        assert bairro_matches("Consolação Sul", "Consolação") is False

    def test_with_accents_cedilla(self):
        assert bairro_matches("Itaim Bibi", "itaim bibi") is True


# ---- Task 2.1: QuintoAndarAdapter ----


class TestQuintoAndarAdapter:
    @pytest.mark.asyncio
    async def test_returns_complement_data_on_match(self):
        html = load_fixture("quintoandar_listing.html")
        page = make_page(html)
        adapter = QuintoAndarAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        assert result.valor_m2 is not None
        assert result.iptu == 150.0
        assert result.condominio == 600.0
        assert result.sources.get("iptu") == "quintoandar"
        assert result.sources.get("condominio") == "quintoandar"

    @pytest.mark.asyncio
    async def test_valor_m2_computed_from_price_and_area(self):
        html = load_fixture("quintoandar_listing.html")
        page = make_page(html)
        adapter = QuintoAndarAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        # price=2800, area=67 → 2800/67 ≈ 41.79
        expected = round(2800 / 67, 2)
        assert result.valor_m2 == pytest.approx(expected, rel=1e-3)

    @pytest.mark.asyncio
    async def test_returns_none_on_bairro_mismatch(self):
        html = load_fixture("quintoandar_wrong_bairro.html")
        page = make_page(html)
        adapter = QuintoAndarAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_when_no_card(self):
        page = make_page("<html><body><p>Sem resultados</p></body></html>")
        adapter = QuintoAndarAdapter()

        result = await adapter.search(page, "Rua A, 1", "Consolação")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_on_goto_timeout(self):
        from playwright.async_api import TimeoutError as PlaywrightTimeout

        page = make_page()
        page.goto = AsyncMock(side_effect=PlaywrightTimeout("timeout"))
        adapter = QuintoAndarAdapter()

        result = await adapter.search(page, "Rua A, 1", "Consolação")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_when_page_is_none(self):
        adapter = QuintoAndarAdapter()

        result = await adapter.search(None, "Rua A, 1", "Consolação")

        assert result is None

    @pytest.mark.asyncio
    async def test_sources_keyed_by_adapter_name(self):
        html = load_fixture("quintoandar_listing.html")
        page = make_page(html)
        adapter = QuintoAndarAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        for field_name, src in result.sources.items():
            assert src == "quintoandar"


# ---- Task 2.1: VivaRealAdapter ----


class TestVivaRealAdapter:
    @pytest.mark.asyncio
    async def test_returns_complement_data_on_match(self):
        html = load_fixture("vivareal_listing.html")
        page = make_page(html)
        adapter = VivaRealAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        assert result.iptu == 200.0
        assert result.condominio == 700.0
        assert result.valor_m2 is not None

    @pytest.mark.asyncio
    async def test_valor_m2_computed_from_price_and_area(self):
        html = load_fixture("vivareal_listing.html")
        page = make_page(html)
        adapter = VivaRealAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        # price=2500, area=65 → 2500/65 ≈ 38.46
        expected = round(2500 / 65, 2)
        assert result.valor_m2 == pytest.approx(expected, rel=1e-3)

    @pytest.mark.asyncio
    async def test_returns_none_on_bairro_mismatch(self):
        html = load_fixture("vivareal_wrong_bairro.html")
        page = make_page(html)
        adapter = VivaRealAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_when_no_article(self):
        page = make_page("<html><body><p>Sem resultados</p></body></html>")
        adapter = VivaRealAdapter()

        result = await adapter.search(page, "Rua A, 1", "Consolação")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_on_exception(self):
        page = make_page()
        page.goto = AsyncMock(side_effect=RuntimeError("boom"))
        adapter = VivaRealAdapter()

        result = await adapter.search(page, "Rua A, 1", "Consolação")

        assert result is None


# ---- Task 2.1: OLXAdapter ----


class TestOLXAdapter:
    @pytest.mark.asyncio
    async def test_returns_complement_data_on_match(self):
        html = load_fixture("olx_listing.html")
        page = make_page(html)
        adapter = OLXAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        assert result.iptu == 100.0
        assert result.condominio == 450.0
        assert result.valor_m2 is not None

    @pytest.mark.asyncio
    async def test_valor_m2_computed_from_price_and_area(self):
        html = load_fixture("olx_listing.html")
        page = make_page(html)
        adapter = OLXAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        # price=1800, area=60 → 1800/60 = 30.0
        assert result.valor_m2 == pytest.approx(30.0, rel=1e-3)

    @pytest.mark.asyncio
    async def test_returns_none_on_bairro_mismatch(self):
        html = load_fixture("olx_wrong_bairro.html")
        page = make_page(html)
        adapter = OLXAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_when_page_is_none(self):
        adapter = OLXAdapter()

        result = await adapter.search(None, "Rua A, 1", "Consolação")

        assert result is None


# ---- Task 2.2: PrefeituraSpAdapter ----


class TestPrefeituraSpAdapter:
    @pytest.mark.asyncio
    async def test_returns_monthly_iptu(self):
        html = load_fixture("prefeitura_sp_iptu.html")
        page = make_page(html)
        adapter = PrefeituraSpAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        # Annual IPTU = 1890.00 → monthly = 1890 / 12 = 157.5
        assert result.iptu == pytest.approx(157.5, rel=1e-3)

    @pytest.mark.asyncio
    async def test_only_provides_iptu_field(self):
        html = load_fixture("prefeitura_sp_iptu.html")
        page = make_page(html)
        adapter = PrefeituraSpAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        assert result.valor_m2 is None
        assert result.condominio is None
        assert "iptu" in result.sources
        assert "valor_m2" not in result.sources
        assert "condominio" not in result.sources

    @pytest.mark.asyncio
    async def test_source_name_is_prefeitura_sp(self):
        html = load_fixture("prefeitura_sp_iptu.html")
        page = make_page(html)
        adapter = PrefeituraSpAdapter()

        result = await adapter.search(page, "Rua das Flores, 123", "Consolação")

        assert result is not None
        assert result.sources["iptu"] == "prefeitura_sp"

    @pytest.mark.asyncio
    async def test_returns_none_when_no_valor_iptu_element(self):
        page = make_page("<html><body><p>Sem resultado</p></body></html>")
        adapter = PrefeituraSpAdapter()

        result = await adapter.search(page, "Rua A, 1", "Consolação")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_on_exception(self):
        page = make_page()
        page.goto = AsyncMock(side_effect=RuntimeError("network error"))
        adapter = PrefeituraSpAdapter()

        result = await adapter.search(page, "Rua A, 1", "Consolação")

        assert result is None


# ---- Task 3.1: Complementer.enrich ----


def make_stub_adapter(name: str, result: object):
    """Create a stub adapter that returns a fixed result."""
    adapter = MagicMock()
    adapter.name = name
    adapter.search = AsyncMock(return_value=result)
    return adapter


def make_complementer(adapters: dict) -> Complementer:
    settings = make_settings()
    return Complementer(settings=settings, browser_context=None, adapters=adapters)


class TestComplementerEnrich:
    @pytest.mark.asyncio
    async def test_fills_all_fields_from_first_source(self):
        data = ComplementData(valor_m2=40.0, iptu=100.0, condominio=500.0,
                              sources={"valor_m2": "qa", "iptu": "qa", "condominio": "qa"})
        adapters = {
            "quintoandar": make_stub_adapter("quintoandar", data),
            "vivareal": make_stub_adapter("vivareal", None),
            "olx": make_stub_adapter("olx", None),
            "prefeitura_sp": make_stub_adapter("prefeitura_sp", None),
        }
        comp = make_complementer(adapters)

        result = await comp.enrich("Rua A, 1", "Consolação")

        assert result.valor_m2 == 40.0
        assert result.iptu == 100.0
        assert result.condominio == 500.0
        assert "busca manual" not in result.sources.values()

    @pytest.mark.asyncio
    async def test_continues_cascade_when_first_source_returns_none(self):
        partial = ComplementData(valor_m2=38.0, sources={"valor_m2": "vivareal"})
        adapters = {
            "quintoandar": make_stub_adapter("quintoandar", None),
            "vivareal": make_stub_adapter("vivareal", partial),
            "olx": make_stub_adapter("olx", None),
            "prefeitura_sp": make_stub_adapter("prefeitura_sp", None),
        }
        comp = make_complementer(adapters)

        result = await comp.enrich("Rua A, 1", "Consolação")

        assert result.valor_m2 == 38.0
        assert result.sources["valor_m2"] == "vivareal"
        assert result.sources.get("iptu") == "busca manual"
        assert result.sources.get("condominio") == "busca manual"

    @pytest.mark.asyncio
    async def test_merges_fields_from_multiple_sources(self):
        qa_data = ComplementData(
            valor_m2=40.0, condominio=600.0,
            sources={"valor_m2": "quintoandar", "condominio": "quintoandar"},
        )
        pref_data = ComplementData(
            iptu=157.5, sources={"iptu": "prefeitura_sp"}
        )
        adapters = {
            "quintoandar": make_stub_adapter("quintoandar", qa_data),
            "vivareal": make_stub_adapter("vivareal", None),
            "olx": make_stub_adapter("olx", None),
            "prefeitura_sp": make_stub_adapter("prefeitura_sp", pref_data),
        }
        comp = make_complementer(adapters)

        result = await comp.enrich("Rua A, 1", "Consolação")

        assert result.valor_m2 == 40.0
        assert result.iptu == 157.5
        assert result.condominio == 600.0
        assert "busca manual" not in result.sources.values()

    @pytest.mark.asyncio
    async def test_unfound_fields_marked_busca_manual(self):
        adapters = {
            "quintoandar": make_stub_adapter("quintoandar", None),
            "vivareal": make_stub_adapter("vivareal", None),
            "olx": make_stub_adapter("olx", None),
            "prefeitura_sp": make_stub_adapter("prefeitura_sp", None),
        }
        comp = make_complementer(adapters)

        result = await comp.enrich("Rua A, 1", "Consolação")

        assert result.valor_m2 is None
        assert result.iptu is None
        assert result.condominio is None
        assert result.sources["valor_m2"] == "busca manual"
        assert result.sources["iptu"] == "busca manual"
        assert result.sources["condominio"] == "busca manual"

    @pytest.mark.asyncio
    async def test_throwing_adapter_is_swallowed(self):
        boom = MagicMock()
        boom.name = "quintoandar"
        boom.search = AsyncMock(side_effect=RuntimeError("crash"))
        adapters = {
            "quintoandar": boom,
            "vivareal": make_stub_adapter("vivareal", None),
            "olx": make_stub_adapter("olx", None),
            "prefeitura_sp": make_stub_adapter("prefeitura_sp", None),
        }
        comp = make_complementer(adapters)

        result = await comp.enrich("Rua A, 1", "Consolação")

        assert isinstance(result, ComplementData)

    @pytest.mark.asyncio
    async def test_enrich_never_raises(self):
        boom = MagicMock()
        boom.name = "quintoandar"
        boom.search = AsyncMock(side_effect=Exception("unexpected"))
        comp = make_complementer({"quintoandar": boom, "vivareal": boom,
                                   "olx": boom, "prefeitura_sp": boom})

        result = await comp.enrich("Rua A, 1", "Consolação")

        assert isinstance(result, ComplementData)

    @pytest.mark.asyncio
    async def test_stops_cascade_when_all_fields_filled(self):
        full_data = ComplementData(
            valor_m2=40.0, iptu=100.0, condominio=500.0,
            sources={"valor_m2": "qa", "iptu": "qa", "condominio": "qa"},
        )
        vivareal_stub = make_stub_adapter("vivareal", full_data)
        adapters = {
            "quintoandar": make_stub_adapter("quintoandar", full_data),
            "vivareal": vivareal_stub,
            "olx": make_stub_adapter("olx", None),
            "prefeitura_sp": make_stub_adapter("prefeitura_sp", None),
        }
        comp = make_complementer(adapters)

        await comp.enrich("Rua A, 1", "Consolação")

        # vivareal should NOT be called since all fields were filled by quintoandar
        vivareal_stub.search.assert_not_called()

    @pytest.mark.asyncio
    async def test_prefeitura_sp_only_fills_iptu(self):
        pref_data = ComplementData(
            valor_m2=99.0, iptu=200.0, condominio=999.0,
            sources={"valor_m2": "prefeitura_sp", "iptu": "prefeitura_sp",
                     "condominio": "prefeitura_sp"},
        )
        adapters = {
            "quintoandar": make_stub_adapter("quintoandar", None),
            "vivareal": make_stub_adapter("vivareal", None),
            "olx": make_stub_adapter("olx", None),
            "prefeitura_sp": make_stub_adapter("prefeitura_sp", pref_data),
        }
        comp = make_complementer(adapters)

        result = await comp.enrich("Rua A, 1", "Consolação")

        # Even if prefeitura_sp returns valor_m2 and condominio, only iptu is taken
        assert result.iptu == 200.0
        assert result.valor_m2 is None
        assert result.condominio is None
        assert result.sources["valor_m2"] == "busca manual"
        assert result.sources["condominio"] == "busca manual"

    @pytest.mark.asyncio
    async def test_first_source_fills_field_second_does_not_overwrite(self):
        qa_data = ComplementData(
            valor_m2=40.0, iptu=100.0, condominio=500.0,
            sources={"valor_m2": "quintoandar", "iptu": "quintoandar",
                     "condominio": "quintoandar"},
        )
        vr_data = ComplementData(
            valor_m2=99.0, iptu=999.0, condominio=9999.0,
            sources={"valor_m2": "vivareal", "iptu": "vivareal", "condominio": "vivareal"},
        )
        adapters = {
            "quintoandar": make_stub_adapter("quintoandar", qa_data),
            "vivareal": make_stub_adapter("vivareal", vr_data),
            "olx": make_stub_adapter("olx", None),
            "prefeitura_sp": make_stub_adapter("prefeitura_sp", None),
        }
        comp = make_complementer(adapters)

        result = await comp.enrich("Rua A, 1", "Consolação")

        # quintoandar wins — vivareal values should not appear
        assert result.valor_m2 == 40.0
        assert result.iptu == 100.0
        assert result.condominio == 500.0
        assert all(v == "quintoandar" for v in result.sources.values())

    @pytest.mark.asyncio
    async def test_returns_complement_data_instance_always(self):
        comp = make_complementer({})

        result = await comp.enrich("Rua A, 1", "Consolação")

        assert isinstance(result, ComplementData)
