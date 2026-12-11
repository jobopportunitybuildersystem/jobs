// SPDX-License-Identifier: AGPL-3.0-or-later
// The user's CV: their CV preferences (the playbook's fixed questions) and choosing, field by
// field, what a CV reading puts into the profile. Nothing changes until the user applies it.

import { api, busy, button, dialog, el, readFile, select, t, toast } from "./core.js";

export const CV_PERSONAL = ["photo", "birth_date", "nationality", "driving_licence", "city"];
// Starting suggestions per country; the user decides. Photo, date of birth and nationality start
// off everywhere: recruiting software often can't read photos, and they invite bias.
const PERSONAL_DEFAULTS = { pt: ["driving_licence", "city"], eu: ["driving_licence", "city"], uk: ["city"], us: ["city"] };

export function defaultCvPrefs() {
  return { country: "pt", pages: 0, language: document.documentElement.lang === "pt-PT" ? "pt" : "en",
    personal: [...PERSONAL_DEFAULTS.pt] };
}

// The four questions. Returns { node, read }.
export function cvPrefsForm(prefs) {
  const p = prefs || defaultCvPrefs();
  const country = select(["pt", "eu", "uk", "us"].map((v) => [v, t(`cv.country.${v}`)]), p.country, { id: "cv-country" });
  const pages = select([[0, t("cv.pages.auto")], [1, t("cv.pages.one")], [2, t("cv.pages.two")]].map(([v, l]) => [String(v), l]),
    String(p.pages), { id: "cv-pages" });
  const language = select(["pt", "en", "both"].map((v) => [v, t(`cv.language.${v}`)]), p.language, { id: "cv-lang" });
  let touched = false;
  const boxes = CV_PERSONAL.map((k) => {
    const box = el("input", { type: "checkbox", checked: p.personal.includes(k), on: { change: () => { touched = true; } } });
    return [k, box];
  });
  // Until the user ticks something themselves, the country sets the starting choices.
  country.addEventListener("change", () => {
    if (touched) return;
    for (const [k, box] of boxes) box.checked = PERSONAL_DEFAULTS[country.value].includes(k);
  });
  const lab = (id, key) => el("label", { for: id }, t(key));
  const node = el("div", { className: "cv-prefs" },
    lab("cv-country", "cv.country.label"), country,
    lab("cv-pages", "cv.pages.label"), pages,
    el("fieldset", {}, el("legend", {}, t("cv.personal.label")),
      boxes.map(([k, box]) => el("label", { className: "option" }, box, " ", t(`cv.personal.${k}`))),
      el("p", { className: "hint" }, t("cv.personal.hint"))),
    lab("cv-lang", "cv.language.label"), language);
  const read = () => ({ country: country.value, pages: Number(pages.value), language: language.value,
    personal: boxes.filter(([, b]) => b.checked).map(([k]) => k) });
  return { node, read };
}

const TEXT = ["name", "email", "phone", "region", "headline", "summary"];
const LISTS = ["skills", "certifications", "links"];
const RECORDS = ["languages", "experience", "education"];
const ym = (d) => (d && d.length >= 7 ? `${d.slice(5, 7)}/${d.slice(0, 4)}` : d || "");  // mm/yyyy, as the app shows dates
const recordLine = (k, r) => (k === "experience" ? `${r.title} — ${r.company} (${ym(r.start)}–${r.end ? ym(r.end) : t("cv.now")})`
  : k === "education" ? `${r.degree}${r.school ? ` — ${r.school}` : ""}` : `${r.name}${r.level ? ` (${r.level})` : ""}`);
const empty = (v) => v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length);

