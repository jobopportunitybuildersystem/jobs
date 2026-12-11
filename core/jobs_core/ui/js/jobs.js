// SPDX-License-Identifier: AGPL-3.0-or-later
// Adding a job (paste a link or the text), the pipeline, and one job's page.
import { api, backLink, busy, button, confirmBox, dateInput, dialog, el, field, fmtDate, input, select, t, textarea, toast, toastUndo, todayISO } from "./core.js";
import { leadCard } from "./dashboard.js";
import { adNotes, pendingAdRead, readAd } from "./ai.js";
import { fitPanel } from "./fit.js";
import { letterPanel } from "./letters.js";
import { jobEmails } from "./mail.js";
import { calendarDialog, peoplePanel } from "./people.js";

const ACTIVE = ["saved", "applied", "replied", "interview", "offer"];
const REASONS = ["rejected", "withdrew", "no_reply", "accepted", "skipped"];
const WORK = ["", "remote", "hybrid", "onsite"];

// -- the job form, shared by "add" and the job page -----------------------------------------------

function jobForm(job) {
  const f = {
    role: input({ value: job.role || "" }), company: input({ value: job.company || "" }),
    location: input({ value: job.location || "" }),
    work_type: select(WORK.map((w) => [w, w ? t(`work.${w}`) : t("jobs.unknown")]), job.work_type || ""),
    salary: input({ value: job.salary || "" }), deadline: dateInput(job.deadline || ""),
    url: input({ type: "url", value: job.url || "" }), source: input({ value: job.source || "" }),
    contact: input({ value: job.contact || "" }),
    next_step: input({ value: job.next_step || "", placeholder: t("jobs.next_step_example") }),
    next_step_date: dateInput(job.next_step_date || ""),
    notes: textarea({ rows: 3, value: job.notes || "" }), description: textarea({ rows: 8, value: job.description || "" }),
  };
  const node = el("div", { className: "form-grid job-form" },
    field(t("jobs.role"), f.role), field(t("jobs.company"), f.company), field(t("jobs.location"), f.location),
    field(t("jobs.work_type"), f.work_type), field(t("jobs.salary"), f.salary), field(t("jobs.deadline") + " " + t("date.format"), f.deadline, t("jobs.deadline_hint")),
    field(t("jobs.url"), f.url), field(t("jobs.source"), f.source), field(t("jobs.contact"), f.contact),
    field(t("jobs.next_step"), f.next_step), field(t("jobs.next_step_date") + " " + t("date.format"), f.next_step_date, t("jobs.next_step_hint")),
    el("div", { className: "span2" }, field(t("jobs.notes"), f.notes)),
    el("div", { className: "span2" }, field(t("jobs.description"), f.description)));
  const read = () => Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v.iso ? v.iso() : v.value.trim()]));
  const get = (k) => (f[k].iso ? f[k].iso() : f[k].value.trim());
  const set = (k, v) => { if (f[k].setISO) f[k].setISO(v); else f[k].value = v; };
  return { node, read, get, set };
}

// "Read the ad with AI": fills the empty fields, offers the AI's value for the others (the user
// decides), and shows what the AI found. Returns the id of the saved read, to keep with the job.
function adReader(jf, settingsAI, applicationId, onRead) {
  const out = el("div", {});
  const progress = el("div", {});
  const noAI = settingsAI === "none";
  const go = button(t(noAI ? "add.check_ad" : "add.read_ad_ai"), () => busy(go, async () => {
    const text = jf.get("description");
    if (!text) return toast(t("add.need_text"), "error");
    const res = await readAd(text, progress, applicationId);
    if (!res) return;
    const offers = [];
    for (const [k, v] of Object.entries(res.form || {})) {
      if (!jf.get(k)) jf.set(k, v);
      else if (jf.get(k) !== v) {
        const use = button(t("add.use_value"), () => { jf.set(k, v); use.disabled = true; }, "btn btn-tiny");
        offers.push(el("li", {}, `${t(`jobs.${k === "work_type" ? "work_type" : k}`)}: `, el("strong", {}, k === "work_type" ? t(`work.${v}`) : v), " ", use));
      }
    }
    out.replaceChildren(el("section", { className: "panel ad-panel" }, el("h2", {}, t("ai.notes.title")),
      offers.length ? el("div", { className: "offers" }, el("p", {}, t("add.ai_offers")), el("ul", {}, offers)) : null,
      adNotes(res)));
    if (onRead) onRead(res);
  }), noAI ? "btn" : "btn btn-primary");
  const hint = noAI ? el("p", { className: "hint" }, t("add.no_ai_hint"), " ", el("a", { href: "#/ai" }, t("ai.title"))) : null;
  if (applicationId && !noAI) {
    // Still being read from before a reload: show its progress, and the notes when it ends.
    go.disabled = true;
    pendingAdRead(applicationId, progress).then((res) => { go.disabled = false; if (res && onRead) onRead(res); },
      () => { go.disabled = false; });
  }
  return { node: el("div", { className: "ad-reader" }, el("div", { className: "actions left" }, go), hint, progress), out };
}

