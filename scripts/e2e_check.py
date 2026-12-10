"""End-to-end browser check for FinSight.

Opens every page against a running server, records console errors and
screenshots each page. Usage:
    python scripts/e2e_check.py [base_url]
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parents[1] / "data" / "e2e_shots"
OUT.mkdir(parents=True, exist_ok=True)

PAGES = [
    ("overview", "/"),
    ("financials", "/financials"),
    ("compare", "/compare"),
    ("evaluation", "/evaluation"),
    ("events", "/events"),
    ("accountability", "/accountability"),
    ("investigations", "/investigations"),
    ("documents", "/documents"),
    ("document-viewer", "/documents/1?page=35"),
    ("reports", "/reports"),
    ("settings", "/settings"),
]

def main() -> int:
    failures = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        console_errors: list[str] = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: console_errors.append(str(exc)))
        for name, path in PAGES:
            console_errors.clear()
            page.goto(f"{BASE}{path}")
            page.wait_for_load_state("networkidle")
            page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
            error_banner = page.locator("text=Something went wrong").count()
            status = "OK"
            if console_errors or error_banner:
                status = f"FAIL (banner={error_banner}, console={console_errors[:3]})"
                failures += 1
            print(f"{name:16} {path:24} {status}")
        # interaction: investigation detail if one exists
        page.goto(f"{BASE}/investigations")
        page.wait_for_load_state("networkidle")
        links = page.locator("a[href^='/investigations/']")
        if links.count() > 0:
            links.first.click()
            page.wait_for_load_state("networkidle")
            page.screenshot(path=str(OUT / "investigation-detail.png"), full_page=True)
            print("investigation-detail opened", page.url)
        # interaction: document search
        page.goto(f"{BASE}/documents")
        page.wait_for_load_state("networkidle")
        page.fill("#search", "data center")
        page.wait_for_timeout(900)
        hits = page.locator("a[href*='/documents/']").count()
        print(f"document search hits rendered: {hits}")
        page.screenshot(path=str(OUT / "documents-search.png"), full_page=True)

        # mobile viewport: nav collapses into a menu
        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.goto(f"{BASE}/")
        mobile.wait_for_load_state("networkidle")
        mobile.get_by_role("button", name="Toggle navigation").click()
        mobile.wait_for_timeout(300)
        mobile.screenshot(path=str(OUT / "mobile-overview.png"), full_page=True)
        print("mobile nav opened:", mobile.get_by_role("navigation", name="Mobile navigation").count() == 1)
        mobile.close()
        browser.close()
    print(f"\n{'ALL PAGES OK' if failures == 0 else f'{failures} page(s) failed'}")
    print(f"screenshots: {OUT}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