// What a CV reading found, to choose from. Resolves to the new profile (current + chosen) or null.
export async function cvApplyDialog(res, current) {
  const found = res.profile || {};
  const picks = [];   // functions that apply one choice to the profile
  const rows = [];
  for (const k of TEXT) {
    const v = found[k];
    if (empty(v) || v === current[k]) continue;
    if (empty(current[k])) {
      const box = el("input", { type: "checkbox", checked: true });
      picks.push((p) => { if (box.checked) p[k] = v; });
      rows.push(el("label", { className: "option cv-row" }, box, " ", el("strong", {}, t(`profile.${k}`)), ": ", v));
    } else {
      const name = `cv-${k}`;
      const keep = el("input", { type: "radio", name, checked: true });
      const use = el("input", { type: "radio", name });
      picks.push((p) => { if (use.checked) p[k] = v; });
      rows.push(el("fieldset", { className: "cv-row" }, el("legend", {}, t(`profile.${k}`)),
        el("label", { className: "option" }, keep, " ", t("cv.keep_yours"), ": ", current[k]),
        el("label", { className: "option" }, use, " ", t("cv.use_cv"), ": ", v)));
    }
  }
  for (const k of LISTS) {
    const have = (current[k] || []).map((x) => x.toLowerCase());
    const add = (found[k] || []).filter((x) => !have.includes(x.toLowerCase()));
    if (!add.length) continue;
    const box = el("input", { type: "checkbox", checked: true });
    picks.push((p) => { if (box.checked) p[k] = [...(p[k] || []), ...add]; });
    rows.push(el("label", { className: "option cv-row" }, box, " ", el("strong", {}, t(`profile.${k}`)), ": ",
      t("cv.add_items", { n: add.length }), " ", add.join(", ")));
  }
  for (const k of RECORDS) {
    const list = found[k] || [];
    if (!list.length) continue;
    const has = (current[k] || []).length;
    const box = el("input", { type: "checkbox", checked: !has });
    picks.push((p) => { if (box.checked) p[k] = list; });
    rows.push(el("div", { className: "cv-row" }, el("label", { className: "option" }, box, " ", el("strong", {}, t(`profile.${k}`)), ": ",
      has ? t("cv.replace_records", { have: has, n: list.length }) : t("cv.add_records", { n: list.length })),
      el("ul", { className: "cv-records" }, list.map((r) => el("li", {}, recordLine(k, r))))));
  }
  // Suggested skills: only used when ticked; the ones left unticked are never suggested again.
  const sugg = (res.suggested_skills || []).map((s) => [s, el("input", { type: "checkbox" })]);
  const notes = res.notes || { achievements: [], gaps: [] };
  const removed = res.removed || [];

  // With no AI set up, only the app's own code read the CV (contacts and links): it said "What the AI found".
  const byCode = !!res.code_only;
  const nothing = !rows.length && !sugg.length;  // only Close then: "Put the ticked ones…" did nothing
  const ok = await dialog(t(byCode ? "cv.found_title_code" : "cv.found_title"), (close) => el("div", { className: "cv-apply" },
    res.code_only ? el("p", { className: "warn" }, t("cv.code_only")) : null,
    res.cut ? el("p", { className: "warn" }, t("cv.cut")) : null,
    rows.length ? el("div", {}, ...rows) : el("p", {}, t(byCode ? "cv.nothing_new_code" : "cv.nothing_new")),
    sugg.length ? el("div", { className: "cv-row" }, el("h3", {}, t("cv.suggested_title")), el("p", { className: "hint" }, t("cv.suggested_hint")),
      sugg.map(([s, box]) => el("label", { className: "option" }, box, " ", s.text, " ", el("span", { className: "quote" }, `“${s.quote}”`)))) : null,
    notes.achievements.length || notes.gaps.length ? el("details", { className: "help" }, el("summary", {}, t("cv.notes_title")),
      el("p", { className: "hint" }, t("cv.notes_hint")),
      notes.achievements.length ? el("ul", {}, notes.achievements.map((a) => el("li", {}, a))) : null,
      notes.gaps.map((g) => el("p", { className: "warn" }, g.to ? t("cv.gap", { from: ym(g.from), to: ym(g.to), n: g.months })
        : t("cv.gap_now", { from: ym(g.from), n: g.months })))) : null,
    removed.length ? el("details", { className: "help" }, el("summary", {}, t("cv.removed_title", { n: removed.length })),
      el("p", { className: "hint" }, t("cv.removed_hint")), el("ul", {}, removed.map((r) => el("li", {}, r.value)))) : null,
    el("div", { className: "actions" }, nothing ? button(t("common.close"), () => close(false), "btn btn-primary") : [
      button(t("common.cancel"), () => close(false), "btn"), button(t("cv.apply"), () => close(true), "btn btn-primary")])));
  if (!ok) return null;
  const out = JSON.parse(JSON.stringify(current));
  for (const pick of picks) pick(out);
  const chosen = sugg.filter(([, b]) => b.checked).map(([s]) => s.text);
  if (chosen.length) out.skills = [...(out.skills || []), ...chosen];
  const rejected = sugg.filter(([, b]) => !b.checked).map(([s]) => s.text);
  if (rejected.length) {
    const settings = await api("settings");
    const all = [...new Set([...(settings.cv_rejected_skills || []), ...rejected])].slice(-300);
    await api("settings", { cv_rejected_skills: all }, "PUT");
  }
  return out;
}

