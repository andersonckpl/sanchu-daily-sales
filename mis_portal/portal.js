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
  const summaryFrom = finance.summary_from || finance.from;
  if (filter.start !== summaryFrom || filter.end !== finance.to) {
    return notice("Sales and COGS", "The verified GoFrugal totals cover " + periodLabel(summaryFrom, finance.to) + ". Select that exact period.");
  }
  const units = filter.unit === "both" ? data.units : [filter.unit];
  const vetRevenue = unit => data.categories.reduce((total, [day, site, , amount]) =>
    site === unit && day >= summaryFrom && day <= finance.to ? total + Number(amount) : total, 0);
  heading(finance.includes_costs === false ? "Net sales" : "Sales and COGS", periodLabel(summaryFrom, finance.to));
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

const analysisGroups = {
  sales: ["Sales & returns", [["net-sales", "Net sales"], ["returns", "Sales returns"], ["finance", "Sales and COGS summary"], ["sales", "Daily Sales image"]]],
  costs: ["COGS", [["cogs", "Top product COGS"], ["lab", "Outsourced lab COGS"]]],
  clinical: ["Clinical & services", [["services", "Top 10 services"], ["categories", "Category revenue"], ["unit-abv", "Compare unit Clinical ABV"], ["doctor", "Compare doctor ABV"], ["doctor-leaders", "Doctor caseload and ABV"], ["review", "Clinical Review image"]]],
  grooming: ["Grooming", [["groom-leaders", "Groomer Combo conversions"], ["groomers", "Groomers dashboard"]]],
  calls: ["Runo calls", [["runo", "Calls, misses and callbacks"]]],
  appointments: ["Appointments", [["no-show", "Appointment status and No Show"]]],
  reports: ["Report delivery", [["delivery", "Report preparation and delivery"]]],
  planning: ["Planning", [["forecast", "Forecast and profit"]]],
};

const suggestions = {
  sales: ["Madurai sale the day before yesterday", "VetBuddy and GoFrugal returns this month"],
  costs: ["Top 10 COGS this week", "Coimbatore product COGS last Sunday"],
  clinical: ["Which doctor had the most cases and best ABV?", "Top services in Coimbatore"],
  grooming: ["Which groomer converted the most?", "Groomer Combo conversion this month"],
  calls: ["Missed calls and connected callbacks yesterday", "Coimbatore inbound calls this month"],
  appointments: ["How many appointments were completed or missed?", "No Show follow-ups yesterday"],
  reports: ["Did WhatsApp accept the report?"],
  planning: ["Where are we likely to close this month?"],
};

function setAnalysis(mode) {
  const category = byId("category");
  const group = Object.keys(analysisGroups).find(key => analysisGroups[key][1].some(([id]) => id === mode));
  if (!group) return;
  category.value = group;
  const select = byId("metric");
  select.replaceChildren();
  for (const [id, label] of analysisGroups[group][1]) option(select, id, label);
  select.value = mode;
  const host = byId("questionSuggestions");
  host.replaceChildren(...suggestions[group].map(phrase => {
    const button = element("button", phrase);
    button.type = "button";
    button.addEventListener("click", () => {
      byId("question").value = phrase;
      submitQuestion(phrase);
    });
    return button;
  }));
  syncDoctorControls();
}

function resolvePeriod(period, mode) {
  if (period?.from) return [period.from, period.to];
  const finance = ["net-sales", "returns", "finance", "cogs"].includes(mode) ? data.finance : null;
  const low = finance?.from || first;
  const high = finance?.to || last;
  if (period?.scope === "day") return [high, high];
  if (period?.scope === "week") {
    const dow = new Date(high + "T00:00:00Z").getUTCDay();
    return [offsetDay(high, -((dow + 6) % 7)), high];
  }
  if (period?.scope === "month") return [high.slice(0, 7) + "-01", high];
  if (period?.scope === "all" || ["finance", "cogs", "services", "categories", "doctor", "unit-abv"].includes(mode)) return [low, high];
  return [high, high];
}