// -- add a job -----------------------------------------------------------------------------------------

export async function renderAddJob(page, manual = false) {
  const [settings, leads, ai] = await Promise.all([api("settings"), api("applications?stage=lead"), api("ai")]);
  const reading = settings.link_reading === "read";
  const url = input({ type: "url", placeholder: "https://…" });
  const text = textarea({ rows: 5, placeholder: t("add.paste_text_placeholder") });
  const formBox = el("div", {});
  const redraw = () => renderAddJob(page);

  const openForm = (fields, note) => {
    const jf = jobForm(fields);
    let adReadId = null;
    const reader = adReader(jf, ai.config.provider, null, (res) => { adReadId = res.ad_read_id; });
    const when = dateInput(todayISO(), { "aria-label": t("jobs.when") + " " + t("date.format") });
    const save = (stage, day) => async () => {
      // The same job twice (same company and title) was added without a word and counted twice.
      const data = jf.read();
      const same = (a, b) => (a || "").trim().toLowerCase() === (b || "").trim().toLowerCase();
      const twin = (data.company || data.role) && (await api("applications")).find((a) => same(a.company, data.company) && same(a.role, data.role));
      if (twin && !(await confirmBox(t("add.duplicate_title"), t("add.duplicate_text", { stage: t(`stage.${twin.stage}`) }), t("add.duplicate_add")))) return;
      const job = await api("applications", { ...data, stage, day });
      if (adReadId) await api(`ad-reads/${adReadId}/link`, { application_id: job.id });
      toast(t(`add.saved_${stage}`));
      location.hash = stage === "lead" ? "#/add" : `#/job/${job.id}`;
      if (stage === "lead") redraw();
    };
    const b1 = button(t("add.to_your_call"), () => busy(b1, save("lead")), "btn");
    const b2 = button(t("add.to_pipeline"), () => busy(b2, save("saved")), "btn btn-primary");
    const b3 = button(t("add.already_applied"), () => busy(b3, () => save("applied", when.iso())()), "btn");
    formBox.replaceChildren(el("section", { className: "panel" },
      backLink(t("common.back"), () => formBox.replaceChildren()),
      el("h2", {}, t("add.check_details")), note ? el("p", { className: note.kind }, note.text) : null, reader.node, jf.node,
      el("div", { className: "actions" }, b1, b2, el("span", { className: "inline" }, b3, " ", el("label", { className: "inline" }, t("add.on"), " ", when, el("span", { className: "muted" }, t("date.format")))))),
      reader.out);
    formBox.scrollIntoView({ behavior: "smooth" });
  };

  const readBtn = button(t("add.read_page"), () => busy(readBtn, async () => {
    if (!url.value.trim()) return toast(t("add.need_link"), "error");
    try {
      const r = await api("leads/read", { url: url.value.trim() });
      const note = r.found ? { kind: "ok-note", text: t("add.read_ok") }
        : r.blocked ? { kind: "warn", text: t("add.read_blocked") }
          : r.partial ? { kind: "warn", text: t("add.read_partial") }
            : { kind: "warn", text: t("add.read_nothing", { title: r.page_title || "?" }) };
      // Text the user pasted wins over text copied from the page.
      openForm({ ...r.fields, ...(text.value.trim() ? { description: text.value } : {}) }, note);
    } catch (err) {
      openForm({ url: url.value.trim(), description: text.value }, { kind: "warn", text: err.message });
    }
  }), "btn btn-primary");
  const manualBtn = button(t(reading ? "add.link_only" : "common.continue"), () => openForm({ url: url.value.trim(), description: text.value }),
    reading ? "btn" : "btn btn-primary");
  const byHand = button(t("add.by_hand"), () => openForm({ url: url.value.trim(), description: text.value }), "btn");

  page.replaceChildren(
    el("section", { className: "panel" }, el("h1", {}, t("add.title")), el("p", { className: "hint" }, t("add.text")),
      field(t("add.link"), url), field(t("add.paste_text"), text, t("add.paste_text_hint")),
      el("div", { className: "actions left" }, reading ? readBtn : null, manualBtn, el("span", { className: "muted" }, t("add.or")), byHand),
      el("p", { className: "hint" }, t("add.by_hand_hint")),
      reading ? el("p", { className: "hint" }, t("add.reading_on")) : el("p", { className: "hint" }, t("add.reading_off"), " ",
        el("a", { href: "#/settings" }, t("nav.settings"))),
      el("p", { className: "hint" }, t("add.import_hint"), " ", el("a", { href: "#/import" }, t("import.title")))),
    formBox,
    el("section", { className: "panel" }, el("h2", {}, t("dash.your_call"), " ", el("span", { className: "count" }, String(leads.length))),
      el("div", { className: "card-grid" }, leads.length ? leads.map((a) => leadCard(a, redraw)) : el("p", { className: "muted" }, t("dash.your_call_empty")))));
  if (manual) openForm({});
}

