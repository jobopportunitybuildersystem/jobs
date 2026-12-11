// SPDX-License-Identifier: AGPL-3.0-or-later
// The setup wizard. All steps are listed; the ones that arrive in later versions are
// marked "coming soon" and can be skipped. Steps 1-2 happen before the encrypted
// database exists; from step 3 on, progress is saved, so setup can be finished later.
import { api, backLink, busy, button, el, letteringChoice, loadLanguage, prosCons, select, t, toast } from "./core.js";
import { loginSetup, recoveryKeyView } from "./login.js";
import { goalsForm, profileForm } from "./profile.js";
import { aiSetup, readCv } from "./ai.js";
import { cvApplyDialog, cvPrefsForm } from "./cv.js";
import { dealbreakersForm } from "./fit.js";
import { mailForm } from "./mail.js";
import { addForm, searchForm } from "./sources.js";
import { wellbeingForm } from "./wellbeing.js";

export const STEPS = [
  { key: "language" }, { key: "login" }, { key: "preset" }, { key: "ai" }, { key: "email" },
  { key: "search" }, { key: "notify" }, { key: "profile" }, { key: "dealbreakers" }, { key: "cv" },
  { key: "sources" },
];

// The presets from the spec. Only page_reading changes anything in this version; the
// other choices are kept and used when their features arrive.
// (Where the AI runs is chosen in the next step, AI setup, not here.)
export const PRESET_LINES = {
  mailbox: ["one_folder", "whole_inbox", "whole_inbox"],
  replies: ["log_only", "auto_update", "auto_update"],
  sending: ["clipboard", "draft", "send_after_approval"],
  calendar: ["ics", "ics_sync", "full_sync"],
  page_reading: ["off", "off", "on"],
  remote: ["off", "off", "tailscale"],
  notifications: ["in_app", "desktop_phone", "push_email"],
  capture: ["paste", "phone_share", "browser_extension"],
};
export const PRESETS = ["max_privacy", "balanced", "hands_off"];
// Choices offered under "Customise" when they differ from the three preset values.
const EXTRA_OPTIONS = { mailbox: ["one_folder", "job_mail", "whole_inbox"] };
export const ACTIVE_LINES = new Set(["page_reading", "mailbox", "replies", "sending"]);

export function presetChoices(preset) {
  const i = PRESETS.indexOf(preset);
  return Object.fromEntries(Object.entries(PRESET_LINES).map(([line, vals]) => [line, vals[i]]));
}

