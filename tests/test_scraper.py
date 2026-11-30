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
    context.request.get = AsyncMock(return_value=MagicMock(ok=False))  # no edital PDFs
    return context


def make_page_mock(html: str = "") -> MagicMock:
    page = MagicMock()
    page.url = "http://example.com/page"
    page.goto = AsyncMock()
    page.content = AsyncMock(return_value=html)
    page.close = AsyncMock()
    page.add_init_script = AsyncMock()
    page.wait_for_load_state = AsyncMock()
    page.wait_for_timeout = AsyncMock()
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


class TestCleanHtmlKeepsSellerHints:
    def test_title_and_logo_alt_are_kept(self) -> None:
        html = (
            "<html><head><title>Apartamento | Frazão Leilões</title></head><body>"
            "<p>Lote 1</p><img alt='Logo Itaú Unibanco' src='x.jpg'>"
            "<img alt='Logo Itaú Unibanco' src='y.jpg'><img alt='' src='z.jpg'></body></html>"
        )
        text = clean_html(html)
        assert text.startswith("[Título da página] Apartamento | Frazão Leilões")
        assert "Lote 1" in text
        assert text.count("Logo Itaú Unibanco") == 1
        assert "[Imagens da página] Logo Itaú Unibanco" in text

    def test_no_title_no_images_is_plain_text(self) -> None:
        assert clean_html("<html><body><p>Só texto</p></body></html>") == "Só texto"


def _tiny_pdf(text: str) -> bytes:
    """Minimal one-page PDF with a single line of Helvetica text."""
    stream = f"BT /F1 12 Tf 50 750 Td ({text}) Tj ET".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


class TestEditalHelpers:
    def test_find_pdf_links_edital_first_and_dedup(self) -> None:
        from core.scraper import find_pdf_links
        html = (
            "<a href='/file/127881.pdf'>Matrícula.pdf</a>"
            "<a href='/preview/abc.pdf'>Visualizar</a><a href='/download/abc.pdf'>Baixar</a>"
            "<a href='https://cdn.x.com/file/127880.pdf'>Edital.pdf</a>"
            "<a href='/lote/2'>Outro lote</a>"
        )
        links = find_pdf_links(html, "https://leilao.example.com/lote/1")
        assert links[0] == ("Edital.pdf", "https://cdn.x.com/file/127880.pdf")
        urls = [u for _, u in links]
        assert "https://leilao.example.com/file/127881.pdf" in urls
        assert sum("abc.pdf" in u for u in urls) == 1      # preview/download collapsed
        assert all("/lote/2" not in u for u in urls)

    def test_pdf_text_reads_text(self) -> None:
        from core.scraper import pdf_text
        assert "EDITAL DE LEILAO" in pdf_text(_tiny_pdf("EDITAL DE LEILAO credor ITAU UNIBANCO S/A"))

    def test_pdf_text_garbage_is_empty(self) -> None:
        from core.scraper import pdf_text
        assert pdf_text(b"not a pdf") == ""

    def test_is_edital(self) -> None:
        from core.scraper import is_edital
        assert is_edital("Edital.pdf", "https://x/1.pdf", "")
        assert is_edital("Visualizar", "https://x/abc.pdf", "EDITAL DE LEILAO DE ALIENACAO FIDUCIARIA")
        assert not is_edital("Visualizar", "https://x/abc.pdf", "O Oficial de Registro de Imoveis certifica")


@pytest.mark.asyncio
class TestFetchEditalText:
    async def test_downloads_only_editais(self) -> None:
        from unittest.mock import AsyncMock, MagicMock
        from core.scraper import fetch_edital_text
        pdfs = {
            "https://l.example/matricula.pdf": _tiny_pdf("Oficial de Registro de Imoveis"),
            "https://l.example/abc.pdf": _tiny_pdf("EDITAL DE LEILAO credor ITAU UNIBANCO"),
        }

        async def get(url, **_):
            resp = MagicMock(ok=url in pdfs)
            resp.body = AsyncMock(return_value=pdfs.get(url, b""))
            return resp

        ctx = MagicMock()
        ctx.request.get = AsyncMock(side_effect=get)
        html = "<a href='/matricula.pdf'>Matrícula</a><a href='/abc.pdf'>Visualizar</a>"
        text = await fetch_edital_text(ctx, html, "https://l.example/lote/1")
        assert "ITAU UNIBANCO" in text
        assert "Registro de Imoveis" not in text

    async def test_download_errors_never_raise(self) -> None:
        from unittest.mock import AsyncMock, MagicMock
        from core.scraper import fetch_edital_text
        ctx = MagicMock()
        ctx.request.get = AsyncMock(side_effect=RuntimeError("net down"))
        assert await fetch_edital_text(ctx, "<a href='/Edital.pdf'>Edital</a>", "https://l.example/") == ""


@pytest.mark.asyncio
class TestWaitUntilReady:
    async def test_load_and_idle_timeouts_are_not_fatal(self, scraper_with_context):
        """Live auction pages never reach networkidle: fetch must still return the page."""
        html = load_fixture("auction_normal.html")
        page = make_page_mock(html)
        page.wait_for_load_state = AsyncMock(side_effect=PlaywrightTimeout("never idle"))
        scraper_with_context._context = make_mock_context(page)
        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            result = await scraper_with_context.fetch("http://example.com/live")
        assert result.status == "ok"
        assert page.goto.call_args.kwargs["wait_until"] == "domcontentloaded"

    async def test_waits_until_text_stops_changing(self):
        from core.scraper import wait_until_ready
        pages = ["<p>carregando</p>", "<p>Lote 1 em carregamento</p>",
                 "<p>Lote 1 completo: Rua A, 1</p>", "<p>Lote 1 completo: Rua A, 1</p>"]
        page = make_page_mock()
        page.content = AsyncMock(side_effect=pages + pages[-1:] * 10)
        html = await wait_until_ready(page)
        assert "completo" in html
        assert page.content.await_count == 4

    async def test_retries_content_while_navigating(self):
        from core.scraper import wait_until_ready
        page = make_page_mock()
        page.content = AsyncMock(side_effect=[
            Exception("Page.content: Unable to retrieve content because the page is navigating"),
            "<p>ok</p>", "<p>ok</p>",
        ])
        assert "ok" in await wait_until_ready(page)


