// SPDX-License-Identifier: AGPL-3.0-or-later
// Cover letter on a job's page: the core writes a complete letter from the user's own facts (no AI needed);
// with an AI, it rewords each part and the core keeps only what uses those facts. Everything is editable.

import { api, busy, button, el, select, t, toast } from "./core.js";
import { letterAi } from "./ai.js";

const PARTS = ["greeting", "opening", "proof", "gap", "closing", "signoff"];

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(t("letter.copied")); }
  catch { toast(t("letter.copy_failed"), "error"); }
}

export function letterPanel(appId, hasAi) {
  const out = el("div", { "aria-live": "polite" });
  const progress = el("div", { className: "ai-progress" });
  const lang = select([["en", "English"], ["pt", "Português"]], "en", { id: "letter-lang" });
  const gap = select([["closest", t("letter.gap.closest")], ["skip", t("letter.gap.skip")]], "closest", { id: "letter-gap-mode" });
  const gapRow = el("div", { hidden: true }, el("label", { for: "letter-gap-mode" }, t("letter.gap.label")), gap);

  const draw = (letter, warnings = [], dropped = []) => {
    if (!letter) { out.replaceChildren(el("p", { className: "muted" }, t("letter.none"))); return; }
    const boxes = Object.fromEntries([...PARTS, "email"].map((k) => [k, el("textarea", {
      id: `letter-${k}`, rows: k === "email" ? 7 : k === "greeting" || k === "signoff" ? 1 : 3, maxLength: 2000, value: letter.parts[k] || "" })]));
    const read = () => Object.fromEntries(Object.entries(boxes).map(([k, b]) => [k, b.value]));
    const save = button(t("common.save"), () => busy(save, async () => {
      const r = await api(`applications/${appId}/letter`, { lang: letter.lang, gap_mode: letter.gap_mode, parts: read() }, "PUT");
      toast(t("common.saved")); draw(r.letter, r.warnings);
    }), "btn");
    const files = el("div", {});
    const make = button(t("letter.files"), () => busy(make, async () => {
      await api(`applications/${appId}/letter`, { lang: letter.lang, gap_mode: letter.gap_mode, parts: read() }, "PUT");
      const r = await api(`applications/${appId}/letter/files`, { formats: ["pdf", "docx"] });
      files.replaceChildren(el("p", { className: "good" }, t("letter.saved_files")), el("ul", {}, r.files.map((f) => el("li", {}, el("code", {}, f)))));
    }), "btn btn-primary");
    out.replaceChildren(...[
      el("p", { className: "hint" }, t(`letter.by.${letter.by}`)),
      ...dropped.map((d) => el("p", { className: "warn" }, t("letter.dropped", { part: t(`letter.part.${d.part}`), reason: t(`prep.reason.${d.reason}`) }))),
      ...warnings.map((w) => el("p", { className: "warn" }, t(`letter.warn.${w.id}`, w))),
      el("h3", {}, t("letter.letter")),
      ...PARTS.map((k) => el("div", { className: "field" }, el("label", { for: `letter-${k}` }, t(`letter.part.${k}`)), boxes[k])),
      el("h3", {}, t("letter.email")), el("p", { className: "hint" }, t("letter.email_hint")), boxes.email,
      el("div", { className: "actions left" }, save, make, button(t("letter.copy_email"), () => copy(boxes.email.value), "btn")),
      files].filter(Boolean));
  };

  const write = button(t("letter.write"), () => busy(write, async () => {
    const r = await api(`applications/${appId}/letter`, { lang: lang.value, gap_mode: gap.value });
    draw(r.letter, r.warnings);
  }), "btn");
  const writeAi = hasAi ? button(t("letter.write_ai"), () => busy(writeAi, async () => {
    const r = await letterAi(appId, lang.value, gap.value, progress);
    if (r) draw(r.letter, r.warnings, r.dropped);
  }), "btn btn-primary") : null;

  api(`applications/${appId}/letter`).then((r) => {
    lang.value = r.lang;
    gapRow.hidden = !r.missing.length;
    if (!r.has_results) out.before(el("p", { className: "hint" }, t("letter.no_results")));
    draw(r.saved, r.warnings);
  }).catch((err) => out.replaceChildren(el("p", { className: "warn" }, err.message)));

  return el("section", { className: "panel letter-panel" }, el("h2", {}, t("letter.title")), el("p", { className: "hint" }, t("letter.text")),
    el("div", { className: "letter-controls" }, el("label", { for: "letter-lang" }, t("letter.lang")), lang, gapRow),
    el("div", { className: "actions left" }, writeAi, write), hasAi ? null : el("p", { className: "hint" }, t("letter.no_ai")), progress, out);
}
