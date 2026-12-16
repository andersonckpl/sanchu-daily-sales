"use strict";

const data = JSON.parse(document.getElementById("portal-data").textContent);
const byId = id => document.getElementById(id);
const covered = new Set(data.coverage);
const currency = Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });
const count = Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
const dateLabel = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const dayLabel = value => dateLabel.format(new Date(value + "T00:00:00Z"));
const money = value => currency.format(Number(value));
const periodLabel = (start, end) => start === end ? dayLabel(start) : dayLabel(start) + " – " + dayLabel(end);
const namedDoctor = new Map();
for (const [, unit, name] of data.doctors) namedDoctor.set(unit + "|" + name, { unit, name });

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function option(parent, value, label = value) {
  const node = element("option", label);
  node.value = value;
  parent.append(node);
}

function setDoctors(id, unit, optional) {
  const select = byId(id);
  const previous = select.value;
  select.replaceChildren();
  option(select, "", optional ? "Choose a comparison doctor" : "Choose a doctor");
  for (const doctor of [...namedDoctor.values()].filter(x => x.unit === unit).sort((a, b) => a.name.localeCompare(b.name))) {
    option(select, doctor.name);
  }
  if ([...select.options].some(x => x.value === previous)) select.value = previous;
}

function stepDay(day) {
  const date = new Date(day + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + 1);
  return date.toISOString().slice(0, 10);
}

function rangeProblem(start, end) {
  if (!start || !end || start > end) return "Choose a valid start and end date.";
  if (start < data.window[0] || end > data.window[1]) return "This export covers " + periodLabel(...data.window) + ".";
  const missing = [];
  for (let day = start; day <= end; day = stepDay(day)) if (!covered.has(day)) missing.push(day);
  if (missing.length) {
    const examples = missing.slice(0, 3).map(dayLabel).join(", ");
    return missing.length + " day(s) are missing from the VetBuddy archive, starting " + examples + ". Choose a fully archived period.";
  }
  return "";
}

function within(day, unit, filter) {
  return day >= filter.start && day <= filter.end && (filter.unit === "both" || unit === filter.unit);
}

function heading(title, summary) {
  const node = element("div", undefined, "answer-head");
  node.append(element("h2", title));
  if (summary) node.append(element("p", summary));
  byId("results").replaceChildren(node);
}

function notice(title, message) {
  heading(title);
  byId("results").append(element("p", message, "notice"));
}

function table(headers, rows, numeric, source) {
  if (!rows.length) {
    byId("results").append(element("p", "No matching records were found in the selected period.", "notice"));
    return;
  }
  const wrap = element("div", undefined, "table-wrap");
  const grid = element("table");
  const head = grid.createTHead().insertRow();
  headers.forEach((header, index) => head.append(element("th", header, numeric.includes(index) ? "num" : "")));
  const body = grid.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    row.forEach((value, index) => line.append(element("td", value, numeric.includes(index) ? "num" : "")));
  }
  wrap.append(grid);
  byId("results").append(wrap);
  if (source) byId("results").append(element("p", source, "source-note"));
}

function rank(filter, mode) {
  const group = new Map();
  for (const [day, unit, label, amount, qty] of data[mode]) {
    if (!within(day, unit, filter)) continue;
    const row = group.get(label) || [0, 0];
    row[0] += Number(amount);
    if (qty !== undefined) row[1] += Number(qty);
    group.set(label, row);
  }
  const sorted = [...group].sort((a, b) => b[1][0] - a[1][0] || a[0].localeCompare(b[0]));
  if (mode === "services") return sorted.slice(0, 10).map(([name, [amount, qty]]) => [name, count.format(qty), money(amount)]);
  return sorted.map(([name, [amount]]) => [name, money(amount)]);
}

function doctorStats(name, unit, start, end) {
  let revenue = 0;
  let pets = 0;
  let seen = false;
  for (const [day, site, doctor, amount, eligible] of data.doctors) {
    if (doctor === name && within(day, site, { unit, start, end })) {
      revenue += Number(amount);
      pets += eligible;
      seen = true;
    }
  }
  return seen ? { revenue, pets, abv: pets ? revenue / pets : null } : null;
}

function renderDoctors(filter) {
  const name = byId("doctorA").value;
  if (!name || filter.unit === "both") {
    notice("Doctor ABV", "Choose a unit and Doctor A. You can add Doctor B or select the same doctor in a different period.");
    return;
  }
  const specs = [[name, filter.unit, filter.start, filter.end]];
  const other = byId("doctorB").value;
  if (other) {
    const start = byId("startB").value;
    const end = byId("endB").value;
    const issue = rangeProblem(start, end);
    if (issue) return notice("Comparison coverage", issue);
    specs.push([other, byId("unitB").value, start, end]);
  }
  const results = specs.map(args => doctorStats(...args));
  const display = (value, fn) => value === null || value === undefined ? "—" : fn(value);
  const rows = specs.map(([doctor, unit, start, end], i) => {
    const stats = results[i];
    return [doctor, unit, periodLabel(start, end), display(stats?.revenue, money),
      display(stats?.pets, count.format), display(stats?.abv, money)];
  });
  heading("Doctor ABV", "Net revenue before GST per eligible pet-day");
  table(["Doctor", "Unit", "Period", "Net revenue", "Pet-days", "ABV"], rows, [3, 4, 5],
    [...new Set(specs.map(([, unit]) => unit))].map(unit =>
      unit + ": " + (data.doctor_sources?.[unit] || "VetBuddy doctor index")).join(" · ")
    + ". Vet on Wheels is excluded. A dash indicates no eligible result.");
  if (results.length === 2 && results.every(x => x?.abv !== null && x?.abv !== undefined)) {
    byId("results").append(element("p", "Doctor B minus Doctor A: " + money(results[1].abv - results[0].abv), "source-note"));
  }
}

