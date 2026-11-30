"""Render the user guide (docs/guia/Guia_do_usuario.html) to a PDF with Chrome.

    python scripts/build_guide_pdf.py [output.pdf]     # default: dist/Guia_do_usuario.pdf
"""
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "docs" / "guia" / "Guia_do_usuario.html"


async def render(out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(channel="chrome")   # installed Google Chrome
        except Exception:
            browser = await p.chromium.launch()                   # Playwright's Chromium
        page = await browser.new_page()
        await page.goto(SOURCE.as_uri())
        await page.pdf(
            path=str(out),
            format="A4",
            print_background=True,
            prefer_css_page_size=True,
            display_header_footer=True,
            header_template="<span></span>",
            footer_template=(
                '<div style="width:100%;font:8px Arial;color:#888;text-align:right;padding-right:18mm">'
                'Página <span class="pageNumber"></span> de <span class="totalPages"></span></div>'
            ),
        )
        await browser.close()


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "Guia_do_usuario.pdf"
    asyncio.run(render(target))
    print(target)
