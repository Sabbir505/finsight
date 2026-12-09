import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = "data/e2e_shots"

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))

    page.goto(f"{BASE}/investigations/2")
    page.wait_for_load_state("networkidle")
    text = page.locator("main").inner_text()
    for expected in ("Executive summary", "Key findings", "Claims and validation",
                     "completed", "90,926"):
        print(f"report contains {expected!r}:", expected in text)
    page.screenshot(path=f"{OUT}/investigation-report.png", full_page=True)

    for tab in ("Evidence", "Calculations", "Context"):
        page.get_by_role("tab", name=tab).click()
        page.wait_for_timeout(400)
        body = page.locator("main").inner_text()
        print(f"--- {tab} tab ({len(body)} chars) ---")
        print(body[:500].replace("\n", " | "))
        page.screenshot(path=f"{OUT}/investigation-{tab.lower()}.png", full_page=True)

    page.goto(f"{BASE}/investigations")
    page.wait_for_load_state("networkidle")
    page.screenshot(path=f"{OUT}/investigations-list.png", full_page=True)

    print("console errors:", errors or "none")
    browser.close()
