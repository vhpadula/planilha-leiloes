import asyncio
import io
import logging
import random
import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)
logging.getLogger("pypdf").setLevel(logging.ERROR)  # font-encoding warnings are noise

from bs4 import BeautifulSoup
from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright
from config.settings import (
    DELAY_MAX_S,
    DELAY_MIN_S,
    HEADLESS,
    IDLE_WAIT_S,
    LOAD_WAIT_S,
    LOCALE,
    SCRAPE_TIMEOUT_S,
    SETTLE_MAX_S,
    TIMEZONE_ID,
    USER_AGENT,
    VIEWPORT,
    Settings,
)

PageStatus = Literal["ok", "blocked", "gone", "timeout", "error"]

# The auction page no longer exists (lot removed / auction over). Specific phrases only:
# generic "não encontrado" also appears in login widgets ("E-mail não encontrado").
GONE_MARKERS: tuple[str, ...] = (
    "página não encontrada",
    "pagina nao encontrada",
    "lote não encontrado",
    "lote nao encontrado",
    "este lote não existe mais",
    "imóvel não encontrado",
    "imovel nao encontrado",
    "leilão não encontrado",
    "leilao nao encontrado",
    "oferta não encontrada",
    "anúncio não encontrado",
    "page not found",
    "404 oops",
)
MIN_PAGE_TEXT = 200  # visible characters; less than this is an empty/unrendered page

BLOCK_MARKERS: tuple[str, ...] = (
    "captcha",
    "recaptcha",
    "g-recaptcha",
    "cf-challenge",
    "acesso negado",
    "access denied",
    "verifique que você é humano",
    "verifique que voce e humano",
    "prove que você não é um robô",
    "you have been blocked",
    "sorry, you have been blocked",
    "403 forbidden",
    "cf-error-details",
    "cloudflare ray id",
    "bot detection",
    "challenge-running",
)


@dataclass
class PageResult:
    url: str
    text: str | None
    status: PageStatus
    block_reason: str | None = None
    error: str | None = None


def _image_labels(soup: BeautifulSoup) -> list[str]:
    """Unique alt/title texts of images — seller logos (e.g. 'Logo Itaú Unibanco') live here."""
    seen: list[str] = []
    for img in soup.find_all("img"):
        for attr in ("alt", "title"):
            label = re.sub(r"\s+", " ", str(img.get(attr) or "")).strip()
            if 2 < len(label) <= 80 and label not in seen:
                seen.append(label)
    return seen