function renderSales(filter, mode) {
  const finance = data.finance;
  if (!finance?.daily || !data.vet_finance) {
    return notice("Daily finance unavailable", "This portal export has no verified daily sales and returns series.");
  }
  const issue = rangeProblem(filter.start, filter.end);
  if (issue) return notice("Sales coverage", issue);
  if (filter.start < finance.from || filter.end > finance.to) {
    return notice("GoFrugal coverage", "GoFrugal sales and returns cover " + periodLabel(finance.from, finance.to) + ".");
  }
  const units = filter.unit === "both" ? data.units : [filter.unit];
  const totals = source => Object.fromEntries(units.map(unit => {
    const rows = source.filter(([day, site]) => day >= filter.start && day <= filter.end && site === unit);
    return [unit, rows.reduce(([gross, returns], [, , value, returned]) =>
      [gross + Math.round(Number(value) * 100), returns + Math.round(Number(returned) * 100)], [0, 0])];
  }));
  const vet = totals(data.vet_finance);
  const retail = totals(finance.daily);
  const net = ([gross, returns]) => gross - returns;
  const cells = fn => units.map(unit => money(fn(unit) / 100));
  const total = cells(unit => mode === "returns" ? vet[unit][1] + retail[unit][1] : net(vet[unit]) + net(retail[unit]));
  heading(mode === "returns" ? "Sales returns" : "Net sales", periodLabel(filter.start, filter.end));
  byId("results").append(element("p", units.map((unit, i) => unit + " · " + total[i]).join("  |  ")));
  const rows = mode === "returns" ? [
    ["Total returns", ...total], ["VetBuddy returns", ...cells(unit => vet[unit][1])],
    ["GoFrugal returns", ...cells(unit => retail[unit][1])],
  ] : [
    ["Total net sales", ...total], ["VetBuddy net sales", ...cells(unit => net(vet[unit]))],
    ["GoFrugal net sales", ...cells(unit => net(retail[unit]))],
    ["VetBuddy returns", ...cells(unit => vet[unit][1])], ["GoFrugal returns", ...cells(unit => retail[unit][1])],
  ];
  table(["Before GST", ...units], rows, units.map((_, i) => i + 1),
    "VetBuddy Detailed Goods & Services Usage and GoFrugal 3123 sales less 3126 returns on their return dates. Unit figures exclude Vet on Wheels under the existing billing rules.");
}

let costLimit = 10;

function renderUnitABV({unit, start, end}) {
  const units = unit === "both" ? data.units : [unit];
  const rows = [];
  for (const site of units) {
    const days = new Map((data.unit_abv || []).filter(([day, label]) => label === site && day >= start && day <= end)
      .map(([day, , net, visits]) => [day, [Number(net), visits]]));
    let total = 0;
    let visits = 0;
    for (let day = start; day <= end; day = stepDay(day)) {
      const values = days.get(day);
      if (!values) return notice("Unit Clinical ABV", "Verified unit ABV is unavailable for " + site + " on " + dayLabel(day) + ".");
      total += values[0];
      visits += values[1];
    }
    rows.push([site, money(total), count.format(visits), visits ? money(total / visits) : "—"]);
  }
  heading("Unit Clinical ABV", periodLabel(start, end));
  table(["Unit", "Clinical net revenue", "Eligible pet-days", "Clinical ABV"], rows, [1, 2, 3],
    "VetBuddy plus attributed GoFrugal, before GST and after returns. Each eligible pet-day is counted once per unit.");
}

function apply(query = "") {
  const mode = byId("metric").value;
  const filter = { unit: byId("unit").value, start: byId("start").value, end: byId("end").value };
  if (mode === "finance") return renderFinance(filter);
  if (mode === "net-sales" || mode === "returns") return renderSales(filter, mode);
  const units = filter.unit === "both" ? data.units : [filter.unit];
  const period = {from: filter.start, to: filter.end};
  if (mode === "cogs") return showCogs(filter, costLimit);
  if (mode === "runo" || mode === "no-show") return renderOperations(mode, units, period);
  if (["groom-leaders", "doctor-leaders"].includes(mode)) return answerLeaders(mode, units, period, query);
  if (["groomers", "review", "sales"].includes(mode)) return answerReport(mode, units, period, query);
  if (mode === "lab") return notice("Outsourced lab COGS", "The approved unit-specific test and vendor rate masters are required.");
  if (mode === "forecast") return notice("Forecast and profit", "The forecast and remaining expenses are required for a verified projection.");
  if (mode === "delivery") return notice("Report delivery", "Daily Reports links to the workflows for preparation and Green API acceptance. Handset delivery status is outside this snapshot.");
  const error = rangeProblem(filter.start, filter.end);
  if (error) return notice("Archive coverage", error);
  if (mode === "unit-abv") return renderUnitABV(filter);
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

let previousQuestion;
const monthNames = "january february march april may june july august september october november december".split(" ");
const weekdays = "sunday monday tuesday wednesday thursday friday saturday".split(" ");

function questionText(value) {
  return value.toLowerCase().replace(/[’']s\b/g, " ").replace(/[’']/g, "").replace(/[^\p{L}\d\s/–—-]/gu, " ").replace(/[–—]/g, "-").replace(/\s+/g, " ").trim();
}

function isoDay(year, month, day) {
  const value = [year, String(month).padStart(2, "0"), String(day).padStart(2, "0")].join("-");
  const date = new Date(value + "T00:00:00Z");
  return Number.isNaN(date.valueOf()) || date.toISOString().slice(0, 10) !== value ? "" : value;
}

function offsetDay(value, days) {
  const date = new Date(value + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function questionPeriod(query) {
  const today = new Intl.DateTimeFormat("en-CA", {timeZone: "Asia/Kolkata", year: "numeric",
    month: "2-digit", day: "2-digit"}).format(new Date());
  const expanded = query.replace(/\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:-|to)\s*(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})(?:\s+(\d{4}))?\b/g,
    (match, from, to, month, year) => monthNames.some(name => name === month || name.slice(0, 3) === month)
      ? from + " " + month + (year ? " " + year : "") + " to " + to + " " + month + (year ? " " + year : "") : match);
  const numeric = expanded.replace(/\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b/g,
    (_, day, month, year) => [year, month.padStart(2, "0"), day.padStart(2, "0")].join("-"));
  const dates = [...numeric.matchAll(/\b(?:(\d{4})-(\d{2})-(\d{2})|(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})(?:\s+(\d{4}))?)\b/g)]
    .flatMap(([, year, month, day, namedDay, namedMonth, namedYear]) => {
      if (year) return [isoDay(year, month, day)];
      const index = monthNames.findIndex(name => name === namedMonth || name.slice(0, 3) === namedMonth);
      return index < 0 ? [] : [isoDay(namedYear || today.slice(0, 4), index + 1, namedDay)];
    });
  if (dates.some(day => !day) || dates.length === 3 || dates.length > 4) return {error: "Enter a valid date or date range."};
  if (dates.length) return {from: dates[0], to: dates[1] || dates[0], scope: dates.length > 1 ? "range" : "day", dates};
  const dow = new Date(today + "T00:00:00Z").getUTCDay();
  const weekday = weekdays.findIndex(name => new RegExp("\\b(?:last|previous) (?:" + name + "|" + name.slice(0, 3) + ")\\b").test(query));
  if (weekday >= 0) {
    const day = offsetDay(today, -((dow - weekday + 7) % 7 || 7));
    return {from: day, to: day, scope: "day"};
  }
  if (/\b(today|intraday|so far today)\b/.test(query)) return {from: today, to: today, scope: "day"};
  const daysAgo = query.match(/\b(\d{1,3}|two|three) days? ago\b/)?.[1];
  if (daysAgo || /\byesterday\b/.test(query)) {
    const offset = daysAgo ? ({two: 2, three: 3}[daysAgo] || Number(daysAgo))
      : /\b(?:day before yesterday|yesterday before)\b/.test(query) ? 2 : 1;
    const day = offsetDay(today, -offset);
    return {from: day, to: day, scope: "day"};
  }
  if (/\b(full|all) (?:loaded |available )?(?:dates|period|time)\b/.test(query)) return {scope: "all"};
  if (/\b(last|previous) week\b/.test(query)) {
    const start = offsetDay(today, -((dow + 6) % 7) - 7);
    return {from: start, to: offsetDay(start, 6), scope: "week"};
  }
  if (/\b(last|previous) month\b/.test(query)) {
    const end = offsetDay(today.slice(0, 7) + "-01", -1);
    return {from: end.slice(0, 7) + "-01", to: end, scope: "month"};
  }
  if (/\b(mtd|month[ -]to[ -]date|this month)\b/.test(query)) {
    return {from: today.slice(0, 7) + "-01", to: offsetDay(today, -1), scope: "month"};
  }
  const scope = query.match(/\b(?:for the |by |this )(day|week|month)\b/)?.[1];
  return scope ? {scope} : null;
}

function questionUnits(query) {
  const aliases = {Madurai: /\bmadurai\b/, Coimbatore: /\b(?:coimbatore|kovai|cbe)\b/};
  return data.units.flatMap(unit => {
    const match = query.match(aliases[unit] || new RegExp("\\b" + unit.toLowerCase() + "\\b"));
    return match ? [[unit, match.index]] : [];
  }).sort((a, b) => a[1] - b[1]).map(([unit]) => unit);
}

function questionIntent(query) {
  if (/\b(?:green api|whatsapp|handset|fallback|delivery)\b.*\b(?:send|sent|accept|skip|fail|deliver|status)|\b(?:did|when|was)\b.*\b(?:send|sent|accept)\b.*\b(?:report|whatsapp)\b/.test(query)) return "delivery";
  if (/\b(?:labs?|outsourc\w*)\b/.test(query) && /\b(?:cogs|cost\w*|rates?)\b/.test(query)) return "lab";
  if (/\b(?:profit\w*|margins?|forecast\w*|projections?|p\s*l)\b|\b(?:close|land|finish) (?:this|the) month\b/.test(query)) return "forecast";
  if (/\b(?:wastage|supplies)\b|\b(?:sales|returns)\b.*\bcogs\b/.test(query)) return "finance";
  if (/\b(?:cogs|cost(?: of goods sold| wot)?|product costs?|costliest|most expensive (?:items|products)|cost(?:s|ing)|(?:spend|spent|spending) on (?:products|inventory|items))\b/.test(query)) return "cogs";
  if (/\b(?:appointment\w*|no[ -]?shows?)\b/.test(query)
      || /\b(?:didnt (?:turn up|show)|did not (?:turn up|show))\b/.test(query)) return "no-show";
  if (/\b(?:runo|callbacks?|call backs?|call waiting|call volume|calls?|callers?|phone enquiries)\b/.test(query)) return "runo";
  if (/\bgroomers? (?:dashboard|workbook|spreadsheet)\b/.test(query)) return "groomers";
  if (/\bgroom\w*\b/.test(query) && /\b(?:combo|convert\w*|conversion\w*)\b/.test(query)) return "groom-leaders";
  if (/\bdoctors?\b/.test(query) && /\b(?:cases?|caseload|busiest|most patients|most pets|highest|best|better|who led|which doctor)\b/.test(query)
      && !/\b(?:invoice bands?|unassigned|conversion|converted)\b/.test(query)) return "doctor-leaders";
  if (/\b(?:daily review|conversions?|convert(?:ed|ing)?|combo|invoice bands?|invoice mix|consultation only|unassigned|boarding from clinical)\b/.test(query)) return "review";
  if (/\b(?:abv|average bill(?:ing)?(?: value)?|per (?:eligible )?pet[ -]day|per billed pet)\b/.test(query)) {
    return /\b(?:image|scorecard|report|each doctor|all doctors)\b/.test(query) ? "review" : "doctor";
  }
  if (/\b(?:categories|category|service mix|revenue breakdown|split by service)\b/.test(query)) return "categories";
  if (/\bservices?\b/.test(query) || /\b(?:biggest|top) revenue drivers\b/.test(query)) return "services";
  if (/\b(?:target|previous weekday|walk[ -]?ins?|daily sales report|sales image|same weekday)\b/.test(query)) return "sales";
  if (/\b(?:returns?|refunds?|returned)\b/.test(query)) return "returns";
  if (/\b(?:vow|vet on wheels)\b/.test(query)) return "finance";
  if (/\b(?:sale|sales|sell|sold|turnover|revenue|gofrugal|vetbuddy|takings|bring in|brought in)\b/.test(query)) return "net-sales";
  return "";
}

function usesDoctor(query, doctor) {
  const name = questionText(doctor.name).replace(/^dr\s+/, "");
  const words = name.split(" ");
  return (" " + query + " ").includes(" " + name + " ")
    || (words[0].length > 3 && (" " + query + " ").includes(" " + words[0] + " "));
}

function answerLeaders(intent, units, period, query) {
  const start = period?.from || (period?.scope === "all" ? first : last);
  const end = period?.to || last;
  const error = rangeProblem(start, end);
  if (error) return notice("Archive coverage", error);
  const grooming = intent === "groom-leaders";
  const totals = new Map();
  function add(unit, name, volume, value) {
    const key = unit + "|" + name;
    const row = totals.get(key) || {unit, name, volume: 0, value: 0};
    row.volume += volume;
    row.value += value;
    totals.set(key, row);
  }
  if (grooming) {
    const verified = new Set();
    for (const [day, unit, rows] of data.grooming || []) {
      if (day < start || day > end || !units.includes(unit)) continue;
      verified.add(unit + "|" + day);
      for (const [name, visits, converted] of rows) add(unit, name, visits, converted);
    }
    for (let day = start; day <= end; day = stepDay(day)) {
      if (units.some(unit => !verified.has(unit + "|" + day))) {
        return notice("Grooming coverage", "Verified groomer-level conversion data is missing for part of " + periodLabel(start, end) + ".");
      }
    }
  } else {
    for (const [day, unit, name, revenue, petDays] of data.doctors) {
      if (day >= start && day <= end && units.includes(unit) && petDays > 0) add(unit, name, petDays, Number(revenue));
    }
  }
  const rows = [...totals.values()].filter(row => row.volume > 0);
  const title = grooming ? "Groomer Combo conversions" : "Doctor caseload and Clinical ABV";
  heading(title, units.join(" and ") + " · " + periodLabel(start, end));
  if (!rows.length) {
    byId("results").append(element("p", "No eligible visits were recorded for those filters.", "notice"));
    return;
  }
  const rate = row => row.value / row.volume;
  const percent = new Intl.NumberFormat("en-IN", {style: "percent", maximumFractionDigits: 1});
  const byVolume = [...rows].sort((a, b) => (grooming ? b.value - a.value : b.volume - a.volume) || a.name.localeCompare(b.name));
  const byRate = [...rows].sort((a, b) => rate(b) - rate(a) || a.name.localeCompare(b.name));
  const volume = row => grooming ? row.value : row.volume;
  const winner = (rank, score) => rank.filter(row => score(row) === score(rank[0]))
    .map(row => row.name + (units.length > 1 ? " (" + row.unit + ")" : "")).join(", ");
  const valueLabel = grooming ? "Combo conversions" : "eligible clinical pet-days";
  const rateLabel = grooming ? "conversion rate" : "Clinical ABV";
  const rateText = grooming ? percent.format(rate(byRate[0])) : money(rate(byRate[0]));
  byId("results").append(
    element("p", "Most " + valueLabel + ": " + winner(byVolume, volume) + " (" + count.format(volume(byVolume[0])) + ")."),
    element("p", "Highest " + rateLabel + ": " + winner(byRate, rate) + " (" + rateText + ").")
  );
  const order = /\b(rate|percent(?:age)?|highest abv|best abv)\b/.test(query) ? byRate : byVolume;
  const headers = grooming ? ["Groomer", "Unit", "Pet visits", "Combo conversions", "Conversion rate"]
    : ["Doctor", "Unit", "Clinical pet-days", "Net revenue", "Clinical ABV"];
  table(headers, order.map(row => [row.name, row.unit, count.format(row.volume),
    grooming ? count.format(row.value) : money(row.value), grooming ? percent.format(rate(row)) : money(rate(row))]),
  [2, 3, 4], grooming ? "VetBuddy. Same-day pet visits and exact Combo items follow the Daily Review rules."
    : units.map(unit => unit + ": " + (data.doctor_sources?.[unit] || "VetBuddy doctor index")).join(" · ")
      + ". Caseload is measured in eligible clinical pet-days.");
}

