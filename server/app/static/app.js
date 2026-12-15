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
  $("#who").textContent = `${ME.username} (${ME.role === "admin" ? "администратор" : "преглед"})`;
  $$(".admin-only").forEach((e) => (e.hidden = ME.role !== "admin"));
}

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
  for (const t of ["tx", "reports", "cards", "devices", "api"]) $(`#tab-${t}`).hidden = t !== b.dataset.tab;
  ({ tx: loadTx, reports: loadReport, cards: loadCards, devices: loadDevices, api: loadApi })[b.dataset.tab]();
}));

async function loadCompanies() {
  const list = await api("/api/admin/companies");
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
  $("#tx-body").replaceChildren(...(d.rows.length ? d.rows.map((r) => el("tr", {},
    el("td", {}, fmtDT(r.started_at)), el("td", {}, r.site), el("td", { className: "num" }, fmtL(r.liters)),
    el("td", { className: "mono" }, r.card_number), el("td", {}, r.registration), el("td", {}, r.company),
    el("td", {}, ...r.flags.map((f) => el("span", { className: "tag " + (FLAG_LABELS[f]?.[1] || "warn") }, FLAG_LABELS[f]?.[0] || f)),
      ...(r.liters === 0 ? [el("span", { className: "tag warn" }, "0 L")] : [])),
  )) : [el("tr", {}, el("td", { colSpan: 7, className: "empty" }, "Няма зареждания за избрания период."))]));
}
$("#tx-filter").addEventListener("submit", (e) => { e.preventDefault(); loadTx(); });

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
    el("td", {}, ME.role === "admin" ? el("button", { className: "link", onclick: () => openCard(r) }, "Промени") : ""),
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
  f.kind.value = r?.kind || "vehicle"; kindChanged();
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
async function loadDevices() {
  const rows = await api("/api/admin/devices");
  $("#devices-body").replaceChildren(...(rows.length ? rows.map((r) => {
    const ageMin = r.last_seen_at ? (Date.now() - new Date(r.last_seen_at)) / 60000 : Infinity;
    const online = ageMin < 3 ? ["на линия", "ok"] : ["няма връзка", "bad"];  // колонката се обажда всяка минута
    return el("tr", {}, el("td", {}, r.name), el("td", {}, r.site), el("td", {}, fmtDT(r.last_seen_at)),
      el("td", {}, el("span", { className: "tag " + (r.cards_up_to_date ? "ok" : "warn") }, r.cards_up_to_date ? "актуални" : "чака синхронизация")),
      el("td", {}, r.sw_version || "—"), el("td", {}, el("span", { className: "tag " + online[1] }, online[0])));
  }) : [el("tr", {}, el("td", { colSpan: 6, className: "empty" }, "Няма регистрирани колонки."))]));
}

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

// Самообновяване на отворения раздел на всеки 30 s. Пропуска, ако разделът е скрит, има отворен прозорец
// (редакция на карта) или в момента се пише в поле – да не се губи въведеното.
const REFRESH_MS = 30000;
const LOADERS = { tx: () => loadTx(), reports: () => loadReport(), cards: () => loadCards(), devices: () => loadDevices() };
function markRefreshed() {
  $("#refreshed").textContent = "обновено " + new Date().toLocaleTimeString("bg-BG", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
async function autoRefresh() {
  if (!ME || document.hidden || $("#app").hidden || document.querySelector("dialog[open]")) return;
  const a = document.activeElement;
  if (a && a.matches("input:not([type=search]):not([type=date]), textarea")) return;
  const tab = $(".tab.active")?.dataset.tab;
  if (!LOADERS[tab]) return;
  try { await LOADERS[tab](); markRefreshed(); } catch { /* без връзка – следващия път */ }
}
setInterval(autoRefresh, REFRESH_MS);
document.addEventListener("visibilitychange", () => { if (!document.hidden) autoRefresh(); });

async function start() {
  showApp();
  await loadCompanies();
  await loadTx();
  markRefreshed();
}

(async () => {
  try { ME = await api("/api/admin/me"); start(); } catch { showLogin(); }
})();