def clean_html(html: str) -> str:
    """Strip script/style/nav/footer noise from HTML and collapse whitespace.

    The page title and image labels are kept (prefixed) because auction sites often
    name the selling bank only there.
    """
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    images = _image_labels(soup)
    for tag in soup(["script", "style", "nav", "footer", "head"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(separator=" ")).strip()
    parts = []
    if title:
        parts.append(f"[Título da página] {title}")
    parts.append(text)
    if images:
        parts.append("[Imagens da página] " + "; ".join(images))
    return "\n".join(parts)


# ---- Edital PDFs (seller bank, praça dates/values often only live there) ----

EDITAL_MAX_PDFS = 3          # PDFs inspected per page
EDITAL_MAX_PAGES = 4         # pages read per PDF
EDITAL_MAX_CHARS = 15_000    # edital text appended to the page text
EDITAL_MAX_BYTES = 15_000_000
EDITAL_TIMEOUT_S = 20


def find_pdf_links(html: str, base_url: str) -> list[tuple[str, str]]:
    """(label, absolute url) of PDF links; links labelled 'edital' first, deduplicated.

    Download/preview pairs pointing at the same file id are collapsed.
    """
    soup = BeautifulSoup(html, "html.parser")
    found: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        label = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if ".pdf" not in href.lower() and "edital" not in (href + label).lower():
            continue
        url = urljoin(base_url, href)
        file_id = url.rsplit("/", 1)[-1].split("?")[0].lower()
        if file_id in seen_ids:
            continue
        seen_ids.add(file_id)
        found.append((label, url))
    found.sort(key=lambda lu: "edital" not in (lu[0] + lu[1]).lower())
    return found


def pdf_text(data: bytes, max_pages: int = EDITAL_MAX_PAGES) -> str:
    """Text of the first pages of a PDF ('' if unreadable or scanned)."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(pg.extract_text() or "") for pg in reader.pages[:max_pages]]
    except Exception as exc:
        logger.debug("PDF unreadable: %s", exc)
        return ""
    return re.sub(r"\s+", " ", " ".join(pages)).strip()


def is_edital(label: str, url: str, text: str) -> bool:
    if "edital" in (label + url).lower():
        return True
    return "edital" in text[:1500].lower()


async def fetch_edital_text(context, html: str, page_url: str) -> str:
    """Download linked PDFs and return the text of those that are editais. Never raises."""
    chunks: list[str] = []
    for label, url in find_pdf_links(html, page_url)[:EDITAL_MAX_PDFS]:
        try:
            resp = await context.request.get(url, timeout=EDITAL_TIMEOUT_S * 1000)
            if not resp.ok:
                continue
            body = await resp.body()
            if len(body) > EDITAL_MAX_BYTES or not body.startswith(b"%PDF"):
                continue
            text = pdf_text(body)
        except Exception as exc:
            logger.debug("edital download failed %s: %s", url, exc)
            continue
        if text and is_edital(label, url, text):
            chunks.append(text)
        if sum(len(c) for c in chunks) >= EDITAL_MAX_CHARS:
            break
    return " ".join(chunks)[:EDITAL_MAX_CHARS]


def _lot_ids(url: str) -> list[str]:
    """Numeric ids (3+ digits) in a URL's path/query, ignoring tracking params."""
    parsed = urlparse(url)
    query = "&".join(
        part for part in parsed.query.split("&") if part and not part.lower().startswith("utm_")
    )
    return re.findall(r"\d{3,}", f"{parsed.path}?{query}")


def detect_gone(requested_url: str, final_url: str, http_status: int | None, text: str) -> str | None:
    """Reason the auction page no longer exists, or None."""
    if http_status in (404, 410):
        return f"HTTP {http_status}"
    lowered = text.lower()
    for marker in GONE_MARKERS:
        if marker in lowered:
            return f"'{marker}'"
    ids = _lot_ids(requested_url)
    if ids and final_url:
        final = urlparse(final_url)
        landed = f"{final.path}?{final.query}"
        if not any(i in landed for i in ids):
            return f"redirected to {final.path or '/'}"
    return None


def visible_text_len(text: str) -> int:
    """Length of the page body text, without the [Título]/[Imagens] lines we add."""
    return len("\n".join(l for l in text.split("\n") if not l.startswith("[")).strip())


async def _page_html(page, attempts: int = 5) -> str:
    """page.content(), retrying while the page is mid-navigation (redirects, CF)."""
    for i in range(attempts):
        try:
            return await page.content()
        except Exception as exc:
            if "navigating" not in str(exc).lower() or i == attempts - 1:
                raise
            await page.wait_for_timeout(1000)
    return ""


async def wait_until_ready(page) -> str:
    """Wait for a page to be usable and return its HTML.

    Live auction pages (countdown timers, websockets, chat widgets) never reach
    "networkidle", so load/idle are best-effort with short caps; readiness is
    decided by the visible text no longer changing.
    """
    for state, cap in (("load", LOAD_WAIT_S), ("networkidle", IDLE_WAIT_S)):
        try:
            await page.wait_for_load_state(state, timeout=cap * 1000)
        except PlaywrightTimeout:
            pass
    html = await _page_html(page)
    prev_len = len(clean_html(html))
    for _ in range(SETTLE_MAX_S):
        await page.wait_for_timeout(1000)
        html = await _page_html(page)
        cur_len = len(clean_html(html))
        if cur_len == prev_len and cur_len > 0:
            break
        prev_len = cur_len
    return html


def _is_cf_challenge(html: str) -> bool:
    """True when Cloudflare is still running its JS challenge (not yet redirected)."""
    lower = html.lower()
    if "challenge-running" in lower or "cf-challenge-running" in lower:
        return True
    if "cloudflare" not in lower:
        return False
    # Interstitial title/text varies with the browser language.
    return any(m in lower for m in (
        "just a moment", "checking your browser", "verifying you are human",
        "um momento", "executando verificação de segurança", "verificando se você é humano",
        "verificação de segurança",
    ))


BLOCK_PAGE_MAX_TEXT = 1500  # block/challenge pages are short; real lot pages are not


def detect_block(html: str, text: str) -> str | None:
    """Return a block_reason if this looks like a CAPTCHA/access-denied page, else None.

    Markers only count on short pages: many normal auction pages embed an invisible
    reCAPTCHA for their login/bid forms, so "captcha" in the HTML alone means nothing.
    """
    if visible_text_len(text) >= BLOCK_PAGE_MAX_TEXT:
        return None
    combined = (html + " " + text).lower()
    for marker in BLOCK_MARKERS:
        if marker in combined:
            return marker
    return None


class Scraper:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._playwright = None
        self._context = None

    async def __aenter__(self) -> "Scraper":
        self._playwright = await async_playwright().start()
        profile_path = self._settings.browser_profile_dir
        profile_name = profile_path.name
        # Chrome stores profiles as subfolders of "User Data" (e.g. "Default", "Profile 1").
        # Playwright needs the parent as user_data_dir and the subfolder via --profile-directory.
        _suppress_dialogs = [
            "--disable-extensions",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-default-apps",
            "--disable-sync",
        ]
        if profile_name == "Default" or profile_name.startswith("Profile "):
            user_data_dir = str(profile_path.parent)
            extra_args = [f"--profile-directory={profile_name}", *_suppress_dialogs]
        else:
            user_data_dir = str(profile_path)
            extra_args = _suppress_dialogs
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=user_data_dir,
            args=extra_args,
            ignore_default_args=["--enable-automation"],
            headless=HEADLESS,
            channel="chrome",
            user_agent=USER_AGENT,
            viewport=VIEWPORT,
            locale=LOCALE,
            timezone_id=TIMEZONE_ID,
            timeout=30000,
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self._context is not None:
            await self._context.close()
        if self._playwright is not None:
            await self._playwright.stop()

    async def fetch(self, url: str) -> PageResult:
        """Navigate to url, detect blocks, return clean text. Never raises."""
        delay = random.uniform(DELAY_MIN_S, DELAY_MAX_S)
        await asyncio.sleep(delay)

        page = None
        try:
            page = await self._context.new_page()
            await page.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
                Object.defineProperty(navigator, 'languages', {get: () => ['pt-BR','pt','en-US','en']});
                window.chrome = {runtime: {}};
            """)
            response = await page.goto(
                url,
                timeout=SCRAPE_TIMEOUT_S * 1000,
                wait_until="domcontentloaded",
            )
            http_status = getattr(response, "status", None)
            if not isinstance(http_status, int):
                http_status = None
            html = await wait_until_ready(page)

            # Cloudflare JS challenges auto-redirect after a few seconds.
            # Poll until the challenge clears or we give up.
            if _is_cf_challenge(html):
                for _ in range(6):
                    await page.wait_for_timeout(3000)
                    html = await _page_html(page)
                    if not _is_cf_challenge(html):
                        html = await wait_until_ready(page)
                        break
                else:
                    return PageResult(
                        url=url, text=None, status="blocked", block_reason="cloudflare challenge"
                    )

            if not html or not html.strip():
                return PageResult(url=url, text=None, status="error", error="empty body")

            text = clean_html(html)
            final_url = page.url if isinstance(page.url, str) else url
            gone = detect_gone(url, final_url, http_status, text)
            if gone:
                return PageResult(url=url, text=None, status="gone", block_reason=gone)

            block_reason = detect_block(html, text)
            if block_reason:
                return PageResult(url=url, text=None, status="blocked", block_reason=block_reason)

            n = visible_text_len(text)
            if n < MIN_PAGE_TEXT:
                return PageResult(url=url, text=None, status="error", error=f"empty page ({n} chars)")

            edital = await fetch_edital_text(self._context, html, page.url or url)
            if edital:
                text = f"{text}\n[Texto do edital (PDF)] {edital}"

            return PageResult(url=url, text=text, status="ok")

        except PlaywrightTimeout:
            return PageResult(url=url, text=None, status="timeout", error="navigation timed out")

        except Exception as exc:
            logger.debug("fetch error for %s: %s", url, exc)
            return PageResult(url=url, text=None, status="error", error=str(exc))

        finally:
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass
