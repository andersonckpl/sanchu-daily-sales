"""Exercise the offline Q&A interface with synthetic data and a real browser."""
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from sales_mis_portal import render


def main():
    data = {
        "version": 1,
        "window": ["2026-12-01", "2026-12-03"],
        "coverage": ["2026-12-01", "2026-12-03"],
        "units": ["Madurai", "Coimbatore"],
        "doctors": [
            ["2026-12-03", "Madurai", "Dr Sample", "420.20", 2],
            ["2026-12-03", "Coimbatore", "Dr Example", "600", 3],
        ],
        "services": [["2026-12-03", "Coimbatore", "Test consultation", "450", "3"]],
        "categories": [["2026-12-03", "Coimbatore", "Clinical", "450"]],
        "finance": {"from": "2026-12-01", "to": "2026-12-03", "units": {
            "Madurai": {"returns_wot": "6", "sales_before_gst": "66", "net_retail_before_gst": "60"},
            "Coimbatore": {"returns_wot": "13", "sales_before_gst": "150", "net_retail_before_gst": "137"},
        }},
    }
    with TemporaryDirectory() as tmp, sync_playwright() as playwright:
        path = Path(tmp) / "portal.html"
        render(data, path)
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(path.as_uri())
        result = page.locator("#results")
        page.get_by_role("button", name="Top services", exact=True).click()
        assert "Test consultation" in result.inner_text()

        page.get_by_role("button", name="Doctor ABV", exact=True).click()
        page.select_option("#unit", "Madurai")
        page.select_option("#doctorA", "Dr Sample")
        page.select_option("#doctorB", "Dr Example")
        page.get_by_role("button", name="Run analysis", exact=True).click()
        assert "₹210.10" in result.inner_text() and "₹200.00" in result.inner_text()

        page.locator("#start").fill("2026-12-01")
        page.get_by_role("button", name="Run analysis", exact=True).click()
        assert "1 day(s) are missing" in result.inner_text()

        page.get_by_role("button", name="Sales and COGS", exact=True).click()
        assert "₹137.00" in result.inner_text()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()
    print("Browser checks passed for ranking, doctor ABV, missing dates, finance and mobile layout.")


if __name__ == "__main__":
    main()
