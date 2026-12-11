// SPDX-License-Identifier: AGPL-3.0-or-later
// Settings, data export, and importing applications from a CSV file.
import { startTour } from "./tour.js";
import { recoveryKeyView } from "./login.js";
import { api, busy, button, confirmBox, el, field, fmtDate, input, letteringChoice, readFile, textSizeChoice, select, t, textarea, toast } from "./core.js";
import { presetEditor } from "./wizard.js";
import { mailPanel } from "./mail.js";
import { wellbeingForm } from "./wellbeing.js";

export async function renderSettings(page) {
  const [settings, status, menu, prefs] = await Promise.all([api("settings"), api("status"), api("desktop"), api("prefs")]);
  const windowMode = select(["fullscreen", "maximized", "window"].map((v) => [v, t(`settings.window.${v}`)]), prefs.window);
  const language = select([["en", "English"], ["pt-PT", "Português (Portugal)"]], settings.language);
  const animation = select(["every", "daily", "once", "off"].map((v) => [v, t(`settings.animation.${v}`)]), settings.animation);
  const silence = input({ type: "number", min: 3, max: 60, value: settings.silence_days, className: "short" });
  const closeDays = input({ type: "number", min: 7, max: 90, value: settings.close_days, className: "short" });
  const pe = presetEditor(settings);

  const saveGeneral = button(t("common.save"), () => busy(saveGeneral, async () => {
    const changedLang = language.value !== settings.language;
    await api("settings", { animation: animation.value, silence_days: Number(silence.value), close_days: Number(closeDays.value) }, "PUT");
    if (windowMode.value !== prefs.window) {
      await api("prefs", { window: windowMode.value }, "PUT");
      window.dispatchEvent(new CustomEvent("jobs-window", { detail: windowMode.value }));
    }
    if (changedLang) { await api("prefs", { language: language.value }, "PUT"); location.reload(); return; }
    toast(t("common.saved"));
  }), "btn btn-primary");
  const replay = button(t("settings.animation_replay"), async () => {
    sessionStorage.removeItem("jobsBooted");
    await api("settings", { animation_last: "" }, "PUT");
    location.hash = "#/home";
  }, "btn");
  const savePreset = button(t("common.save"), () => busy(savePreset, async () => {
    await api("settings", pe.read(), "PUT"); toast(t("common.saved"));
  }), "btn btn-primary");
  const exportBtn = button(t("settings.export_button"), () => busy(exportBtn, async () => {
    const r = await api("export", {});
    toast(t("settings.exported", { path: r.path }));
  }), "btn btn-primary");
  // Restore: everything from an export replaces what's here (a copy of it is exported first).
  const restoreFile = el("input", { type: "file", accept: ".zip,.json", hidden: true });
  const restoreBtn = button(t("restore.button"), () => restoreFile.click(), "btn");
  restoreFile.addEventListener("change", () => busy(restoreBtn, async () => {
    const file = restoreFile.files[0];
    restoreFile.value = "";
    if (!file) return;
    const data = await readFile(file, true);
    const info = await api("restore/check", { data });
    const what = t("restore.what", { date: info.exported_at ? fmtDate(info.exported_at.slice(0, 10)) : "?", jobs: info.applications,
      goals: info.goals, dates: info.dates });
    if (!(await confirmBox(t("restore.title"), `${what}\n\n${t("restore.warning")}`, t("restore.confirm"), true))) return;
    const r = await api("restore", { data });
    toast(t("restore.done", { path: r.backup }));
    setTimeout(() => location.reload(), 2500);     // every page, the language and the lettering as restored
  }));
  const diagBtn = button(t("diag.button"), () => busy(diagBtn, async () => {
    const r = await api("diagnostics", {});
    toast(t("diag.saved", { path: r.path }));
  }), "btn");
  const tourBtn = button(t("tour.again"), () => { location.hash = "#/home"; setTimeout(startTour, 600); }, "btn");
  const rerun = button(t("settings.rerun_setup"), async () => {
    if (await confirmBox(t("settings.rerun_setup"), t("settings.rerun_text"), t("common.continue"))) {
      await api("settings", { setup_complete: false, setup_step: 2 }, "PUT");
      location.hash = "";
      location.reload();
    }
  }, "btn");

  const menuBtn = button(t(menu.installed ? "settings.menu_remove" : "settings.menu_add"), () => busy(menuBtn, async () => {
    await api("desktop", menu.installed ? undefined : {}, menu.installed ? "DELETE" : "POST");
    toast(t(menu.installed ? "settings.menu_removed" : "settings.menu_added"));
    renderSettings(page);
  }), menu.installed ? "btn" : "btn btn-primary");

  const b = status.build;
  page.replaceChildren(el("h1", {}, t("settings.title")),
    el("div", { className: "settings-grid" },
      el("section", { className: "panel" }, el("h2", {}, t("settings.general")),
        field(t("settings.language"), language),
        field(t("settings.window"), windowMode, t("settings.window_hint")),
        el("p", {}, el("strong", {}, t("lettering.label"))), letteringChoice(prefs.lettering),
        el("p", {}, el("strong", {}, t("textsize.label"))), textSizeChoice(prefs.text_size), el("p", { className: "hint" }, t("textsize.hint")),
        field(t("settings.animation"), animation, t("settings.animation_hint")), el("div", { className: "actions left" }, replay),
        field(t("settings.silence_days"), silence, t("settings.silence_hint")),
        field(t("settings.close_days"), closeDays, t("settings.close_hint")),
        el("div", { className: "actions" }, saveGeneral)),
      el("section", { className: "panel" }, el("h2", {}, t("ai.title")), el("p", {}, t("settings.ai_text")),
        el("div", { className: "actions left" }, el("a", { href: "#/ai", className: "btn btn-primary" }, t("settings.ai_open")))),
      await mailPanel(),
      el("section", { className: "panel", id: "wellbeing" }, el("h2", {}, t("wb.title")), wellbeingForm(settings)),
      el("section", { className: "panel" }, el("h2", {}, t("settings.preset")), el("p", { className: "hint" }, t("settings.preset_text")),
        pe.node, el("div", { className: "actions" }, savePreset)),
      el("section", { className: "panel" }, el("h2", {}, t("settings.data")),
        el("p", {}, t("settings.export_text")), el("p", { className: "warn" }, t("settings.export_warning")),
        el("div", { className: "actions left" }, exportBtn, el("a", { href: "#/import", className: "btn" }, t("import.title")), restoreBtn, restoreFile),
        el("p", { className: "hint" }, t("restore.hint")),
        diagBtn ? el("h3", {}, t("diag.title")) : null,
        diagBtn ? el("p", { className: "hint" }, t("diag.text")) : null,
        diagBtn ? el("div", { className: "actions left" }, diagBtn) : null,
        menu.available ? el("h3", {}, t("settings.menu")) : null,
        menu.available ? el("p", { className: "hint" }, t("settings.menu_hint")) : null,
        menu.available ? el("div", { className: "actions left" }, menuBtn) : null,
        el("h3", {}, t("settings.setup")), el("p", { className: "hint" }, t("settings.rerun_hint")), el("div", { className: "actions left" }, rerun, tourBtn),
        ["password", "password_totp"].includes(status.login_mode) ? recoveryBox(status) : null),
      el("section", { className: "panel" }, el("h2", {}, t("settings.about")),
        el("p", {}, t("settings.about_text")),
        el("p", {}, t("settings.version", { v: b.version || "?" })),
        b.test_build ? el("p", { className: "warn" }, t("settings.test_build", { date: fmtDate(b.built) })) : null,
        el("h3", {}, t("support.title")), el("p", {}, t("support.text")),
        el("div", { className: "actions left" }, linkButton("kofi", "support.kofi", "btn btn-primary"),
          linkButton("sponsors", "support.sponsors"), linkButton("issues", "support.issues"), linkButton("repo", "support.repo")),
        el("p", { className: "hint" }, t("settings.fonts")))));
}

