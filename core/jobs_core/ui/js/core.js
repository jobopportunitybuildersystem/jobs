// SPDX-License-Identifier: AGPL-3.0-or-later
// Shared helpers for every screen: talking to the core, building the page safely,
// translations, dates, small dialogs and notices.
//
// Safety rule for the whole UI: pages are built with el()/svg() and textContent only,
// never innerHTML with data, so nothing from a job page, a CSV or the user can run code.
"use strict";

// -- the launch token -----------------------------------------------------------
// The desktop shell puts it in the address after "#token=". Keep it for this window
// only, then take it out of the address bar.
(function takeToken() {
  const m = location.hash.match(/token=([^&]+)/);
  if (m) {
    sessionStorage.setItem("jobsToken", decodeURIComponent(m[1]));
    history.replaceState(null, "", location.pathname);
  }
})();

export const onLock = { handler: null }; // main.js sets this: what to do when the core says "locked"

export async function api(path, body, method) {
  const m = method || (body === undefined ? "GET" : "POST");
  const res = await fetch("/api/" + path, {
    method: m,
    headers: { "Content-Type": "application/json", "X-Jobs-Token": sessionStorage.getItem("jobsToken") || "" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try { data = await res.json(); } catch { /* empty answer */ }
  if (res.status === 423 && onLock.handler) onLock.handler();
  if (!res.ok) {
    // The core answers in English; known messages have a translation under "core:<message>".
    const msg = typeof data.detail === "string" ? data.detail : t("error.generic");
    const err = new Error(coreText(msg));
    err.status = res.status;
    err.data = data;  // e.g. {code, preview} from the AI routes
    throw err;
  }
  return data;
}

// -- building the page ----------------------------------------------------------------

// "value" is NOT here on purpose: it must be set as a property, or <textarea> stays empty.
const ATTRS = new Set(["role", "for", "id", "type", "name", "href", "src", "alt", "title", "placeholder",
  "min", "max", "step", "accept", "rows", "colspan", "scope", "tabindex", "autocomplete", "lang", "list", "pattern", "inputmode"]);

// "Easy to read" lettering: one class on the page switches every font (see style.css).
export function setLettering(mode) {
  document.documentElement.classList.toggle("legible", mode === "legible");
}

// The lettering choice: the "Easy to read" option is always drawn in that lettering, so people who
// can't read the pixel font can still find it. Saves at once and switches the page.
export function letteringChoice(current) {
  return radioChoice("lettering", ["pixel", "legible"], current || "pixel", (m) => setLettering(m),
    (m) => el("span", { className: m === "legible" ? "font-legible" : "" }, t(`lettering.${m}`)));
}

// Text size: the whole page bigger (counters and small headings were 9 to 13 px).
export function setTextSize(size) {
  document.documentElement.classList.toggle("text-large", size === "large");
  document.documentElement.classList.toggle("text-larger", size === "larger");
}
export function textSizeChoice(current) {
  return radioChoice("text_size", ["normal", "large", "larger"], current || "normal", (m) => setTextSize(m),
    (m) => el("span", {}, t(`textsize.${m}`)));
}

// Radio buttons that save a preference at once. Only the "on" mark moves: redrawing them threw
// keyboard focus away, so the arrow keys stopped working after one press.
function radioChoice(key, values, current, apply, label) {
  const box = el("div", { className: "lettering", role: "radiogroup", "aria-label": t(key === "lettering" ? "lettering.label" : "textsize.label") });
  const labels = values.map((m) => el("label", { className: m === current ? "on" : "" },
    el("input", { type: "radio", name: key, value: m, checked: m === current,
      on: { change: async () => {
        apply(m);
        labels.forEach((l, i) => l.classList.toggle("on", values[i] === m));
        await api("prefs", { [key]: m }, "PUT");
      } } }),
    label(m)));
  box.append(...labels);
  return box;
}

export function el(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) node.addEventListener(ev, fn);
    else if (k === "className") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("aria-") || k.startsWith("data-") || ATTRS.has(k)) node.setAttribute(k, v === true ? "" : String(v));
    else node[k] = v;
  }
  add(node, kids);
  return node;
}

function add(node, kids) {
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
}

const SVG_NS = "http://www.w3.org/2000/svg";
export function svg(tag, attrs = {}, ...kids) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) node.setAttribute(k, String(v));
  add(node, kids);
  return node;
}

export function field(label, input, hint) {
  const id = input.id || "f" + Math.random().toString(36).slice(2, 9);
  input.id = id;
  return el("div", { className: "field" }, el("label", { for: id }, label), input, hint ? el("p", { className: "hint" }, hint) : null);
}