// -- pipeline ---------------------------------------------------------------------------------------------

export async function renderPipeline(page) {
  const apps = await api("applications");
  const leads = apps.filter((a) => a.stage === "lead").length;
  const closed = apps.filter((a) => a.stage === "closed");
  const card = (a) => el("a", { href: `#/job/${a.id}`, className: "card link-card" },
    el("span", { className: "card-title" }, a.role || t("leads.untitled")), el("span", {}, a.company),
    a.next_step_date ? el("span", { className: "muted" }, `${a.next_step || t("dash.next_step")} · ${fmtDate(a.next_step_date)}`) : null);
  page.replaceChildren(
    el("div", { className: "page-head" }, el("h1", {}, t("pipeline.title")),
      el("div", { className: "actions left" }, el("a", { href: "#/add", className: "btn btn-primary" }, t("nav.add")),
        el("a", { href: "#/add/manual", className: "btn" }, t("add.by_hand")),
        leads ? el("a", { href: "#/add", className: "btn" }, t("pipeline.leads_waiting", { n: leads })) : null)),
    el("div", { className: "columns" }, ACTIVE.map((stage) => {
      const list = apps.filter((a) => a.stage === stage);
      return el("section", { className: "panel column", "aria-labelledby": `col-${stage}` },
        el("h2", { id: `col-${stage}` }, t(`stage.${stage}`), " ", el("span", { className: "count" }, String(list.length))),
        el("div", { className: "scroll column-list" }, list.length ? list.map(card) : el("p", { className: "muted empty" }, t("pipeline.empty"))));
    })),
    el("details", { className: "panel closed" }, el("summary", {}, t("pipeline.closed", { n: closed.length })),
      el("div", { className: "table-wrap" }, el("table", { className: "grid-table" },
        el("thead", {}, el("tr", {}, ["jobs.role", "jobs.company", "pipeline.reason", "pipeline.updated"].map((k) => el("th", { scope: "col" }, t(k))))),
        el("tbody", {}, closed.map((a) => el("tr", {}, el("td", {}, el("a", { href: `#/job/${a.id}` }, a.role || t("leads.untitled"))),
          el("td", {}, a.company), el("td", {}, t(`reason.${a.close_reason}`)), el("td", {}, fmtDate(a.updated_at.slice(0, 10))))))))));
}

// -- one job -------------------------------------------------------------------------------------------------

const NEXT = { lead: ["saved"], saved: ["applied"], applied: ["replied", "interview"], replied: ["interview", "offer"],
  interview: ["offer"], offer: [], closed: ["saved"] };

const MOVE_SETTLE_MS = 1200;
let lastMove = 0;

