"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
let ME = null;

const FLAG_LABELS = {
  unknown_card: ["непозната карта", "bad"], inactive_card: ["спряна карта", "bad"],
  clock_suspect: ["съмнителен час", "warn"], legacy_import: ["стара система", "ok"],
  calibration: ["калибрация", "ok"], implausible_flow: ["нереален дебит", "bad"], pulse_loss: ["изпуснати импулси", "bad"],
  power_loss: ["спрян ток", "warn"], meter_channel_mismatch: ["разходомер: каналите се различават", "bad"],
};

async function api(path, opts = {}) {
  const res = await fetch(path, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...opts });
  if (res.status === 401 && !path.endsWith("/login")) { showLogin(); throw new Error("401"); }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new Error(data?.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : res.statusText);
  return data;
}

function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  for (const c of children) e.append(c instanceof Node ? c : document.createTextNode(c ?? ""));
  return e;
}
const fmtDT = (iso) => iso ? new Date(iso).toLocaleString("bg-BG", { timeZone: "Europe/Sofia", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
const fmtL = (n) => n.toLocaleString("bg-BG", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
const params = (form) => new URLSearchParams([...new FormData(form)].filter(([, v]) => v !== ""));

function showLogin() { $("#app").hidden = true; $("#login").hidden = false; }
function showApp() {
  $("#login").hidden = true; $("#app").hidden = false;
  $("#who").textContent = `${ME.username} (${ROLE_LABELS[ME.role] || ME.role})`;
  $$(".admin-only").forEach((e) => (e.hidden = ME.role !== "admin"));
  $$(".editor-only").forEach((e) => (e.hidden = !canEditCards()));
}
const ROLE_LABELS = { admin: "администратор", user: "обикновен", viewer: "само преглед" };
const canEditCards = () => ME && (ME.role === "admin" || ME.role === "user");

$("#login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#login-error").textContent = "";
  const f = new FormData(ev.target);
  try {
    ME = await api("/api/admin/login", { method: "POST", body: JSON.stringify({ username: f.get("username"), password: f.get("password") }) });
    ev.target.reset(); start();
  } catch (e) { $("#login-error").textContent = e.message; }
});
$("#logout").addEventListener("click", async () => { await api("/api/admin/logout", { method: "POST" }).catch(() => {}); ME = null; showLogin(); });

$$(".tab").forEach((b) => b.addEventListener("click", () => {
  $$(".tab").forEach((x) => x.classList.toggle("active", x === b));
  for (const t of ["home", "tx", "reports", "cards", "devices", "events", "api", "users"]) $(`#tab-${t}`).hidden = t !== b.dataset.tab;
  ({ home: loadHome, tx: loadTx, reports: loadReport, cards: loadCards, devices: loadDevices, events: loadEvents, api: loadApi, users: loadUsers })[b.dataset.tab]();
}));

async function loadCompanies() {
  const list = await api("/api/admin/companies");
  COMPANIES = list;
  for (const sel of $$(".company-select")) {
    const cur = sel.value;
    sel.replaceChildren(el("option", { value: "" }, "всички"), ...list.map((c) => el("option", { value: c }, c)));
    sel.value = cur;
  }
  $("#company-list").replaceChildren(...list.map((c) => el("option", { value: c })));
}

// ---------------------------------------------------------------- зареждания
let txSeq = 0, repSeq = 0;  // при бързо писане – показва се само отговорът на последната заявка
async function loadTx() {
  const my = ++txSeq;
  const p = params($("#tx-filter"));
  $("#tx-csv").href = "/api/admin/transactions.csv?" + p;
  const d = await api("/api/admin/transactions?" + p);
  if (my !== txSeq) return;
  $("#tx-summary").textContent = `${d.total_count} зареждания · ${fmtL(d.total_liters)} L` + (d.rows.length < d.total_count ? ` (показани последните ${d.rows.length})` : "");
  $("#tx-body").replaceChildren(...(d.rows.length ? d.rows.map((r) => txTr(r, fmtDT(r.started_at)))
    : [el("tr", {}, el("td", { colSpan: 7, className: "empty" }, "Няма зареждания за избрания период."))]));
}
const fmtLpm = (r) => r.avg_lpm == null ? "—" : (r.avg_lpm_approx ? "≈ " : "") + r.avg_lpm.toLocaleString("bg-BG", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
function txTr(r, when, withFlow = false) {
  return el("tr", {},
    el("td", {}, when), el("td", {}, r.registration), el("td", { className: "num" }, fmtL(r.liters)),
    ...(withFlow ? [el("td", { className: "num", title: r.avg_lpm_approx ? "приблизително: от началото до края на зареждането" : "" }, fmtLpm(r))] : []),
    el("td", { className: "mono" }, r.card_number), el("td", {}, r.site), el("td", {}, r.company),
    el("td", {}, ...r.flags.map((f) => el("span", { className: "tag " + (FLAG_LABELS[f]?.[1] || "warn") }, FLAG_LABELS[f]?.[0] || f)),
      ...(r.liters === 0 ? [el("span", { className: "tag warn" }, "0 L")] : [])));
}
$("#tx-filter").addEventListener("submit", (e) => { e.preventDefault(); loadTx(); });

// ---------------------------------------------------------------- начало (табло)
// Цветът следва фирмата (поредността ѝ в списъка с фирми), не мястото ѝ по литри – при филтър не се пребоядисва.
let COMPANIES = [], homeSeq = 0;
const NO_COMPANY = "(без фирма)";
const companyColor = (name) => {
  const i = COMPANIES.indexOf(name);
  return name === NO_COMPANY || i < 0 ? "var(--series-none)" : `var(--series-${(i % 8) + 1})`;
};
const fmtL1 = (n) => n.toLocaleString("bg-BG", { minimumFractionDigits: 0, maximumFractionDigits: 1 });
const fmtDay = (iso) => { const [, m, d] = iso.split("-"); return `${d}.${m}`; };
const sortedCompanies = (names) => [...names].sort((a, b) => companyColor(a) === "var(--series-none)" ? 1 : COMPANIES.indexOf(a) - COMPANIES.indexOf(b));

function companySub(list) {
  if (!list.length) return "няма зареждания";
  return list.map((c) => `${c.company}: ${fmtL1(c.liters)} L`).join(" · ");
}

function legend(names) {
  return names.map((n) => el("span", { className: "legend-item" }, el("i", { className: "swatch", style: `background:${companyColor(n)}` }), n));
}

function showTip(ev, d) {
  const tip = $("#viz-tip");
  const names = sortedCompanies(Object.keys(d.by_company));
  tip.replaceChildren(
    el("strong", {}, barLabel(d)),
    ...names.map((n) => el("div", { className: "tip-row" }, el("i", { className: "swatch", style: `background:${companyColor(n)}` }),
      el("span", {}, n), el("b", {}, fmtL1(d.by_company[n]) + " L"))),
    el("div", { className: "tip-total" }, `Общо ${fmtL1(d.liters)} L · ${d.fills} зареждания`));
  tip.hidden = false;
  const r = ev.currentTarget.getBoundingClientRect();
  const x = Math.min(window.innerWidth - tip.offsetWidth - 8, Math.max(8, r.left + r.width / 2 - tip.offsetWidth / 2));
  tip.style.left = x + window.scrollX + "px";
  tip.style.top = r.top + window.scrollY - tip.offsetHeight - 8 + "px";
}
const barLabel = (d) => d.unit === "month" ? d.weekday : `${d.weekday} ${fmtDate(d.day)}`;
const hideTip = () => { $("#viz-tip").hidden = true; };

// Колони по дни, натрупани по фирми. dense: без число над всяка колона (само над най-голямата).
function barChart(box, days, dense) {
  const max = Math.max(1, ...days.map((d) => d.liters));
  const best = days.reduce((a, d) => (d.liters > a.liters ? d : a), days[0]);
  box.replaceChildren(...days.map((d) => {
    const names = sortedCompanies(Object.keys(d.by_company)).reverse();  // първата фирма най-долу
    const stack = el("div", { className: "stack", style: `height:${(d.liters / max) * 100}%` },
      ...names.filter((n) => d.by_company[n] > 0).map((n) => el("div", { className: "seg", style: `flex:${d.by_company[n]};background:${companyColor(n)}` })));
    const showVal = d.liters > 0 && (!dense || d === best);
    const col = el("div", { className: "col" + (d.future ? " future" : "") + (d.day === HOME_TODAY ? " today" : ""), tabIndex: 0 },
      el("span", { className: "val" }, showVal ? fmtL1(d.liters) : ""),
      el("div", { className: "plot" }, stack),
      el("span", { className: "day" }, d.unit === "month" ? d.weekday.slice(0, 3) : dense ? String(+d.day.slice(8)) : d.weekday),
      dense || d.unit === "month" ? "" : el("span", { className: "date" }, fmtDay(d.day)));
    col.setAttribute("aria-label", `${barLabel(d)}: ${fmtL1(d.liters)} литра`);
    col.addEventListener("mouseenter", (e) => showTip(e, d));
    col.addEventListener("focus", (e) => showTip(e, d));
    col.addEventListener("mouseleave", hideTip);
    col.addEventListener("blur", hideTip);
    return col;
  }));
}

function companyTable(p, emptyText) {
  if (!p.by_company.length) return el("p", { className: "empty" }, emptyText);
  const max = Math.max(...p.by_company.map((c) => c.liters), 1);
  return el("table", { className: "company-table" },
    el("thead", {}, el("tr", {}, el("th", {}, "Фирма"), el("th", { className: "num" }, "Литри"), el("th", {}, "Дял"),
      el("th", { className: "num" }, "Зареждания"), el("th", { className: "num" }, "МПС"))),
    el("tbody", {}, ...p.by_company.map((c) => el("tr", {},
      el("td", {}, el("i", { className: "swatch", style: `background:${companyColor(c.company)}` }), c.company),
      el("td", { className: "num" }, fmtL1(c.liters)),
      el("td", { className: "share" }, el("span", { className: "share-bar", style: `width:${(c.liters / max) * 100}%;background:${companyColor(c.company)}` }),
        el("span", { className: "share-pct" }, p.liters ? Math.round((c.liters / p.liters) * 100) + "%" : "")),
      el("td", { className: "num" }, String(c.fills)), el("td", { className: "num" }, String(c.vehicles))))),
    el("tfoot", {}, el("tr", {}, el("th", {}, "Общо"), el("th", { className: "num" }, fmtL1(p.liters)), el("th", {}),
      el("th", { className: "num" }, String(p.fills)), el("th", {}))));
}

let HOME_TODAY = "";
const MONTHS = ["януари", "февруари", "март", "април", "май", "юни", "юли", "август", "септември", "октомври", "ноември", "декември"];
const cap = (x) => x[0].toUpperCase() + x.slice(1);
const sofiaToday = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Sofia" });
const isoAdd = (iso, days) => { const d = new Date(iso + "T12:00:00Z"); d.setUTCDate(d.getUTCDate() + days); return d.toISOString().slice(0, 10); };
const fmtDate = (iso) => `${fmtDay(iso)}.${iso.slice(0, 4)}`;

// Избраният период → [от, до] (ISO дати по българско време); null = обичайният изглед днес/седмица/месец.
function periodRange(v, today) {
  const y = +today.slice(0, 4), m = +today.slice(5, 7);
  const wd = (new Date(today + "T12:00:00Z").getUTCDay() + 6) % 7;  // 0 = понеделник
  const pad = (n) => String(n).padStart(2, "0");
  switch (v) {
    case "yesterday": return [isoAdd(today, -1), isoAdd(today, -1)];
    case "last-week": return [isoAdd(today, -wd - 7), isoAdd(today, -wd - 1)];
    case "last-month": { const first = m === 1 ? `${y - 1}-12-01` : `${y}-${pad(m - 1)}-01`; return [first, isoAdd(`${y}-${pad(m)}-01`, -1)]; }
    case "7d": return [isoAdd(today, -6), today];
    case "30d": return [isoAdd(today, -29), today];
    case "year": return [`${y}-01-01`, today];
    case "last-year": return [`${y - 1}-01-01`, `${y - 1}-12-31`];
    case "custom": {
      const f = $("#home-filter [name=date_from]").value, t = $("#home-filter [name=date_to]").value;
      return f && t ? [f, t] : f ? [f, today] : t ? [t, t] : null;
    }
    default: return null;
  }
}

$("#home-period").addEventListener("change", () => {
  const custom = $("#home-period").value === "custom";
  $$(".home-custom").forEach((e) => (e.hidden = !custom));
  if (custom && !$("#home-filter [name=date_from]").value) {
    $("#home-filter [name=date_from]").value = isoAdd(sofiaToday(), -13);
    $("#home-filter [name=date_to]").value = sofiaToday();
  }
  loadHome().catch(() => {});
});

const whenTime = (iso) => new Date(iso).toLocaleTimeString("bg-BG", { timeZone: "Europe/Sofia", hour: "2-digit", minute: "2-digit" });

async function loadHome() {
  const my = ++homeSeq;
  loadTanks().catch(() => {});
  const form = $("#home-filter");
  const p = new URLSearchParams();
  for (const k of ["q", "company"]) { const v = form.elements[k].value; if (v) p.set(k, v); }
  const range = periodRange($("#home-period").value, HOME_TODAY || sofiaToday());
  if (range) { p.set("date_from", range[0]); p.set("date_to", range[1]); }
  const d = await api("/api/admin/dashboard?" + p);
  HOME_TODAY = d.date;
  const tp = new URLSearchParams(p);
  if (!range) { tp.set("date_from", d.date); tp.set("date_to", d.date); }
  const t = await api("/api/admin/transactions?" + tp);
  if (my !== homeSeq) return;
  const month = MONTHS[+d.date.slice(5, 7) - 1];
  const kpi = (k, label, value, sub) => { $(`#kpi-${k}-label`).textContent = label; $(`#kpi-${k}`).textContent = value; $(`#kpi-${k}-sub`).textContent = sub; };
  $("#mdays-panel").hidden = !!range;

  if (!range) {
    kpi("today", "Днес", `${fmtL1(d.today.liters)} L`, `${d.today.fills} зареждания · ${companySub(d.today.by_company)}`);
    kpi("week", "Тази седмица", `${fmtL1(d.week.liters)} L`, `${fmtDay(d.week.from)}–${fmtDay(d.week.to)} · ${d.week.fills} зареждания · ${companySub(d.week.by_company)}`);
    kpi("month", "Този месец", `${fmtL1(d.month.liters)} L`, `${month} · ${d.month.fills} зареждания · ${companySub(d.month.by_company)}`);
    $("#week-title").textContent = `Седмицата по дни (${fmtDay(d.week.from)}–${fmtDay(d.week.to)}), литри`;
    $("#month-title").textContent = `${cap(month)} по фирми`;
    $("#mdays-title").textContent = `${cap(month)} по дни, литри`;
    $("#week-legend").replaceChildren(...legend(sortedCompanies(new Set([...d.week.by_company, ...d.month.by_company].map((c) => c.company)))));
    barChart($("#week-chart"), d.week.days, false);
    barChart($("#month-chart"), d.month.days, true);
    $("#month-companies").replaceChildren(companyTable(d.month, "Няма зареждания този месец."));
    $("#today-title").textContent = "Зареждания днес";
    $("#today-when").textContent = "Час";
  } else {
    const r = d.range;
    const span = r.from === r.to ? fmtDate(r.from) : `${fmtDate(r.from)} – ${fmtDate(r.to)}`;
    const label = $("#home-period").selectedOptions[0].textContent.replace("…", "");
    const elapsed = Math.max(1, Math.min(r.day_count, Math.round((new Date(d.date) - new Date(r.from)) / 864e5) + 1));
    kpi("today", label, `${fmtL1(r.liters)} L`, `${span} · ${r.fills} зареждания · ${companySub(r.by_company)}`);
    kpi("week", "Средно на ден", `${fmtL1(r.liters / elapsed)} L`, `за ${elapsed} ${elapsed === 1 ? "ден" : "дни"}` + (elapsed < r.day_count ? " (без бъдещите)" : ""));
    kpi("month", "Средно на зареждане", r.fills ? `${fmtL1(r.liters / r.fills)} L` : "—",
      `${r.by_company.reduce((a, c) => a + c.vehicles, 0)} МПС · ${r.fills} зареждания`);
    $("#week-title").textContent = `${span} по ${r.unit === "month" ? "месеци" : "дни"}, литри`;
    $("#month-title").textContent = "По фирми за периода";
    $("#week-legend").replaceChildren(...legend(sortedCompanies(r.by_company.map((c) => c.company))));
    barChart($("#week-chart"), r.days, r.days.length > 14);
    $("#month-companies").replaceChildren(companyTable(r, "Няма зареждания за периода."));
    $("#today-title").textContent = "Зареждания за периода";
    $("#today-when").textContent = "Дата/час";
  }
  $("#today-summary").textContent = `${t.total_count} зареждания · ${fmtL1(t.total_liters)} L` + (t.rows.length < t.total_count ? ` (показани последните ${t.rows.length})` : "");
  $("#today-body").replaceChildren(...(t.rows.length ? t.rows.map((x) => txTr(x, range ? fmtDT(x.started_at) : whenTime(x.started_at), true))
    : [el("tr", {}, el("td", { colSpan: 8, className: "empty" }, range ? "Няма зареждания за периода." : "Днес още няма зареждания."))]));
}

// ---------------------------------------------------------------- резервоар
// Нивото се смята в централата: зададено ниво + доливания − отчетеното от брояча на колонката.
const TANK_STATE = { unset: ["не е зададен", ""], ok: ["нормално", "ok"], warn: ["намалява", "warn"], low: ["почти празен", "bad"],
  empty: ["празен", "bad"], over: ["над обема – проверете", "warn"] };
const fmtLiters = (n) => `${fmtL1(n)} L`;
function tankShape(t) {
  const pct = t.percent == null ? 0 : Math.max(t.level_l > 0 ? 2 : 0, Math.min(100, t.percent));
  const box = el("div", { className: `tank ${t.state}` },
    el("div", { className: "liquid", style: `height:${pct}%` }),
    ...[25, 50, 75].map((m) => el("i", { className: "mark", style: `bottom:${m}%` })),
    el("span", { className: "pct" }, t.percent == null ? "—" : `${Math.round(t.percent)}%`));
  const text = t.level_l == null ? "Резервоарът не е зададен" : `В резервоара: ${fmtLiters(t.level_l)}` + (t.capacity_l ? ` от ${fmtLiters(t.capacity_l)}` : "");
  box.setAttribute("role", "img"); box.setAttribute("aria-label", text); box.title = text;
  return el("div", { className: "tank-wrap" }, el("i", { className: "tank-cap" }), box);
}
function tankInfo(t, title) {
  const info = el("div", { className: "tank-info" });
  if (title) info.append(el("span", { className: "tank-name" }, title));
  if (t.level_l == null) {
    info.append(el("span", {}, el("span", { className: "tag" }, TANK_STATE.unset[0])),
      el("span", { className: "summary" }, t.capacity_l ? `Обем ${fmtLiters(t.capacity_l)}. Още не е въведено колко има в резервоара.`
        : "Още не са въведени обемът на резервоара и колко има в него."));
    return info;
  }
  const [label, cls] = TANK_STATE[t.state] || TANK_STATE.ok;
  info.append(el("span", { className: "tank-level" }, fmtLiters(t.level_l), " ", el("small", {}, t.capacity_l ? `от ${fmtLiters(t.capacity_l)}` : "обемът не е въведен")),
    el("span", {}, el("span", { className: "tag " + cls }, label)));
  // за колко ще стигне: само резервоарът (кога да се прелее) и общо със съдовете (до следващата доставка)
  if (t.avg_daily_l) {
    const days = (d, text) => el("div", {}, el("b", {}, d == null ? "празен" : d < 1 ? "под 1 ден" : `≈ ${daysText(d)}`), el("span", {}, text));
    info.append(el("div", { className: "tank-days" }, ...(t.vessels.length
      ? [days(t.days_left, "стига само резервоарът"), days(t.total_days_left, "стигат общо резервоарът и външните съдове")]
      : [days(t.days_left, "стига резервоарът")])));
  }
  const facts = el("div", { className: "tank-facts" });
  const fact = (k, v) => facts.append(el("span", {}, k), el("b", {}, v));
  if (t.capacity_l) fact("Свободно място", fmtLiters(Math.max(0, t.capacity_l - t.level_l)));
  fact(`Налято от ${fmtDT(t.since)}`, fmtLiters(t.dispensed_l));
  if (t.avg_daily_l) fact("Среден разход (14 дни)", `${fmtLiters(t.avg_daily_l)} на ден`);
  if (t.last_refill) fact("Последно доливане", `${fmtLiters(t.last_refill.liters)} · ${fmtDT(t.last_refill.at)}`);
  info.append(facts);
  return info;
}
/* Външни съдове до резервоара (кубове, варели): всеки е малка графика с № и литри; обща наличност = резервоар + съдове */
const daysText = (d) => d < 1 ? "по-малко от ден" : `${Math.round(d)} ${Math.round(d) === 1 ? "ден" : "дни"}`;
const vesselWord = (n) => `${n} ${n === 1 ? "външен съд" : "външни съда"}`;
function vesselShape(v) {
  const pct = Math.max(v.level_l > 0 ? 4 : 0, Math.min(100, v.percent));
  const box = el("div", { className: "vessel" }, el("div", { className: "liquid", style: `height:${pct}%` }));
  const text = `Външен съд №${v.number}: ${fmtLiters(v.level_l)}` + (v.level_l < v.capacity_l ? ` от ${fmtLiters(v.capacity_l)}` : "");
  box.setAttribute("role", "img"); box.setAttribute("aria-label", text);
  const item = el("div", { className: "vessel-item" }, el("i", { className: "vessel-cap" }), box, el("b", {}, `№${v.number}`), el("span", {}, fmtLiters(v.level_l)));
  item.title = text + ` · добавен ${fmtDT(v.created_at)}` + (v.note ? ` · ${v.note}` : "");
  return item;
}
function tankTotal(t) {
  const parts = `резервоар ${t.level_l == null ? "(не е зададен)" : fmtLiters(Math.max(0, t.level_l))} + ${vesselWord(t.vessels.length)} ${fmtLiters(t.vessels_l)}`;
  return el("div", { className: "tank-total" }, el("span", {}, "Обща наличност"), el("b", {}, fmtLiters(t.total_l)),
    el("small", {}, parts + (t.level_l == null && t.total_days_left != null ? ` · стига за около ${daysText(t.total_days_left)}` : "")));
}
function tankBlock(t, info) {
  const row = el("div", { className: "tank-row" }, el("div", { className: "tank-card" }, tankShape(t), info));
  const block = el("div", { className: "tank-block" }, row);
  if (t.vessels.length) {
    row.append(el("div", { className: "vessels" },
      el("span", { className: "tank-name" }, `Външни съдове · ${t.vessels.length} бр. · ${fmtLiters(t.vessels_l)}`),
      el("div", { className: "vessel-row" }, ...t.vessels.map(vesselShape))));
    block.append(tankTotal(t));
  }
  return block;
}
let TANK_GOTO = null;
function goTank(id) { OPEN_DEVICES.add(id); TANK_GOTO = id; $('.tab[data-tab="devices"]').click(); }
async function loadTanks() {
  const list = await api("/api/admin/tanks");
  $("#tanks-panel").hidden = !list.length;
  $("#tanks").replaceChildren(...list.map((t) => {
    const info = tankInfo(t, list.length > 1 || t.site !== t.name ? `${t.site} · ${t.name}` : t.name);
    if (ME.role === "admin") info.append(el("button", { type: "button", className: "secondary", onclick: () => goTank(t.device_id) }, "Отиди да администрираш"));
    return tankBlock(t, info);
  }));
}

/* Колонки: резервоарът на колонката – доливане, задаване на ниво и обем, последни действия */
function tankAdmin(r) {
  const t = r.tank, btn = (text, kind, cls = "secondary") => el("button", { type: "button", className: cls, onclick: () => openTank(r, kind) }, text);
  const info = tankInfo(t, "");
  info.append(el("div", { className: "actions-left" }, btn("+ Долей в резервоара", "refill", ""), btn("Задай текущо ниво", "level"), btn("Обем на резервоара", "capacity")));
  const box = el("div", { className: "tank-admin", id: `tank-${r.id}` }, el("h3", {}, "Резервоар"), tankBlock(t, info));
  if (t.history.length) box.append(el("div", { className: "table-wrap" }, el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, "Кога"), el("th", {}, "Действие"), el("th", { className: "num" }, "Литри"), el("th", {}, "Кой"), el("th", {}, "Бележка"))),
    el("tbody", {}, ...t.history.map((h) => el("tr", {}, el("td", {}, fmtDT(h.at)), el("td", {}, h.title),
      el("td", { className: "num" }, (["refill", "transfer"].includes(h.kind) ? "+" : "") + fmtL1(h.liters)), el("td", {}, h.by), el("td", {}, h.note)))))));
  box.append(vesselAdmin(r));
  return box;
}
function vesselAdmin(r) {
  const t = r.tank, th = (text, cls = "") => el("th", { className: cls }, text), num = (v) => el("td", { className: "num" }, fmtL1(v));
  const box = el("div", { className: "vessel-admin" }, el("h3", {}, "Външни съдове"),
    el("p", { className: "summary" }, t.vessels.length
      ? `${vesselWord(t.vessels.length)} с общо ${fmtLiters(t.vessels_l)}. Влизат в общата наличност. Излятият докрай съд изчезва от списъка.`
      : "Няма добавени. Тук се въвеждат кубовете или варелите с AdBlue до резервоара – влизат в общата наличност и се следят поотделно."),
    el("div", { className: "actions-left" }, el("button", { type: "button", onclick: () => openVessel(r, null) }, "+ Добави външни съдове")));
  if (t.vessels.length) box.append(el("div", { className: "table-wrap" }, el("table", {},
    el("thead", {}, el("tr", {}, th("Съд"), th("Обем", "num"), th("Налично", "num"), th("Прелято", "num"), th("Добавен"), th("Бележка"), th(""))),
    el("tbody", {}, ...t.vessels.map((v) => el("tr", {}, el("td", {}, el("b", {}, `№${v.number}`)), num(v.capacity_l), num(v.level_l), num(v.poured_l),
      el("td", {}, `${fmtDT(v.created_at)} · ${v.created_by}`), el("td", {}, v.note),
      el("td", {}, el("div", { className: "actions-left" },
        el("button", { type: "button", onclick: () => openVessel(r, v) }, "Прелей в основния"),
        el("button", { type: "button", className: "secondary", onclick: () => removeVessel(r, v) }, "Махни")))))))));
  if (t.vessel_history.length) box.append(el("div", { className: "table-wrap" }, el("table", {},
    el("thead", {}, el("tr", {}, th("Кога"), th("Съд"), th("Действие"), th("Литри", "num"), th("Кой"), th("Бележка"))),
    el("tbody", {}, ...t.vessel_history.map((h) => el("tr", {}, el("td", {}, fmtDT(h.at)), el("td", {}, h.vessel),
      el("td", {}, h.count > 1 ? `Добавени ${h.count} съда по ${fmtLiters(h.capacity_l)}` : h.title), num(h.liters), el("td", {}, h.by), el("td", {}, h.note)))))));
  return box;
}
let VESSEL_ROW = null, VESSEL = null;   // VESSEL = null: добавяне на съдове; иначе преливане от този съд
function vesselPreview() {
  const f = $("#vessel-form"), t = VESSEL_ROW.tank, v = parseFloat(f.elements.liters.value), n = parseInt(f.elements.count.value, 10);
  let text = "";
  if (!VESSEL && v > 0 && n > 0) text = n === 1 ? `Ще се добави 1 съд с ${fmtLiters(v)}.` : `Ще се добавят ${n} съда по ${fmtLiters(v)} – общо ${fmtLiters(v * n)}.`;
  if (VESSEL && v > 0) {
    const rest = VESSEL.level_l - v, after = (t.level_l || 0) + v;
    text = rest < -0.1 ? `В съда има само ${fmtLiters(VESSEL.level_l)}.`
      : (rest < 0.1 ? "Съдът се излива докрай и изчезва от списъка." : `В съда остават ${fmtLiters(rest)}.`) +
        ` Ниво в резервоара след преливането: ${fmtLiters(after)}` + (t.capacity_l ? ` от ${fmtLiters(t.capacity_l)}` : "") +
        (t.capacity_l && after > t.capacity_l * 1.02 ? " – ⚠ повече от обема на резервоара" : "");
  }
  $("#vessel-preview").textContent = text;
}
function openVessel(r, v) {
  VESSEL_ROW = r; VESSEL = v;
  const f = $("#vessel-form");
  f.reset(); $("#vessel-error").textContent = "";
  $("#vessel-title").textContent = v ? `Преливане в основния резервоар – съд №${v.number}` : `Външни съдове – ${r.name}`;
  $("#vessel-help").textContent = v ? "Литрите се вадят от съда и се прибавят към резервоара. За преливане на части въведете по-малко литри."
    : "Съдовете се добавят пълни. Всеки получава номер и се следи отделно.";
  $("#vessel-liters-label").textContent = v ? "Колко литра се преливат" : "Обем на един съд (литри)";
  $("#vessel-count-label").hidden = !!v;
  $("#vessel-submit").textContent = v ? "Прелей" : "Добави";
  f.elements.liters.max = v ? v.level_l : 100000;
  if (v) f.elements.liters.value = v.level_l;
  vesselPreview();
  $("#vessel-dialog").showModal();
}
async function removeVessel(r, v) {
  if (!confirm(`Да махна ли съд №${v.number} (${fmtLiters(v.level_l)}) от списъка?\n\nНищо не се прелива и резервоарът не се променя. Ползва се за сгрешен или изнесен съд.`)) return;
  try {
    await api(`/api/admin/devices/${encodeURIComponent(r.id)}/vessels/${v.id}/remove`, { method: "POST", body: "{}" });
    loadDevices();
  } catch (e) { alert(e.message); }
}
for (const n of ["liters", "count"]) $("#vessel-form").elements[n].addEventListener("input", vesselPreview);
$("#vessel-cancel").addEventListener("click", () => $("#vessel-dialog").close());
$("#vessel-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target, liters = parseFloat(f.elements.liters.value), t = VESSEL_ROW.tank, note = f.elements.note.value;
  const base = `/api/admin/devices/${encodeURIComponent(VESSEL_ROW.id)}/vessels`;
  if (VESSEL && t.capacity_l && (t.level_l || 0) + liters > t.capacity_l * 1.02 &&
    !confirm(`След преливането нивото ще е ${fmtLiters((t.level_l || 0) + liters)} – повече от обема на резервоара (${fmtLiters(t.capacity_l)}).\n\nДа го запиша ли така?`)) return;
  try {
    if (VESSEL) await api(`${base}/${VESSEL.id}/transfer`, { method: "POST", body: JSON.stringify({ liters, note }) });
    else await api(base, { method: "POST", body: JSON.stringify({ capacity_l: liters, count: parseInt(f.elements.count.value, 10), note }) });
    $("#vessel-dialog").close(); loadDevices();
  } catch (e) { $("#vessel-error").textContent = e.message; }
});
const TANK_FORMS = {
  refill: ["Доливане в резервоара", "Колко литра са долети", "Добави", "Литрите се прибавят към сегашното ниво."],
  level: ["Задаване на текущото ниво", "Колко литра има сега в резервоара", "Запиши",
    "Ползва се при първото въвеждане или след измерване на място. От този момент колонката отчислява от това ниво."],
  capacity: ["Обем на резервоара", "Колко литра събира резервоарът", "Запиши", "Нужен е, за да се показва нивото в проценти."],
};
let TANK_ROW = null, TANK_KIND = null;
function tankPreview() {
  const t = TANK_ROW.tank, v = parseFloat($("#tank-form").elements.liters.value);
  let text = "";
  if (TANK_KIND === "refill" && v > 0) {
    const after = (t.level_l || 0) + v;
    text = `Ниво след доливането: ${fmtLiters(after)}` + (t.capacity_l ? ` от ${fmtLiters(t.capacity_l)}` : "") +
      (t.capacity_l && after > t.capacity_l * 1.02 ? " – ⚠ повече от обема на резервоара" : "");
  }
  $("#tank-preview").textContent = text;
}
function openTank(r, kind) {
  TANK_ROW = r; TANK_KIND = kind;
  const f = $("#tank-form"), [title, label, submit, help] = TANK_FORMS[kind];
  f.reset(); $("#tank-error").textContent = "";
  $("#tank-title").textContent = `${title} – ${r.name}`;
  $("#tank-liters-label").textContent = label; $("#tank-submit").textContent = submit; $("#tank-help").textContent = help;
  $("#tank-note-label").hidden = kind === "capacity";
  if (kind === "capacity" && r.tank.capacity_l) f.elements.liters.value = r.tank.capacity_l;
  tankPreview();
  $("#tank-dialog").showModal();
}
$("#tank-form").elements.liters.addEventListener("input", tankPreview);
$("#tank-cancel").addEventListener("click", () => $("#tank-dialog").close());
$("#tank-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target, liters = parseFloat(f.elements.liters.value), t = TANK_ROW.tank;
  if (TANK_KIND === "refill" && t.capacity_l && (t.level_l || 0) + liters > t.capacity_l * 1.02 &&
    !confirm(`След доливането нивото ще е ${fmtLiters((t.level_l || 0) + liters)} – повече от обема на резервоара (${fmtLiters(t.capacity_l)}).\n\nДа го запиша ли така?`)) return;
  try {
    await api(`/api/admin/devices/${encodeURIComponent(TANK_ROW.id)}/tank`, { method: "POST",
      body: JSON.stringify({ kind: TANK_KIND, liters, note: f.elements.note.value }) });
    $("#tank-dialog").close(); loadDevices();
  } catch (e) { $("#tank-error").textContent = e.message; }
});

// ---------------------------------------------------------------- справки
async function loadReport() {
  const sel = $("#rep-kind");
  if (!sel.options.length) {
    const kinds = await api("/api/admin/reports");
    sel.replaceChildren(...kinds.map((k) => el("option", { value: k.kind }, k.title)));
  }
  const my = ++repSeq;
  const p = params($("#rep-filter"));
  const kind = p.get("kind"); p.delete("kind");
  $("#rep-csv").href = `/api/admin/reports/${kind}.csv?` + p;
  const d = await api(`/api/admin/reports/${kind}?` + p);
  if (my !== repSeq) return;
  $("#rep-summary").textContent = `${d.title}: ${d.rows.length} реда · общо ${d.totals.fills} зареждания · ${fmtL(d.totals.liters)} L · с 0 L: ${d.totals.zero_fills}`;
  $("#rep-head").replaceChildren(el("tr", {}, ...d.columns.map((c) => el("th", { className: typeof d.rows[0]?.[c.key] === "number" ? "num" : "" }, c.label))));
  $("#rep-body").replaceChildren(...(d.rows.length ? d.rows.map((r) => el("tr", {}, ...d.columns.map((c) => {
    const v = r[c.key];
    return el("td", { className: typeof v === "number" ? "num" : "" }, c.key.includes("liters") ? fmtL(v) : String(v ?? ""));
  }))) : [el("tr", {}, el("td", { colSpan: d.columns.length, className: "empty" }, "Няма данни за избрания период."))]));
}
$("#rep-filter").addEventListener("submit", (e) => { e.preventDefault(); loadReport(); });
$("#rep-kind").addEventListener("change", () => loadReport());

// Търсачката търси, докато се пише (0,35 s след последния знак); смяна на дата/фирма също обновява веднага.
function liveSearch(form, load) {
  let timer = null;
  form.querySelector(".searchbar").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => load().catch(() => {}), 350); });
  form.querySelectorAll("select:not(#rep-kind), input[type=date]").forEach((e) => e.addEventListener("change", () => load().catch(() => {})));
}
liveSearch($("#home-filter"), loadHome);
liveSearch($("#tx-filter"), loadTx);
liveSearch($("#rep-filter"), loadReport);

// ---------------------------------------------------------------- карти
async function loadCards() {
  const rows = await api("/api/admin/cards?" + params($("#cards-filter")));
  $("#cards-summary").textContent = `${rows.length} карти · активни ${rows.filter((r) => r.active).length}`;
  $("#cards-body").replaceChildren(...(rows.length ? rows.map((r) => el("tr", {},
    el("td", { className: "mono" }, r.card_number), el("td", {}, r.registration), el("td", {}, r.company || "—"),
    el("td", {}, el("span", { className: "tag " + (r.active ? "ok" : "bad") }, r.active ? "активна" : "спряна"),
      ...(r.kind === "calibration" ? [el("span", { className: "tag warn" }, "калибровъчна")] : [])),
    el("td", {}, fmtDT(r.last_fill)), el("td", {}, r.note || ""),
    el("td", {}, canEditCards() && (ME.role === "admin" || r.kind !== "calibration")
      ? el("button", { className: "link", onclick: () => openCard(r) }, "Промени") : ""),
  )) : [el("tr", {}, el("td", { colSpan: 7, className: "empty" }, "Няма карти."))]));
}
$("#cards-filter").addEventListener("submit", (e) => { e.preventDefault(); loadCards(); });

function openCard(r) {
  const f = $("#card-form");
  f.reset(); $("#card-error").textContent = "";
  $("#card-dialog-title").textContent = r ? `Карта ${r.card_number}` : "Нова карта";
  f.card_number.value = r?.card_number || ""; f.card_number.readOnly = !!r;
  f.registration.value = r?.registration || ""; f.company.value = r?.company || "";
  f.active.checked = r ? r.active : true; f.note.value = r?.note || "";
  f.kind.value = r?.kind || "vehicle";
  f.kind.querySelector('option[value="calibration"]').hidden = ME.role !== "admin";  // само администратор
  f.kind.disabled = ME.role !== "admin";
  kindChanged();
  $("#card-dialog").showModal();
}
function kindChanged() {
  const f = $("#card-form"), cal = f.kind.value === "calibration";
  $("#note-label").textContent = cal ? "Кой калибрира (излиза в историята)" : "Бележка";
  f.note.required = cal;
  if (cal && !f.registration.value) f.registration.value = "KALIBROVKA";
}
$("#card-form").kind.addEventListener("change", kindChanged);
$("#card-new").addEventListener("click", () => openCard(null));
$("#card-cancel").addEventListener("click", () => $("#card-dialog").close());
$("#card-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    await api("/api/admin/cards", { method: "PUT", body: JSON.stringify({
      card_number: f.card_number.value, registration: f.registration.value, company: f.company.value,
      active: f.active.checked, note: f.note.value, kind: f.kind.value }) });
    $("#card-dialog").close(); await loadCompanies(); loadCards();
  } catch (e) { $("#card-error").textContent = e.message; }
});

