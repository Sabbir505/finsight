from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto("http://127.0.0.1:8000/investigations/2")
    page.wait_for_load_state("networkidle")
    text = page.locator("main").inner_text()
    print(text[:1200])
    page.screenshot(path="data/e2e_shots/investigation-2-now.png")
    browser.close()