export function runWizard({ status, settings, onDone }) {
  const box = el("div", { className: "panel card wizard" });
  let step = status.recovery_unseen ? 1 : status.setup_done ? Math.max(2, settings?.setup_step || 2) : 0;

  const stepper = () => el("ol", { className: "stepper" }, STEPS.map((s, i) =>
    el("li", { className: i === step ? "now" : i < step ? "done" : "", "aria-current": i === step ? "step" : null },
      el("span", { className: "num" }, i < step ? "✓" : String(i + 1)), " ", t(`wizard.${s.key}.name`),
      s.soon ? el("span", { className: "tag" }, t("common.soon")) : null)));

  // Saving the step also gives back the saved settings: the steps use them, so a fresh install
  // (no settings before the login exists) has them too, and Back shows what was chosen.
  // One move at a time: a double-click on Back went back two steps (and from step 4 to the
  // login form, which then failed with "Setup is already done").
  let moving = false;
  const go = async (to) => {
    if (moving) return;
    moving = true;
    try {
      step = to;
      if (step >= 2) settings = await api("settings", { setup_step: step }, "PUT");
      draw();
      box.querySelector("#wstep")?.focus();   // the new step is read out, and Tab goes on from there
    } finally { moving = false; }
  };
  const nav = (nextLabel, onNext, { back = true } = {}) => el("div", { className: "actions" },
    back && step > 0 && step !== 2 ? button(t("common.back"), () => go(step - 1), "btn") : null,
    back && step === 2 ? button(t("common.back"), () => go(0), "btn") : null, // login can't be undone: back to language
    (() => { const b = button(nextLabel, () => busy(b, onNext), "btn btn-primary"); return b; })());

  const views = {
    language: () => {
      const current = document.documentElement.lang === "pt-PT" ? "pt-PT" : "en";
      const choice = select([["en", "English"], ["pt-PT", "Português (Portugal)"]], current, { id: "lang" });
      choice.addEventListener("change", async () => {
        await loadLanguage(choice.value);
        document.querySelectorAll(".exit-full").forEach((b) => { b.textContent = t("nav.exit_fullscreen"); });   // drawn before the switch
        draw();
        box.querySelector("#lang")?.focus();
      });
      const letters = document.documentElement.classList.contains("legible") ? "legible" : "pixel";
      return [el("label", { for: "lang" }, t("wizard.language.text")), choice,
        el("p", { className: "font-legible" }, t("lettering.hint")), letteringChoice(letters),
        nav(t("common.next"), async () => {
          await api("prefs", { language: choice.value }, "PUT");
          status = await api("status");   // the login may exist by now: never show its form again
          if (status.setup_done) { await api("settings", { language: choice.value }, "PUT"); return go(2); }
          return go(1);
        })];
    },
    // The login exists but its recovery key wasn't confirmed as saved (a refresh on that screen):
    // show it again before going on.
    recovery: () => {
      const holder = el("div", {}, el("p", { className: "loading" }, t("common.loading")));
      const onward = () => { status.recovery_unseen = false; go(2); };
      api("recovery").then((r) => (r.recovery_key ? holder.replaceChildren(recoveryKeyView(r.recovery_key, onward)) : onward()));
      return [holder];
    },
    login: () => [backLink(t("common.back"), () => go(0)), loginSetup(status, async () => {
      await api("settings", { language: document.documentElement.lang === "pt-PT" ? "pt-PT" : "en" }, "PUT");
      status = await api("status");
      return go(2);
    })],
    preset: () => presetStep(settings, nav, () => go(3)),
    ai: () => aiStep(nav, () => go(4)),
    profile: () => profileStep(nav, () => go(8)),
    dealbreakers: () => {
      const form = dealbreakersForm(settings?.dealbreakers);
      return [el("p", {}, t("wizard.dealbreakers.text")), form.node,
        nav(t("common.next"), async () => { await api("settings", { dealbreakers: form.read() }, "PUT"); go(9); })];
    },
    cv: () => cvStep(settings, nav, () => go(10)),
    notify: () => [el("p", {}, t("wizard.notify.text")), wellbeingForm(settings || {}, () => go(7)),
      nav(t("common.skip_for_now"), () => go(7))],
    search: () => {
      const holder = el("div", {});
      api("sources").then((d) => holder.replaceChildren(searchForm(d.search, () => go(6))));
      return [el("p", {}, t("wizard.search.text")), holder, nav(t("common.skip_for_now"), () => go(6))];
    },
    email: () => {
      const holder = el("div", {});
      api("mail").then((st) => holder.replaceChildren(mailForm(st, () => go(5))));
      return [el("p", {}, t("wizard.email.text")), holder, nav(t("common.skip_for_now"), () => go(5))];
    },
  };

  const soon = (s) => [el("p", {}, t(`wizard.${s.key}.text`)), el("p", { className: "soon" }, t("wizard.soon_text")),
    nav(t("common.skip_for_now"), () => go(step + 1))];

  // The text asks to add sources: the form to add them is here too (the step had none).
  const finishStep = () => {
    const added = el("ul", { "aria-live": "polite" });
    const list = async () => {
      const d = await api("sources");
      added.replaceChildren(...(d.sources || []).map((src) => el("li", {}, src.name || src.url || src.query)));
    };
    list();
    return [el("p", {}, t(`wizard.sources.text`)), addForm(list), added, el("p", { className: "hint" }, t("wizard.sources.later")),
    nav(t("wizard.finish"), async () => {
      await api("settings", { setup_complete: true, setup_step: 0 }, "PUT");
      sessionStorage.setItem("jobsWelcome", "1");  // the main page welcomes them once, by name
      onDone();
    })];
  };

  function draw() {
    const s = STEPS[step];
    const view = s.key === "login" && status.recovery_unseen ? "recovery" : s.key;
    const body = s.key === "sources" ? finishStep() : s.soon ? soon(s) : views[view]();
    box.replaceChildren(
      el("h1", { className: "wizard-title" }, t("wizard.title")),
      el("div", { className: "wizard-grid" }, stepper(),
        el("section", { className: "wizard-body", "aria-labelledby": "wstep" },
          el("h2", { id: "wstep", tabindex: "-1" }, `${step + 1}. ${t(`wizard.${s.key}.name`)}`), body)));
  }
  draw();
  return box;
}

