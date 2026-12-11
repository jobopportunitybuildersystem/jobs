// SPDX-License-Identifier: AGPL-3.0-or-later
// Dealbreakers (the user's own reasons to skip a job), the fit check on a job's page, and the
// "Ask the AI" box on the home screen. The checks are done by the core's code; the AI only adds
// what code can confirm (see fit.py, ai/fit_check.py, ai/ask.py).

import { api, busy, button, el, fmtDate, t, toast, toastUndo } from "./core.js";
import { askAi, fitCheckAi } from "./ai.js";

export const DEALBREAKERS = ["too_far", "onsite_only", "shifts", "too_much_experience", "unreasonable_tasks", "no_salary", "pay_below", "words"];
const lines = (text) => text.split(/\n|,|;/).map((x) => x.trim()).filter(Boolean);

// -- dealbreakers -------------------------------------------------------------------------------

// The form (setup and Profile). Returns { node, read }.
export function dealbreakersForm(rules) {
  const r = { on: [], places: [], words: [], years_over: 3, ...(rules || {}) };
  const boxes = DEALBREAKERS.map((k) => [k, el("input", { type: "checkbox", checked: r.on.includes(k) })]);
  const places = el("textarea", { id: "db-places", rows: 2, value: r.places.join(", ") });
  const words = el("textarea", { id: "db-words", rows: 2, value: r.words.join(", ") });
  const years = el("input", { type: "number", id: "db-years", min: 1, max: 10, value: r.years_over, className: "num-small" });
  const extra = { too_far: el("div", { className: "db-extra" }, el("label", { for: "db-places" }, t("db.places.label")), places,
      el("p", { className: "hint" }, t("db.places.hint"))),
    too_much_experience: el("div", { className: "db-extra" }, el("label", { for: "db-years" }, t("db.years_over.label")), " ", years),
    words: el("div", { className: "db-extra" }, el("label", { for: "db-words" }, t("db.words.field")), words,
      el("p", { className: "hint" }, t("db.words.examples"))) };
  const node = el("div", { className: "dealbreakers" },
    boxes.map(([k, box]) => el("div", { className: "db-row" },
      el("label", { className: "option" }, box, " ", el("span", {}, el("strong", {}, t(`db.${k}.label`)), el("br"),
        el("span", { className: "hint" }, t(`db.${k}.hint`)))),
      extra[k] || null)));
  const read = () => ({
    on: boxes.filter(([, b]) => b.checked).map(([k]) => k),
    places: lines(places.value).map((x) => x.slice(0, 60)).slice(0, 30),
    words: lines(words.value).map((x) => x.slice(0, 60)).slice(0, 30),
    years_over: Math.min(10, Math.max(1, parseInt(years.value, 10) || 3)),
  });
  return { node, read };
}

const hitText = (h) => t(`fit.hit.${h.id}`, h.vars || {});
const quote = (q) => (q ? el("span", { className: "quote" }, `“${q}”`) : null);

// On a Your call card: "Skip? <reasons>". Nothing is hidden; the user decides.
export function skipLine(hits) {
  if (!hits?.length) return null;
  return el("p", { className: "warn skip" }, el("strong", {}, t("fit.skip")), " ", hits.map(hitText).join(" · "));
}

// -- fit check ------------------------------------------------------------------------------------

const GROUPS = ["required", "unmarked", "experience", "work_mode", "location", "salary", "shifts", "plus"];
const STATUS_MARK = { met: "✓", missing: "✗", unclear: "?" };

function reasonText(it) {
  const v = { ...(it.vars || {}) };
  if (v.mode) v.mode = t(`work.${v.mode}`);
  if ("per" in v) v.per = v.per ? t(`profile.per.${v.per}`) : t("fit.per_unknown");
  if ("ad_per" in v) v.ad_per = v.ad_per ? t(`profile.per.${v.ad_per}`) : t("fit.per_unknown");
  return t(`fit.reason.${it.reason}`, v);
}

