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

        # ---- deep interaction checks -------------------------------------
        import re as _re

        def step(label: str, fn) -> None:
            nonlocal failures
            try:
                detail = fn()
                print(f"{label:32} OK  {detail or ''}")
            except Exception as exc:  # noqa: BLE001 - keep going, report the failure
                print(f"{label:32} FAIL  {exc}")
                failures += 1

        def switch_company():
            page.goto(f"{BASE}/")
            page.wait_for_load_state("networkidle")
            page.get_by_role("button", name="Active company").click()
            page.get_by_role("option", name="AMD · ADVANCED MICRO DEVICES INC").click()
            page.wait_for_timeout(1200)
            heading = page.locator("h1").inner_text()
            assert "ADVANCED MICRO DEVICES" in heading.upper(), heading
            return heading

        def compare_selection():
            page.goto(f"{BASE}/compare")
            page.wait_for_load_state("networkidle")
            page.get_by_role("button", name="INTC", exact=True).click()
            page.wait_for_timeout(1200)
            rows = page.locator("table tbody tr").count()
            assert rows >= 2, f"expected >=2 company rows, got {rows}"
            return f"{rows} summary rows"

        def events_filter():
            page.goto(f"{BASE}/events")
            page.wait_for_load_state("networkidle")
            before = page.get_by_text(_re.compile(r"\d+ shown")).inner_text()
            page.get_by_role("button", name="Filter by category").click()
            page.get_by_role("option", name="revenue growth").click()
            page.wait_for_timeout(700)
            after = page.get_by_text(_re.compile(r"\d+ shown")).inner_text()
            assert before != after, f"filter did not change the list ({before})"
            return f"{before} -> {after}"

        def page_has_rows(path: str):
            def run():
                page.goto(f"{BASE}{path}")
                page.wait_for_load_state("networkidle")
                rows = page.locator("table tbody tr").count()
                assert rows > 0, "no table rows rendered"
                return f"{rows} rows"
            return run

        def viewer_pagination():
            page.goto(f"{BASE}/documents/1")
            page.wait_for_load_state("networkidle")
            page.get_by_role("button", name="Next").click()
            page.wait_for_timeout(600)
            assert "page=2" in page.url, page.url
            return page.url

        def settings_companies():
            page.goto(f"{BASE}/settings")
            page.wait_for_load_state("networkidle")
            rows = page.locator("table tbody tr").count()
            assert rows >= 4, f"expected the company registry, got {rows} rows"
            return f"{rows} rows"

        step("company switcher (NVDA -> AMD)", switch_company)
        step("compare multi-select", compare_selection)
        step("events category filter", events_filter)
        step("accountability content", page_has_rows("/accountability"))
        step("evaluation content", page_has_rows("/evaluation"))
        step("document viewer paging", viewer_pagination)
        step("settings company registry", settings_companies)
        # ------------------------------------------------------------------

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
