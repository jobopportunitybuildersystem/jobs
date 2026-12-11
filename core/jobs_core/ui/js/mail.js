// SPDX-License-Identifier: AGPL-3.0-or-later
// Email: setting up the mailbox (setup and Settings), replies on the dashboard (with Undo), follow-ups,
// and a job's emails on its page. The core does the reading and matching (mail.py).

import { api, busy, button, confirmBox, coreText, dialog, el, fmtDate, select, t, toast } from "./core.js";
import { mailCheckAi } from "./ai.js";
import { notifyDesktop } from "./wellbeing.js";

const GMAIL_HELP = "https://myaccount.google.com/apppasswords";

// A dialog with buttons; a button's action returning true closes it.
function box(title, body, buttons) {
  return dialog(title, (close) => el("div", {}, body, el("div", { className: "actions" }, buttons.map(([label, fn], i) => {
    const b = button(label, () => busy(b, async () => { if (await fn()) close(true); }), i === buttons.length - 2 ? "btn btn-primary" : "btn");
    return b;
  }))));
}

// The mailbox form. onSaved(status) after a successful save.
export function mailForm(status, onSaved) {
  const acc = status.account || {};
  const provider = select([["gmail", "Gmail"], ["custom", t("mail.other")]], acc.provider || "gmail", { id: "mail-provider" });
  const f = (id, label, value, type = "text", extra = {}) => {
    const i = el("input", { type, id: `mail-${id}`, value: value ?? "", autocomplete: "off", ...extra });
    return [i, el("div", { className: "field" }, el("label", { for: `mail-${id}` }, label), i)];
  };
  const [address, addressF] = f("address", t("mail.address"), acc.address, "email");
  const [password, passwordF] = f("password", t("mail.password"), "", "password",
    { placeholder: acc.has_password ? t("mail.password_kept") : "" });
  const [imapHost, imapHostF] = f("imap-host", t("mail.imap_host"), acc.imap_host);
  const [imapPort, imapPortF] = f("imap-port", t("mail.imap_port"), acc.imap_port || 993, "number");
  const [smtpHost, smtpHostF] = f("smtp-host", t("mail.smtp_host"), acc.smtp_host);
  const [smtpPort, smtpPortF] = f("smtp-port", t("mail.smtp_port"), acc.smtp_port || 465, "number");
  const security = select([["ssl", "SSL/TLS"], ["starttls", "STARTTLS"]], acc.smtp_security || "ssl", { id: "mail-security" });
  const [folder, folderF] = f("folder", t("mail.folder"), acc.folder);
  const custom = el("div", {}, imapHostF, imapPortF, smtpHostF, smtpPortF,
    el("div", { className: "field" }, el("label", { for: "mail-security" }, t("mail.smtp_security")), security));
  const help = el("div", { className: "help" }, el("p", {}, t("mail.gmail_help")),
    el("p", { className: "url" }, el("a", { href: GMAIL_HELP, target: "_blank", rel: "noopener" }, GMAIL_HELP)));
  // "App password" is a Gmail idea: other mailboxes ask for the normal password.
  const pwLabel = passwordF.querySelector("label");
  const show = () => {
    custom.hidden = provider.value !== "custom"; help.hidden = provider.value !== "gmail";
    pwLabel.textContent = t(provider.value === "gmail" ? "mail.password" : "mail.password_plain");
  };
  provider.addEventListener("change", show);
  show();
  const read = () => ({ provider: provider.value, address: address.value.trim(), password: password.value,
    imap_host: imapHost.value.trim(), imap_port: Number(imapPort.value), smtp_host: smtpHost.value.trim(),
    smtp_port: Number(smtpPort.value), smtp_security: security.value, folder: folder.value.trim() });
  const result = el("div", { "aria-live": "polite" });
  const testB = button(t("mail.test"), () => busy(testB, async () => {
    const r = await api("mail/test", read());
    // "One folder only" doesn't read spam: say which folders there are instead, to pick the right name.
    result.replaceChildren(el("p", { className: "good" }, status.choices?.mailbox === "one_folder"
      ? t("mail.test_ok_folder", { folder: folder.value.trim(), names: (r.names || []).join(", ") })
      : t("mail.test_ok", { n: r.folders, spam: r.spam || "—", drafts: r.drafts || "—" })));
  }), "btn");
  const saveB = button(t("common.save"), () => busy(saveB, async () => {
    await api("mail/test", read());
    const st = await api("mail/account", read(), "PUT");
    toast(t("mail.saved"));
    onSaved?.(st);
  }), "btn btn-primary");
  const removeB = status.account ? button(t("mail.remove"), () => busy(removeB, async () => {
    // A misclick lost the app password, which Google shows only once.
    if (!(await confirmBox(t("mail.remove_title"), t("mail.remove_text"), t("mail.remove"), true))) return;
    onSaved?.(await api("mail/account", undefined, "DELETE"));
  }), "btn") : null;
  return el("div", { className: "mail-form" },
    el("div", { className: "field" }, el("label", { for: "mail-provider" }, t("mail.provider")), provider), help,
    addressF, passwordF, custom, status.choices?.mailbox === "one_folder" ? folderF : null,
    el("p", { className: "hint" }, t(`mail.reads.${status.choices?.mailbox || "whole_inbox"}`)),
    el("p", { className: "hint" }, t("mail.never")),
    el("div", { className: "actions left" }, testB, saveB, removeB), result);
}

