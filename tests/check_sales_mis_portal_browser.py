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
        "coverage": ["2026-12-01", "2026-12-02", "2026-12-03"],
        "unit_abv": [
            ["2026-12-01", "Madurai", "250", 1], ["2026-12-02", "Madurai", "0", 0],
            ["2026-12-03", "Madurai", "750", 2], ["2026-12-01", "Coimbatore", "100", 1],
            ["2026-12-02", "Coimbatore", "200", 1], ["2026-12-03", "Coimbatore", "300", 1],
        ],
        "units": ["Madurai", "Coimbatore"],
        "doctors": [
            ["2026-12-03", "Madurai", "Dr Sample", "420.20", 2],
            ["2026-12-03", "Madurai", "Dr Fast", "380", 1],
            ["2026-12-03", "Coimbatore", "Dr Example", "600", 3],
        ],
        "services": [["2026-12-03", "Coimbatore", "Test consultation", "450", "3"]],
        "traffic": [["2026-12-03", "Coimbatore", "Clinical", 3, 3], ["2026-12-03", "Coimbatore", "All", 3, 3]],
        "groom_sales": [["2026-12-03", "Madurai", "Test Groomer", 800, 1, 1, 0, 0, 0]],
        "categories": [["2026-12-03", "Coimbatore", "Clinical", "450"]],
        "grooming": [["2026-12-03", "Madurai", [["Test Groomer", 8, 3], ["Other Groomer", 2, 2]]]],
        "vet_finance": [["2026-12-03", "Madurai", "400", "20"],
                        ["2026-12-03", "Coimbatore", "470", "20"]],
        "reports": [
            {"id": "coimbatore-runo", "label": "Coimbatore Runo", "date": "2026-12-03",
             "workflow": "https://github.com/example/example/actions", "filename": "example.xlsx",
             "workbook": "AA==", "sheets": [
                 {"name": "Summary", "rows": [
                     ["Line", "Total Calls (Inbound + Outbound)", "Total Outbound Calls",
                      "Total Inbound Calls", "Inbound answered", "Missed", "Possible busy overlap"],
                     ["Total", "22", "5", "17", "10", "7", "1"], [],
                     ["Site", "Missed", "Attempted", "Connected", "No callback found"],
                     ["Total", "7", "6", "5", "1"],
                 ], "complete": True},
                 {"name": "MTD Call Details", "rows": [
                     ["Unavailable source dates: 2026-12-02"],
                     ["Call ID", "Call start (IST)", "Call type"],
                     ["1", "2026-12-01T12:00", "missed"], ["2", "2026-12-03T12:00", "incoming"],
                 ], "complete": True},
             ]},
            {"id": "madurai-no-show", "label": "Madurai No Show", "date": "2026-12-03",
             "workflow": "https://github.com/example/example/actions", "filename": "appointment.xlsx",
             "workbook": "AA==", "sheets": [
                 {"name": "Appointment Call Timing", "rows": [
                     ["Appointment ID", "Appointment status", "Appointment start (IST)"],
                     ["1", "Check Out / Completed", "2026-12-03T11:30"],
                     ["2", "No Show", "2026-12-03T12:30"],
                 ], "complete": True},
             ]},
        ],
        "finance": {"from": "2026-12-01", "to": "2026-12-03", "daily": [
            ["2026-12-03", "Madurai", "66", "6"], ["2026-12-03", "Coimbatore", "150", "13"],
        ], "cost_lines": [
            ["2026-12-03", "Madurai", "Product", "FOOD", "101", "Food A", "30"],
            ["2026-12-03", "Coimbatore", "Product", "FOOD", "102", "Food B", "10"],
            ["2026-12-03", "Coimbatore", "Clinical", "MEDICINE", "103", "Medicine C", "45"],
            *[["2026-12-01", "Coimbatore", "Product", f"Group {i}", str(i), f"Item {i}", str(i)] for i in range(1,13)],
        ], "product_costs": [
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
        page.get_by_role("button", name="Both", exact=True).click()
        page.select_option("#period", "latest")
        cards = page.locator("#summary button")
        assert all(t in cards.nth(0).inner_text() for t in ["Madurai", "Coimbatore", "Combined", "₹440.00", "₹587.00", "₹1,027.00"])
        assert all(t in cards.nth(1).inner_text() for t in ["₹375.00", "₹300.00", "₹350.00"])
        assert page.locator("#insights tbody tr td:first-child").all_inner_texts() == ["Madurai", "Coimbatore", "Combined"]
        page.locator("#sections").get_by_role("button", name="Sales", exact=True).click()
        assert page.locator("#insights tbody tr td:nth-child(2)").all_inner_texts() == ["Madurai", "Coimbatore", "Combined"]
        assert "₹1,027.00" in page.locator("#insights tr.pooled").inner_text()
        nav = page.locator("#sections")
        nav.get_by_role("button", name="COGS", exact=True).click()
        table = page.locator("#insights tbody")
        assert "₹197.00" in table.inner_text() and "20.3%" in table.inner_text()
        assert "₹450.00" in table.inner_text() and "10.0%" in table.inner_text()
        page.locator("#query").fill("Top 10 product COGS categories")
        page.locator("#query").press("Enter")
        assert "FOOD" in table.inner_text() and "MEDICINE" not in table.inner_text()
        assert "₹40.00" in table.inner_text()
        table.get_by_role("button", name="FOOD", exact=True).first.click()
        assert "Food A" in table.inner_text() and "Food B" in table.inner_text()
        page.locator("#query").fill("clinical COGS day wise")
        page.locator("#query").press("Enter")
        assert "₹45.00" in table.inner_text() and "Food A" not in table.inner_text()
        assert page.locator("#fromDate").input_value() == "2026-12-03"
        page.select_option("#period", "mtd")
        page.locator("#query").fill("Top 10 product categories")
        page.locator("#query").press("Enter")
        assert table.locator("tr.pooled").count() == 10
        assert "Group 12" in table.inner_text() and "Group 3" not in table.inner_text()
        page.select_option("#period", "latest")
        assert "Grooming" not in nav.inner_text()
        nav.get_by_role("button", name="Department", exact=True).click()
        assert "Walk-ins" in page.locator("#insights thead").inner_text()
        assert "₹150.00" in page.locator("#insights").inner_text()
        nav.get_by_role("button", name="ABV", exact=True).click()
        team = page.locator("#toolbar").get_by_role("combobox", name="Department", exact=True)
        team.select_option(label="Groomers")
        assert "₹100.00" in page.locator("#insights").inner_text()
        assert "Dr Example" not in page.locator("#insights").inner_text()
        team.select_option(label="Everyone")
        assert all(name in page.locator("#insights").inner_text() for name in ["Dr Example", "Test Groomer"])
        assert page.locator("#fromDate").input_value() == "2026-12-03"
        page.locator("#query").fill("doctor wise ABV")
        page.locator("#query").press("Enter")
        assert "Dr Example" in page.locator("#insights").inner_text()
        assert "₹350.00" in page.locator("#insights tr.pooled").inner_text()
        page.locator("#sites").get_by_role("button", name="Madurai", exact=True).click()
        page.locator("#query").fill("compare the top two")
        page.locator("#query").press("Enter")
        assert "Dr Fast" in page.locator("#insights").inner_text()
        assert "Dr Example" not in page.locator("#insights").inner_text()
        page.locator("#query").fill("now Coimbatore")
        page.locator("#query").press("Enter")
        assert page.locator("#fromDate").input_value() == "2026-12-03"
        assert page.locator("#sites button[aria-pressed=true]").inner_text() == "Coimbatore"
        page.get_by_role("button", name="Walk-ins", exact=True).click()
        page.locator("#query").fill("show sales by day")
        page.locator("#query").press("Enter")
        assert "₹587.00" in page.locator("#insights").inner_text()
        page.get_by_role("button", name="Runo", exact=True).click()
        assert page.locator("#fromDate").input_value() == page.locator("#toDate").input_value() == "2026-12-03"
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1280, "height": 900})
        page.get_by_role("button", name="More", exact=True).click()
        result = page.locator("#results")
        question = page.locator("#question")
        ask = page.get_by_role("button", name="Ask", exact=True)
        run = page.get_by_role("button", name="Run analysis", exact=True)

        def ask_text(text):
            question.fill(text)
            ask.click()

        def rows():
            return result.locator("table").inner_text()

        assert page.locator("#question-library").count() == 0
        assert page.locator("#questionSuggestions button").count() == 2
        page.select_option("#category", "clinical")
        page.select_option("#unit", "Coimbatore")
        run.click()
        assert "Test consultation" in rows()
        page.select_option("#metric", "doctor")
        page.select_option("#unit", "Madurai")
        page.select_option("#doctorA", "Dr Sample")
        page.select_option("#doctorB", "Dr Example")
        run.click()
        assert "₹210.10" in rows() and "₹200.00" in rows()

        page.clock.set_fixed_time(datetime(2026, 12, 5, 12, tzinfo=timezone.utc))
        ask_text("What's Madurai's sale the day before yesterday?")
        assert page.locator("#category").input_value() == "sales"
        assert page.locator("#metric").input_value() == "net-sales"
        assert page.locator("#unit").input_value() == "Madurai"
        assert page.locator("#start").input_value() == page.locator("#end").input_value() == "2026-12-03"
        assert page.locator("#doctorFilters").is_hidden()
        assert "₹440.00" in rows() and "₹380.00" in rows() and "₹60.00" in rows()

        ask_text("And Coimbatore?")
        assert "₹587.00" in rows()
        ask_text("madurai returns 2 days ago")
        assert "₹26.00" in rows() and "VetBuddy returns" in rows() and "GoFrugal returns" in rows()
        ask_text("Coimbatore missed calls 3 Dec")
        assert "Misses with a connected follow-up" in rows()
        assert "7" in rows() and "5" in rows()
        page.get_by_role("button", name="Open Coimbatore Runo", exact=True).click()
        assert page.locator("#reportDetail h3").inner_text() == "Coimbatore Runo"
        ask_text("coimbatore runo 1 Dec to 3 Dec")
        assert "1 Dec 2026" in rows() and "3 Dec 2026" in rows() and "2 Dec 2026" not in rows()

        ask_text("madurai appointments 3 dec")
        assert "Completed" in result.inner_text() and "No Show" in result.inner_text()
        ask_text("Top 10 product COGS for the day in Coimbatore")
        assert "Latest item" in rows() and "Earlier item" not in rows() and "Other unit" not in rows()
        page.locator("#start").fill("2026-12-01")
        run.click()
        assert "Earlier item" in rows()

        page.clock.set_fixed_time(datetime(2026, 12, 6, 12, tzinfo=timezone.utc))
        ask_text("What's Madurai's COGS last Sunday?")
        assert page.locator("#start").input_value() == "2026-11-29"
        assert "GoFrugal product COGS is verified for" in result.inner_text()
        ask_text("What did Madurai spend on products on 3 Dec 2026?")
        assert "₹999.00" in rows()
        ask_text("Which groomer converted the most in Madurai?")
        assert "Most Combo conversions: Test Groomer (3)" in result.inner_text()
        ask_text("Which doctor had the most cases and better ABV?")
        assert "Most eligible clinical pet-days: Dr Sample (2)" in result.inner_text()
        assert "Highest Clinical ABV: Dr Fast (₹380.00)" in result.inner_text()
        ask_text("Madurai vs Coimbatore’s ABV for 1-3 Dec")
        assert page.locator("#metric").input_value() == "unit-abv"
        assert page.locator("#unit").input_value() == "both"
        assert page.locator("#start").input_value() == "2026-12-01"
        assert page.locator("#end").input_value() == "2026-12-03"
        assert "₹333.33" in rows() and "₹200.00" in rows()

        ask_text("Madurai sale on 03rd Dec")
        ask_text("Which doctor had the best ABV then?")
        assert page.locator("#metric").input_value() == "doctor-leaders"
        assert page.locator("#unit").input_value() == "Madurai"
        assert page.locator("#start").input_value() == page.locator("#end").input_value() == "2026-12-03"
        assert "Highest Clinical ABV: Dr Fast (₹380.00)" in result.inner_text()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()
    print("Browser checks passed for ranking, doctor ABV, missing dates, finance and mobile layout.")


if __name__ == "__main__":
    main()