const financeMetrics = [
  ["Product sales before GST", "sales_before_gst"], ["Sales returns · Report 3126", "returns_wot"],
  ["Net product sales before GST", "net_retail_before_gst"], ["Product COGS · Cost WOT", "product_cost_wot_as_exported"],
  ["Consultation COGS", "consultation_cogs"], ["Grooming COGS", "grooming_cogs"],
  ["Cleaning supplies", "cleaning_supplies"], ["Office supplies", "office_supplies"],
  ["VOW product sales before GST", "vow_sales_before_gst"], ["VOW returns", "vow_returns_wot"],
  ["VOW wastage", "vow_wastage_wot"],
  ["Untagged VOW bills excluded", "vow_violation_bills", true],
];

function renderFinance(filter) {
  const finance = data.finance;
  if (!finance) return notice("Sales and COGS", "This portal export has no verified GoFrugal finance snapshot.");
  if (filter.start !== finance.from || filter.end !== finance.to) {
    return notice("Sales and COGS", "The verified GoFrugal totals cover " + periodLabel(finance.from, finance.to) + ". Select that exact period.");
  }
  const units = filter.unit === "both" ? data.units : [filter.unit];
  const vetRevenue = unit => data.categories.reduce((total, [day, site, , amount]) =>
    site === unit && day >= finance.from && day <= finance.to ? total + Number(amount) : total, 0);
  heading(finance.includes_costs === false ? "Net sales" : "Sales and COGS", periodLabel(finance.from, finance.to));
  const totals = [
    ["Total unit net sales before GST", ...units.map(unit =>
      money(vetRevenue(unit) + Number(finance.units[unit].net_retail_before_gst)))],
    ["VetBuddy net sales before GST", ...units.map(unit => money(vetRevenue(unit)))],
  ];
  const metrics = financeMetrics.filter(([, key]) => units.some(unit => finance.units[unit]?.[key] !== undefined));
  const rows = metrics.map(([label, key, isCount]) => [label, ...units.map(unit => {
    const value = finance.units[unit]?.[key];
    return value === undefined ? "—" : (isCount ? count.format(value) : money(value));
  })]);
  const costs = finance.includes_costs === false ? "" :
    " Cost WOT comes from 3123, wastage from 3218, and Item Master KOM from 13033.";
  table(["Metric", ...units], [...totals, ...rows], units.map((_, i) => i + 1),
    "Sources: VetBuddy net sales, GoFrugal 3123 before-GST sales and 3126 returns. Unit totals exclude VOW." + costs);
  renderVowReviews(filter);
  const exceptions = units.flatMap(unit => Object.entries(finance.units[unit]?.review || {}).filter(([, value]) => value)
    .map(([key, value]) => unit + ": " + count.format(value) + " " + key.replaceAll("_", " ")));
  if (exceptions.length) byId("results").append(element("p", exceptions.join(". "), "notice"));
}

function renderVowReviews(filter) {
  const review = new Map();
  for (const [day, unit, vaccine, unexpected, services] of data.vow_reviews || []) {
    if (!within(day, unit, filter)) continue;
    const totals = review.get(unit) || { vaccine: 0, unexpected: 0, services: new Set() };
    totals.vaccine += vaccine;
    totals.unexpected += unexpected;
    services.forEach(name => totals.services.add(name));
    review.set(unit, totals);
  }
  for (const [unit, { vaccine, unexpected, services }] of review) {
    if (vaccine) byId("results").append(element("p", unit + " · VOW violation · " + count.format(vaccine)
      + " invoice(s) excluded for Nobivac DHPPI+L+ARV without Mobile Veterinary or Home Visit.", "source-note"));
    if (unexpected) byId("results").append(element("p", unit + " · VOW review · " + count.format(unexpected)
      + " invoice(s) with unexpected VOW services · " + [...services].sort().join(", "), "source-note"));
  }
}

function apply() {
  const mode = byId("metric").value;
  const filter = { unit: byId("unit").value, start: byId("start").value, end: byId("end").value };
  if (mode === "finance") return renderFinance(filter);
  const error = rangeProblem(filter.start, filter.end);
  if (error) return notice("Archive coverage", error);
  if (mode === "doctor") return renderDoctors(filter);
  const title = mode === "services" ? "Top 10 services" : "Category revenue";
  heading(title, (filter.unit === "both" ? "Madurai and Coimbatore" : filter.unit) + " · " + periodLabel(filter.start, filter.end));
  const headers = mode === "services" ? ["Service", "Source quantity", "Net before GST"] : ["VetBuddy category", "Net before GST"];
  table(headers, rank(filter, mode), mode === "services" ? [1, 2] : [1],
    "Source: VetBuddy. Net sales less returns before GST. Vet on Wheels is excluded.");
  renderVowReviews(filter);
}