function ask(raw, plan) {
  const query = questionText(raw);
  if (!query) return notice("Ask a question", "Enter a question or choose one of the examples.");
  if (/^(start over|reset|new question)$/.test(query)) {
    previousQuestion = undefined;
    byId("question").value = "";
    return notice("Ask a new question", "The previous question’s filters have been cleared.");
  }
  const explicitUnits = questionUnits(query);
  const statedUnits = explicitUnits.length ? explicitUnits : plan?.unit === "both" ? data.units
    : data.units.includes(plan?.unit) ? [plan.unit] : [];
  const named = [...namedDoctor.values()].filter(doctor => usesDoctor(query, doctor));
  const parsedPeriod = questionPeriod(query);
  const plannedPeriod = plan?.from && plan?.to && isoDay(...plan.from.split("-")) && isoDay(...plan.to.split("-"))
    ? {from: plan.from, to: plan.to} : null;
  if (parsedPeriod?.error) return notice("Check the dates", parsedPeriod.error);
  if (/\b(?:adyar|chennai|trichy|velachery|annanagar|anna nagar|neelankarai|valasaravakkam)\b/.test(query)) {
    return notice("Unit unavailable", "This export contains Madurai and Coimbatore.");
  }
  const mentionsUnitABV = /\b(?:abv|average bill(?:ing)? value)\b/.test(query) && !named.length && !/\bdoctors?\b/.test(query)
    && (statedUnits.length > 1 || /\b(?:unit|branch|both|hospital)\b/.test(query));
  const modelIntent = Object.values(analysisGroups).some(([, modes]) => modes.some(([id]) => id === plan?.intent))
    ? plan.intent : "";
  const explicitIntent = (mentionsUnitABV ? "unit-abv" : modelIntent || questionIntent(query)) || (parsedPeriod && explicitUnits.length && /\bhow much\b/.test(query) ? "net-sales" : "");
  const filterFollowUp = /^(?:(?:and|what about|how about|same|instead|now|only|just)\b)|^(?:coimbatore|cbe|kovai|madurai|both)(?: units)?$/.test(query)
    || /^(?:(?:for|on|last|this|yesterday|today|the day|\d)\b)/.test(query);
  const carryPeriod = /\b(?:then|that (?:day|date|week|month|period)|same (?:day|date|period)|on that)\b/.test(query) || plan?.carry === true;
  const followUp = Boolean(previousQuestion && (/^(?:and|what about|how about|same|instead|now|only|just)\b/.test(query)
    || carryPeriod || (!explicitIntent && filterFollowUp)));
  let intent = explicitIntent || (followUp ? previousQuestion.intent : "")
    || (filterFollowUp && parsedPeriod ? byId("metric").value : "");
  if (!intent && named.length) intent = "doctor";
  if (!intent) return notice("What would you like to check?",
    "Ask about unit sales, product COGS, services, doctor ABV, Runo or No Show. You can include a branch and period, then say “And Coimbatore?”");
  if (/\b(?:why|reason)\b.*\b(?:drop|fall|rise|failed|missing|declin\w*)\b/.test(query) && intent !== "delivery") {
    return notice("A cause needs more evidence", "Ask for the change in the figures or open the source report to investigate what drove it.");
  }
  const both = /\bboth(?: units)?\b/.test(query);
  const inferredUnits = [...new Set(named.map(doctor => doctor.unit))];
  const units = both ? data.units : statedUnits.length ? statedUnits : inferredUnits.length ? inferredUnits
    : followUp ? previousQuestion.units : [byId("unit").value].flatMap(unit => unit === "both" ? data.units : [unit]);
  const sameTopic = followUp && (intent === previousQuestion.intent || carryPeriod);
  const period = parsedPeriod || plannedPeriod || (sameTopic ? previousQuestion.period : null);
  const rememberedDoctors = followUp && previousQuestion.intent === "doctor" ? previousQuestion.named : [];
  const doctors = named.length ? named : rememberedDoctors.filter(doctor => units.includes(doctor.unit));
  const unit = units.length > 1 ? "both" : units[0];
  byId("unit").value = unit;

  setAnalysis(intent);
  const [start, end] = resolvePeriod(period, intent);
  fillPeriod(start, end);
  previousQuestion = {intent, units, period: {...period, from: start, to: end}, named: doctors};
  if (intent === "cogs") costLimit = Math.min(10, Number(query.match(/\b(?:top|highest|largest)\s+([1-9]\d?)\b/)?.[1]) || 10);
  if (intent === "doctor") {
    const [a, b] = doctors.filter(doctor => units.includes(doctor.unit))
      .sort((left, right) => units.indexOf(left.unit) - units.indexOf(right.unit));
    if (a) byId("unit").value = a.unit;
    if (a && (b || period?.dates?.length === 4)) byId("unitB").value = b?.unit || a.unit;
    syncDoctorControls();
    byId("doctorA").value = a?.name || "";
    byId("doctorB").value = b?.name || (period?.dates?.length === 4 ? a?.name || "" : "");
    byId("startB").value = period?.dates?.[2] || start || first;
    byId("endB").value = period?.dates?.[3] || end || last;
  } else syncDoctorControls();
  apply(query);
}