// -- the CV page: your CV file, your CV preferences, the honest review -------------------------------

const ICON = { true: "✓", false: "✗" };

// One line of the review, in plain words, with what the user can do about it right there.
function checkView(c, ctx) {
  const parts = [el("span", { className: `cv-mark ${c.ok ? "ok" : c.level}`, "aria-hidden": "true" }, ICON[c.ok]),
    el("strong", {}, t(`cv.check.${c.id}.title`)), c.ok ? null : el("span", { className: "tag" }, t(`cv.level.${c.level}`))];
  const body = [];
  if (!c.ok) {
    if (c.id === "too_long") body.push(t("cv.check.too_long.text", { pages: c.pages, limit: c.limit }) + (c.estimated ? " " + t("cv.check.too_long.estimated") : ""));
    else if (c.id === "no_target") body.push(t("cv.check.no_target.text", { targets: c.targets.join(", ") }));
    else if (c.id === "no_history") body.push(t("cv.check.no_history.text"));
    else if (c.id === "dates_wrong") body.push(t("cv.check.dates_wrong.text"), el("ul", {}, c.jobs.map((j) => el("li", {}, j))));
    else if (c.id === "dates_mixed") body.push(t("cv.check.dates_mixed.text", { styles: c.styles.join(", ") }));
    else if (c.id === "contact") body.push(t("cv.check.contact.text", { missing: c.missing.map((k) => t(`profile.${k}`)).join(", ") }));
    else if (c.id === "language") body.push(t("cv.check.language.text", { cv: t(`cv.language.${c.cv}`), want: t(`cv.language.${c.want}`) }));
    else if (c.id === "personal_extra") body.push(t("cv.check.personal_extra.text", { items: c.items.map((k) => t(`cv.personal.${k}`)).join(", ") }));
    else if (c.id === "personal_missing") body.push(t("cv.check.personal_missing.text", { items: c.items.map((k) => t(`cv.personal.${k}`)).join(", ") }));
    else if (c.id === "walls") body.push(t("cv.check.walls.text"), el("ul", {}, c.examples.map((x) => el("li", { className: "quote" }, x))));
    else if (c.id === "typos") {
      body.push(t("cv.check.typos.text"), el("ul", {}, c.words.map((w) => el("li", {}, el("s", {}, w.word), " → ", el("strong", {}, w.fix), " ",
        button(t("cv.check.typos.right"), () => ctx.answer((a) => { a.words = [...new Set([...(a.words || []), w.word])]; }), "btn btn-small")))));
    } else if (c.id === "gaps") {
      body.push(t("cv.check.gaps.text"), ...c.gaps.map((g) => {
        const what = el("input", { type: "text", maxLength: 120, placeholder: t("cv.check.gaps.placeholder"), "aria-label": t("cv.check.gaps.placeholder") });
        return el("div", { className: "cv-gap" },
          el("p", {}, g.to ? t("cv.gap", { from: ym(g.from), to: ym(g.to), n: g.months }) : t("cv.gap_now", { from: ym(g.from), n: g.months })),
          el("div", { className: "actions left" }, what, button(t("common.save"), () => {
            if (!what.value.trim()) return;
            ctx.answer((a) => { a.explained_gaps = { ...(a.explained_gaps || {}), [g.from]: what.value.trim() }; });
          }, "btn btn-small")));
      }));
    } else if (c.id === "results") {
      const out = el("div", {});
      body.push(t("cv.check.results.text", { n: c.with_numbers, total: c.total }), el("ul", {}, c.examples.map((x) => el("li", { className: "quote" }, x))),
        el("div", { className: "actions left" }, button(t("cv.check.results.ai"), (ev) => ctx.rewrite(ev.target, c.examples, out), "btn")), out);
    } else if (c.id === "missing_must") {
      body.push(t("cv.check.missing_must.text"), el("ul", {}, c.items.map((x) => el("li", {}, x.text, " ", el("span", { className: "quote" }, `“${x.quote}”`)))),
        c.nice.length ? el("p", { className: "hint" }, t("cv.check.missing_must.nice", { items: c.nice.join(", ") })) : null);
    } else body.push(t(`cv.check.${c.id}.text`));
  }
  return el("li", { className: `cv-check ${c.ok ? "ok" : c.level}` }, el("p", {}, ...parts), ...body.map((b) => (typeof b === "string" ? el("p", {}, b) : b)));
}

