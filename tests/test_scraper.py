"""Tests for core/scraper.py — no live browser, no live sites."""
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeout

from core.scraper import (
    BLOCK_MARKERS,
    PageResult,
    Scraper,
    clean_html,
    detect_block,
)

FIXTURES = Path(__file__).parent / "fixtures" / "pages"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# ---- Task 2.1: clean_html ----

class TestCleanHtml:
    def test_strips_script_tags(self):
        html = "<html><body><script>alert(1)</script><p>Processo: 1234</p></body></html>"
        result = clean_html(html)
        assert "alert" not in result
        assert "Processo: 1234" in result

    def test_strips_style_tags(self):
        html = "<html><head><style>body{color:red}</style></head><body><p>Bairro: Centro</p></body></html>"
        result = clean_html(html)
        assert "color:red" not in result
        assert "Bairro: Centro" in result

    def test_strips_nav_and_footer(self):
        html = "<html><body><nav>Menu</nav><main><p>Endereço</p></main><footer>Rodapé</footer></body></html>"
        result = clean_html(html)
        assert "Menu" not in result
        assert "Rodapé" not in result
        assert "Endereço" in result

    def test_collapses_whitespace(self):
        html = "<html><body><p>Valor:   \n\n   R$   100</p></body></html>"
        result = clean_html(html)
        assert "  " not in result
        assert "\n" not in result

    def test_preserves_auction_content(self):
        html = load_fixture("auction_normal.html")
        result = clean_html(html)
        assert "Processo: 1047998-45.2017.8.26.0100" in result
        assert "Rua das Flores, 123" in result
        assert "Consolação" in result
        assert "67,5 m²" in result

    def test_strips_scripts_from_normal_fixture(self):
        html = load_fixture("auction_normal.html")
        result = clean_html(html)
        assert "console.log" not in result
        assert "var x" not in result

    def test_preserves_extrajudicial_content(self):
        html = load_fixture("auction_extrajudicial.html")
        result = clean_html(html)
        assert "Banco Itaú" in result
        assert "Avenida Paulista, 900" in result

    def test_returns_non_empty_string_for_real_page(self):
        html = load_fixture("auction_normal.html")
        result = clean_html(html)
        assert isinstance(result, str)
        assert len(result) > 50


# ---- Task 2.2: detect_block ----

class TestDetectBlock:
    def test_returns_none_for_normal_auction_page(self):
        html = load_fixture("auction_normal.html")
        text = clean_html(html)
        assert detect_block(html, text) is None

    def test_returns_reason_for_captcha_page(self):
        html = load_fixture("captcha_page.html")
        text = clean_html(html)
        reason = detect_block(html, text)
        assert reason is not None
        assert isinstance(reason, str)

    def test_detects_recaptcha_marker(self):
        html = '<div class="g-recaptcha" data-sitekey="x"></div>'
        assert detect_block(html, "") is not None

    def test_detects_acesso_negado(self):
        html = "<html><body><h1>Acesso Negado</h1></body></html>"
        assert detect_block(html, "Acesso Negado") is not None

    def test_detects_cf_challenge(self):
        html = '<div id="cf-challenge-running">verificação</div>'
        assert detect_block(html, "verificação") is not None

    def test_detects_you_have_been_blocked(self):
        html = "<p>You have been blocked</p>"
        assert detect_block(html, "you have been blocked") is not None

    def test_returns_none_for_extrajudicial_page(self):
        html = load_fixture("auction_extrajudicial.html")
        text = clean_html(html)
        assert detect_block(html, text) is None

    def test_block_markers_is_tuple_of_strings(self):
        assert isinstance(BLOCK_MARKERS, tuple)
        assert all(isinstance(m, str) for m in BLOCK_MARKERS)


# ---- Task 4.1: Scraper.fetch with mocked Playwright page ----

def make_mock_context(page_mock: MagicMock) -> MagicMock:
    context = MagicMock()
    context.new_page = AsyncMock(return_value=page_mock)
    return context