class TestDetectGone:
    LOT = "https://www.portalzuk.com.br/imovel/sp/sao-paulo/lapa/rua-x-1407/36182-224874?utm_source=Leilao_Imovel"

    def test_http_404(self):
        from core.scraper import detect_gone
        assert detect_gone(self.LOT, self.LOT, 404, "anything") == "HTTP 404"

    @pytest.mark.parametrize("text", [
        "404 Oops! Página não encontrada Voltar para a página inicial",
        "Busca avançada ... Lote não encontrado ...",
        "Este lote não existe mais ou o leilão já foi encerrado.",
    ])
    def test_not_found_messages(self, text):
        from core.scraper import detect_gone
        assert detect_gone(self.LOT, self.LOT, 200, text)

    def test_login_widget_is_not_gone(self):
        from core.scraper import detect_gone
        text = "Login E-mail não encontrado. Sua senha foi enviada. Lote 1 Rua X, 1407 Processo 123"
        assert detect_gone(self.LOT, self.LOT, 200, text) is None

    def test_redirect_to_catalogue_is_gone(self):
        from core.scraper import detect_gone
        final = "https://www.portalzuk.com.br/leilao-de-imoveis/u/todos-imoveis/sp"
        assert "redirected" in detect_gone(self.LOT, final, 200, "catálogo de imóveis")
        assert "redirected" in detect_gone(
            "https://www.leje.com.br/index.php?acao=evento&cod=7743&utm_source=x",
            "https://www.leje.com.br/index.php", 200, "home")

    def test_harmless_redirects_are_not_gone(self):
        from core.scraper import detect_gone
        assert detect_gone(self.LOT, self.LOT.split("?")[0] + "/", 200, "lote ok") is None
        assert detect_gone("http://x.com/lote/3380", "https://www.x.com/lote/3380/?ref=1", 200, "ok") is None
        assert detect_gone("http://x.com/lote/abc", "https://x.com/", 200, "ok") is None  # no ids: can't tell

    def test_utm_numbers_ignored(self):
        from core.scraper import _lot_ids
        assert _lot_ids("https://x.com/lote/120/?utm_source=a123&utm_medium=b456") == ["120"]


@pytest.mark.asyncio
class TestFetchGoneAndEmpty:
    async def test_404_page_is_gone(self, scraper_with_context):
        page = make_page_mock("<p>404 Oops! Página não encontrada</p>")
        scraper_with_context._context = make_mock_context(page)
        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            r = await scraper_with_context.fetch("http://example.com/lote/3380")
        assert r.status == "gone"
        assert r.text is None

    async def test_empty_page_is_retryable_error(self, scraper_with_context):
        page = make_page_mock("<html><head><title>Superbid</title></head><body> </body></html>")
        page.url = "http://example.com/oferta/4643488"
        scraper_with_context._context = make_mock_context(page)
        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            r = await scraper_with_context.fetch("http://example.com/oferta/4643488")
        assert r.status == "error"
        assert "empty page" in r.error


class TestCloudflareChallenge:
    @pytest.mark.parametrize("html", [
        "<title>Just a moment...</title><p>Cloudflare</p>",
        "<title>Um momento…</title><p>Executando verificação de segurança</p><p>Desempenho e segurança da Cloudflare</p>",
        "<div id='challenge-running'></div>",
    ])
    def test_detected(self, html):
        from core.scraper import _is_cf_challenge
        assert _is_cf_challenge(html)

    def test_normal_page_with_cloudflare_cdn_is_not_challenge(self):
        from core.scraper import _is_cf_challenge
        assert not _is_cf_challenge("<p>Lote 1</p><script src='https://cdnjs.cloudflare.com/x.js'></script>")


class TestDetectBlockOnlyShortPages:
    def test_full_page_with_recaptcha_script_is_not_blocked(self):
        from core.scraper import clean_html, detect_block
        body = "<p>" + ("Lote 1 Apartamento Rua A, 100 Processo 0001234-56.2024.8.26.0100. " * 40) + "</p>"
        html = f"<html><body>{body}<div class='g-recaptcha'></div><script src='https://www.google.com/recaptcha/api.js'></script></body></html>"
        assert detect_block(html, clean_html(html)) is None

    def test_short_captcha_page_is_blocked(self):
        from core.scraper import clean_html, detect_block
        html = "<html><body><h1>Verifique que você é humano</h1><div class='g-recaptcha'></div></body></html>"
        assert detect_block(html, clean_html(html)) is not None


@pytest.mark.asyncio
class TestCloudflareNeverClears:
    async def test_stuck_challenge_is_blocked_not_ok(self, scraper_with_context):
        html = ("<html><head><title>Um momento…</title></head><body>Executando verificação de segurança. "
                + "Este site utiliza um serviço de segurança para proteção contra bots maliciosos. " * 5
                + "Desempenho e segurança da Cloudflare</body></html>")
        page = make_page_mock(html)
        scraper_with_context._context = make_mock_context(page)
        with patch("core.scraper.asyncio.sleep", new_callable=AsyncMock):
            r = await scraper_with_context.fetch("http://example.com/oferta/4643488")
        assert r.status == "blocked"
        assert r.block_reason == "cloudflare challenge"