export function reviewView(r, ctx) {
  const byId = Object.fromEntries(r.checks.map((c) => [c.id, c]));
  const failed = r.checks.filter((c) => !c.ok);
  const passed = r.checks.filter((c) => c.ok);
  return el("div", { className: "cv-review" },
    r.partial ? el("p", { className: "warn" }, t("cv.review.partial")) : null,
    el("p", { className: `verdict ${r.verdict === "ready" ? "good" : r.verdict === "needs_work" ? "usable" : "unreliable"}` },
      el("strong", {}, t(`cv.verdict.${r.verdict}`)), " ", t(`cv.verdict.${r.verdict}_text`)),
    r.top.length ? el("div", {}, el("h3", {}, t("cv.top_title")), el("ol", { className: "cv-checks" }, r.top.map((id) => checkView(byId[id], ctx)))) : null,
    failed.length > r.top.length ? el("div", {}, el("h3", {}, t("cv.more_title")),
      el("ul", { className: "cv-checks" }, failed.filter((c) => !r.top.includes(c.id)).map((c) => checkView(c, ctx)))) : null,
    passed.length ? el("details", { className: "help" }, el("summary", {}, t("cv.passed_title", { n: passed.length })),
      el("ul", { className: "cv-checks" }, passed.map((c) => checkView(c, ctx)))) : null);
}

