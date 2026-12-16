const questionLibrary = [
  ["Daily and live sales", [
    ["What did Madurai and Coimbatore sell yesterday?", "report", "coimbatore-sales"],
    ["How much came from VetBuddy versus GoFrugal?", "ask", "Net sales for both units"],
    ["What are Coimbatore and Madurai at so far today?", "note", "This offline export covers completed report dates. Live intraday sales require a fresh source connection."]
  ]],
  ["Period comparisons, targets and forecasting", [
    ["How did yesterday compare with the previous day and the same weekday last week?", "report", "madurai-sales"],
    ["How does MTD compare with the equivalent period last month?", "report", "coimbatore-sales"],
    ["What is our sales target, actual average daily sales and required daily sales?", "report", "madurai-sales"],
    ["Where are we likely to close this month based on MTD actuals?", "note", "Month-end projections require the approved forecast inputs. Daily Sales shows the target and required average daily sales."],
    ["How do Madurai, Coimbatore and Adyar compare?", "note", "This portal contains verified Madurai and Coimbatore data."]
  ]],
  ["Sales drivers and service mix", [
    ["What are the top 10 services by revenue in Coimbatore?", "ask", "Top 10 services in Coimbatore"],
    ["Which sales categories generated the most revenue?", "ask", "Category revenue for both units"],
    ["Did sales change because of walk-ins, ABV or service mix?", "report", "madurai-sales"],
    ["How did sales change by weekday, hour, new versus returning pets or camp activity?", "note", "The snapshot contains category and service aggregates. Hour, customer cohort and camp comparisons require their own data views."]
  ]],
  ["Vet on Wheels, returns and reconciliation", [
    ["How much did each unit and Vet on Wheels sell?", "ask", "Net sales for both units"],
    ["Which VOW bills lacked a GoFrugal PO tag or a VetBuddy visit marker?", "report", "madurai-sales"],
    ["How much did returns reduce VetBuddy and GoFrugal sales?", "ask", "Net sales and returns for both units"],
    ["Which amount fields are used, and where do I check invoice-level differences?", "note", "Unit sales use VetBuddy net sales less returns and GoFrugal 3123 Item Amt BeforeGST less 3126 returns. The portal shows totals and VOW counts. Invoice-level reconciliation requires its source workbook."]
  ]],
  ["Doctor ABV and conversions", [
    ["What is each doctor’s daily and MTD Clinical ABV?", "report", "madurai-review"],
    ["Can I compare doctors across units and periods?", "ask", "Compare doctor ABV"],
    ["How many invoices were consultation only or in each invoice band?", "report", "coimbatore-review"],
    ["Which clinical visits converted to IP Boarding or a GoFrugal purchase?", "report", "madurai-review"],
    ["How many converted invoices could not be assigned to a doctor?", "report", "coimbatore-review"]
  ]],
  ["Grooming", [
    ["How many pets did each groomer see and convert to Combo, daily and MTD?", "report", "coimbatore-review"],
    ["Where can I see the full Madurai Groomers Dashboard?", "report", "madurai-groomers"]
  ]],
  ["COGS and profitability", [
    ["What are the top 10 product costs on a day?", "cogs", "day"],
    ["What are the top 10 product costs for a week?", "cogs", "week"],
    ["What are the top 10 product costs for a month?", "cogs", "month"],
    ["What are the top 10 product costs across the full available period?", "cogs", "all"],
    ["What are the product COGS, wastage and supplies by unit?", "ask", "Sales and COGS for both units"],
    ["What did outsourced lab tests cost, and which tests have unmapped rates?", "note", "Outsourced lab rankings require the approved unit-specific test and vendor rate master."],
    ["What does the unit’s margin or month-end profit look like?", "note", "The portal shows verified sales and GoFrugal product costs. Full margin and P&L require the remaining expense inputs."]
  ]],
  ["Runo calls and callbacks", [
    ["How many calls came in, were missed, or were missed while staff were on another call?", "report", "madurai-runo"],
    ["How many unique callers were missed, and which lines or hours had the most missed calls?", "report", "coimbatore-runo"],
    ["How quickly did we call back, and how many callbacks connected?", "report", "madurai-runo"],
    ["Can I see the underlying call details and compare MTD with the daily figures?", "report", "coimbatore-runo"],
    ["Can we compare missed calls across two different weeks?", "note", "Open the detailed Runo workbook for the available daily and MTD rows. A cross-week comparison requires both periods to be loaded."]
  ]],
  ["No Show and delivery", [
    ["Which appointments were missed and what follow-ups are due in Madurai?", "report", "madurai-no-show"],
    ["Which appointments were missed and what follow-ups are due in Coimbatore?", "report", "coimbatore-no-show"],
    ["When was a report built, and did Green API accept it or a fallback skip it?", "note", "Open the linked GitHub Actions workflow from Daily Reports to check preparation, send acceptance, and duplicate claims."]
  ]]
];

