// SPDX-License-Identifier: AGPL-3.0-or-later
// Research and people on a job's page: the people met through the job, what the company's own pages say
// (gathered by code; the AI only summarises those pages, and the core checks every fact), and calendar
// files (.ics) that add an event to any calendar app (see people.py, ai/research.py).

import { api, busy, button, dateInput, dialog, el, field, fmtDate, input, t, toast } from "./core.js";
import { researchAi } from "./ai.js";

// -- calendar --------------------------------------------------------------------------------------------

// Opens the event form; saves an .ics file in Downloads. defaults: { title, day, location, notes }.
export async function calendarDialog(defaults = {}) {
  const title = input({ id: "cal-title", value: defaults.title || "", maxLength: 200 });
  const day = dateInput(defaults.day || "", { id: "cal-day" });
  const start = el("input", { type: "time", id: "cal-start", value: defaults.start || "" });
  const minutes = el("input", { type: "number", id: "cal-minutes", min: 5, max: 1440, step: 5, value: defaults.minutes || 60 });
  const where = input({ id: "cal-where", value: defaults.location || "", maxLength: 300 });
  const notes = el("textarea", { id: "cal-notes", rows: 3, maxLength: 2000, value: defaults.notes || "" });
  const msg = el("div", { "aria-live": "polite" });
  await dialog(t("cal.title"), (close) => {
    const save = button(t("cal.save"), () => busy(save, async () => {
      const r = await api("calendar", { title: title.value, day: day.iso(), start: start.value, minutes: Number(minutes.value) || 60,
        location: where.value, notes: notes.value });
      msg.replaceChildren(el("p", { className: "good" }, t("cal.saved")), el("p", {}, el("code", {}, r.file)), el("p", { className: "hint" }, t("cal.open_it")));
      save.remove();
    }), "btn btn-primary");
    return el("div", {}, el("p", { className: "hint" }, t("cal.text")),
      field(t("cal.what"), title), field(t("cal.day") + " " + t("date.format"), day),
      field(t("cal.start"), start, t("cal.start_hint")), field(t("cal.minutes"), minutes),
      field(t("cal.where"), where), field(t("cal.notes"), notes), msg,
      el("div", { className: "actions" }, button(t("common.close"), () => close(true), "btn"), save));
  });
}

// -- contacts --------------------------------------------------------------------------------------------

function contactForm(appId, c, onSaved) {
  const box = {};
  const fields = ["name", "role", "email", "phone", "link"].map((k) => {
    box[k] = input({ id: `contact-${k}`, value: c?.[k] || "", maxLength: 200, type: k === "email" ? "email" : k === "phone" ? "tel" : "text" });
    return field(t(`people.${k}`), box[k]);
  });
  box.notes = el("textarea", { id: "contact-notes", rows: 3, maxLength: 500, value: c?.notes || "" });
  box.last = dateInput(c?.last_contact || "", { id: "contact-last" });
  return dialog(t(c ? "people.edit" : "people.add"), (close) => {
    const save = button(t("common.save"), () => busy(save, async () => {
      const body = { application_id: appId, ...Object.fromEntries(["name", "role", "email", "phone", "link", "notes"].map((k) => [k, box[k].value])),
        last_contact: box.last.iso() };
      await api(c ? `contacts/${c.id}` : "contacts", body, c ? "PUT" : "POST");
      toast(t("common.saved")); close(true); onSaved();
    }), "btn btn-primary");
    return el("div", {}, ...fields, field(t("people.notes"), box.notes), field(t("people.last") + " " + t("date.format"), box.last),
      el("div", { className: "actions" }, button(t("common.cancel"), () => close(false), "btn"), save));
  });
}

function contactsBox(appId, list, redraw) {
  const rows = list.map((c) => {
    const link = /^https?:\/\//.test(c.link) ? el("a", { href: c.link, target: "_blank", rel: "noopener" }, t("people.profile")) : null;
    return el("li", { className: "contact" },
      el("div", {}, el("strong", {}, c.name), c.role ? el("span", { className: "muted" }, " · ", c.role) : null),
      el("div", { className: "muted" }, [c.email ? el("a", { href: `mailto:${c.email}` }, c.email) : null, c.phone ? el("span", {}, c.phone) : null, link,
        c.last_contact ? el("span", {}, t("people.last_on", { date: fmtDate(c.last_contact) })) : null].filter(Boolean).flatMap((x, i) => (i ? [" · ", x] : [x]))),
      c.notes ? el("p", { className: "notes" }, c.notes) : null,
      el("div", { className: "actions left" },
        button(t("people.edit"), () => contactForm(appId, c, redraw), "btn btn-small"),
        button(t("common.delete"), () => busy(null, async () => { await api(`contacts/${c.id}`, undefined, "DELETE"); redraw(); }), "btn btn-small",
          { "aria-label": t("people.delete_named", { name: c.name }) })));
  });
  return el("div", {}, el("h3", {}, t("people.title")), el("p", { className: "hint" }, t("people.text")),
    rows.length ? el("ul", { className: "contacts" }, rows) : el("p", { className: "muted" }, t("people.none")),
    el("div", { className: "actions left" }, button(t("people.add"), () => contactForm(appId, null, redraw), "btn")));
}