// The CV page. ai: { readCv, rewriteLines, cvPrompt, translateLines } from ai.js (kept apart so cv.js has no circular imports).
export async function renderCvPage(page, ai) {
  const [status, settings, apps] = await Promise.all([api("cv"), api("settings"), api("applications")]);
  const prefs = cvPrefsForm(settings.cv_prefs);
  const progress = el("div", { className: "ai-progress" });
  const reviewBox = el("div", { "aria-live": "polite" });
  const file = el("input", { type: "file", accept: ".pdf,.docx", className: "visually-hidden", id: "cvp-file" });
  file.addEventListener("change", async () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    try {
      const res = await ai.readCv(f, progress);
      const merged = res && await cvApplyDialog(res, await api("profile"));
      if (merged) await api("profile", merged, "PUT");
      // Redraw the CV page only if it's still the page shown (after going Home meanwhile, the CV page
      // was drawn under "Home").
      if (res && location.hash.startsWith("#/cv")) renderCvPage(page, ai);
    } catch (err) { toast(err.message, "error"); }
  });
  const jobs = select([["", t("cv.review.general")], ...apps.filter((a) => a.company || a.role)
    .map((a) => [String(a.id), `${a.role || ""}${a.role && a.company ? " — " : ""}${a.company || ""}`])], "", { id: "cv-job" });
  const run = async () => {
    try {
      const r = await api("cv/review", jobs.value ? { application_id: Number(jobs.value) } : {});
      reviewBox.replaceChildren(reviewView(r, ctx));
    } catch (err) {
      // The job's ad isn't read yet: the general review, and a way to the job to read it (the whole
      // review disappeared behind one line, with nothing saying where to read the ad).
      if (err.status === 409 && jobs.value) {
        const r = await api("cv/review", {});
        reviewBox.replaceChildren(el("p", { className: "warn" }, t("cv.review.ad_not_read"), " ",
          el("a", { href: `#/job/${jobs.value}` }, t("cv.review.open_job"))), reviewView(r, ctx));
      } else reviewBox.replaceChildren(el("p", { className: "warn" }, err.message));
    }
  };
  const ctx = {
    answer: async (change) => {
      const s = await api("settings");
      const a = { explained_gaps: {}, words: [], ...(s.cv_answers || {}) };
      change(a);
      await api("settings", { cv_answers: a }, "PUT");
      run();
    },
    rewrite: (btn, lines, out) => busy(btn, async () => {
      const res = await ai.rewriteLines(lines, out);
      if (!res) return;
      out.replaceChildren(el("p", { className: "hint" }, t("cv.check.results.ai_hint")),
        el("ul", {}, res.lines.map((x) => el("li", {}, el("span", { className: "quote" }, x.original), " → ",
          x.line ? el("strong", {}, x.line) : el("em", {}, t({ same: "cv.check.results.same", too_long: "cv.check.results.too_long", lost_fact: "cv.check.results.lost_fact" }[x.dropped] || "cv.check.results.dropped"))))));
    }),
  };
  const savePrefs = button(t("common.save"), () => busy(savePrefs, async () => {
    await api("settings", { cv_prefs: prefs.read() }, "PUT"); toast(t("common.saved")); if (status.has_cv) run();
  }), "btn btn-primary");
  page.replaceChildren(el("section", { className: "panel" }, el("h1", {}, t("cv.page.title")),
    el("p", {}, status.has_cv ? t("cv.page.have", { file: status.file, day: (status.at || "").slice(0, 10).split("-").reverse().join("/") }) : t("cv.page.none")),
    el("div", { className: "actions left" }, el("label", { for: "cvp-file", className: "btn btn-primary" }, t(status.has_cv ? "cv.page.read_new" : "profile.import_cv")), file),
    progress),
  el("section", { className: "panel" }, el("h2", {}, t("cv.prefs.title")), prefs.node, el("div", { className: "actions" }, savePrefs)),
  el("section", { className: "panel" }, el("h2", {}, t("cv.review.title")), el("p", { className: "hint" }, t("cv.review.text")),
    status.has_cv ? el("div", {}, el("label", { for: "cv-job" }, t("cv.review.against")), jobs,
      el("div", { className: "actions left" }, button(t("cv.review.run"), (ev) => busy(ev.target, run), "btn btn-primary")), reviewBox)
      : el("p", { className: "muted" }, t("cv.review.need_cv"))),
  buildPanel(apps, ai));
  if (status.has_cv) run();
}

// -- the builder: every item the CV could show, pre-ticked by fixed rules with the reason shown;
// the user changes anything. Files hold only the ticked items. ----------------------------------------------

const TEMPLATES = ["classic", "skills", "europass"];
const whyTag = (w) => (w ? el("span", { className: `why why-${w}` }, t(`cv.why.${w}`)) : null);
const month = (d) => (!d ? t("cv.build.now") : d.length >= 7 ? `${d.slice(5, 7)}/${d.slice(0, 4)}` : d.slice(0, 4));

function tick(item, label, ...extra) {
  const box = el("input", { type: "checkbox", checked: !!item.on, on: { change: () => { item.on = box.checked; } } });
  return el("label", { className: "option" }, box, " ", el("span", {}, label), " ", whyTag(item.why), ...extra);
}

function group(title, items, label, hint) {
  if (!items?.length) return null;
  return el("fieldset", { className: "cv-group" }, el("legend", {}, title), hint ? el("p", { className: "hint" }, hint) : null,
    items.map((x) => tick(x, label(x))));
}

