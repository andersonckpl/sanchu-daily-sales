"""Exercise the offline Q&A interface with synthetic data and a real browser."""
from datetime import datetime, timezone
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
            ["2026-12-03", "Madurai", "Dr Fast", "380", 1],
            ["2026-12-03", "Coimbatore", "Dr Example", "600", 3],
        ],
        "services": [["2026-12-03", "Coimbatore", "Test consultation", "450", "3"]],
        "categories": [["2026-12-03", "Coimbatore", "Clinical", "450"]],
        "grooming": [["2026-12-03", "Madurai", [["Test Groomer", 8, 3], ["Other Groomer", 2, 2]]]],
        "reports": [
            {"id": "coimbatore-runo", "label": "Coimbatore Runo", "date": "2026-12-03",
             "workflow": "https://github.com/example/example/actions", "filename": "example.xlsx",
             "workbook": "AA==", "sheets": [{"name": "Missed calls", "rows": [["Callback connected"]],
                                             "complete": True}]},
        ],
        "finance": {"from": "2026-12-01", "to": "2026-12-03", "product_costs": [
            ["2026-12-01", "Coimbatore", "A", "Earlier item", "500"],
            ["2026-12-03", "Coimbatore", "B", "Latest item", "137"],
            ["2026-12-03", "Madurai", "C", "Other unit", "999"],
        ], "units": {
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
        page.clock.set_fixed_time(datetime(2026, 12, 6, 12, tzinfo=timezone.utc))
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
        page.locator("#questionSearch").fill("unique callers")
        page.get_by_role("button", name="How many unique callers were missed, and which lines or hours had the most missed calls?").click()
        assert "Callback connected" in page.locator("#reportDetail").inner_text()
        page.locator("#question").fill("Top 10 product COGS for the day in Coimbatore")
        page.get_by_role("button", name="Ask", exact=True).click()
        assert "Latest item" in result.inner_text() and "Earlier item" not in result.inner_text()
        assert "Other unit" not in result.inner_text()
        page.get_by_role("combobox", name="COGS period").select_option("week")
        assert "Earlier item" in result.inner_text() and "Partial period" in result.inner_text()
        page.get_by_role("combobox", name="COGS period").select_option("month")
        assert "Earlier item" in result.inner_text()
        page.get_by_role("combobox", name="COGS period").select_option("all")
        assert "Earlier item" in result.inner_text() and "Partial period" not in result.inner_text()
        # The current date is Sunday, so "last Sunday" resolves to the previous one.
        page.clock.set_fixed_time(datetime(2026, 12, 6, 12, tzinfo=timezone.utc))
        question = page.locator("#question")
        ask = page.get_by_role("button", name="Ask", exact=True)
        question.fill("What's Madurai's COGS last Sunday?")
        ask.click()
        assert page.get_by_label("COGS date", exact=True).input_value() == "2026-11-29"
        assert "GoFrugal product COGS is verified for" in result.inner_text()
        question.fill("What's Madurai's COGS last Thursday?")
        ask.click()
        assert page.get_by_label("COGS unit", exact=True).input_value() == "Madurai"
        assert "₹999.00" in result.inner_text() and "Other unit" in result.inner_text()
        question.fill("What did Madurai spend on products on 3 Dec 2026?")
        ask.click()
        assert "₹999.00" in result.inner_text() and "Other unit" in result.inner_text()
        question.fill("And Coimbatore?")
        ask.click()
        assert "₹137.00" in result.inner_text() and "Other unit" not in result.inner_text()
        question.fill("Which groomer converted the most in Madurai?")
        ask.click()
        assert "Most Combo conversions: Test Groomer (3)" in result.inner_text()
        assert "Highest conversion rate: Other Groomer (100%)" in result.inner_text()
        question.fill("Which doctor had the most cases and better ABV?")
        ask.click()
        assert "Most eligible clinical pet-days: Dr Sample (2)" in result.inner_text()
        assert "Highest Clinical ABV: Dr Fast (₹380.00)" in result.inner_text()
        question.fill("Who didn't turn up for an appointment?")
        ask.click()
        assert "Report unavailable" in result.inner_text()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()
    print("Browser checks passed for ranking, doctor ABV, missing dates, finance and mobile layout.")


if __name__ == "__main__":
    main()