const reportSelect = byId("reportSelect");
const detail = byId("reportDetail");
const availableReports = data.reports || [];
const options = {day: "Day", week: "Week", month: "Month", all: "Full loaded period"};

function jump(id) {
  byId(id).scrollIntoView({block: "start"});
}

function addLink(parent, title, url, filename) {
  const link = element("a", title);
  link.href = url;
  if (filename) link.download = filename;
  else link.rel = "noopener";
  parent.append(link);
  return link;
}

function renderSheet(report, sheet, page = 0) {
  const host = byId("sheetPreview");
  host.replaceChildren();
  const limit = 30;
  const pages = Math.max(1, Math.ceil(sheet.rows.length / limit));
  const nav = element("div", undefined, "report-actions");
  const previous = element("button", "Previous rows");
  previous.disabled = page === 0;
  previous.addEventListener("click", () => renderSheet(report, sheet, page - 1));
  const next = element("button", "Next rows");
  next.disabled = page + 1 >= pages;
  next.addEventListener("click", () => renderSheet(report, sheet, page + 1));
  nav.append(previous, element("span", `Page ${page + 1} of ${pages}`), next);
  host.append(nav);
  const wrap = element("div", undefined, "table-wrap");
  const grid = element("table");
  grid.setAttribute("aria-label", sheet.name);
  const body = grid.createTBody();
  for (const [index, values] of sheet.rows.slice(page * limit, (page + 1) * limit).entries()) {
    const row = body.insertRow();
    const number = element("th", String(page * limit + index + 1));
    number.scope = "row";
    row.append(number, ...values.map(value => element("td", value)));
  }
  wrap.append(grid);
  host.append(wrap);
  if (!sheet.complete) host.append(element("p", "Open the original workbook for rows beyond the preview limit."));
}

function renderReport(id) {
  const report = availableReports.find(item => item.id === id);
  detail.replaceChildren();
  if (!report) {
    detail.append(element("p", "This export does not contain a dated report snapshot."));
    return;
  }
  detail.append(element("h3", report.label), element("p", dayLabel(report.date)));
  const actions = element("div", undefined, "report-actions");
  detail.append(actions);
  addLink(actions, "Open GitHub Actions workflow", report.workflow);
  if (report.run) addLink(actions, "Open source run", report.run);
  if (report.image) {
    const src = "data:image/png;base64," + report.image;
    addLink(actions, "Save image", src, report.filename);
    const image = element("img", undefined, "report-image");
    image.src = src;
    image.alt = report.label + " for " + dayLabel(report.date);
    detail.append(image);
  } else if (report.workbook) {
    const src = "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64," + report.workbook;
    addLink(actions, "Save original workbook", src, report.filename);
    if (!report.sheets.length) return;
    const tabs = element("select");
    tabs.setAttribute("aria-label", "Workbook sheet");
    report.sheets.forEach((sheet, index) => option(tabs, String(index), sheet.name));
    const preview = element("div");
    preview.id = "sheetPreview";
    detail.append(tabs, preview);
    tabs.addEventListener("change", () => renderSheet(report, report.sheets[Number(tabs.value)]));
    renderSheet(report, report.sheets[0]);
  } else {
    detail.append(element("p", "A validated output for this report date was unavailable when this portal was built."));
  }
}

