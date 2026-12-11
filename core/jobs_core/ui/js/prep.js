// SPDX-License-Identifier: AGPL-3.0-or-later
// Interview prep: jobs coming up with their notes, "tell me about a time" stories (STAR), results with
// numbers, gaps and changes to explain, weak spots to prepare. Gathered by the core's code; the user's
// own words are saved. The AI only puts a story in STAR order from the user's words (see ai/star.py).

import { api, busy, button, el, fmtDate, select, t, toast } from "./core.js";
import { starAi } from "./ai.js";
import { mockPanel } from "./mock.js";

const STAR = ["situation", "task", "action", "result"];
let QUESTION_KEYS = {};  // the fixed questions (the rest are the user's own)
const ym = (d) => (d && d.length >= 7 ? `${d.slice(5, 7)}/${d.slice(0, 4)}` : d || "");

// A textarea with its own Save button; onSave(text) stores it.
function answerBox(id, value, label, onSave) {
  const box = el("textarea", { id, rows: 2, maxLength: 1500, value: value || "" });
  const save = button(t("common.save"), () => busy(save, async () => { await onSave(box.value.trim()); toast(t("common.saved")); }), "btn btn-small");
  return el("div", { className: "prep-answer" }, el("label", { for: id }, label), box, el("div", { className: "actions left" }, save));
}

const list = (title, items, fmt = (x) => x) => (items?.length ? el("div", {}, el("h4", {}, title), el("ul", {}, items.map((x) => el("li", {}, fmt(x))))) : null);

function jobCard(j) {
  return el("article", { className: "card prep-job" },
    el("a", { href: `#/job/${j.id}`, className: "card-title" }, j.name || t("leads.untitled")),
    el("p", {}, t(`stage.${j.stage}`), j.next_step ? ` · ${j.next_step}${j.next_step_date ? " " + fmtDate(j.next_step_date) : ""}` : "",
      " · ", t(`fit.verdict.${j.verdict}`)),
    el("details", { className: "help" }, el("summary", {}, t("prep.job.notes")),
      list(t("ai.prep.examples"), j.examples_for), list(t("ai.prep.brush_up"), j.brush_up), list(t("ai.prep.company"), j.company),
      list(t("prep.job.process"), j.interview_process), list(t("ai.notes.ask"), j.ask, (q) => t(`ai.ask.${q}`))));
}

function storyView(s, edit, remove) {
  const q = s.question in QUESTION_KEYS ? t(`prep.q.${s.question}`) : s.question;
  return el("li", { className: "prep-story" }, el("p", {}, el("strong", {}, q)),
    STAR.some((k) => s[k]) ? el("dl", {}, STAR.filter((k) => s[k]).map((k) => [el("dt", {}, t(`prep.star.${k}`)), el("dd", {}, s[k])]))
      : el("p", {}, s.notes),
    el("div", { className: "actions left" }, button(t("prep.story.edit"), () => edit(s), "btn btn-small"),
      button(t("common.delete"), () => remove(s), "btn btn-small")));
}
// The story editor: question, the user's words, then the four STAR parts (AI can draft them from the words).
function storyEditor(data, story, hasAi, done) {
  const own = !(story.question in QUESTION_KEYS) && story.question;
  const qSel = select([...data.questions.map((q) => [q, t(`prep.q.${q}`)]), ["own", t("prep.q.own")]], own ? "own" : story.question || "problem", { id: "st-q" });
  const qOwn = el("input", { type: "text", id: "st-own", maxLength: 200, value: own || "", hidden: !own, "aria-label": t("prep.q.own") });
  qSel.addEventListener("change", () => { qOwn.hidden = qSel.value !== "own"; });
  const base = select([["", t("prep.story.no_base")], ...data.results.map((r) => [r, r])], story.base || "", { id: "st-base" });
  const notes = el("textarea", { id: "st-notes", rows: 4, maxLength: 1500, value: story.notes || "", placeholder: t("prep.story.notes_eg") });
  const parts = Object.fromEntries(STAR.map((k) => [k, el("textarea", { id: `st-${k}`, rows: 2, maxLength: 800, value: story[k] || "" })]));
  const progress = el("div", { className: "ai-progress" });
  const warn = el("div", { "aria-live": "polite" });
  const question = () => (qSel.value === "own" ? qOwn.value.trim() : qSel.value);
  const draft = hasAi ? button(t("prep.story.draft"), () => busy(draft, async () => {
    const res = await starAi({ question: question(), base: base.value, notes: notes.value }, progress);
    if (!res) return;
    for (const k of STAR) if (res.star[k]) parts[k].value = res.star[k];
    // Nothing usable came back: say so (it said "the AI's draft is in the boxes" with the boxes empty).
    const filled = STAR.some((k) => res.star[k]);
    warn.replaceChildren(el("p", { className: filled ? "hint" : "warn" }, t(filled ? "prep.story.drafted" : "prep.story.nothing")),
      ...res.dropped.map((d) => el("p", { className: "warn" }, t("prep.story.dropped", { part: t(`prep.star.${d.part}`), reason: t(`prep.reason.${d.reason}`) }))));
  }), "btn") : null;
  const save = button(t("common.save"), () => busy(save, async () => {
    await api("prep/story", { id: story.id, question: question(), base: base.value, notes: notes.value,
      ...Object.fromEntries(STAR.map((k) => [k, parts[k].value])) }, "PUT");
    toast(t("common.saved")); done(true);
  }), "btn btn-primary");
  return el("div", { className: "panel prep-editor" },
    el("label", { for: "st-q" }, t("prep.story.question")), qSel, qOwn,
    el("label", { for: "st-base" }, t("prep.story.base")), base,
    el("label", { for: "st-notes" }, t("prep.story.notes")), notes,
    el("p", { className: "hint" }, t(hasAi ? "prep.story.ai_hint" : "prep.story.no_ai")),
    draft ? el("div", { className: "actions left" }, draft) : null, progress, warn,
    STAR.map((k) => el("div", { className: "field" }, el("label", { for: `st-${k}` }, t(`prep.star.${k}`), " ",
      el("span", { className: "hint" }, t(`prep.star.${k}_hint`))), parts[k])),
    el("div", { className: "actions" }, button(t("common.cancel"), () => done(false), "btn"), save));
}