def make_page_mock(html: str = "") -> MagicMock:
    page = MagicMock()
    page.goto = AsyncMock()
    page.content = AsyncMock(return_value=html)
    page.close = AsyncMock()
    return page


def make_settings() -> MagicMock:
    settings = MagicMock()
    settings.browser_profile_dir = "/tmp/test_profile"
    return settings


@pytest.fixture
def scraper_with_context():
    """Return a Scraper whose _context is already injected (bypasses __aenter__)."""
    settings = make_settings()
    scraper = Scraper.__new__(Scraper)
    scraper._settings = settings
    scraper._playwright = None
    scraper._context = None
    return scraper


class TestScraperFetch:
    @pytest.mark.asyncio
    async def test_ok_status_with_clean_text(self, scraper_with_context):
        html = load_fixture("auction_normal.html")
        page = make_page_mock(html)
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch("http://example.com/leilao")

        assert result.status == "ok"
        assert result.text is not None
        assert "Processo: 1047998-45.2017.8.26.0100" in result.text
        assert result.block_reason is None
        assert result.error is None

    @pytest.mark.asyncio
    async def test_blocked_status_for_captcha_page(self, scraper_with_context):
        html = load_fixture("captcha_page.html")
        page = make_page_mock(html)
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch("http://example.com/blocked")

        assert result.status == "blocked"
        assert result.block_reason is not None
        assert result.text is None

    @pytest.mark.asyncio
    async def test_timeout_returns_timeout_status(self, scraper_with_context):
        page = make_page_mock()
        page.goto = AsyncMock(side_effect=PlaywrightTimeout("timeout"))
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch("http://example.com/slow")

        assert result.status == "timeout"
        assert result.text is None
        assert "timed out" in (result.error or "")

    @pytest.mark.asyncio
    async def test_generic_exception_returns_error_status(self, scraper_with_context):
        page = make_page_mock()
        page.goto = AsyncMock(side_effect=RuntimeError("connection refused"))
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch("http://example.com/fail")

        assert result.status == "error"
        assert result.text is None
        assert result.error is not None

    @pytest.mark.asyncio
    async def test_page_always_closed_on_success(self, scraper_with_context):
        html = load_fixture("auction_normal.html")
        page = make_page_mock(html)
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            await scraper_with_context.fetch("http://example.com/leilao")

        page.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_page_always_closed_on_timeout(self, scraper_with_context):
        page = make_page_mock()
        page.goto = AsyncMock(side_effect=PlaywrightTimeout("timeout"))
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            await scraper_with_context.fetch("http://example.com/slow")

        page.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_page_always_closed_on_error(self, scraper_with_context):
        page = make_page_mock()
        page.goto = AsyncMock(side_effect=RuntimeError("boom"))
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            await scraper_with_context.fetch("http://example.com/fail")

        page.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_empty_body_returns_error(self, scraper_with_context):
        page = make_page_mock(html="")
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch("http://example.com/empty")

        assert result.status == "error"

    @pytest.mark.asyncio
    async def test_fetch_never_raises(self, scraper_with_context):
        page = make_page_mock()
        page.goto = AsyncMock(side_effect=Exception("unexpected crash"))
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch("http://example.com")

        assert isinstance(result, PageResult)

    @pytest.mark.asyncio
    async def test_url_preserved_in_result(self, scraper_with_context):
        url = "http://example.com/leilao/123"
        html = load_fixture("auction_normal.html")
        page = make_page_mock(html)
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch(url)

        assert result.url == url

    @pytest.mark.asyncio
    async def test_no_retry_on_block(self, scraper_with_context):
        """Blocked page returns immediately — no additional goto calls."""
        html = load_fixture("captcha_page.html")
        page = make_page_mock(html)
        scraper_with_context._context = make_mock_context(page)

        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch("http://example.com/blocked")

        assert page.goto.call_count == 1
        assert result.status == "blocked"