function openReport(id) {
  if (availableReports.some(item => item.id === id)) reportSelect.value = id;
  renderReport(id);
  jump("daily-reports");
}

function cogsRanking(scope, anchor, through, unit, limit, host) {
  const finance = data.finance;
  host.replaceChildren();
  if (!finance?.product_costs) {
    host.append(element("p", "Build the portal with Include finance to rank verified product costs."));
    return;
  }
  if (scope !== "all" && (!anchor || anchor > finance.to || (scope === "day" && anchor < finance.from))) {
    host.append(element("p", "GoFrugal product COGS is verified for " + periodLabel(finance.from, finance.to) + "."));
    return;
  }
  let start = anchor;
  let end = anchor;
  if (scope === "week") {
    const date = new Date(anchor + "T00:00:00Z");
    date.setUTCDate(date.getUTCDate() - (date.getUTCDay() + 6) % 7);
    start = date.toISOString().slice(0, 10);
    date.setUTCDate(date.getUTCDate() + 6);
    end = date.toISOString().slice(0, 10);
  }
  if (scope === "month") {
    start = anchor.slice(0, 7) + "-01";
    const date = new Date(start + "T00:00:00Z");
    date.setUTCMonth(date.getUTCMonth() + 1, 0);
    end = date.toISOString().slice(0, 10);
  }
  if (scope === "all") [start, end] = [finance.from, finance.to];
  if (scope === "range") end = through;
  if (!end || start > end || end < finance.from) {
    host.append(element("p", "Choose a valid period within " + periodLabel(finance.from, finance.to) + "."));
    return;
  }
  if (start < finance.from || end > finance.to) {
    start = start < finance.from ? finance.from : start;
    end = end > finance.to ? finance.to : end;
    host.append(element("p", "Partial period. The ranking covers only the dates verified in this build."));
  }
  const items = new Map();
  for (const [day, outlet, code, name, amount] of finance.product_costs) {
    if (day < start || day > end || (unit !== "both" && outlet !== unit)) continue;
    const key = code || name;
    const row = items.get(key) || {code, name, value: 0};
    if (!row.name) row.name = name;
    row.value += Math.round(Number(amount) * 100);
    items.set(key, row);
  }
  const label = unit === "both" ? "Madurai and Coimbatore" : unit;
  const total = [...items.values()].reduce((sum, item) => sum + item.value, 0);
  const rows = [...items.values()].sort((a, b) => b.value - a.value || a.name.localeCompare(b.name)).slice(0, limit);
  if (!rows.length) {
    host.append(element("p", "No product costs were recorded for these filters."));
    return;
  }
  host.append(element("p", label + " had " + money(total / 100) + " in product COGS for " + periodLabel(start, end) + "."));
  const grid = element("table");
  const headers = grid.createTHead().insertRow();
  headers.append(...["Rank", "Item", "Item code", "Cost WOT"].map(label => element("th", label)));
  rows.forEach((item, index) => {
    const row = grid.insertRow();
    row.append(...[String(index + 1), item.name || item.code, item.code, money(item.value / 100)].map(value => element("td", value)));
  });
  const wrap = element("div", undefined, "table-wrap");
  wrap.append(grid);
  host.append(wrap, element("p", "GoFrugal 3123 Cost WOT as exported. Unit rankings exclude Vet on Wheels.", "source-note"));
}