// ---------------------------------------------------------------- колонки
const fmtInterval = (s) => s < 60 ? `${s} секунди` : s === 60 ? "1 минута" : s < 3600 ? `${s / 60} минути` : "1 час";
const fmtTime = (iso) => new Date(iso).toLocaleTimeString("bg-BG", { timeZone: "Europe/Sofia", hour: "2-digit", minute: "2-digit" });
const REMOTE_EVENTS = {
  remote_open: "разрешен", remote_close: "затворен ръчно", remote_open_denied: "грешна парола",
  remote_device_opened: "колонката отвори достъпа", remote_device_closed: "колонката затвори достъпа",
  remote_login: "ВХОД в контролера", remote_device_error: "грешка",
};

async function loadSyncInterval() {
  const d = await api("/api/admin/sync-interval");
  const sel = $("#sync-seconds");
  if (document.activeElement === sel) return;  // не пречи, докато се избира
  sel.replaceChildren(...d.choices.map((s) => el("option", { value: s }, fmtInterval(s))));
  sel.value = d.seconds; sel.disabled = ME.role !== "admin";
}
$("#sync-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const d = await api("/api/admin/sync-interval", { method: "PUT", body: JSON.stringify({ seconds: +$("#sync-seconds").value }) });
    $("#sync-msg").textContent = `✓ Записано: ${fmtInterval(d.seconds)}. Важи от следващото обаждане на колонката.`;
  } catch (e) { $("#sync-msg").textContent = e.message; }
});

function remoteLine(r) {
  const st = r.remote || {}, admin = ME.role === "admin", parts = [];
  if (st.active) parts.push(el("span", { className: "tag bad" }, `ОТВОРЕН до ${fmtTime(st.until || r.remote_until)}` + (st.ssh_sessions ? ` · ${st.ssh_sessions} вход` : "")));
  else if (r.remote_until) parts.push(el("span", { className: "tag warn" }, `разрешен до ${fmtTime(r.remote_until)} – чака колонката`));
  else parts.push(el("span", { className: "tag ok" }, "затворен"));
  if (st.error) parts.push(el("span", { className: "tag warn", title: st.error }, st.error));
  if (admin) {
    if (r.remote_until || st.active) parts.push(el("button", { className: "link", onclick: () => closeRemote(r) }, "Затвори"));
    else parts.push(el("button", { className: "link", onclick: () => openRemote(r) }, "Отвори"));
    parts.push(el("button", { className: "link", onclick: () => loadRemoteLog(r) }, "Дневник"));
  }
  return el("div", { className: "io-line" }, el("b", {}, "Отдалечен достъп"), ...parts);
}