// Where the AI runs: the same panel as the AI setup page. "Next" works with any choice,
// including none; it can be changed later in Settings -> AI setup.
function aiStep(nav, next) {
  const holder = el("div", {});
  aiSetup(holder, { wizard: true });
  return [holder, nav(t("common.next"), () => next())];
}

// The preset cards plus "Customise". read() returns the settings to save.
export function presetEditor(settings) {
  let preset = settings?.preset || "balanced";
  let choices = { ...presetChoices(preset), ...(settings?.preset_choices || {}) };
  const table = el("div", {});
  const cards = el("div", { className: "preset-cards", role: "radiogroup", "aria-label": t("wizard.preset.name") });
  const drawCards = () => cards.replaceChildren(...PRESETS.map((p) => el("label", { className: "preset-card" + (p === preset ? " on" : "") },
    el("input", { type: "radio", name: "preset", value: p, checked: p === preset, on: { change: () => {
      preset = p; choices = presetChoices(p); drawCards(); drawTable();
      cards.querySelector("input:checked")?.focus();   // redrawn: keep the keyboard on the choice (arrow keys)
    } } }),
    el("strong", {}, t(`preset.${p}`)), el("span", { className: "hint" }, t(`preset.${p}.text`)), prosCons(`preset.${p}`))));
  const drawTable = () => table.replaceChildren(el("details", {}, el("summary", {}, t("wizard.preset.customise")),
    el("table", { className: "grid-table" },
      el("thead", {}, el("tr", {}, el("th", { scope: "col" }, t("wizard.preset.setting")), el("th", { scope: "col" }, t("wizard.preset.choice")))),
      el("tbody", {}, Object.entries(PRESET_LINES).map(([line, vals]) => {
        const sel = select((EXTRA_OPTIONS[line] || [...new Set(vals)]).map((v) => [v, t(`preset.value.${v}`)]), choices[line], { "aria-label": t(`preset.line.${line}`) });
        // What the chosen value means (privacy and who does what), for the settings that work today.
        const note = el("p", { className: "hint" });
        const explain = () => { note.textContent = ACTIVE_LINES.has(line) ? t(`preset.note.${sel.value}`) : ""; };
        sel.addEventListener("change", () => { choices[line] = sel.value; explain(); });
        explain();
        return el("tr", {}, el("th", { scope: "row" }, t(`preset.line.${line}`),
          ACTIVE_LINES.has(line) ? null : el("span", { className: "tag" }, t("common.later"))), el("td", {}, sel, note));
      })))));
  drawCards();
  drawTable();
  return { node: el("div", {}, cards, table),
    read: () => ({ preset, preset_choices: choices, link_reading: choices.page_reading === "on" ? "read" : "link_only" }) };
}

function presetStep(settings, nav, next) {
  const pe = presetEditor(settings);
  return [el("p", {}, t("wizard.preset.text")), pe.node,
    nav(t("common.next"), async () => { await api("settings", pe.read(), "PUT"); next(); })];
}