async function submitQuestion(raw) {
  const token = document.querySelector('meta[name="sanchu-local-ai"]')?.content;
  if (!token || !raw.trim() || /^(start over|reset|new question)$/.test(questionText(raw))) return ask(raw);
  const button = byId("questionForm").querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  const prior = previousQuestion;
  const context = {
    unit: prior ? (prior.units.length > 1 ? "both" : prior.units[0]) : byId("unit").value,
    from: prior?.period.from || byId("start").value,
    to: prior?.period.to || byId("end").value,
    intent: prior?.intent || byId("metric").value,
  };
  try {
    notice("Interpreting question", "OpenAI is identifying the analysis and filters.");
    const response = await fetch("/interpret", {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-Portal-Token": token},
      body: JSON.stringify({question: raw, context, latest: last})});
    if (!response.ok) throw new Error("Question interpretation unavailable");
    ask(raw, await response.json());
  } catch {
    ask(raw);
    byId("results").append(element("p", "OpenAI interpretation was unavailable. The portal used its offline question parser.", "source-note"));
  } finally {
    button.disabled = false;
  }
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
for (const [id, [label]] of Object.entries(analysisGroups)) option(byId("category"), id, label);
function chooseDefault(mode) {
  previousQuestion = undefined;
  costLimit = 10;
  setAnalysis(mode);
  fillPeriod(...resolvePeriod(null, mode));
}
byId("category").addEventListener("change", () => chooseDefault(analysisGroups[byId("category").value][1][0][0]));
byId("metric").addEventListener("change", () => chooseDefault(byId("metric").value));
for (const name of ["unit", "unitB"]) byId(name).addEventListener("change", () => {
  previousQuestion = undefined;
  syncDoctorControls();
});
byId("filterForm").addEventListener("submit", event => { event.preventDefault(); apply(); });
byId("questionForm").addEventListener("submit", event => { event.preventDefault(); submitQuestion(byId("question").value); });
chooseDefault("net-sales");
if (document.querySelector('meta[name="sanchu-local-ai"]')) {
  byId("question").placeholder = "Ask OpenAI about the loaded data";
}