export const input = (props = {}) => el("input", { type: "text", ...props });
export const textarea = (props = {}) => el("textarea", { rows: 4, ...props });
export function select(options, value, props = {}) {
  // options: [[value, label], ...]
  return el("select", props, options.map(([v, label]) => el("option", { value: v, selected: v === value }, label)));
}
export const button = (label, onClick, className = "btn", props = {}) =>
  el("button", { type: "button", className, on: { click: onClick }, ...props }, label);

// Pros and cons of a choice, from two texts with "|" between lines (base + ".pros", base + ".cons").
export function prosCons(base) {
  const list = (key, cls) => el("ul", { className: cls }, t(key).split("|").map((line) => el("li", {}, line)));
  return el("div", { className: "proscons" }, list(`${base}.pros`, "pros"), list(`${base}.cons`, "cons"));
}

export function backLink(label, onBack) {
  return el("p", { className: "back" }, el("button", { type: "button", className: "link", on: { click: onBack } }, "← " + label));
}

// -- translations --------------------------------------------------------------------------

let dict = {};
let fallback = {};
export let lang = "en";

export async function loadLanguage(code) {
  lang = code === "pt-PT" ? "pt-PT" : "en";
  const get = async (c) => (await fetch(`/i18n/${c}.json`)).json();
  fallback = await get("en");
  dict = lang === "en" ? fallback : await get(lang);
  document.documentElement.lang = lang === "pt-PT" ? "pt-PT" : "en";
}

// t("pipeline.count", {n: 3}) uses "pipeline.count.one" when n is 1 and that key exists.
// A message from the core, in the user's language. Exact match first; then messages with details
// ("{}" in the key: a status code, a folder name, filled in by the core), then messages that end
// with a technical detail after the known sentence. Unknown messages stay as the core wrote them.
function fieldLabel(value) {
  return /^[a-z_]+$/.test(value) ? (dict[`profile.${value}`] || dict[`jobs.${value}`] || dict[`settings.${value}`] || dict[`goals.${value}`] || value) : value;
}

export function coreText(msg) {
  const exact = dict["core:" + msg];
  if (exact) return exact;
  for (const [key, text] of Object.entries(dict)) {
    if (!key.startsWith("core:")) continue;
    const en = key.slice(5);
    if (en.includes("{}")) {
      const parts = en.split("{}").map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
      const m = msg.match(new RegExp("^" + parts.join("(.*?)") + "$", "s"));
      // A field's own name ("name", "company") becomes its label on screen ("Nome", "Empresa").
      if (m) { let i = 1; return text.replace(/\{\}/g, () => fieldLabel(m[i++])); }
    } else if (msg.startsWith(en + " ")) {
      return text + msg.slice(en.length);
    }
  }
  // Untranslated "field: message" (English): the field's label instead of its internal name.
  const m = msg.match(/^([a-z_]+): (.*)$/s);
  return m ? `${fieldLabel(m[1])}: ${m[2]}` : msg;
}

export function t(key, vars = {}) {
  let k = key;
  if (typeof vars.n === "number" && vars.n === 1 && (dict[key + ".one"] || fallback[key + ".one"])) k = key + ".one";
  const text = dict[k] ?? fallback[k] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) => (vars[name] ?? `{${name}}`));
}

// -- dates and numbers --------------------------------------------------------------------------

export const todayISO = () => new Date().toLocaleDateString("sv-SE"); // YYYY-MM-DD in local time
const asDate = (iso) => new Date(iso + "T12:00:00");
// Dates are always dd/mm/yyyy (or dd/mm with "short"), so nobody mixes up day and month.
// Pass Intl options only for dates written in words (e.g. month names).
export function fmtDate(iso, opts) {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-");
  if (!opts) return `${d}/${m}/${y}`;
  if (opts === "short") return `${d}/${m}`;
  return new Intl.DateTimeFormat(lang, opts).format(asDate(iso));
}