function buildPanel(apps, ai) {
  const box = el("div", { "aria-live": "polite" });
  const jobs = select([["", t("cv.review.general")], ...apps.filter((a) => a.company || a.role)
    .map((a) => [String(a.id), `${a.role || ""}${a.role && a.company ? " — " : ""}${a.company || ""}`])], "", { id: "cv-build-job" });
  const load = async () => {
    try {
      const m = await api(`cv/build${jobs.value ? `?application_id=${jobs.value}` : ""}`);
      box.replaceChildren(builder(m, ai));
    } catch (err) { box.replaceChildren(el("p", { className: "warn" }, err.message)); }
  };
  jobs.addEventListener("change", load);
  load();
  return el("section", { className: "panel", id: "cv-build" }, el("h2", {}, t("cv.build.title")),
    el("p", { className: "hint" }, t("cv.build.text")),
    el("label", { for: "cv-build-job" }, t("cv.build.for")), jobs, box);
}

function builder(m, ai) {
  if (!m.name) return el("p", { className: "warn" }, t("cv.build.no_name"));
  let template = m.chosen_template || m.recommended.template;
  const cards = el("div", { className: "cv-templates", role: "radiogroup", "aria-label": t("cv.build.template") },
    TEMPLATES.map((k) => el("label", { className: "cv-template" },
      el("input", { type: "radio", name: "cv-tpl", value: k, checked: k === template, on: { change: () => { template = k; } } }),
      el("strong", {}, t(`cv.tpl.${k}.name`)), " ",
      k === m.recommended.template ? el("span", { className: "badge" }, t("cv.build.recommended")) : null,
      el("span", { className: "hint" }, t(`cv.tpl.${k}.text`)))));

  // Headline and summary: the user's own words (from the profile and CV), editable here.
  const hl = el("input", { type: "text", id: "cv-hl", value: m.headline.text, maxLength: 160, list: "cv-hl-list", "aria-label": t("cv.build.headline"),
    on: { input: () => { m.headline.text = hl.value; } } });
  const sum = el("textarea", { id: "cv-sum", rows: 4, value: m.summary.text, maxLength: 1500, "aria-label": t("cv.build.summary"),
    on: { input: () => { m.summary.text = sum.value; } } });
  const c = m.contact;
  const contact = ["email", "phone", "city"].map((k) => {
    const i = el("input", { type: "text", id: `cv-c-${k}`, value: c[k] || "", maxLength: 160, on: { input: () => { c[k] = i.value; } } });
    return el("div", { className: "field" }, el("label", { for: `cv-c-${k}` }, t(`cv.build.contact.${k}`)), i);
  });

  // Personal details: only the ones the user's CV preferences allow are ticked; the text is theirs to type.
  const personal = ["birth_date", "nationality", "driving_licence"].map((k) => {
    const item = m.personal[k];
    const i = el("input", { type: "text", maxLength: 80, value: item.text || "", "aria-label": t(`cv.personal.${k}`),
      placeholder: t(`cv.build.personal.${k}_eg`), on: { input: () => { item.text = i.value; } } });
    return tick(item, t(`cv.personal.${k}`), i);
  });
  const photoState = el("span", { className: "hint" }, t(m.has_photo ? "cv.build.photo.have" : "cv.build.photo.none"));
  const photoFile = el("input", { type: "file", accept: ".png,.jpg,.jpeg", className: "visually-hidden", id: "cv-photo" });
  photoFile.addEventListener("change", async () => {
    const f = photoFile.files[0];
    photoFile.value = "";
    if (!f) return;
    try {
      await api("cv/photo", { data: await readFile(f, true) }, "PUT");
      m.has_photo = true;
      photoState.textContent = t("cv.build.photo.have");
    } catch (err) { toast(err.message, "error"); }
  });
  const photo = el("div", {}, tick(m.personal.photo, t("cv.personal.photo")), " ",
    el("label", { for: "cv-photo", className: "btn btn-small" }, t("cv.build.photo.choose")), photoFile, " ", photoState,
    el("p", { className: "hint" }, t("cv.build.photo.hint")));

  const jobsBox = el("fieldset", { className: "cv-group" }, el("legend", {}, t("cv.build.experience")),
    m.experience.map((e) => el("div", { className: "cv-job" },
      tick(e, `${e.title}${e.company ? " — " + e.company : ""} (${month(e.start)} – ${month(e.end)})`),
      el("div", { className: "cv-bullets" }, e.bullets.map((b) => tick(b, b.text))))));

  // Language names inside a Portuguese sentence are lower-case ("em inglês").
  const langName = (k) => (document.documentElement.lang === "pt-PT" ? t(`cv.language.${k}`).toLowerCase() : t(`cv.language.${k}`));
  const lang = select(["pt", "en", "both"].map((v) => [v, t(`cv.language.${v}`)]), m.language, { id: "cv-out-lang" });
  const pdf = el("input", { type: "checkbox", checked: true, id: "cv-out-pdf" });
  const word = el("input", { type: "checkbox", checked: true, id: "cv-out-docx" });
  const out = el("div", { "aria-live": "polite" });
  const make = button(t("cv.build.make"), () => busy(make, async () => {
    const formats = [pdf.checked && "pdf", word.checked && "docx"].filter(Boolean);
    if (!formats.length) { toast(t("cv.build.pick_format"), "error"); return; }
    if (m.personal.photo.on && !m.has_photo) toast(t("cv.build.photo.missing"));
    const res = await api("cv/build/files", { model: m, template, language: lang.value, formats });
    const over = Object.values(res.pages).some((n) => res.limit && n > res.limit);
    out.replaceChildren(...[el("p", { className: "good" }, t("cv.build.saved")),
      el("ul", {}, res.files.map((f) => el("li", {}, el("code", {}, f),
        res.pages[f] ? " · " + t("cv.build.pages", { n: res.pages[f] }) : null))),
      over ? el("p", { className: "warn" }, t("cv.build.too_long", { limit: res.limit })) : null,
      ...res.mixed.map((l) => el("p", { className: "warn" }, t("cv.build.mixed", {
        cv: langName(l), text: langName(res.text_language) })))].filter(Boolean));
  }), "btn btn-primary");

  return el("div", { className: "cv-builder" },
    el("h3", {}, t("cv.build.template")), el("p", { className: "hint" }, t(`cv.rec.${m.recommended.why}`)), cards,
    m.limit ? el("p", { className: "hint" }, t("cv.build.limit", { limit: m.limit })) : null,
    m.can_prompt ? promptBox(m, ai) : null,
    el("h3", {}, t("cv.build.top")),
    el("div", { className: "field" }, el("label", { className: "option" },
      el("input", { type: "checkbox", checked: m.headline.on, on: { change: (ev) => { m.headline.on = ev.target.checked; } } }),
      " ", t("cv.build.headline"), " ", whyTag(m.headline.why)), hl,
      el("datalist", { id: "cv-hl-list" }, m.headline.suggestions.map((x) => el("option", { value: x })))),
    el("div", { className: "field" }, el("label", { className: "option" },
      el("input", { type: "checkbox", checked: m.summary.on, on: { change: (ev) => { m.summary.on = ev.target.checked; } } }),
      " ", t("cv.build.summary"), " ", whyTag(m.summary.why)), sum),
    el("fieldset", { className: "cv-group" }, el("legend", {}, t("cv.build.contact.title")), contact,
      m.contact.links.map((x) => tick(x, x.url))),
    el("fieldset", { className: "cv-group" }, el("legend", {}, t("cv.personal.label")), personal, photo),
    m.experience.length ? jobsBox : null,
    group(t("cv.build.gaps"), m.gaps, (g) => `${month(g.from)} – ${month(g.to)}: ${g.text}`),
    group(t("cv.build.education"), m.education, (e) => [e.degree, e.school].filter(Boolean).join(" — ") + (e.end ? ` (${month(e.end)})` : "")),
    group(t("cv.build.skills"), m.skills, (x) => x.text),
    group(t("cv.build.achievements"), m.achievements, (x) => x.text, t("cv.build.achievements_hint")),
    group(t("cv.build.certifications"), m.certifications, (x) => x.text),
    group(t("cv.build.languages"), m.languages, (x) => [x.name, x.level].filter(Boolean).join(" — ")),
    el("h3", {}, t("cv.build.files")),
    el("div", { className: "cv-prefs" }, el("label", { for: "cv-out-lang" }, t("cv.language.label")), lang),
    m.has_ai ? translateBox(m, ai, lang) : null,
    el("label", { className: "option" }, pdf, " PDF"), el("label", { className: "option" }, word, " Word"),
    el("div", { className: "actions left" }, make), out);
}

