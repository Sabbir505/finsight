from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto("http://127.0.0.1:8000/events")
    page.wait_for_load_state("networkidle")
    page.locator("aside").screenshot(path="data/e2e_shots/nav-after.png")
    browser.close()
print("saved data/e2e_shots/nav-after.png")