// A date box that takes dd/mm/yyyy (also d/m/yy, with - or . instead of /).
// box.iso() gives YYYY-MM-DD, "" when empty, and throws a readable error when wrong.
export function dateInput(iso = "", props = {}) {
  const box = el("input", { type: "text", inputmode: "numeric", autocomplete: "off", placeholder: t("date.placeholder"),
    value: iso ? fmtDate(iso) : "", className: "date", ...props });
  // No length limit: it cut "  03/12/2026" (pasted with spaces) to "  03/12/20", saved as 2020.
  box.iso = () => {
    const v = box.value.trim();
    if (!v) return "";
    const m = v.match(/^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})$/);
    const year = m && (m[3].length === 2 ? 2000 + Number(m[3]) : Number(m[3]));
    const day = m && new Date(Date.UTC(year, Number(m[2]) - 1, Number(m[1])));
    if (!m || day.getUTCDate() !== Number(m[1]) || day.getUTCMonth() !== Number(m[2]) - 1) {
      box.focus();
      throw new Error(t("date.invalid", { value: v }));
    }
    return day.toISOString().slice(0, 10);
  };
  box.setISO = (iso) => { box.value = iso ? fmtDate(iso) : ""; };
  return box;
}
export const fmtWeekday = (iso) => new Intl.DateTimeFormat(lang, { weekday: "short" }).format(asDate(iso)).replace(".", "").toUpperCase();
export const fmtNumber = (n) => new Intl.NumberFormat(lang, { maximumFractionDigits: 1 }).format(n);
export function daysBetween(fromISO, toISO) {
  return Math.round((asDate(toISO) - asDate(fromISO)) / 86400000);
}

// -- notices and dialogs ------------------------------------------------------------------------

export function toast(message, kind = "ok") {
  const box = document.getElementById("toasts");
  const note = el("div", { className: `toast toast-${kind}`, role: kind === "error" ? "alert" : "status" }, message);
  box.append(note);
  setTimeout(() => note.remove(), kind === "error" ? 8000 : 4000);
}

// A done move with an Undo button for a few seconds: undo is what the server gave back for the move(s);
// after() redraws the page.
export function toastUndo(message, undo, after) {
  const moves = (Array.isArray(undo) ? undo : [undo]).filter(Boolean);
  const box = document.getElementById("toasts");
  const btn = el("button", { type: "button", className: "btn btn-tiny toast-undo" }, t("common.undo"));
  const note = el("div", { className: "toast toast-ok", role: "status" }, message, moves.length ? [" ", btn] : null);
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      await api("applications/undo-moves", { moves });
      note.remove();
      toast(t("common.undone"));
      await after?.();
    } catch (err) { showError(err); }
  });
  box.append(note);
  setTimeout(() => note.remove(), 10000);
}

export function showError(err) { toast(err.message || String(err), "error"); }

// A modal dialog. build(close) returns the content; resolves with what close(value) gets.
export function dialog(title, build) {
  return new Promise((resolve) => {
    const d = el("dialog", { className: "panel dialog", "aria-label": title });
    // Going to another page (browser Back, a link) closes it: it stayed on top of the next page.
    const onPage = () => close(undefined);
    const close = (value) => { window.removeEventListener("hashchange", onPage); d.close(); d.remove(); resolve(value); };
    window.addEventListener("hashchange", onPage);
    d.addEventListener("cancel", (ev) => { ev.preventDefault(); close(undefined); });
    d.append(el("h2", {}, title), build(close));
    document.body.append(d);
    d.showModal();
  });
}

export function confirmBox(title, text, okLabel, danger = false) {
  return dialog(title, (close) => el("div", {},
    el("p", { className: "pre-line" }, text),   // line breaks in the text show (lists of jobs)
    el("div", { className: "actions" },
      button(t("common.cancel"), () => close(false), "btn"),
      button(okLabel, () => close(true), danger ? "btn btn-danger" : "btn btn-primary"))));
}

// Runs an action while a button shows it is busy; errors become a notice.
export async function busy(btn, action) {
  const label = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = t("common.working"); }
  try { return await action(); } catch (err) { showError(err); return undefined; }
  finally { if (btn) { btn.disabled = false; btn.textContent = label; } }
}

// Reads a file the user picked: as text, or as base64 for binary files.
// Text: UTF-8 when the file is valid UTF-8, otherwise Windows-1252. Excel on a Portuguese
// (or any Western) Windows saves "CSV" in Windows-1252, and reading that as UTF-8 turned
// "Câmara" into "C�mara" (and column names like "Função" were no longer recognised).
export function readFile(file, asBase64) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onerror = () => reject(new Error(t("error.file")));
    r.onload = () => {
      if (asBase64) return resolve(String(r.result).split(",", 2)[1] || "");
      try { resolve(new TextDecoder("utf-8", { fatal: true }).decode(r.result)); }
      catch { resolve(new TextDecoder("windows-1252").decode(r.result)); }
    };
    asBase64 ? r.readAsDataURL(file) : r.readAsArrayBuffer(file);
  });
}

export function pixelBar(done, total, label) {
  // A row of pixel segments, one per unit (or 10 for big targets).
  const segs = total <= 12 ? Math.max(1, Math.round(total)) : 10;
  const filled = Math.min(segs, Math.floor((done / total) * segs + 1e-9));
  return el("div", { className: "segbar", role: "img", "aria-label": label },
    Array.from({ length: segs }, (_, i) => el("span", { className: i < filled ? "on" : "" })));
}