function showCogs(scope = "all", anchor = data.finance?.to, unit = byId("unit").value, limit = 10, period) {
  heading("Top " + limit + " product COGS", "GoFrugal 3123 Cost WOT");
  const filters = element("div", undefined, "report-actions");
  const interval = element("select");
  interval.setAttribute("aria-label", "COGS period");
  Object.entries(options).forEach(([id, label]) => option(interval, id, label));
  option(interval, "range", "Date range");
  interval.value = scope;
  const day = element("input");
  day.type = "date";
  day.setAttribute("aria-label", "COGS date");
  day.value = anchor || "";
  day.min = data.finance?.from || "";
  day.max = data.finance?.to || "";
  const through = element("input");
  through.type = "date";
  through.setAttribute("aria-label", "COGS through date");
  through.value = period?.to || anchor || "";
  const site = element("select");
  site.setAttribute("aria-label", "COGS unit");
  option(site, "both", "Both units");
  data.units.forEach(name => option(site, name));
  site.value = unit;
  const results = element("div");
  const update = () => {
    day.hidden = interval.value === "all";
    through.hidden = interval.value !== "range";
    cogsRanking(interval.value, day.value, through.value, site.value, limit, results);
  };
  [interval, day, through, site].forEach(control => control.addEventListener("change", update));
  filters.append(interval, day, through, site);
  byId("results").append(filters, results);
  update();
  jump("analysis");
}

function answerReport(kind, units, period, query) {
  const ids = kind === "groomers" ? ["madurai-groomers"]
    : units.map(unit => unit.toLowerCase() + "-" + kind);
  const matching = availableReports.filter(report => ids.includes(report.id));
  const requestedDay = period?.from === period?.to ? period?.from : null;
  if (period?.from && (!requestedDay || !matching.some(report => report.date === requestedDay))) {
    return notice("Report date unavailable", matching.length
      ? "This copy has the report dated " + dayLabel(matching[0].date) + "."
      : "This copy does not contain the requested report.");
  }
  if (!matching.length) return notice("Report unavailable", "This copy does not contain the requested report.");
  heading("Matching daily reports", "Report date " + dayLabel(matching[0].date));
  for (const report of matching) {
    const button = element("button", "Open " + report.label, "question-link");
    button.addEventListener("click", () => {
      openReport(report.id);
      if (report.sheets?.length) {
        const terms = /callback|call back/.test(query) ? /callback|call back/i
          : /missed|waiting/.test(query) ? /missed|waiting/i : /mtd|month/.test(query) ? /mtd/i : null;
        const index = terms ? report.sheets.findIndex(sheet => terms.test(sheet.name)) : -1;
        const tabs = detail.querySelector("select");
        if (tabs && index >= 0) {
          tabs.value = String(index);
          renderSheet(report, report.sheets[index]);
        }
      }
    });
    byId("results").append(button);
  }
}

function renderQuestions(filter = "") {
  const host = byId("questionGroups");
  host.replaceChildren();
  for (const [group, questions] of questionLibrary) {
    const matches = questions.filter(([label]) => (group + " " + label).toLowerCase().includes(filter));
    if (!matches.length) continue;
    const panel = element("details");
    panel.open = Boolean(filter);
    panel.append(element("summary", group));
    const list = element("ul");
    for (const [label, action, value] of matches) {
      const row = element("li");
      const button = element("button", label, "question-link");
      button.addEventListener("click", () => {
        if (action === "report") openReport(value);
        if (action === "cogs") showCogs(value);
        if (action === "ask") {
          byId("question").value = value;
          ask(value);
          jump("analysis");
        }
        if (action === "note") {
          notice(label, value);
          jump("analysis");
        }
      });
      row.append(button);
      list.append(row);
    }
    panel.append(list);
    host.append(panel);
  }
  if (!host.children.length) host.append(element("p", "No matching questions."));
}

for (const report of availableReports) option(reportSelect, report.id, report.label);
reportSelect.disabled = !availableReports.length;
reportSelect.addEventListener("change", () => renderReport(reportSelect.value));
renderReport(reportSelect.value);
byId("questionSearch").addEventListener("input", event => renderQuestions(event.target.value.trim().toLowerCase()));
renderQuestions();