// Opens one of the project's fixed links (see PROJECT_LINKS in routes.py) in the user's own browser.
function linkButton(name, label, cls = "btn") {
  const b = button(t(label), () => busy(b, async () => {
    const r = await api(`open/${name}`, {});
    if (!r.opened) toast(t("support.copy", { url: r.url }));
  }), cls);
  return b;
}

// -- CSV import -----------------------------------------------------------------------------------

export async function renderImport(page) {
  const file = el("input", { type: "file", accept: ".csv,.txt", className: "visually-hidden", id: "csv-file" });
  const pasted = textarea({ rows: 5, placeholder: t("import.paste_placeholder") });
  const work = el("div", {});
  let text = "";

  const preview = async () => {
    const p = await api("import/csv/preview", { text });
    const pick = {};
    const options = [["", t("import.none")], ...p.columns.map((c, i) => [String(i), c || `#${i + 1}`])];
    const rows = p.fields.map((f) => {
      pick[f] = select(options, p.mapping[f] === null ? "" : String(p.mapping[f]), { "aria-label": t(`import.field.${f}`) });
      return el("tr", {}, el("th", { scope: "row" }, t(`import.field.${f}`)), el("td", {}, pick[f]));
    });
    const order = select([["dmy", t("import.dmy")], ["mdy", t("import.mdy")]], p.date_order);
    const go = button(t("import.go", { n: p.rows }), () => busy(go, async () => {
      const mapping = Object.fromEntries(Object.entries(pick).map(([f, s]) => [f, s.value === "" ? null : Number(s.value)]));
      const r = await api("import/csv", { text, mapping, date_order: order.value });
      work.replaceChildren(el("section", { className: "panel" }, el("h2", {}, t("import.result")),
        el("p", {}, t("import.done", { imported: r.imported, skipped: r.skipped })),
        r.unknown_stages.length ? el("p", { className: "warn" }, t("import.unknown_stages", { list: r.unknown_stages.join(", ") })) : null,
        r.bad_dates?.length ? el("p", { className: "warn" }, t("import.bad_dates", { list: r.bad_dates.join("; ") })) : null,
        el("div", { className: "actions left" }, el("a", { href: "#/pipeline", className: "btn btn-primary" }, t("pipeline.title")))));
    }), "btn btn-primary");
    work.replaceChildren(el("section", { className: "panel" }, el("h2", {}, t("import.match")), el("p", { className: "hint" }, t("import.match_hint")),
      el("table", { className: "grid-table narrow" }, el("tbody", {}, rows)),
      field(t("import.date_order"), order),
      el("h3", {}, t("import.sample")),
      el("div", { className: "table-wrap" }, el("table", { className: "grid-table" },
        el("thead", {}, el("tr", {}, p.columns.map((c) => el("th", { scope: "col" }, c)))),
        el("tbody", {}, p.sample.map((r) => el("tr", {}, r.map((c) => el("td", {}, c))))))),
      el("p", { className: "hint" }, t("import.chart_note")), el("div", { className: "actions" }, go)));
  };

  file.addEventListener("change", async () => {
    if (!file.files[0]) return;
    try { text = await readFile(file.files[0]); await preview(); } catch (err) { toast(err.message, "error"); }
    file.value = "";   // so picking the same file again works (the box only reacts to a change)
  });
  const usePaste = button(t("import.use_paste"), async () => {
    text = pasted.value;
    try { await preview(); } catch (err) { toast(err.message, "error"); }
  }, "btn");
  page.replaceChildren(el("section", { className: "panel" }, el("h1", {}, t("import.title")), el("p", { className: "hint" }, t("import.text")),
    el("div", { className: "actions left" }, el("label", { for: "csv-file", className: "btn btn-primary" }, t("import.pick_file")), file),
    field(t("import.or_paste"), pasted), el("div", { className: "actions left" }, usePaste),
    el("p", { className: "hint" }, t("import.test_first"))), work);
}

// A new recovery key (the old one stops working): for a lost key, or one never written down.
function recoveryBox(status) {
  const box = el("div", {});
  const pw = input({ type: "password", autocomplete: "current-password", id: "rk-pw" });
  const make = button(t("recovery.new"), () => busy(make, async () => {
    const r = await api("recovery/new", { password: pw.value });
    box.replaceChildren(recoveryKeyView(r.recovery_key, () => { box.replaceChildren(el("p", { className: "ok-note" }, t("recovery.done"))); }));
  }), "btn");
  box.append(el("h3", {}, t("recovery.title")),
    el("p", { className: "hint" }, t(status.has_recovery ? "recovery.text_has" : "recovery.text_none")),
    field(t("login.password"), pw), el("div", { className: "actions left" }, make));
  return box;
}
