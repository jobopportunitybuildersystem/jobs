// SPDX-License-Identifier: AGPL-3.0-or-later
// Profile form (also used by the setup wizard), LinkedIn / Europass import, default goals.
import { api, button, busy, dialog, el, field, input, readFile, select, t, textarea, toast } from "./core.js";
import { dealbreakersForm } from "./fit.js";
import { readCv } from "./ai.js";
import { cvApplyDialog } from "./cv.js";

const LIST_FIELDS = ["target_titles", "skills", "certifications", "links"];
const TEXT_FIELDS = ["name", "email", "phone", "region", "max_commute", "salary_min", "salary_max", "currency", "notice_period"];
const WORK = ["remote", "hybrid", "onsite"];

// The first amount in a salary text, read like the fit check reads it (fit.py _amounts): "1.200 €",
// "1 250,50", "30 000", "30k". null when there's none.
function firstAmount(text) {
  const s = ` ${text}`.replace(/(\d)[ \u00a0](?=\d{3}\b)/g, "$1");
  const m = s.match(/(?:^|[^\w.,])(\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*(k\b)?/i);
  if (!m) return null;
  const n = Number(m[1].replace(/[.,]/g, "") + (m[2] ? `.${m[2]}` : ""));
  return m[3] ? n * 1000 : n;
}

const splitList = (text, byComma) => text.split(byComma ? /[\n,;]/ : /\n/).map((s) => s.trim()).filter(Boolean);
const langsToText = (langs = []) => langs.map((l) => (l.level ? `${l.name} - ${l.level}` : l.name)).join("\n");
const textToLangs = (text) => splitList(text).map((line) => {
  const [name, ...level] = line.split(/\s+-\s+|:\s*/);
  return { name: name.trim(), level: level.join(" ").trim() };
});

export function profileForm(profile, { compact = false } = {}) {
  let data = { ...profile };
  const node = el("div", { className: "profile-form" });
  const inputs = {};

  function draw() {
    // The core's limits (store.MAX_LEN): typing past them gave "field too long" only on saving.
    for (const f of TEXT_FIELDS) inputs[f] = input({ value: data[f] || "", maxLength: 2000, autocomplete: { name: "name", email: "email", phone: "tel" }[f] || "off" });
    inputs.email.type = "email";
    inputs.target_titles = input({ value: (data.target_titles || []).join(", ") });
    inputs.skills = textarea({ rows: 3, value: (data.skills || []).join(", ") });
    inputs.certifications = textarea({ rows: 3, value: (data.certifications || []).join("\n") });
    inputs.links = textarea({ rows: 3, value: (data.links || []).join("\n") });
    inputs.languages = textarea({ rows: 3, value: langsToText(data.languages) });
    inputs.currency.classList.add("currency");
    inputs.salary_period = select(["", "month", "year", "hour"].map((p) => [p, t(`profile.per.${p || "none"}`)]), data.salary_period || "",
      { "aria-label": t("profile.salary_period") });
    inputs.work = WORK.map((w) => el("input", { type: "checkbox", value: w, checked: (data.work_types || []).includes(w) }));
    if (!compact) {
      inputs.headline = input({ value: data.headline || "" });
      inputs.summary = textarea({ rows: 4, value: data.summary || "" });
    }
    node.replaceChildren(
      importBar(),
      el("div", { className: "form-grid" },
        field(t("profile.name"), inputs.name), field(t("profile.email"), inputs.email), field(t("profile.phone"), inputs.phone),
        field(t("profile.region"), inputs.region, t("profile.region_hint")),
        field(t("profile.target_titles"), inputs.target_titles, t("profile.comma_hint")),
        el("fieldset", { className: "field" }, el("legend", {}, t("profile.work_types")),
          inputs.work.map((box, i) => el("label", { className: "option inline" }, box, " ", t(`work.${WORK[i]}`)))),
        field(t("profile.max_commute"), inputs.max_commute, t("profile.max_commute_hint")),
        el("div", { className: "field salary span2" }, el("span", { className: "label" }, t("profile.salary")),
          el("div", { className: "row wrap" }, labelled(inputs.salary_min, t("profile.salary_min")),
            labelled(inputs.salary_max, t("profile.salary_max")), labelled(inputs.currency, t("profile.currency")), inputs.salary_period),
          el("p", { className: "hint" }, t("profile.salary_hint"))),
        field(t("profile.notice_period"), inputs.notice_period, t("profile.notice_hint")),
        field(t("profile.languages"), inputs.languages, t("profile.languages_hint")),
        field(t("profile.skills"), inputs.skills, t("profile.comma_hint")),
        field(t("profile.certifications"), inputs.certifications, t("profile.line_hint")),
        field(t("profile.links"), inputs.links, t("profile.line_hint")),
        compact ? null : field(t("profile.headline"), inputs.headline),
        compact ? null : field(t("profile.summary"), inputs.summary)),
      ...[history()].filter(Boolean));  // no imported history: nothing (replaceChildren would print "null")
  }

  const labelled = (inp, label) => { inp.setAttribute("aria-label", label); inp.placeholder = label; return inp; };

  // Work history and education, typed by hand or checked after an import (they were read-only:
  // someone without a CV had no way to add a job, so the CV builder had nothing to show).
  const records = { experience: (data.experience || []).map((x) => ({ ...x })), education: (data.education || []).map((x) => ({ ...x })) };
  const REC = { experience: ["title", "company", "location", "start", "end", "description"], education: ["degree", "school", "start", "end"] };
  const monthOut = (v) => { const m = String(v || "").match(/^(\d{4})-(\d{2})$/); return m ? `${m[2]}/${m[1]}` : v || ""; };
  const monthIn = (v) => {
    const s = v.trim(); const m = s.match(/^(\d{1,2})[/.-](\d{4})$/);
    return m ? `${m[2]}-${m[1].padStart(2, "0")}` : s;
  };
  function history() {
    const box = el("div", { className: "history" });
    const draw = () => box.replaceChildren(...["experience", "education"].map((kind) => el("fieldset", { className: "records" },
      el("legend", {}, t(`profile.${kind}`)),
      ...records[kind].map((r, i) => el("div", { className: "record" },
        ...REC[kind].map((f) => {
          const isDate = f === "start" || f === "end";
          const box = f === "description" ? textarea({ rows: 3, value: r[f] || "", maxLength: 20000 })
            : input({ value: isDate ? monthOut(r[f]) : r[f] || "", maxLength: 2000, placeholder: isDate ? t("profile.month_hint") : "" });
          box.addEventListener("input", () => { r[f] = isDate ? monthIn(box.value) : box.value; });
          return field(t(`profile.rec.${f}`) + (f === "end" && kind === "experience" ? ` (${t("profile.rec.end_hint")})` : ""), box);
        }),
        el("div", { className: "actions left" }, button(t("profile.rec.remove"), () => { records[kind].splice(i, 1); draw(); }, "btn btn-small")))),
      el("div", { className: "actions left" }, button(t(`profile.rec.add_${kind}`), () => { records[kind].push({}); draw(); }, "btn")))));
    draw();
    return compact ? null : el("div", {}, box, el("p", { className: "hint" }, t("profile.history_hint")));
  }

  function read() {
    const out = { ...data };
    for (const f of TEXT_FIELDS) out[f] = inputs[f].value.trim();
    out.target_titles = splitList(inputs.target_titles.value, true);
    out.skills = splitList(inputs.skills.value, true);
    out.certifications = splitList(inputs.certifications.value);
    out.links = splitList(inputs.links.value);
    out.languages = textToLangs(inputs.languages.value);
    out.salary_period = inputs.salary_period.value;
    out.work_types = inputs.work.filter((b) => b.checked).map((b) => b.value);
    if (!compact) { out.headline = inputs.headline.value.trim(); out.summary = inputs.summary.value.trim(); }
    for (const kind of ["experience", "education"]) {   // rows left empty are dropped
      out[kind] = records[kind].map((r) => Object.fromEntries(Object.entries(r).map(([k, v]) => [k, String(v ?? "").trim()])))
        .filter((r) => Object.values(r).some(Boolean));
    }
    return out;
  }

  function importBar() {
    const li = el("input", { type: "file", accept: ".zip", className: "visually-hidden", id: "li-file" });
    const ep = el("input", { type: "file", accept: ".xml,.pdf", className: "visually-hidden", id: "ep-file" });
    li.addEventListener("change", () => li.files[0] && importFile("linkedin", li.files[0]));
    ep.addEventListener("change", () => ep.files[0] && importFile("europass", ep.files[0]));
    // "Read my CV": the AI reads it; the user picks field by field what goes into the form.
    const cvFile = el("input", { type: "file", accept: ".pdf,.docx", className: "visually-hidden", id: "cv-file" });
    const cvProgress = el("div", { className: "ai-progress" });
    cvFile.addEventListener("change", async () => {
      const f = cvFile.files[0];
      cvFile.value = "";
      if (!f) return;
      data = read();  // keep what was typed
      try {
        const res = await readCv(f, cvProgress);
        const merged = res && await cvApplyDialog(res, data);
        if (merged) { data = merged; draw(); toast(t("profile.import_applied")); }
      } catch (err) {
        toast(err.message, "error");
      }
    });
    return el("div", { className: "import-bar" },
      el("p", { className: "hint" }, t("profile.import_text")),
      el("div", { className: "actions left" },
        el("label", { for: "li-file", className: "btn" }, t("profile.import_linkedin")), li,
        el("label", { for: "ep-file", className: "btn" }, t("profile.import_europass")), ep,
        el("label", { for: "cv-file", className: "btn" }, t("profile.import_cv")), cvFile),
      cvProgress,
      el("details", { className: "help" }, el("summary", {}, t("profile.import_how")), el("p", {}, t("profile.import_linkedin_how")),
        el("p", {}, t("profile.import_europass_how"))));
  }

  async function importFile(kind, file) {
    data = read(); // keep what was typed
    try {
      const b64 = await readFile(file, true);
      const res = await api(`import/${kind}`, { data: b64 });
      const found = res.profile || {};
      const keys = Object.keys(found);
      if (!keys.length) return toast(t("profile.import_nothing"), "error");
      const apps = res.applications || [];
      const alsoApps = apps.length ? el("input", { type: "checkbox", checked: true }) : null;
      const choice = await dialog(t("profile.import_found"), (close) => el("div", {},
        el("ul", {}, keys.map((k) => el("li", {}, t(`profile.${k}`), ": ", summary(found[k])))),
        alsoApps ? el("label", { className: "option" }, alsoApps, " ", t("profile.import_linkedin_apps", { n: apps.length })) : null,
        el("p", { className: "hint" }, t("profile.import_merge_hint")),
        el("div", { className: "actions" }, button(t("common.cancel"), () => close(null), "btn"),
          button(t("profile.import_fill_empty"), () => close("empty"), "btn"),
          button(t("profile.import_replace"), () => close("replace"), "btn btn-primary"))));
      if (!choice) return;
      for (const k of keys) {
        const empty = data[k] === undefined || data[k] === "" || (Array.isArray(data[k]) && !data[k].length);
        if (choice === "replace" || empty) data[k] = found[k];
      }
      if (alsoApps?.checked) {
        const r = await api("import/linkedin/applications", { data: b64 });
        toast(t("import.done", { imported: r.imported, skipped: r.skipped }));
      }
      draw();
      toast(t("profile.import_applied"));
    } catch (err) {
      toast(err.message, "error");
    }
  }

  const summary = (v) => Array.isArray(v) ? (typeof v[0] === "object" ? t("profile.n_entries", { n: v.length }) : v.slice(0, 6).join(", ") + (v.length > 6 ? "…" : "")) : String(v).slice(0, 80);

  draw();
  // For saving: "from" more than "to" (a typo such as 12000 for 1200) was saved without a word. Reading
  // a CV keeps what was typed through read() above, without this check.
  function readChecked() {
    const out = read();
    const from = firstAmount(out.salary_min || ""), to = firstAmount(out.salary_max || "");
    if (from !== null && to !== null && from > to) {
      inputs.salary_max.focus();
      throw new Error(t("profile.salary_order", { from: out.salary_min, to: out.salary_max }));
    }
    return out;
  }
  return { node, read: readChecked };
}

export function goalsForm() {
  const rows = [
    { name: t("goals.default.applications"), target: 10, counts: "applications", unit: "" },
    { name: t("goals.default.networking"), target: 3, counts: "manual", unit: "" },
    { name: t("goals.default.study"), target: 6, counts: "manual", unit: "h" },
  ].map((g) => ({ g, on: el("input", { type: "checkbox", checked: true }), target: input({ type: "number", min: 1, max: 1000, value: g.target, className: "short" }) }));
  const node = el("div", { className: "goal-rows" }, el("p", { className: "hint" }, t("goals.setup_hint")),
    rows.map((r) => el("div", { className: "row" }, el("label", { className: "option inline" }, r.on, " ", r.g.name),
      el("label", { className: "inline" }, t("goals.target_per_week"), " ", r.target, r.g.unit ? ` ${r.g.unit}` : ""))));
  return { node, read: () => rows.filter((r) => r.on.checked).map((r, i) => ({ ...r.g, target: Number(r.target.value) || r.g.target, sort: i })) };
}

export async function renderProfile(page) {
  const [profile, settings] = await Promise.all([api("profile"), api("settings")]);
  const pf = profileForm(profile);
  const save = button(t("common.save"), () => busy(save, async () => { await api("profile", pf.read(), "PUT"); toast(t("common.saved")); }), "btn btn-primary");
  const db = dealbreakersForm(settings.dealbreakers);
  const saveDb = button(t("common.save"), () => busy(saveDb, async () => {
    await api("settings", { dealbreakers: db.read() }, "PUT"); toast(t("common.saved"));
  }), "btn btn-primary");
  page.replaceChildren(el("section", { className: "panel" },
    el("h1", {}, t("profile.title")), el("p", { className: "hint" }, t("profile.text")), pf.node, el("div", { className: "actions" }, save)),
  el("section", { className: "panel", id: "dealbreakers" }, el("h2", {}, t("db.title")), el("p", { className: "hint" }, t("db.text")),
    db.node, el("div", { className: "actions" }, saveDb)));
}