// Settings: the mailbox panel.
export async function mailPanel() {
  const box = el("section", { className: "panel", id: "mail" });
  const draw = (st) => box.replaceChildren(el("h2", {}, t("mail.title")),
    st.account ? el("p", {}, t("mail.connected", { address: st.account.address })) : el("p", { className: "hint" }, t("mail.text")),
    mailForm(st, draw));
  draw(await api("mail"));
  return box;
}

// -- dashboard ------------------------------------------------------------------------------------------

export function syncButton(mailInfo, redraw) {
  if (!mailInfo?.set_up) return null;
  const state = el("span", { className: "hint" }, mailInfo.last ? t("mail.last", { when: mailInfo.last.slice(11, 16), day: fmtDate(mailInfo.last.slice(0, 10)) }) : "");
  const b = button(t("mail.check"), () => busy(b, async () => { await runSync(state); redraw(); }), "btn btn-small");
  return el("div", { className: "mail-sync" }, b, " ", state);
}

async function runSync(state) {
  let st = await api("mail/sync", {});
  for (let i = 0; i < 300 && st.state === "running"; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    st = await api("mail");
    if (state) state.textContent = t("mail.checking");
  }
  if (st.state === "error") toast(coreText(st.error), "error");
  else if (st.counts) {
    toast(t("mail.checked", st.counts));
    if (st.counts.replies) notifyDesktop("J.O.B.S.", t("mail.checked", st.counts));
  }
}

// Checks the mailbox when the dashboard opens, if the last check is older than 15 minutes
// (at most once every 15 minutes per session, also when a check fails).
let autoAt = 0;
export function autoSync(mailInfo, redraw) {
  if (!mailInfo?.set_up || Date.now() - autoAt < 15 * 60 * 1000) return;
  const last = mailInfo.last ? new Date(mailInfo.last) : null;
  if (last && Date.now() - last.getTime() < 15 * 60 * 1000) return;
  autoAt = Date.now();
  runSync(null).then(redraw).catch(() => {});
}

export function emailCard(e, apps, hasAi, redraw) {
  const job = [e.role, e.company].filter(Boolean).join(" · ");
  const head = el("p", {}, el("strong", {}, t(`mail.kind.${e.kind}`)), e.spam ? el("span", { className: "tag warn" }, t("mail.in_spam")) : null);
  const meta = el("p", { className: "hint" }, `${e.from_name || e.from_addr} · ${fmtDate(e.received.slice(0, 10))} · ${e.subject}`);
  const quote = e.quote ? el("p", { className: "quote" }, `“${e.quote}”`) : null;
  const done = (fn) => async (ev) => busy(ev.target, async () => { await fn(); redraw(); });
  const actions = [];
  if (e.action) {
    actions.push(el("p", { className: "good" }, t("mail.moved", { job, stage: t(`stage.${e.action.stage}`) })),
      button(t("mail.undo"), done(() => api(`mail/emails/${e.id}/undo`, {})), "btn btn-small"),
      button(t("mail.ok"), done(() => api(`mail/emails/${e.id}`, { status: "done" }, "PATCH")), "btn btn-small"));
  } else if (!e.application_id) {
    const pick = select([["", t("mail.pick_job")], ...apps.map((a) => [String(a.id), [a.role, a.company].filter(Boolean).join(" · ")])], "");
    actions.push(el("p", {}, t("mail.no_job")), pick,
      button(t("mail.link"), done(async () => { if (pick.value) await api(`mail/emails/${e.id}`, { application_id: pick.value }, "PATCH"); }), "btn btn-small"));
  } else if (e.kind === "unclear") {
    actions.push(el("p", {}, t("mail.unclear", { job })),
      ...["interview", "offer", "rejection", "info", "other"].map((k) => button(t(`mail.kind.${k}`), done(() => api(`mail/emails/${e.id}`, { kind: k }, "PATCH")), "btn btn-tiny")),
      hasAi ? button(t("mail.ask_ai"), done(() => mailCheckAi(e.id, null)), "btn btn-tiny") : null);
  } else if (e.proposal) {
    const stage = e.proposal.stage === "closed" ? `${t("stage.closed")}: ${t("reason.rejected")}` : t(`stage.${e.proposal.stage}`);
    actions.push(button(t("mail.apply", { job, stage }), done(() => api(`mail/emails/${e.id}/apply`, {})), "btn btn-small btn-primary"));
  }
  actions.push(button(t("mail.read"), () => showEmail(e), "btn btn-tiny"),
    button(t("mail.dismiss"), done(() => api(`mail/emails/${e.id}`, { status: "dismissed" }, "PATCH")), "btn btn-tiny"));
  return el("article", { className: "card mail-card" }, head, job ? el("a", { href: `#/job/${e.application_id}`, className: "card-title" }, job) : null,
    meta, quote, el("div", { className: "actions left" }, ...actions.filter(Boolean)));
}