export async function renderPrep(page) {
  const [data, ai] = await Promise.all([api("prep"), api("ai")]);
  QUESTION_KEYS = Object.fromEntries(data.questions.map((q) => [q, true]));
  const hasAi = ai.config.provider !== "none";
  const redraw = () => renderPrep(page);
  const editorBox = el("div", {});
  const openEditor = (story) => {
    editorBox.replaceChildren(storyEditor(data, story, hasAi, (saved) => { editorBox.replaceChildren(); if (saved) redraw(); }));
    editorBox.scrollIntoView({ block: "start" });
  };
  const remove = async (s) => { await api(`prep/story/${s.id}`, undefined, "DELETE"); redraw(); };
  const saveGap = async (from, text) => {
    const s = await api("settings");
    const a = { explained_gaps: {}, words: [], ...(s.cv_answers || {}) };
    if (text) a.explained_gaps[from] = text; else delete a.explained_gaps[from];
    await api("settings", { cv_answers: a }, "PUT");
  };
  const saveAnswer = (key) => (text) => api("prep/answer", { key, text }, "PUT");

  page.replaceChildren(
    el("section", { className: "panel" }, el("h1", {}, t("prep.title")), el("p", { className: "hint" }, t("prep.text"))),
    await mockPanel(hasAi),
    el("section", { className: "panel" }, el("h2", {}, t("prep.jobs.title")),
      data.jobs.length ? el("div", { className: "prep-jobs" }, data.jobs.map(jobCard)) : el("p", { className: "muted" }, t("prep.jobs.none"))),
    el("section", { className: "panel" }, el("h2", {}, t("prep.stories.title")), el("p", { className: "hint" }, t("prep.stories.text")),
      el("div", { className: "actions left" }, button(t("prep.story.new"), () => openEditor({}), "btn btn-primary")), editorBox,
      data.stories.length ? el("ul", { className: "prep-stories" }, data.stories.map((s) => storyView(s, openEditor, remove)))
        : el("p", { className: "muted" }, t("prep.stories.none"))),
    el("section", { className: "panel" }, el("h2", {}, t("prep.results.title")), el("p", { className: "hint" }, t("prep.results.text")),
      data.results.length ? el("ul", { className: "prep-results" }, data.results.map((r) => el("li", {}, r, " ",
        button(t("prep.results.story"), () => openEditor({ question: "improve", base: r }), "btn btn-tiny"))))
        : el("p", { className: "muted" }, t(data.has_cv ? "prep.results.none" : "prep.results.no_cv"))),
    el("section", { className: "panel" }, el("h2", {}, t("prep.gaps.title")), el("p", { className: "hint" }, t("prep.gaps.tip")),
      !data.gaps.length && !data.change ? el("p", { className: "muted" }, t("prep.gaps.none")) : null,
      data.gaps.map((g, i) => answerBox(`gap-${i}`, g.text, t("prep.gaps.gap", { from: ym(g.from), to: ym(g.to), n: g.months ?? "" }), (x) => saveGap(g.from, x))),
      data.change ? answerBox("chg", data.change.text, t("prep.gaps.change", { from: data.change.from, to: data.change.to }), saveAnswer("change:field")) : null),
    el("section", { className: "panel", id: "bank" }, el("h2", {}, t("prep.bank.title")), el("p", { className: "hint" }, t("prep.bank.text")),
      data.bank.map((b) => el("div", { className: "prep-bank" },
        answerBox(`bank-${b.id}`, b.answer || b.suggested, t(`prep.bank.q.${b.id}`), saveAnswer(`bank:${b.id}`)),
        !b.answer && b.suggested ? el("p", { className: "hint" }, t("prep.bank.suggested")) : null))),
    el("section", { className: "panel" }, el("h2", {}, t("prep.weak.title")), el("p", { className: "hint" }, t("prep.weak.text")),
      data.weak_spots.length ? data.weak_spots.map((w, i) => el("div", { className: "prep-weak" },
        el("p", {}, el("strong", {}, w.text), " ", el("span", { className: "hint" }, t("prep.weak.asked", { n: w.jobs.length }), " ",
          w.jobs.slice(0, 4).map((j, k) => [k ? ", " : "", el("a", { href: `#/job/${j.id}` }, j.name)]))),
        answerBox(`weak-${i}`, w.answer, t("prep.weak.answer"), saveAnswer(`weak:${w.key}`))))
        : el("p", { className: "muted" }, t("prep.weak.none"))));
}
