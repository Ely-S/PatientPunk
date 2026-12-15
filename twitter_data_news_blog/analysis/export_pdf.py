"""Export the deck and the article as PDFs.

    uv run --with playwright python twitter_data_news_blog/analysis/export_pdf.py [out_dir]

Uses the installed Google Chrome through Playwright. The deck prints one slide per
16:10 page with every fragment revealed (slides.html?print); the article prints on
Letter pages. Output defaults to twitter_data_news_blog/export/, which is not tracked.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "export"
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)

    page = browser.new_page(viewport={"width": 1440, "height": 900}, color_scheme="light")
    page.goto((HERE / "slides.html").as_uri() + "?print", wait_until="networkidle")
    page.wait_for_timeout(2500)
    page.emulate_media(media="print")
    page.pdf(path=str(OUT / "slides.pdf"), width="1440px", height="900px", print_background=True,
             prefer_css_page_size=True, margin={"top": "0", "bottom": "0", "left": "0", "right": "0"})

    page = browser.new_page(viewport={"width": 1000, "height": 900}, color_scheme="light")
    page.goto((HERE / "post.html").as_uri(), wait_until="networkidle")
    page.wait_for_timeout(1000)
    page.emulate_media(media="print")
    page.pdf(path=str(OUT / "post.pdf"), format="Letter", print_background=True, prefer_css_page_size=True)

    browser.close()

for name in ("slides.pdf", "post.pdf"):
    print("wrote", OUT / name)
