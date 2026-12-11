// SPDX-License-Identifier: AGPL-3.0-or-later
// Choosing how to log in (setup step 2), unlocking, recovery key, authenticator code.
import { api, backLink, busy, button, dialog, el, field, input, prosCons, showError, t, toast } from "./core.js";

const MODES = ["password", "password_totp", "password_key", "key_only"];

// Setup step 2. onDone() runs once the encrypted database exists and is open.
export function loginSetup(status, onDone) {
  const box = el("div", {});
  // Every choice shows its pros and cons (a fixed rule of the app), and what it means for privacy.
  const radios = [...MODES.map((m, i) => el("div", { className: "login-choice" }, el("label", { className: "option" },
    el("input", { type: "radio", name: "mode", value: m, checked: i === 0 }), " ", t(`login.mode.${m}`)), prosCons(`login.p.${m}`))),
  el("p", { className: "hint" }, t("login.p.privacy"))];
  const pw = input({ type: "password", autocomplete: "new-password" });
  const pw2 = input({ type: "password", autocomplete: "new-password" });
  const pwBlock = el("div", {}, field(t("login.password"), pw, t("login.password_hint", { n: status.min_password_len })),
    field(t("login.password_again"), pw2));
  const pin = input({ type: "password" });
  const pinBlock = el("div", { hidden: true }, field(t("login.key_pin"), pin, t("login.key_pin_hint")));
  const rec = el("input", { type: "checkbox", checked: true });
  const recWarn = el("p", { className: "warn", hidden: true }, t("login.no_recovery_warning"));
  const keys = status.security_key;
  const keyInfo = el("p", { className: "hint" },
    t("login.keys_seen", { n: keys.usb_keys }) + (keys.windows_api ? " " + t("login.windows_hello") : ""));
  const go = el("button", { type: "submit", className: "btn btn-primary" }, t("common.continue"));
  const form = el("form", {},
    el("fieldset", {}, el("legend", {}, t("login.how")), radios), keyInfo, pwBlock, pinBlock,
    el("label", { className: "option" }, rec, " ", t("login.make_recovery")), recWarn,
    el("div", { className: "actions" }, go));
  const mode = () => form.querySelector("input[name=mode]:checked").value;
  const sync = () => { pwBlock.hidden = mode() === "key_only"; pinBlock.hidden = !mode().includes("key"); recWarn.hidden = rec.checked; };
  form.addEventListener("change", sync);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const m = mode();
    if (m !== "key_only" && pw.value !== pw2.value) return showError(new Error(t("login.passwords_differ")));
    await busy(go, async () => {
      const begin = await api("setup/begin", { login_mode: m, password: m === "key_only" ? null : pw.value });
      if (begin.next === "key") {
        go.textContent = t("login.touch_key_twice");
        await api("setup/key", { pin: pin.value || null });
      }
      if (m === "password_totp") return totpSetup(box, begin, rec.checked, () => loginSetup(status, onDone), onDone);
      return finish(box, { create_recovery: rec.checked }, onDone);
    });
  });
  box.replaceChildren(form);
  sync();
  return box;
}

function totpSetup(box, begin, createRecovery, restart, onDone) {
  const code = input({ inputmode: "numeric", autocomplete: "one-time-code" });
  const go = el("button", { type: "submit", className: "btn btn-primary" }, t("login.finish"));
  const form = el("form", {},
    el("h3", {}, t("login.totp_title")), el("p", {}, t("login.totp_scan")),
    el("img", { src: begin.totp_qr, alt: t("login.totp_qr_alt"), width: 200, height: 200, className: "qr" }),
    el("p", { className: "code" }, begin.totp_secret),
    el("p", { className: "warn" }, t("login.totp_note")),
    field(t("login.totp_code"), code), el("div", { className: "actions" }, go));
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    busy(go, () => finish(box, { totp_code: code.value.trim(), create_recovery: createRecovery }, onDone));
  });
  // One way back here: the wizard's own "Back" is hidden while this screen shows (there were two).
  const outer = [...document.querySelectorAll(".wizard .back")];
  outer.forEach((b) => { b.hidden = true; });
  box.replaceChildren(backLink(t("login.back_to_choices"), () => { outer.forEach((b) => { b.hidden = false; }); box.replaceWith(restart()); }), form);
}

async function finish(box, body, onDone) {
  const res = await api("setup/finish", body);
  if (!res.recovery_key) return onDone();
  // No way back from here: going Back (or refreshing) on this screen used to lose the key.
  document.querySelectorAll(".wizard .back").forEach((b) => { b.hidden = true; });
  box.replaceChildren(recoveryKeyView(res.recovery_key, onDone));
  box.querySelector("h3")?.focus();   // the key screen is read out (focus fell to the top of the page)
}

