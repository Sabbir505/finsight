from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto("http://127.0.0.1:8000/")
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name="Active company").first.click()
    page.wait_for_timeout(300)
    options = page.get_by_role("option")
    print("options shown:", options.count(), [options.nth(i).inner_text().strip() for i in range(options.count())])
    page.locator("aside").screenshot(path="data/e2e_shots/nav-dropdown.png")
    browser.close()
print("saved data/e2e_shots/nav-dropdown.png")