// The least the AI tasks need (the fit check compares jobs with these), so setup can't skip them.
const PROFILE_NEEDED = ["name", "target_titles", "region", "skills"];

// "Your CV": the CV preferences (fixed questions), then "I have a CV" (read it into the profile)
// or "I don't have one" (the builder, next build). Skippable: Profile has "Read my CV" too.
function cvStep(settings, nav, next) {
  const prefs = cvPrefsForm(settings?.cv_prefs);
  const progress = el("div", { className: "ai-progress" });
  const status = el("p", { role: "status" });
  const file = el("input", { type: "file", accept: ".pdf,.docx", className: "visually-hidden", id: "cv-file" });
  file.addEventListener("change", async () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    try {
      const res = await readCv(f, progress);
      if (!res) return;
      const merged = await cvApplyDialog(res, await api("profile"));
      if (merged) {
        await api("profile", merged, "PUT");
        status.textContent = t("wizard.cv.applied");
      }
      // The honest review's verdict and its 3 most important fixes; the rest is on the CV page.
      await api("settings", { cv_prefs: prefs.read() }, "PUT");
      const r = await api("cv/review", {});
      summary.replaceChildren(...[el("p", { className: "verdict" }, el("strong", {}, t(`cv.verdict.${r.verdict}`)), " ", t(`cv.verdict.${r.verdict}_text`)),
        r.top.length ? el("ol", {}, r.top.map((id) => el("li", {}, t(`cv.check.${id}.title`)))) : null,
        el("p", { className: "hint" }, t("wizard.cv.review_later"))].filter(Boolean));   // a null showed as "null"
    } catch (err) {
      toast(err.message, "error");
    }
  });
  const none = el("p", { className: "hint", hidden: true }, t("wizard.cv.none_text"));
  const summary = el("div", { "aria-live": "polite" });
  return [el("p", {}, t("wizard.cv.text")),
    el("h3", {}, t("cv.prefs.title")), prefs.node,
    el("h3", {}, t("wizard.cv.have_title")),
    el("div", { className: "actions left" },
      el("label", { for: "cv-file", className: "btn btn-primary" }, t("wizard.cv.have")), file,
      button(t("wizard.cv.none"), () => { none.hidden = false; }, "btn")),
    none, progress, status, summary,
    el("p", { className: "hint" }, t("wizard.cv.later")),
    nav(t("common.next"), async () => { await api("settings", { cv_prefs: prefs.read() }, "PUT"); next(); })];
}

function profileStep(nav, next) {
  const holder = el("div", {});
  (async () => {
    const [profile, goals] = await Promise.all([api("profile"), api("goals")]);
    const pf = profileForm(profile, { compact: true });
    const gf = goals.length ? null : goalsForm();
    // The fields setup needs are marked with *, and what's missing stays on screen (it was only a toast).
    for (const label of pf.node.querySelectorAll("label")) {
      if (PROFILE_NEEDED.some((k) => label.textContent.trim().startsWith(t(`profile.${k}`)))) label.append(" *");
    }
    const missingNote = el("p", { className: "warn", role: "alert", hidden: true });
    holder.replaceChildren(...[el("p", {}, t("wizard.profile.text")), el("p", { className: "hint" }, t("wizard.profile.needed")),
      pf.node, gf ? el("h3", {}, t("goals.title")) : null, gf ? gf.node : null, missingNote,
      nav(t("common.next"), async () => {
        const data = pf.read();
        const missing = PROFILE_NEEDED.filter((k) => (Array.isArray(data[k]) ? !data[k].length : !data[k]));
        missingNote.hidden = !missing.length;
        missingNote.textContent = t("wizard.profile.missing", { fields: missing.map((k) => t(`profile.${k}`)).join(", ") });
        if (missing.length) throw new Error(missingNote.textContent);
        await api("profile", data, "PUT");
        if (gf) for (const g of gf.read()) await api("goals", g);
        next();
      })].filter(Boolean));
  })();
  return [holder];
}