// "Translate my lines": the CV's own words in the language of the files (headings were translated,
// the person's lines stayed in the other language). Every line is checked by code; a line that
// fails keeps its wording and is listed. Undo puts the original lines back.
function translateBox(m, ai, lang) {
  const progress = el("div", { className: "ai-progress" });
  const slots = () => [
    [m.headline, "text"], [m.summary, "text"],
    ...m.experience.flatMap((e) => [[e, "title"], ...e.bullets.map((b) => [b, "text"])]),
    ...m.gaps.map((g) => [g, "text"]), ...m.education.map((e) => [e, "degree"]),
    ...m.skills.map((x) => [x, "text"]), ...m.achievements.map((x) => [x, "text"]),
  ].filter(([o, k]) => o && typeof o[k] === "string" && o[k].trim());
  const go = button(t("cv.translate.run"), () => busy(go, async () => {
    // "Both" makes two files from the same lines: the lines can be in one language only.
    if (lang.value === "both") { toast(t("cv.translate.pick"), "error"); return; }
    const to = lang.value;
    const list = slots();
    const res = await ai.translateLines(list.map(([o, k]) => o[k]), to, progress);
    if (!res) return;
    const before = JSON.parse(JSON.stringify(m));
    const kept = [];
    res.lines.forEach((r, i) => { if (r.line) list[i][0][list[i][1]] = r.line; else kept.push(r.original); });
    const holder = go.closest(".cv-builder");
    const next = builder(m, ai);
    const undo = button(t("cv.translate.undo"), () => next.replaceWith(builder(before, ai)), "btn btn-small");
    next.prepend(el("div", { className: "panel-note" },
      el("p", { className: "good" }, t("cv.translate.done", { n: res.lines.length - kept.length, lang: t(`cv.language.${to}`) }), " ", undo),
      kept.length ? el("p", { className: "warn" }, t("cv.translate.kept", { n: kept.length })) : null,
      kept.length ? el("ul", {}, kept.map((x) => el("li", {}, x))) : null));
    holder.replaceWith(next);
  }), "btn");
  return el("div", { className: "cv-translate" }, el("p", { className: "hint" }, t("cv.translate.hint")), go, progress);
}