// The recovery key, shown until the person ticks "I saved it" (the core keeps it in memory until
// then, so a refresh shows it again). Used at setup and by Settings' "Make a new recovery key".
export function recoveryKeyView(key, onDone) {
  const saved = el("input", { type: "checkbox" });
  const next = button(t("common.continue"), async (ev) => {
    ev.target.disabled = true;
    await api("recovery/seen", {});
    onDone();
  }, "btn btn-primary", { disabled: true });
  saved.addEventListener("change", () => { next.disabled = !saved.checked; });
  return el("div", {},
    el("h3", { tabindex: "-1" }, t("login.recovery_title")), el("p", {}, t("login.recovery_text")),
    el("p", { className: "code big" }, key),
    el("label", { className: "option" }, saved, " ", t("login.recovery_saved")),
    el("div", { className: "actions" }, next));
}

// -- unlocking ---------------------------------------------------------------------------

export function unlockScreen(status, onUnlocked) {
  const box = el("div", {});
  const draw = () => {
    const mode = status.login_mode;
    const pw = input({ type: "password", autocomplete: "current-password" });
    const pin = input({ type: "password" });
    const go = el("button", { type: "submit", className: "btn btn-primary" }, t("login.unlock"));
    const form = el("form", {}, el("h2", {}, t("login.unlock_title")),
      mode !== "key_only" ? field(t("login.password"), pw) : null,
      mode.includes("key") ? field(t("login.key_pin_if_asked"), pin) : null,
      el("div", { className: "actions" }, go));
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      if (mode.includes("key")) go.textContent = t("login.touch_key");
      busy(go, async () => {
        const res = await api("unlock", { password: pw.value || null, pin: pin.value || null });
        return res.totp_pending ? totp() : onUnlocked();
      });
    });
    const other = status.has_recovery
      ? el("p", {}, button(t("login.use_recovery"), recovery, "link")) : null;
    box.replaceChildren(...[form, other, el("p", {}, button(t("login.forgot"), startOver, "link"))].filter(Boolean));  // "null" showed without a recovery key
    (mode !== "key_only" ? pw : go).focus();
  };
  // Lost login: start over with a new, empty app. Nothing is deleted (see Core.start_over).
  const startOver = async () => {
    const word = t("login.start_over.word");
    const ok = await dialog(t("login.start_over.title"), (close) => {
      const typed = input({ autocomplete: "off", "aria-label": t("login.start_over.type", { word }) });
      const go = button(t("login.start_over.button"), () => close(true), "btn btn-danger");
      go.disabled = true;
      typed.addEventListener("input", () => { go.disabled = typed.value.trim().toUpperCase() !== word.toUpperCase(); });
      return el("div", {},
        el("p", {}, t("login.start_over.text")),
        status.has_recovery ? el("p", { className: "hint" }, t("login.start_over.recovery_first")) : null,
        el("p", { className: "warn" }, t("login.start_over.kept")),
        field(t("login.start_over.type", { word }), typed),
        el("div", { className: "actions" }, button(t("common.cancel"), () => close(false), "btn"), go));
    });
    if (!ok) return;
    const r = await api("start-over", { confirm: true });
    toast(t("login.start_over.done", { path: r.moved_to }));
    sessionStorage.removeItem("jobsBooted");
    setTimeout(() => location.reload(), 2500);
  };

  const recovery = () => {
    const rk = input({ autocomplete: "off" });
    const go = el("button", { type: "submit", className: "btn btn-primary" }, t("login.unlock"));
    const form = el("form", {}, el("h2", {}, t("login.recovery_unlock_title")),
      field(t("login.recovery_key"), rk, t("login.recovery_key_hint")), el("div", { className: "actions" }, go));
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      busy(go, async () => { await api("unlock/recovery", { recovery_key: rk.value }); onUnlocked(); });
    });
    box.replaceChildren(backLink(t("login.back_to_unlock"), draw), form);
    rk.focus();
  };
  const totp = () => {
    const code = input({ inputmode: "numeric", autocomplete: "one-time-code" });
    const go = el("button", { type: "submit", className: "btn btn-primary" }, t("common.continue"));
    const form = el("form", {}, el("h2", {}, t("login.totp_title_unlock")), field(t("login.totp_code"), code),
      el("div", { className: "actions" }, go));
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      go.disabled = true;
      try { await api("unlock/totp", { code: code.value.trim() }); onUnlocked(); }
      catch (err) {
        showError(err);
        go.disabled = false;
        // Too many wrong codes locks the app again: then go back to the password.
        if (err.status === 401 && !(await api("status")).totp_pending) draw();
      }
    });
    box.replaceChildren(backLink(t("login.back_to_password"), async () => { await api("lock", {}); draw(); }), form);
    code.focus();
  };
  if (status.totp_pending) totp(); else draw();
  return box;
}
