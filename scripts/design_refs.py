"""Capture design references from Dribbble / Behance for the finance UI review."""

from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parents[1] / "data" / "design_refs"
OUT.mkdir(parents=True, exist_ok=True)

PAGES = [
    ("dribbble-finance-dashboard", "https://dribbble.com/search/financial-dashboard"),
    ("dribbble-dark-analytics", "https://dribbble.com/search/dark-dashboard-analytics"),
    ("behance-finance", "https://www.behance.net/search/projects?search=financial%20dashboard"),
]

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    for name, url in PAGES:
        try:
            page.goto(url, timeout=60000)
            page.wait_for_load_state("networkidle", timeout=60000)
            page.wait_for_timeout(1500)
            for label in ("Accept", "Accept all", "Accept All Cookies", "I agree"):
                button = page.get_by_role("button", name=label)
                if button.count():
                    button.first.click(timeout=5000)
                    page.wait_for_timeout(800)
                    break
            page.screenshot(path=str(OUT / f"{name}.png"))
            print(f"{name}: OK -> {OUT / (name + '.png')}")
        except Exception as exc:  # noqa: BLE001
            print(f"{name}: FAILED {exc}")
    browser.close()