// -- company research ------------------------------------------------------------------------------------

// A link only for web addresses (http/https); anything else is shown as text, never clickable.
const webLink = (url) => (!url ? null : /^https?:\/\//i.test(url)
  ? el("a", { href: url, target: "_blank", rel: "noopener" }, url) : el("span", { className: "muted" }, url));
const sourceName = (s) => (s.title === "ad" ? t("research.the_ad") : s.title === "about" ? t("research.about") : s.title || s.url);

function researchBox(appId, data, hasAi, redraw) {
  const r = data.research;
  const site = input({ id: "research-site", value: data.site || "", placeholder: "https://…", type: "url" });
  const progress = el("div", { className: "ai-progress" });
  const gatherB = button(t(r ? "research.gather_again" : "research.gather"), () => busy(gatherB, async () => {
    await api(`applications/${appId}/research`, { website: site.value.trim() }); redraw();
  }), r && hasAi ? "btn" : "btn btn-primary");
  const aiB = hasAi && r?.sources?.length ? button(t("research.summarise"), () => busy(aiB, async () => {
    if (await researchAi(appId, progress)) redraw();
  }), "btn btn-primary") : null;

  const parts = [];
  if (r) {
    parts.push(el("p", { className: "hint" }, t(r.sources.length === 1 ? "research.gathered_one" : "research.gathered", { date: fmtDate(r.at.slice(0, 10)), n: r.sources.length })));
    for (const e of r.errors || []) parts.push(el("p", { className: "warn" }, t(`research.error.${e.where}`, { error: e.error })));
    if (!r.search) parts.push(el("p", { className: "hint" }, t("research.no_search")));
    const sum = r.summary;
    if (sum) {
      const byId = Object.fromEntries(r.sources.map((s) => [s.id, s]));
      parts.push(el("h3", {}, t("research.facts")), el("p", { className: "hint" }, t("research.facts_hint")));
      parts.push(sum.facts.length ? el("ul", { className: "facts" }, sum.facts.map((f) => el("li", {},
        el("span", { className: "tag" }, t(`research.topic.${f.topic}`)), " ", f.text, " ",
        el("details", { className: "inline" }, el("summary", {}, t("research.from", { source: sourceName(byId[f.source] || {}) })),
          el("blockquote", {}, f.quote), webLink(f.url))))) : el("p", { className: "muted" }, t("research.no_facts")));
      if (sum.dropped.length) parts.push(el("p", { className: "warn" }, t("research.dropped", { n: sum.dropped.length })));
    }
    parts.push(el("details", {}, el("summary", {}, t("research.pages", { n: r.sources.length })),
      r.sources.length ? el("ol", { className: "sources-read" }, r.sources.map((s) => el("li", {},
        el("strong", {}, sourceName(s)), s.url ? [" · ", webLink(s.url)] : null,
        el("p", { className: "snippet" }, s.text.slice(0, 600) + (s.text.length > 600 ? "…" : ""))))) : el("p", { className: "muted" }, t("research.nothing"))));
  }
  return el("div", {}, el("h3", {}, t("research.title")), el("p", { className: "hint" }, t(hasAi ? "research.text" : "research.text_no_ai")),
    field(t("research.site"), site, t("research.site_hint")), el("div", { className: "actions left" }, aiB, gatherB), progress, ...parts);
}

export function peoplePanel(appId, hasAi) {
  const section = el("section", { className: "panel people-panel", "aria-labelledby": "people-h" });
  const redraw = () => api(`applications/${appId}/people`).then((d) => section.replaceChildren(
    el("h2", { id: "people-h" }, t("people.panel")), contactsBox(appId, d.contacts, redraw), researchBox(appId, d, hasAi, redraw)))
    .catch((err) => section.replaceChildren(el("p", { className: "warn" }, err.message)));
  redraw();
  return section;
}