const fmtWhen = (iso) => iso ? new Date(iso).toLocaleString("bg-BG", { timeZone: "Europe/Sofia", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "няма данни";
function fmtSpan(s) {
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return d ? `${d} дни ${h} ч` : h ? `${h} ч ${m} мин` : `${m} мин`;
}
/* Мрежи: състояние на 4G и Wi-Fi, търсене и свързване */
const fmtMB = (b) => b === undefined ? "—" : (b / 1e6).toLocaleString("bg-BG", { maximumFractionDigits: 1 }) + " MB";
const viaName = (v) => !v ? "няма" : v.startsWith("wwan") ? "4G" : v.startsWith("wlan") ? "Wi-Fi" : v.startsWith("eth") ? "кабел" : v;
function modemState(m) {
  if (!m || !m.present) return ["модемът не се вижда", "bad"];
  if (m.lock) return ["SIM картата иска PIN", "bad"];
  if (!m.sim) return ["няма SIM карта", "bad"];
  if (m.state !== "connected") return ["не е свързан", "bad"];
  return m.signal < 25 ? ["слаб сигнал", "warn"] : ["свързан", "ok"];
}
const modemText = (m) => !m || !m.present ? "" : [m.operator, (m.tech || "").toUpperCase(), `сигнал ${m.signal}%`,
  m.registration === "roaming" ? "роуминг" : "", m.error || ""].filter((x) => x && x !== "--").join(" · ");
const wifiText = (w) => w.connected ? `${w.ssid}${w.signal == null ? "" : ` · сигнал ${w.signal}%`}${w.ip ? ` · ${w.ip}` : ""}` : "не е свързан";
function netLine(r, tag, line) {
  const n = r.status.net || {};
  if (!n.available || !n.wifi) return line("Интернет", tag("няма данни", ""), "");
  const l = line("Интернет", tag(`през ${viaName(n.via)}`, n.via ? "ok" : "bad"), `4G: ${modemState(n.modem)[0]}, ${modemText(n.modem)} · Wi-Fi: ${wifiText(n.wifi)}`);
  l.append(el("button", { className: "link", onclick: () => openNet(r.id) }, "Мрежи"));
  return l;
}
let NET_DEVICE = null, NET_TIMER = null, NET_ROWS = [];
function openNet(id) { NET_DEVICE = id; $("#net-msg").textContent = ""; loadNet().then(() => $("#net-box").scrollIntoView({ behavior: "smooth", block: "nearest" })); }
$("#net-close").addEventListener("click", () => { NET_DEVICE = null; clearTimeout(NET_TIMER); $("#net-box").hidden = true; });
const NET_KIND = { wifi_scan: "търсене на мрежи", wifi_connect: "свързване с", wifi_forget: "забравяне на", restore_data: "възстановяване на данните" };
async function loadNet() {
  clearTimeout(NET_TIMER);
  const id = NET_DEVICE, r = NET_ROWS.find((x) => x.id === id);
  if (!r) return;
  const d = await api(`/api/admin/devices/${encodeURIComponent(id)}/network`);
  if (NET_DEVICE !== id) return;
  placeDeviceBoxes();
  const n = r.status.net || {}, m = n.modem || {}, w = n.wifi || {}, st = modemState(m), saved = n.saved || [];
  $("#net-title").textContent = `Мрежи – ${r.name}`;
  const line = (name, t, cls, text) => el("div", { className: "io-line" }, el("b", {}, name), el("span", { className: "tag " + cls }, t), el("span", {}, text));
  $("#net-state").replaceChildren(
    line("4G (SIM)", st[0], st[1], `${modemText(m)} · данни от пускането: ↓ ${fmtMB(m.rx)} ↑ ${fmtMB(m.tx)}`),
    line("Wi-Fi", w.connected ? "свързан" : "не е свързан", w.connected ? "ok" : "", w.connected ? wifiText(w) : ""),
    line("Интернет сега", viaName(n.via), n.via ? "ok" : "bad", `към ${fmtWhen(r.last_seen_at)}`));
  const p = d.pending, l = d.last, what = (c) => NET_KIND[c.kind] + (c.ssid && c.kind !== "restore_data" ? ` „${c.ssid}“` : "");
  $("#net-msg").textContent = p ? `⏳ ${what(p)} – чака колонката (до около минута)…`
    : l ? `${l.ok ? "✓" : "✗"} ${what(l)}${l.ok ? "" : ": " + (l.error || "неуспешно")} (${fmtWhen(l.at)})` : "";
  for (const b of ["#net-scan", "#net-other"]) $(b).disabled = !!p;
  const nets = (d.scan?.networks || []).map((x) => ({ ...x, in_use: w.connected && x.ssid === w.ssid }));
  for (const s of saved) if (!nets.some((x) => x.ssid === s.ssid)) nets.push({ ssid: s.ssid, away: true });
  const SEC = { psk: "парола", sae: "парола (WPA3)", open: "отворена", enterprise: "фирмен вход", wep: "стара (WEP)" };
  $("#net-body").replaceChildren(...(nets.length ? nets.map((x) => {
    const sv = saved.find((s) => s.ssid === x.ssid), act = el("td", {});
    if (x.in_use) act.append(el("span", { className: "tag ok" }, "свързан"));
    else if (x.security === "enterprise" || x.security === "wep") act.append(el("span", { className: "summary" }, "не се поддържа"));
    else if (!x.away) act.append(el("button", { className: "link", disabled: !!p, onclick: () => openWifi(x.ssid, x.security) }, "Свържи"));
    if (sv) act.append(" ", el("span", { className: "tag" }, "запазена"));
    if (sv?.removable) act.append(el("button", { className: "link", disabled: !!p, onclick: () => forgetWifi(x.ssid) }, "Забрави"));
    return el("tr", {}, el("td", {}, x.ssid), el("td", {}, x.away ? "не се вижда" : `${x.signal}%`), el("td", {}, SEC[x.security] || "—"), el("td", {}, x.band ? `${x.band} GHz` : "—"), act);
  }) : [el("tr", {}, el("td", { colSpan: 5, className: "empty" }, "Натиснете „Потърси мрежи“."))]));
  $("#net-scan").textContent = d.scan ? `Потърси пак (последно ${fmtWhen(d.scan.at)})` : "Потърси мрежи";
  $("#net-box").hidden = false;
  if (p) NET_TIMER = setTimeout(() => { if (NET_DEVICE === id && !$("#tab-devices").hidden) loadDevices().catch(() => {}); }, 4000);
}
async function netCommand(path, body) {
  await api(`/api/admin/devices/${encodeURIComponent(NET_DEVICE)}/network/${path}`, { method: "POST", body: JSON.stringify(body || {}) });
  await loadNet();
}
$("#net-scan").addEventListener("click", () => netCommand("scan").catch((e) => { $("#net-msg").textContent = e.message; }));
$("#net-other").addEventListener("click", () => openWifi("", "psk"));
function openWifi(ssid, security) {
  const f = $("#wifi-form"); f.reset(); $("#wifi-error").textContent = "";
  f.elements.ssid.value = ssid; f.elements.ssid.readOnly = !!ssid;
  $("#wifi-pw").hidden = security === "open"; $("#wifi-open").hidden = security !== "open";
  f.elements.password.required = security !== "open";
  $("#wifi-dialog").showModal(); (ssid ? f.elements.password : f.elements.ssid).focus();
}
$("#wifi-cancel").addEventListener("click", () => $("#wifi-dialog").close());
$("#wifi-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target.elements;
  try {
    await netCommand("connect", { ssid: f.ssid.value, password: f.password.value });
    ev.target.reset(); $("#wifi-dialog").close();
  } catch (e) { $("#wifi-error").textContent = e.message; }
});
function forgetWifi(ssid) {
  if (confirm(`Да махна ли запазената мрежа „${ssid}“ от контролера?`)) netCommand("forget", { ssid }).catch((e) => { $("#net-msg").textContent = e.message; });
}

/* Данни на колонката: копие в платформата и връщане */
const fmtK = (k) => k == null ? "—" : `${(+k).toLocaleString("bg-BG", { maximumFractionDigits: 4 })} имп/л`;
const fmtMin = (s) => s == null ? "—" : `${(s / 60).toLocaleString("bg-BG", { maximumFractionDigits: 1 })} мин`;
function dataLine(r, tag, line) {
  const b = r.backup, out = r.status.outbox || 0;
  const l = line("Данни (копие)", b ? tag(out ? `${out} зареждания чакат` : "запазени", out ? "warn" : "ok") : tag("още няма копие", "warn"),
    b ? `последно от колонката: ${fmtWhen(b.seen_at)} · калибрация ${fmtK(b.pulses_per_liter)}${b.calibrated_at ? ` от ${fmtWhen(b.calibrated_at)}` : ""}` : "");
  if (b) l.append(el("button", { className: "link", onclick: () => openBackups(r.id) }, "Възстанови…"));
  return l;
}
let BK_DEVICE = null, BK_TIMER = null;
function closeBackups() { BK_DEVICE = null; clearTimeout(BK_TIMER); $("#bk-box").hidden = true; }
$("#bk-close").addEventListener("click", closeBackups);
function openBackups(id) { BK_DEVICE = id; loadBackups().catch((e) => { $("#bk-msg").textContent = e.message; }); }
async function loadBackups() {
  clearTimeout(BK_TIMER);
  const id = BK_DEVICE, r = NET_ROWS.find((x) => x.id === id);
  if (!r) return;
  const d = await api(`/api/admin/devices/${encodeURIComponent(id)}/backups`);
  if (BK_DEVICE !== id) return;
  placeDeviceBoxes();
  const p = d.pending, l = d.last;
  $("#bk-title").textContent = `Данни – ${r.site}, ${r.name}`;
  $("#bk-msg").textContent = p ? (p.kind === "restore_data" ? `⏳ Възстановяване на копието от ${fmtWhen(p.ssid)} – чака колонката…` : "⏳ Колонката изпълнява друга команда…")
    : l?.kind === "restore_data" ? (l.ok ? `✓ Възстановено копие от ${fmtWhen(l.ssid)} (${fmtWhen(l.at)})${l.restart ? " – програмата се рестартира сама, когато никой не зарежда" : ""}` : `✗ Неуспешно: ${l.error || "грешка"} (${fmtWhen(l.at)})`) : "";
  $("#bk-body").replaceChildren(...d.backups.map((b, i) => el("tr", {},
    el("td", {}, fmtWhen(b.created_at)), el("td", {}, fmtWhen(b.seen_at)),
    el("td", {}, `${fmtK(b.pulses_per_liter)}${b.calibrated_by ? ` · ${b.calibrated_by}` : b.calibrated_at ? "" : " · начална"}`),
    el("td", {}, `${fmtMin(b.pump_on_s)} / ${fmtMin(b.pump_off_s)}`), el("td", {}, `до ${fmtMin(b.max_duration_s)}, ${b.max_liters ?? "—"} л`),
    el("td", {}, i === 0 ? el("span", { className: "tag ok" }, "сега в колонката") : "", " ",
      el("button", { className: "link", disabled: !!p, onclick: () => restoreBackup(r, b, i === 0) }, i === 0 ? "Изпрати пак" : "Възстанови")))));
  $("#bk-box").hidden = false;
  if (p) BK_TIMER = setTimeout(() => { if (BK_DEVICE === id && !$("#tab-devices").hidden) loadDevices().catch(() => {}); }, 4000);
}
async function restoreBackup(r, b, current) {
  const text = current ? `Да изпратя ли наново данните и всички карти към „${r.site}, ${r.name}“?`
    : `Да върна ли „${r.site}, ${r.name}“ към копието от ${fmtWhen(b.created_at)}?\n\nКалибрация: ${fmtK(b.pulses_per_liter)} (сега ${fmtK(r.backup?.pulses_per_liter)})\nПомпа: ${fmtMin(b.pump_on_s)} работа / ${fmtMin(b.pump_off_s)} почивка\nЕдно зареждане: до ${fmtMin(b.max_duration_s)}, ${b.max_liters} л\n\nКалибрацията променя отчетените литри.`;
  if (!confirm(text)) return;
  try { await api(`/api/admin/devices/${encodeURIComponent(r.id)}/restore`, { method: "POST", body: JSON.stringify({ backup_id: b.id }) }); await loadBackups(); }
  catch (e) { $("#bk-msg").textContent = e.message; }
}

/* Колонки: всяка е един ред; при натискане се разгъва всичко за нея, при второ – се събира */
const OPEN_DEVICES = new Set();
const isOnline = (r) => !!r.last_seen_at && (Date.now() - new Date(r.last_seen_at)) / 1000 < Math.max(120, 3 * (r.sync_interval_s || 60));
const relayFault = (io) => (io.relays || []).some((x) => x !== io.pump_expected);

/* Какво изисква внимание – вижда се и когато редът е събран: [текст, вид] */
function deviceIssues(r) {
  const s = r.status, io = s.io || {}, p = s.power || {}, n = s.net || {}, out = [];
  if (r.remote?.active) out.push(["отдалечен достъп: отворен", "warn"]);
  if (["low", "empty", "warn", "over"].includes(r.tank?.state)) out.push([`резервоар: ${TANK_STATE[r.tank.state][0]}`, TANK_STATE[r.tank.state][1]]);
  if (!isOnline(r)) return [["няма връзка", "bad"], ...out];  // останалото е старо
  if (io.relays && relayFault(io)) out.push(["релета", "bad"]);
  if (io.no_flow_streak >= 3) out.push(["разходомер", "bad"]);
  if (s.uncommanded_pulses) out.push(["поток без карта", "warn"]);
  if (p.low_now) out.push(["ниско напрежение", "bad"]); else if (p.low_seen) out.push(["имало е спад на напрежението", "warn"]);
  if (n.available && n.modem) { const m = modemState(n.modem); if (m[1] !== "ok") out.push([`4G: ${m[0]}`, "warn"]); }
  if (s.pump_rest_s > 0 && Date.now() < new Date(r.last_seen_at).getTime() + s.pump_rest_s * 1000) out.push(["помпата почива", "warn"]);
  if (!r.cards_up_to_date) out.push(["картите чакат обновяване", "warn"]);
  return out;
}

function deviceDetails(r) {
  const online = isOnline(r), io = r.status.io, p = r.status.power || {};
  const tag = (text, cls) => el("span", { className: "tag " + (online ? cls : "") }, text);
  const line = (name, t, text) => el("div", { className: "io-line" }, el("b", {}, name), t, el("span", {}, text));
  const td = el("td", { colSpan: 6, className: "io-cell" });
  if (!io) td.append(line("Импулси и релета", tag("няма данни", ""), "колонката още не ги е изпратила"));
  else {
    const unc = r.status.uncommanded_pulses || 0;
    td.append(line("Импулси", io.no_flow_streak >= 3 ? tag("вероятно не отчита", "bad") : !io.pulse_at ? tag("още няма импулс", "") : unc ? tag("има поток без карта", "warn") : tag("нормално", "ok"),
      `последен: ${fmtWhen(io.pulse_at)} · от ${fmtWhen(io.since)}: ${io.pulses}${unc ? `, без карта: ${unc}` : ""}` +
      (io.flow_open === undefined ? "" : ` · вход: ${io.flow_open ? "отворен (покой)" : "затворен"}`)));
    const rel = io.relays || [];
    td.append(line("Релета на помпата", !rel.length ? tag("не се четат", "bad") : relayFault(io) ? tag("не съвпадат с командата", "bad") : rel.some(Boolean) ? tag("включени", "warn") : tag("изключени", "ok"),
      rel.map((x, i) => `${["Реле 1 (фаза)", "Реле 2 (нула)"][i] || `Реле ${i + 1}`}: ${x ? "ВКЛ" : "ИЗКЛ"}`).concat(
        `последно включени: ${fmtWhen(io.pump_on_at)}`, `изключени: ${fmtWhen(io.pump_off_at)}`).join(" · ")));
    td.append(dutyLine(r, tag, line));
    td.append(line("Захранване", p.low_now === undefined ? tag("няма данни", "") : p.low_now ? tag("ниско напрежение", "bad") : p.low_seen ? tag("имало е спад", "warn") : tag("нормално", "ok"),
      [p.uptime_s === undefined ? "" : `контролерът работи от ${fmtSpan(p.uptime_s)}`,
        p.last_loss ? `последен спрян ток: ${fmtWhen(p.last_loss)}` : "няма записано спиране на тока"].filter(Boolean).join(" · ")));
  }
  td.append(netLine(r, tag, line),
    line("Карти", tag(r.cards_up_to_date ? "актуални" : "чака синхронизация", r.cards_up_to_date ? "ok" : "warn"), r.status.cards === undefined ? "" : `${r.status.cards} карти в колонката`),
    dataLine(r, tag, line),
    remoteLine(r),
    tankAdmin(r),
    el("div", { className: "summary" }, `${online ? "Състояние към" : "Няма връзка. Последно известно към"} ${fmtWhen(r.last_seen_at)} · версия ${r.sw_version || "—"}`));
  return el("tr", { className: "io-row", id: `dev-${r.id}` }, td);
}

// Защита на помпата (работа/почивка) с обратен брояч. Колонката праща остатъка към момента на синхронизацията;
// браузърът го отброява всяка секунда (почивката тече винаги, работата – само докато помпата е включена).
const fmtClock = (sec) => { sec = Math.max(0, Math.ceil(sec)); return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`; };
function dutyLine(r, tag, line) {
  const s = r.status, online = isOnline(r);
  if (s.pump_work_left_s === undefined) return line("Защита на помпата", tag("няма данни", ""), "колонката е със стара версия");
  const at = new Date(r.last_seen_at).getTime();
  const limits = `${Math.round(s.duty_max_on_s / 60)} мин работа / ${Math.round(s.duty_min_off_s / 60)} мин почивка`;
  const clock = el("strong", { className: "countdown" });
  if (s.pump_rest_s > 0) {
    clock.dataset.until = at + s.pump_rest_s * 1000;
    clock.dataset.prefix = "почива още ";
    clock.dataset.done = "почивката свърши";
    return line("Защита на помпата", tag("почива", "warn"), el("span", {}, clock, ` · ${limits}`));
  }
  const running = online && s.io?.pump_expected;
  if (running) { clock.dataset.until = at + s.pump_work_left_s * 1000; clock.dataset.prefix = "спира за почивка след "; clock.dataset.done = "спира за почивка"; }
  else clock.textContent = `може да работи още ${fmtClock(s.pump_work_left_s)}`;
  return line("Защита на помпата", tag(running ? "работи" : "готова", "ok"), el("span", {}, clock, ` · ${limits}`));
}
function tickCountdowns() {
  for (const c of $$(".countdown[data-until]")) {
    const left = (+c.dataset.until - Date.now()) / 1000;
    c.textContent = left > 0 ? c.dataset.prefix + fmtClock(left) : c.dataset.done;
  }
}
setInterval(tickCountdowns, 1000);

function deviceRow(r) {
  const open = OPEN_DEVICES.has(r.id), issues = deviceIssues(r), n = r.status.net || {}, online = isOnline(r);
  const btn = el("button", { type: "button", className: "dev-toggle", title: open ? "Скрий подробностите" : "Покажи подробностите" },
    el("span", { className: "arrow" }, open ? "▾" : "▸"), r.site);
  btn.setAttribute("aria-expanded", open);
  return el("tr", { className: "dev-row" + (open ? " open" : ""), onclick: () => toggleDevice(r.id) },
    el("td", {}, btn), el("td", {}, r.name),
    el("td", {}, el("span", { className: "tag " + (online ? "ok" : "bad") }, online ? "на линия" : "няма връзка")),
    el("td", {}, ...(issues.length ? issues.filter((x) => x[0] !== "няма връзка").map((x) => el("span", { className: "tag " + x[1] }, x[0])) : [el("span", { className: "tag ok" }, "всичко е наред")])),
    el("td", {}, online && n.via ? viaName(n.via) : "—"), el("td", {}, fmtDT(r.last_seen_at)));
}

function toggleDevice(id) {
  if (getSelection().toString()) return;  // маркира се текст, не се натиска
  if (!OPEN_DEVICES.delete(id)) OPEN_DEVICES.add(id);
  else {
    if (NET_DEVICE === id) { NET_DEVICE = null; clearTimeout(NET_TIMER); $("#net-box").hidden = true; }
    if (BK_DEVICE === id) closeBackups();
    if (LOG_DEVICE?.id === id) { LOG_DEVICE = null; $("#remote-log-box").hidden = true; }
  }
  renderDevices();
  $(`.dev-toggle[aria-expanded]`, [...$$("#devices-body .dev-row")][NET_ROWS_SHOWN.indexOf(id)])?.focus({ preventScroll: true });
}

/* Панелите „Мрежи“ и „Дневник на достъпа“ са по един – стоят в разгънатия ред на своята колонка */
function placeDeviceBoxes() {
  for (const [box, id] of [["#bk-box", BK_DEVICE], ["#net-box", NET_DEVICE], ["#remote-log-box", LOG_DEVICE?.id]])
    ((id && document.getElementById(`dev-${id}`)?.firstChild) || $("#dev-park")).append($(box));
}

let NET_ROWS_SHOWN = [];
function renderDevices() {
  const words = $("#dev-search").value.toLowerCase().split(/\s+/).filter(Boolean), only = $("#dev-only").checked;
  const rows = [...NET_ROWS].sort((a, b) => a.site.localeCompare(b.site, "bg") || a.name.localeCompare(b.name, "bg", { numeric: true }))
    .filter((r) => words.every((w) => `${r.site} ${r.name} ${r.id}`.toLowerCase().includes(w)) && (!only || deviceIssues(r).length));
  NET_ROWS_SHOWN = rows.map((r) => r.id);
  const on = NET_ROWS.filter(isOnline).length, bad = NET_ROWS.filter((r) => deviceIssues(r).length).length;
  $("#dev-summary").textContent = `${NET_ROWS.length} ${NET_ROWS.length === 1 ? "колонка" : "колонки"} · на линия: ${on} · за внимание: ${bad}`;
  $("#dev-park").append($("#bk-box"), $("#net-box"), $("#remote-log-box"));
  $("#devices-body").replaceChildren(...(rows.length ? rows.flatMap((r) => OPEN_DEVICES.has(r.id) ? [deviceRow(r), deviceDetails(r)] : [deviceRow(r)])
    : [el("tr", {}, el("td", { colSpan: 6, className: "empty" }, NET_ROWS.length ? "Няма колонки по това търсене." : "Няма регистрирани колонки."))]));
  placeDeviceBoxes();
  const goto = TANK_GOTO && document.getElementById(`tank-${TANK_GOTO}`);  // дошли сме от бутона на таблото
  if (goto) { TANK_GOTO = null; goto.scrollIntoView({ behavior: "smooth", block: "center" }); }
}
$("#dev-search").addEventListener("input", renderDevices);
$("#dev-only").addEventListener("change", renderDevices);
$("#dev-all").addEventListener("click", () => { NET_ROWS_SHOWN.forEach((id) => OPEN_DEVICES.add(id)); renderDevices(); });
$("#dev-none").addEventListener("click", () => {
  closeBackups(); OPEN_DEVICES.clear(); NET_DEVICE = LOG_DEVICE = null; clearTimeout(NET_TIMER);
  $("#net-box").hidden = $("#remote-log-box").hidden = true; renderDevices();
});

async function loadDevices() {
  loadSyncInterval().catch(() => {});
  NET_ROWS = await api("/api/admin/devices");
  renderDevices();
  if (NET_DEVICE) loadNet().catch(() => {});
  if (BK_DEVICE) loadBackups().catch(() => {});
  if (!$("#remote-log-box").hidden && LOG_DEVICE) loadRemoteLog(LOG_DEVICE).catch(() => {});
}

let REMOTE_DEVICE = null, LOG_DEVICE = null;
function openRemote(r) {
  REMOTE_DEVICE = r;
  const f = $("#remote-form"); f.reset(); $("#remote-error").textContent = "";
  $("#remote-title").textContent = `Отдалечен достъп – ${r.name}`;
  $("#remote-dialog").showModal();
}
$("#remote-cancel").addEventListener("click", () => $("#remote-dialog").close());
$("#remote-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    await api(`/api/admin/devices/${encodeURIComponent(REMOTE_DEVICE.id)}/remote`, { method: "POST",
      body: JSON.stringify({ password: f.elements.password.value, hours: +f.elements.hours.value }) });
    $("#remote-dialog").close(); loadDevices();
  } catch (e) { $("#remote-error").textContent = e.message; f.elements.password.value = ""; }
});
async function closeRemote(r) {
  if (!confirm(`Да затворя ли отдалечения достъп до „${r.name}“? Колонката го затваря до 1 минута.`)) return;
  await api(`/api/admin/devices/${encodeURIComponent(r.id)}/remote/close`, { method: "POST" });
  loadDevices();
}
async function loadRemoteLog(r) {
  LOG_DEVICE = r;
  const rows = await api(`/api/admin/devices/${encodeURIComponent(r.id)}/remote-log`);
  $("#remote-log-title").textContent = `Дневник на отдалечения достъп – ${r.name}`;
  $("#remote-log-body").replaceChildren(...(rows.length ? rows.map((x) => el("tr", {},
    el("td", {}, fmtDT(x.at)), el("td", {}, x.actor),
    el("td", {}, el("span", { className: "tag " + (x.action === "remote_login" || x.action === "remote_open_denied" ? "bad" : "ok") }, REMOTE_EVENTS[x.action] || x.action)),
    el("td", {}, x.detail.until ? `до ${fmtDT(x.detail.until)}` : x.detail.error || (x.detail.from || []).join(", ")),
  )) : [el("tr", {}, el("td", { colSpan: 4, className: "empty" }, "Няма записи."))]));
  placeDeviceBoxes();
  $("#remote-log-box").hidden = false;
}

// ---------------------------------------------------------------- дневник на събитията
let evSeq = 0;
async function loadEvents() {
  const my = ++evSeq;
  const d = await api("/api/admin/events?" + params($("#ev-filter")));
  if (my !== evSeq) return;
  const bad = d.rows.filter((r) => r.level === "error").length, warn = d.rows.filter((r) => r.level === "warn").length;
  $("#ev-summary").textContent = `${d.rows.length} събития · сериозни: ${bad} · предупреждения: ${warn}` + (d.has_more ? " (показани са последните)" : "");
  $("#ev-body").replaceChildren(...(d.rows.length ? d.rows.map((r) => el("tr", {},
    el("td", {}, new Date(r.at).toLocaleString("bg-BG", { timeZone: "Europe/Sofia" })), el("td", {}, r.device),
    el("td", {}, el("span", { className: "tag " + ({ error: "bad", warn: "warn" }[r.level] || "ok") }, r.title)),
    el("td", {}, r.text),
  )) : [el("tr", {}, el("td", { colSpan: 4, className: "empty" }, "Няма събития за избрания период."))]));
}
$("#ev-filter").addEventListener("submit", (e) => { e.preventDefault(); loadEvents(); });
liveSearch($("#ev-filter"), loadEvents);

// ---------------------------------------------------------------- API ключове
async function loadApi() {
  const base = location.origin;
  $$("[data-base]").forEach((e) => (e.textContent = base + "/api/v1"));
  $$("[data-example]").forEach((e) => (e.textContent =
    `curl -H "X-API-Key: ВАШИЯТ_КЛЮЧ" \\\n  "${base}/api/v1/${e.dataset.example}"`));
  const rows = await api("/api/admin/api-clients");
  $("#api-body").replaceChildren(...(rows.length ? rows.map((r) => el("tr", {},
    el("td", {}, r.name), el("td", { className: "mono" }, r.id),
    el("td", {}, el("span", { className: "tag " + (r.active ? "ok" : "bad") }, r.active ? "активен" : "спрян")),
    el("td", {}, fmtDT(r.last_used_at)),
    el("td", {}, r.active ? el("button", { className: "link", onclick: () => revokeApi(r) }, "Спри") : ""),
  )) : [el("tr", {}, el("td", { colSpan: 5, className: "empty" }, "Няма издадени ключове."))]));
}
async function revokeApi(r) {
  if (!confirm(`Да спра ли ключа за „${r.name}“? Системата, която го ползва, губи достъп веднага.`)) return;
  try { await api(`/api/admin/api-clients/${encodeURIComponent(r.id)}/revoke`, { method: "POST" }); loadApi(); }
  catch (e) { $("#api-error").textContent = e.message; }
}
$("#api-new").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#api-error").textContent = "";
  try {
    const r = await api("/api/admin/api-clients", { method: "POST", body: JSON.stringify({ name: ev.target.elements.name.value }) });
    $("#api-key-value").textContent = r.api_key; $("#api-key-box").hidden = false;
    ev.target.reset(); loadApi();
  } catch (e) { $("#api-error").textContent = e.message; }
});
$("#api-key-copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("#api-key-value").textContent); $("#api-key-copy").textContent = "Копирано ✓"; }
  catch { getSelection().selectAllChildren($("#api-key-value")); }
  setTimeout(() => ($("#api-key-copy").textContent = "Копирай"), 2000);
});

// ---------------------------------------------------------------- потребители
async function loadUsers() {
  const rows = await api("/api/admin/users");
  $("#users-body").replaceChildren(...rows.map((u) => {
    const me = u.username === ME.username;
    const role = el("select", { disabled: me, title: me ? "собствените права не могат да се сменят" : "",
      onchange: (e) => updateUser(u, { role: e.target.value }, `Да сменя ли правата на „${u.username}“ на „${ROLE_LABELS[e.target.value]}“?`) },
      ...Object.entries(ROLE_LABELS).map(([v, t]) => el("option", { value: v, selected: v === u.role }, t)));
    return el("tr", {}, el("td", {}, u.username + (me ? " (вие)" : "")), el("td", {}, role),
      el("td", {}, el("span", { className: "tag " + (u.active ? "ok" : "bad") }, u.active ? "активен" : "спрян")),
      el("td", {},
        el("button", { className: "link", onclick: () => openPassword(u) }, "Нова парола"), " ",
        me ? "" : el("button", { className: "link", onclick: () => updateUser(u, { active: !u.active },
          u.active ? `Да спра ли „${u.username}“? Излиза веднага от всички устройства.` : `Да пусна ли отново „${u.username}“?`) },
          u.active ? "Спри" : "Пусни")));
  }));
}
async function updateUser(u, body, question) {
  $("#user-msg").textContent = "";
  if (question && !confirm(question)) { loadUsers(); return; }
  try { await api(`/api/admin/users/${u.id}`, { method: "PUT", body: JSON.stringify(body) }); }
  catch (e) { $("#user-msg").textContent = e.message; }
  loadUsers();
}
$("#user-new").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target.elements;
  $("#user-msg").textContent = "";
  try {
    await api("/api/admin/users", { method: "POST", body: JSON.stringify({ username: f.username.value.trim(), password: f.password.value, role: f.role.value }) });
    ev.target.reset(); loadUsers();
  } catch (e) { $("#user-msg").textContent = e.message; }
});

// Смяна на парола: собствената (с текущата парола) или от администратор за друг потребител
let PW_USER = null;
function openPassword(u) {
  PW_USER = u && u.username !== ME.username ? u : null;
  const f = $("#pw-form"); f.reset(); $("#pw-error").textContent = "";
  $("#pw-title").textContent = PW_USER ? `Нова парола за „${PW_USER.username}“` : "Смяна на моята парола";
  $("#pw-old-label").hidden = !!PW_USER; f.elements.old_password.required = !PW_USER;
  $("#pw-dialog").showModal();
}
$("#my-password").addEventListener("click", () => openPassword(null));
$("#pw-cancel").addEventListener("click", () => $("#pw-dialog").close());
$("#pw-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target.elements;
  if (f.new_password.value !== f.new_password2.value) { $("#pw-error").textContent = "Двете нови пароли не съвпадат."; return; }
  try {
    if (PW_USER) await api(`/api/admin/users/${PW_USER.id}`, { method: "PUT", body: JSON.stringify({ password: f.new_password.value }) });
    else await api("/api/admin/me/password", { method: "POST", body: JSON.stringify({ old_password: f.old_password.value, new_password: f.new_password.value }) });
    $("#pw-dialog").close(); alert("Паролата е сменена.");
  } catch (e) { $("#pw-error").textContent = e.message; }
});

// Самообновяване на отворения раздел на всеки 30 s. Пропуска, ако разделът е скрит, има отворен прозорец
// (редакция на карта) или в момента се пише в поле – да не се губи въведеното.
const REFRESH_MS = 30000;
const LOADERS = { home: () => loadHome(), tx: () => loadTx(), reports: () => loadReport(), cards: () => loadCards(), devices: () => loadDevices(), events: () => loadEvents() };
function markRefreshed() {
  $("#refreshed").textContent = "обновено " + new Date().toLocaleTimeString("bg-BG", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
async function autoRefresh() {
  if (!ME || document.hidden || $("#app").hidden || document.querySelector("dialog[open]")) return;
  const a = document.activeElement;
  if (a && a.matches("input:not([type=search]):not([type=date]):not([type=checkbox]), textarea")) return;
  const tab = $(".tab.active")?.dataset.tab;
  if (!LOADERS[tab]) return;
  try { await LOADERS[tab](); markRefreshed(); } catch { /* без връзка – следващия път */ }
}
setInterval(autoRefresh, REFRESH_MS);
document.addEventListener("visibilitychange", () => { if (!document.hidden) autoRefresh(); });

async function start() {
  showApp();
  await loadCompanies();
  await loadHome();
  markRefreshed();
}

(async () => {
  try { ME = await api("/api/admin/me"); start(); } catch { showLogin(); }
})();