export async function renderDetail(page, id) {
  const [job, saved, ai] = await Promise.all([api(`applications/${id}`), api(`applications/${id}/ad-read`), api("ai")]);
  const redraw = () => renderDetail(page, id);
  const jf = jobForm(job);
  const when = dateInput(todayISO(), { "aria-label": t("jobs.when") + " " + t("date.format") });
  const move = (stage, reason = "") => async () => {
    const moved = await api(`applications/${id}/stage`, { stage, day: when.iso(), close_reason: reason });
    lastMove = Date.now();
    toastUndo(t("jobs.moved", { stage: t(`stage.${stage}`) }), moved.undo, redraw);
    await redraw();
    page.querySelector(".stage-chip")?.focus();   // the new stage is read out (focus fell to the top of the page)
  };
  // After a move the next stage's button appears where the last one was: a second click moments
  // later recorded a reply that never came. The new buttons wait a moment before they work.
  const settle = Math.max(0, MOVE_SETTLE_MS - (Date.now() - lastMove));
  const stageButtons = NEXT[job.stage].map((s) => {
    const b = button(t(`jobs.move.${s}`), () => busy(b, move(s)), "btn btn-primary", { disabled: settle > 0 });
    if (settle > 0) setTimeout(() => { b.disabled = false; }, settle);
    return b;
  });
  const closeBtn = job.stage === "closed" ? null : button(t("jobs.close"), async () => {
    const reason = select(REASONS.map((r) => [r, t(`reason.${r}`)]), "rejected");
    const ok = await dialog(t("jobs.close_title"), (close) => el("div", {}, field(t("pipeline.reason"), reason),
      el("div", { className: "actions" }, button(t("common.cancel"), () => close(false), "btn"), button(t("jobs.close"), () => close(true), "btn btn-primary"))));
    if (ok) await busy(null, move("closed", reason.value));
  }, "btn");

  const save = button(t("common.save"), () => busy(save, async () => {
    // Only what was changed here: the whole form undid a change saved meanwhile in another window.
    const changed = Object.fromEntries(Object.entries(jf.read()).filter(([k, v]) => v !== (job[k] ?? "")));
    if (Object.keys(changed).length) await api(`applications/${id}`, changed, "PATCH");
    toast(t("common.saved")); redraw();
  }), "btn btn-primary");
  const del = button(t("jobs.delete"), async () => {
    if (await confirmBox(t("jobs.delete"), t("jobs.delete_confirm"), t("common.delete"), true)) {
      await api(`applications/${id}`, undefined, "DELETE"); location.hash = "#/pipeline";
    }
  }, "btn btn-danger");
  const calendar = button(t("cal.add"), () => calendarDialog({
    title: [job.next_step || t(`stage.${job.stage}`), job.company].filter(Boolean).join(" · "), day: job.next_step_date || "",
    notes: [job.role, job.url].filter(Boolean).join("\n") }), "btn");
  const copy = job.url ? button(t("jobs.copy_link"), async () => {
    try { await navigator.clipboard.writeText(job.url); toast(t("jobs.link_copied")); } catch { toast(job.url); }
  }, "btn btn-small") : null;

  const history = job.events.map((e) => {
    const day = dateInput(e.day, { "aria-label": t("jobs.event_day") + " " + t("date.format") });
    day.addEventListener("change", () => busy(null, async () => { await api(`events/${e.id}`, { day: day.iso() }, "PATCH"); toast(t("common.saved")); }));
    const rm = button("×", async () => {
      if (await confirmBox(t("jobs.remove_event"), t("jobs.remove_event_text"), t("common.delete"), true)) { await api(`events/${e.id}`, undefined, "DELETE"); redraw(); }
    }, "btn btn-tiny", { "aria-label": t("jobs.remove_event") });
    const kind = e.kind.startsWith("closed_") ? `${t("stage.closed")}: ${t(`reason.${e.kind.slice(7)}`)}` : t(`stage.${e.kind}`);
    return el("li", {}, el("span", {}, kind), day, rm);
  });

  // What the AI found in the ad, kept with the job for interviews; "read again" replaces it.
  const reader = adReader(jf, ai.config.provider, id, () => redraw());
  const notes = el("section", { className: "panel ad-panel" }, el("h2", {}, t("ai.notes.title")),
    saved.ad_read ? el("p", { className: "hint" }, t("ai.notes.saved_on", { date: fmtDate(saved.ad_read.created_at.slice(0, 10)) })) : null,
    saved.ad_read ? adNotes(saved.ad_read.result, saved.ad_read.ad_text) : el("p", { className: "muted" }, t("ai.notes.none")),
    reader.node);

  page.replaceChildren(
    backLink(t("pipeline.title"), () => { location.hash = "#/pipeline"; }),
    el("section", { className: "panel" },
      el("div", { className: "page-head" }, el("h1", {}, [job.role, job.company].filter(Boolean).join(" · ") || t("leads.untitled")),
        el("span", { className: "stage-chip", tabindex: "-1" }, job.stage === "closed" ? `${t("stage.closed")}: ${t(`reason.${job.close_reason}`)}` : t(`stage.${job.stage}`))),
      job.url ? el("p", { className: "url" }, el("span", { className: "muted" }, job.url), " ", copy) : null,
      el("div", { className: "actions left" }, stageButtons, closeBtn, (stageButtons.length || closeBtn) ? el("label", { className: "inline" }, t("jobs.when"), " ", when, el("span", { className: "muted" }, t("date.format"))) : null)),
    el("div", { className: "detail" },
      el("section", { className: "panel" }, el("h2", {}, t("jobs.details")), jf.node, el("div", { className: "actions" }, del, calendar, save)),
      el("section", { className: "panel" }, el("h2", {}, t("jobs.history")),
        history.length ? el("ol", { className: "history" }, history) : el("p", { className: "muted" }, t("jobs.no_history")),
        el("p", { className: "hint" }, t("jobs.history_hint")))),
    notes, fitPanel(id, ai.config.provider !== "none"), letterPanel(id, ai.config.provider !== "none"), peoplePanel(id, ai.config.provider !== "none"));
  jobEmails(id).then((s) => s && page.append(s)).catch(() => {});
}