function itemView(it) {
  const title = it.text;  // where and pay: the group's heading says it
  const tip = it.tip ? el("p", { className: "fit-tip" }, el("strong", {}, t("fit.tip_title")), " ", t("fit.tip"),
    it.related ? el("span", {}, " ", t("fit.tip_related"), " ", quote(it.related)) : null) : null;
  return el("li", { className: `fit-item ${it.status}` },
    el("p", {}, el("span", { className: "fit-mark", "aria-label": t(`fit.status.${it.status}`) }, STATUS_MARK[it.status]), " ",
      title ? el("strong", {}, title) : null, " ", it.quote && it.quote !== it.text ? quote(it.quote) : null),
    el("p", { className: "hint" }, reasonText(it), " ", it.evidence ? quote(it.evidence) : null), tip);
}

export function fitView(saved) {
  const r = saved.result;
  const level = { good: "good", maybe: "usable", poor: "unreliable" }[r.verdict.level];
  const groups = GROUPS.map((g) => [g, r.items.filter((i) => i.group === g)]).filter(([, items]) => items.length);
  return el("div", { className: "fit-result" },
    el("p", { className: "hint" }, t("fit.saved_on", { date: fmtDate(saved.at.slice(0, 10)) }),
      r.ai ? " · " + t("fit.ai_done", r.ai) : ""),
    r.partial ? el("p", { className: "warn" }, t("fit.partial")) : null,
    el("p", { className: `verdict ${level}` }, el("strong", {}, t(`fit.verdict.${r.verdict.level}`)), " ",
      r.verdict.why.map((w) => t(`fit.why.${w}`, r.verdict)).join(" ")),
    r.dealbreakers.length ? el("div", { className: "fit-db" }, el("h3", {}, t("fit.dealbreakers")),
      el("ul", {}, r.dealbreakers.map((h) => el("li", {}, hitText(h), " ", quote(h.quote))))) : null,
    groups.map(([g, items]) => el("div", { className: "fit-group" },
      el("h3", {}, t(`fit.group_title.${g}`)), el("ul", { className: "fit-items" }, items.map(itemView)))));
}

// The panel on a job's page. hasAi: an AI is set up.
export function fitPanel(appId, hasAi) {
  const out = el("div", { "aria-live": "polite" });
  const progress = el("div", { className: "ai-progress" });
  const show = async () => {
    const { fit } = await api(`applications/${appId}/fit`);
    out.replaceChildren(fit ? fitView(fit) : el("p", { className: "muted" }, t("fit.none")));
  };
  const run = button(t("fit.run"), () => busy(run, async () => { await api(`applications/${appId}/fit`, {}); await show(); }), "btn btn-primary");
  const runAi = hasAi ? button(t("fit.run_ai"), () => busy(runAi, async () => {
    const res = await fitCheckAi(appId, progress);
    if (res) await show();
  }), "btn") : null;
  show().catch((err) => out.replaceChildren(el("p", { className: "warn" }, err.message)));
  return el("section", { className: "panel fit-panel" }, el("h2", {}, t("fit.title")), el("p", { className: "hint" }, t("fit.text")),
    el("div", { className: "actions left" }, run, runAi), hasAi ? null : el("p", { className: "hint" }, t("fit.ai_hint")), progress, out);
}

// -- Ask the AI (home screen) --------------------------------------------------------------------

const asked = [];  // this session's questions and answers (not saved)

function changeButton(c, redraw) {
  const job = [c.role, c.company].filter(Boolean).join(" · ");
  const label = c.stage
    ? t("ask.change.stage", { job, stage: c.stage === "closed" ? `${t("stage.closed")}: ${t(`reason.${c.close_reason}`)}` : t(`stage.${c.stage}`) })
    : t("ask.change.next_step", { job, step: c.next_step, date: c.next_step_date ? fmtDate(c.next_step_date) : "" });
  const b = button(label, () => busy(b, async () => {
    if (c.stage) {
      const moved = await api(`applications/${c.application_id}/stage`, { stage: c.stage, close_reason: c.close_reason });
      toastUndo(t("ask.change.done"), moved.undo, redraw);
    } else {
      await api(`applications/${c.application_id}`, { next_step: c.next_step, next_step_date: c.next_step_date }, "PATCH");
      toast(t("ask.change.done"));
    }
    redraw();
  }), "btn btn-small btn-primary");
  return el("div", { className: "ask-change" }, el("p", { className: "hint" }, t("ask.change.hint")), b);
}