async function showEmail(e) {
  const { body } = await api(`mail/emails/${e.id}`);
  box(e.subject || t("mail.no_subject"), el("div", {}, el("p", { className: "hint" }, `${e.from_name} <${e.from_addr}> · ${fmtDate(e.received.slice(0, 10))}`),
    el("pre", { className: "mail-body" }, body)), [[t("mail.close"), () => true]]);
}

// The follow-up for a job with no reply: edit, then copy / save as draft / send, as the user chose.
export async function followUpDialog(appId, redraw) {
  const d = await api(`applications/${appId}/follow-up`);
  const to = el("input", { type: "email", value: d.to, id: "fu-to" });
  const subject = el("input", { type: "text", value: d.subject, id: "fu-subject" });
  const body = el("textarea", { rows: 9, value: d.body, id: "fu-body" });
  const read = () => ({ to: to.value.trim(), subject: subject.value, body: body.value });
  const copy = async () => { try { await navigator.clipboard.writeText(`${subject.value}\n\n${body.value}`); toast(t("letter.copied")); } catch { toast(t("letter.copy_failed"), "error"); } return false; };
  const buttons = [[t("mail.copy"), copy]];
  if (d.set_up && d.sending !== "clipboard") buttons.push([t("mail.save_draft"), async () => { const r = await api("mail/draft", read()); toast(t("mail.draft_saved", { folder: r.folder })); await markStep(appId); redraw(); return true; }]);
  if (d.set_up && d.sending === "send_after_approval") buttons.push([t("mail.send"), async () => { await api("mail/send", read()); toast(t("mail.sent")); await markStep(appId); redraw(); return true; }]);
  buttons.push([t("common.cancel"), () => true]);
  box(t("mail.follow_title"), el("div", { className: "mail-form" },
    el("p", { className: "hint" }, t(d.set_up ? `mail.sending.${d.sending}` : "mail.not_set_up")),
    el("div", { className: "field" }, el("label", { for: "fu-to" }, t("mail.to")), to),
    el("div", { className: "field" }, el("label", { for: "fu-subject" }, t("mail.subject")), subject),
    el("div", { className: "field" }, el("label", { for: "fu-body" }, t("mail.body")), body)), buttons);
}

// After a follow-up, the next step is to wait a week for the answer (the reminder comes back then).
async function markStep(appId) {
  const day = new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10);
  await api(`applications/${appId}`, { next_step: t("mail.next_step"), next_step_date: day }, "PATCH");
}

// A job's page: its emails.
export async function jobEmails(appId) {
  const { emails } = await api(`mail/emails?application_id=${appId}`);
  if (!emails.length) return null;
  // A stage this email changed can be undone here too (the job page had no Undo).
  const undo = (e) => button(t("mail.undo"), (ev) => busy(ev.target, async () => {
    await api(`mail/emails/${e.id}/undo`, {});
    window.dispatchEvent(new HashChangeEvent("hashchange"));   // redraw the job page with its old stage
  }), "btn btn-tiny");
  return el("section", { className: "panel" }, el("h2", {}, t("mail.job_title")),
    el("ul", { className: "mail-list" }, emails.map((e) => el("li", {},
      el("strong", {}, t(`mail.kind.${e.kind}`)), " · ", fmtDate(e.received.slice(0, 10)), " · ", e.subject, " ",
      button(t("mail.read"), () => showEmail(e), "btn btn-tiny"),
      e.action ? [" ", el("span", { className: "hint" }, t("mail.moved_here", { stage: t(`stage.${e.action.stage}`) })), " ", undo(e)] : null))));
}