function syncDoctorControls() {
  byId("doctorFilters").hidden = byId("metric").value !== "doctor";
  setDoctors("doctorA", byId("unit").value, false);
  setDoctors("doctorB", byId("unitB").value, true);
}

function fillPeriod(start, end) {
  byId("start").value = start;
  byId("end").value = end;
}

function ask(raw) {
  const text = raw.trim().toLowerCase();
  if (!text) return notice("Ask a question", "Enter a question or choose one of the examples.");
  if (routePortalQuestion(text)) return;
  let mode;
  if (/\babv\b|average bill/.test(text)) mode = "doctor";
  else if (/\btop\b.*\bservices?\b/.test(text)) mode = "services";
  else if (/\bcategor(?:y|ies)\b/.test(text)) mode = "categories";
  else if (/\bcogs\b|\bproduct sales\b|\bnet sales\b|\breturns\b/.test(text)) mode = "finance";
  else return notice("Choose an available analysis", "Try top services, doctor ABV, category revenue, or GoFrugal sales and COGS. Groomer conversion needs an agreed definition and source.");
  byId("metric").value = mode;
  const units = data.units.filter(unit => text.includes(unit.toLowerCase()))
    .sort((a, b) => text.indexOf(a.toLowerCase()) - text.indexOf(b.toLowerCase()));
  if (units.length === 1) byId("unit").value = units[0];
  if (/both units/.test(text) || (units.length === 2 && mode !== "doctor")) byId("unit").value = "both";
  if (units.length === 2 && mode === "doctor") {
    byId("unit").value = units[0];
    byId("unitB").value = units[1];
  }
  if (mode === "finance" && data.finance) fillPeriod(data.finance.from, data.finance.to);
  const dates = text.match(/\b\d{4}-\d{2}-\d{2}\b/g) || [];
  if (dates.length >= 2) fillPeriod(dates[0], dates[1]);
  else if (dates.length === 1 && mode !== "finance") fillPeriod(dates[0], dates[0]);
  if (dates.length === 4 && mode === "doctor") {
    byId("startB").value = dates[2];
    byId("endB").value = dates[3];
  }
  syncDoctorControls();
  if (mode === "doctor") {
    byId("doctorA").value = "";
    byId("doctorB").value = "";
    const usesName = d => text.includes(d.name.toLowerCase().replace(/^dr\.?\s+/, ""));
    const matchesA = [...namedDoctor.values()].filter(d => d.unit === byId("unit").value && usesName(d));
    const matchesB = [...namedDoctor.values()].filter(d => d.unit === byId("unitB").value && usesName(d));
    if (matchesA.length === 1) byId("doctorA").value = matchesA[0].name;
    if (matchesA.length === 2 && byId("unit").value === byId("unitB").value) {
      matchesA.sort((a, b) => text.indexOf(a.name.toLowerCase().replace(/^dr\.?\s+/, "")) - text.indexOf(b.name.toLowerCase().replace(/^dr\.?\s+/, "")));
      byId("doctorA").value = matchesA[0].name;
      byId("doctorB").value = matchesA[1].name;
    } else if (units.length === 2 && matchesB.length === 1) {
      byId("doctorB").value = matchesB[0].name;
    }
  }
  apply();
}

const last = data.coverage.at(-1);
let first = last;
const sorted = data.coverage;
for (let i = sorted.length - 2; i >= 0 && stepDay(sorted[i]) === first; i--) first = sorted[i];
byId("coverageHeadline").textContent = count.format(data.coverage.length) + " verified VetBuddy days";
byId("coverageDates").textContent = "Latest " + dayLabel(last);
option(byId("unit"), "both", "Madurai and Coimbatore");
for (const unit of data.units) {
  option(byId("unit"), unit);
  option(byId("unitB"), unit);
}
byId("unit").value = data.units[0];
byId("unitB").value = data.units[1] || data.units[0];
fillPeriod(first, last);
byId("startB").value = first;
byId("endB").value = last;
byId("metric").addEventListener("change", () => {
  if (byId("metric").value === "finance" && data.finance) fillPeriod(data.finance.from, data.finance.to);
  syncDoctorControls();
});
for (const name of ["unit", "unitB"]) byId(name).addEventListener("change", syncDoctorControls);
byId("filterForm").addEventListener("submit", event => { event.preventDefault(); apply(); });
byId("questionForm").addEventListener("submit", event => { event.preventDefault(); ask(byId("question").value); });
for (const button of document.querySelectorAll("[data-question]")) {
  button.addEventListener("click", () => { byId("question").value = button.dataset.question; ask(button.dataset.question); });
}
syncDoctorControls();
apply();