const SOURCE_LINK = (code) => (code[0] === "A" || code[0] === "J" ? `#/job/${code.slice(1)}` : code[0] === "T" || code[0] === "G" ? "#/" : code[0] === "R" || code[0] === "B" ? "#/cv"
  : code[0] === "S" || code[0] === "W" ? "#/prep" : "#/profile");

function answerView(q, res, redraw) {
  return el("li", { className: "ask-item" },
    el("p", { className: "ask-q" }, q),
    el("p", { className: "ask-a" }, res.answer),
    !res.in_data ? el("p", { className: "warn" }, t("ask.not_in_data"), res.missing ? " " + t("ask.missing", { what: res.missing }) : "") : null,
    res.general ? el("p", { className: "hint" }, t("ask.general")) : null,
    res.warnings.map((w) => el("p", { className: "warn" }, t(`ask.warn.${w.key}`, w))),
    res.sources.length ? el("p", { className: "ask-sources" }, el("span", { className: "hint" }, t("ask.sources")), " ",
      res.sources.map((s) => el("a", { href: SOURCE_LINK(s.code), className: "chip", title: s.text }, s.code))) : null,
    res.change ? changeButton(res.change, redraw) : null);
}

export function askPanel(provider, settings, redraw) {
  const box = el("section", { className: "panel ask-panel", id: "ask" }, el("h2", {}, t("ask.title")));
  if (provider === "none") {
    box.append(el("p", { className: "hint" }, t("ask.no_ai")), el("a", { href: "#/ai", className: "btn btn-small" }, t("ask.setup_ai")));
    return box;
  }
  let style = settings.ask_style || "";
  const body = el("div", {});
  const list = el("ol", { className: "ask-list", "aria-live": "polite" });
  const progress = el("div", { className: "ai-progress" });
  const draw = () => {
    if (!style) {  // first use: the user picks how answers look
      body.replaceChildren(el("p", {}, t("ask.style.title")), el("div", { className: "actions left" },
        ["short", "detailed", "bullets"].map((s) => button(t(`ask.style.${s}`), async () => {
          await api("settings", { ask_style: s }, "PUT"); style = s; draw();
        }, "btn btn-small"))), el("p", { className: "hint" }, t("ask.style.later")));
      return;
    }
    const q = el("input", { type: "text", id: "ask-q", maxLength: 500, placeholder: t("ask.placeholder"), autocomplete: "off" });
    const go = button(t("ask.run"), () => busy(go, async () => {
      const question = q.value.trim();
      if (question.length < 3) { toast(t("ask.empty"), "error"); return; }
      const res = await askAi(question, progress);
      if (!res) return;
      asked.unshift([question, res]);
      q.value = "";
      list.replaceChildren(...asked.slice(0, 5).map(([qq, rr]) => answerView(qq, rr, redraw)));
    }), "btn btn-primary");
    q.addEventListener("keydown", (ev) => { if (ev.key === "Enter") go.click(); });
    const styleSel = el("select", { id: "ask-style", "aria-label": t("ask.style.label"), on: { change: async () => {
      style = styleSel.value; await api("settings", { ask_style: style }, "PUT");
    } } }, ["short", "detailed", "bullets"].map((s) => el("option", { value: s, selected: s === style }, t(`ask.style.${s}`))));
    body.replaceChildren(el("div", { className: "ask-row" }, el("label", { for: "ask-q", className: "visually-hidden" }, t("ask.title")), q, go),
      el("p", { className: "hint" }, t("ask.hint"), " ", el("label", { for: "ask-style" }, t("ask.style.label")), " ", styleSel),
      progress, list);
    list.replaceChildren(...asked.slice(0, 5).map(([qq, rr]) => answerView(qq, rr, redraw)));
  };
  draw();
  box.append(body);
  return box;
}
