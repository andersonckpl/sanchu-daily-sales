const reportSelect = byId("reportSelect");
const detail = byId("reportDetail");
const availableReports = data.reports || [];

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

function showCogs({start, end, unit}, limit) {
  heading("Top " + limit + " product COGS", "GoFrugal 3123 Cost WOT");
  const host = element("div");
  byId("results").append(host);
  const finance = data.finance;
  if (!finance?.product_costs) {
    host.append(element("p", "Build the portal with Include finance to rank verified product costs."));
    return;
  }
  if (!start || !end || start > end || start > finance.to || end < finance.from) {
    host.append(element("p", "GoFrugal product COGS is verified for " + periodLabel(finance.from, finance.to) + "."));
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

function summaryFields(rows, headerLabel, totalLabel = "") {
  const offset = rows.findIndex(row => row.includes(headerLabel));
  if (offset < 0) return {};
  const headers = rows[offset];
  const values = totalLabel ? rows.slice(offset + 1).find(row => row[0] === totalLabel) : rows[offset + 1];
  return Object.fromEntries(headers.map((label, i) => [label, values?.[i] || "—"]));
}

function renderRuno(report, period) {
  const summary = report.sheets?.find(sheet => sheet.name === "Summary")?.rows || [];
  if (period.from === report.date && period.to === report.date) {
    const volume = summaryFields(summary, "Total Inbound Calls", "Total");
    const followUps = summaryFields(summary, "No callback found", "Total");
    if (!Object.keys(volume).length) return false;
    table(["Call volume", "Calls"], [
      ["Total calls", volume["Total Calls (Inbound + Outbound)"]],
      ["Inbound calls", volume["Total Inbound Calls"]],
      ["Inbound answered", volume["Inbound answered"]],
      ["Missed calls", volume["Missed"]],
      ["Outbound calls", volume["Total Outbound Calls"]],
      ["Possible busy overlap", volume["Possible busy overlap"]],
      ["Misses with a follow-up attempt", followUps["Attempted"]],
      ["Misses with a connected follow-up", followUps["Connected"]],
      ["No callback found", followUps["No callback found"]],
    ].map(([label, value]) => [label, value ?? "—"]), [1], "Runo daily Summary. Busy overlap indicates a possible cause. Follow-ups include eligible answered customer return calls.");
    return true;
  }
  const mtd = report.sheets?.find(sheet => sheet.name === "MTD Call Details");
  if (!mtd?.complete || !mtd.rows.some(row => row[1] === "Call start (IST)" && row[2] === "Call type")) return false;
  const unavailable = new Set(mtd.rows.flatMap(row => row[0]?.startsWith("Unavailable source dates:") ? row[0].match(/\d{4}-\d\d-\d\d/g) || [] : []));
  const totals = new Map();
  for (const [, stamp, kind] of mtd.rows) {
    const day = stamp?.slice(0, 10);
    if (!day || day < period.from || day > period.to || unavailable.has(day) || !["incoming", "missed"].includes(kind)) continue;
    const entry = totals.get(day) || [0, 0];
    entry[kind === "incoming" ? 0 : 1]++;
    totals.set(day, entry);
  }
  if (!totals.size) return false;
  const entries = [...totals].sort(([a], [b]) => a.localeCompare(b));
  table(["Verified date", "Inbound answered", "Missed calls"], entries.map(([day, [incoming, missed]]) =>
    [dayLabel(day), count.format(incoming), count.format(missed)]), [1, 2],
    "Runo MTD Call Details. Dates with no verified call rows are omitted. The daily report provides the callback metrics for its own date.");
  return true;
}

function renderAppointments(report, period) {
  if (period.from !== report.date || period.to !== report.date) return false;
  const timing = report.sheets?.find(sheet => sheet.name === "Appointment Call Timing");
  const offset = timing?.rows.findIndex(row => row.includes("Appointment status")) ?? -1;
  if (timing?.complete && offset >= 0) {
    const status = timing.rows[offset].indexOf("Appointment status");
    const booked = timing.rows[offset].indexOf("Appointment start (IST)");
    const totals = new Map();
    for (const row of timing.rows.slice(offset + 1)) {
      if (!row[booked]?.startsWith(report.date)) continue;
      const label = row[status]?.trim().toLowerCase() || "Unspecified";
      totals.set(label, (totals.get(label) || 0) + 1);
    }
    const display = label => ({ "check out / completed": "Completed", "cancel": "Cancelled", "no show": "No Show" }[label]
      || label.charAt(0).toUpperCase() + label.slice(1));
    table(["VetBuddy appointment status", "Appointments"], [...totals]
      .sort(([, a], [, b]) => b - a).map(([label, value]) => [display(label), count.format(value)]), [1],
      "VetBuddy Appointment Status records included in the No Show workbook’s Appointment Call Timing tab.");
  }
  const followUps = report.sheets?.find(sheet => sheet.name === "No Show Follow-up");
  const summary = summaryFields(followUps?.rows || [], "No-show appointments");
  if (Object.keys(summary).length) {
    table(["No Show follow-up", "Count"], ["No-show appointments", "Unique clients", "Attempted", "Connected",
      "No attempt", "Callback pending"].map(label => [label, summary[label] ?? "—"]), [1],
    "No Show Follow-up workbook summary.");
  }
  return offset >= 0 || Object.keys(summary).length > 0;
}

function renderOperations(kind, units, period) {
  if (!period.from || !period.to || period.from > period.to) return notice("Check the dates", "Choose a valid date range.");
  const title = kind === "runo" ? "Runo calls and callbacks" : "Appointment status and No Show";
  heading(title, periodLabel(period.from, period.to));
  for (const unit of units) {
    const report = availableReports.find(item => item.id === unit.toLowerCase() + "-" + kind);
    byId("results").append(element("h3", unit));
    const rendered = report && (kind === "runo" ? renderRuno(report, period) : renderAppointments(report, period));
    if (!rendered) {
      const message = report ? "Verified figures for this selection are unavailable. The workbook is dated " + dayLabel(report.date) + "."
        : "This export does not contain the workbook.";
      byId("results").append(element("p", message, "notice"));
    }
    if (report) {
      const button = element("button", "Open " + report.label, "question-link");
      button.addEventListener("click", () => openReport(report.id));
      byId("results").append(button);
    }
  }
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

for (const report of availableReports) option(reportSelect, report.id, report.label);
reportSelect.disabled = !availableReports.length;
reportSelect.addEventListener("change", () => renderReport(reportSelect.value));
renderReport(reportSelect.value);



apply();