// "Write my CV from a prompt": capable AIs only. The AI picks from the items above by code and may
// write the headline and summary; the core throws away text with numbers or names not in the user's CV.
function promptBox(m, ai) {
  const wish = el("textarea", { id: "cv-wish", rows: 3, maxLength: 1500, placeholder: t("cv.prompt.eg") });
  const progress = el("div", { className: "ai-progress" });
  const go = button(t("cv.prompt.run"), () => busy(go, async () => {
    if (!wish.value.trim()) { toast(t("cv.prompt.empty"), "error"); return; }
    const res = await ai.cvPrompt(m, wish.value, progress);
    if (!res) return;
    // Replace the builder with the AI's choices; the user still checks and changes everything.
    const holder = go.closest(".cv-builder");
    const next = builder(res.model, ai);
    next.prepend(el("p", { className: "hint" }, t("cv.prompt.done")),
      ...res.dropped.map((d) => el("p", { className: "warn" }, t(`cv.prompt.dropped.${d.what}`, { reason: t(`cv.prompt.reason.${d.reason}`) }))));
    holder.replaceWith(next);
  }), "btn");
  return el("details", { className: "help cv-prompt" }, el("summary", {}, t("cv.prompt.title")),
    el("p", { className: "hint" }, t("cv.prompt.text")),
    el("label", { for: "cv-wish" }, t("cv.prompt.label")), wish, el("div", { className: "actions left" }, go), progress);
}
