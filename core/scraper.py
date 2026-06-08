import asyncio
import logging
import random
import re
from dataclasses import dataclass
from typing import Literal

logger = logging.getLogger(__name__)

from bs4 import BeautifulSoup
from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright
from config.settings import (
    DELAY_MAX_S,
    DELAY_MIN_S,
    HEADLESS,
    LOCALE,
    SCRAPE_TIMEOUT_S,
    TIMEZONE_ID,
    USER_AGENT,
    VIEWPORT,
    Settings,
)

PageStatus = Literal["ok", "blocked", "timeout", "error"]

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


def clean_html(html: str) -> str:
    """Strip script/style/nav/footer noise from HTML and collapse whitespace."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "head"]):
        tag.decompose()
    text = soup.get_text(separator=" ")
    return re.sub(r"\s+", " ", text).strip()


def _is_cf_challenge(html: str) -> bool:
    """True when Cloudflare is still running its JS challenge (not yet redirected)."""
    lower = html.lower()
    return "challenge-running" in lower or "cf-challenge-running" in lower or (
        "just a moment" in lower and "cloudflare" in lower
    )


def detect_block(html: str, text: str) -> str | None:
    """Return a block_reason string if CAPTCHA/access-denied markers are found, else None."""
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
            await page.goto(
                url,
                timeout=SCRAPE_TIMEOUT_S * 1000,
                wait_until="networkidle",
            )
            html = await page.content()

            # Cloudflare JS challenges auto-redirect after a few seconds.
            # Poll until the challenge clears or we give up.
            if _is_cf_challenge(html):
                for _ in range(6):
                    await page.wait_for_timeout(3000)
                    html = await page.content()
                    if not _is_cf_challenge(html):
                        break

            if not html or not html.strip():
                return PageResult(url=url, text=None, status="error", error="empty body")

            text = clean_html(html)
            block_reason = detect_block(html, text)
            if block_reason:
                return PageResult(url=url, text=None, status="blocked", block_reason=block_reason)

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
