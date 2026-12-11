// SPDX-License-Identifier: AGPL-3.0-or-later
// Start-up flow and the app frame.
//
//   not set up      -> setup wizard (language, login, then the rest)
//   locked          -> unlock
//   set up, open    -> wizard if unfinished, else the app (header + pages)
import { api, button, el, loadLanguage, onLock, setLettering, setTextSize, showError, t } from "./core.js";
import { unlockScreen } from "./login.js";
import { runWizard } from "./wizard.js";
import { renderDashboard } from "./dashboard.js";
import { renderAddJob, renderDetail, renderPipeline } from "./jobs.js";
import { renderProfile } from "./profile.js";
import { renderCvPage } from "./cv.js";
import { renderPrep } from "./prep.js";
import { renderSources } from "./sources.js";
import { renderReview, startTimeCounter } from "./wellbeing.js";
import { renderImport, renderSettings } from "./settings.js";
import { cvPrompt, translateLines, readCv, renderAI, rewriteLines } from "./ai.js";

const root = document.getElementById("app");

async function start() {
  let status, prefs;
  try {
    [status, prefs] = await Promise.all([api("status"), api("prefs")]);
  } catch (err) {
    root.replaceChildren(el("div", { className: "center" }, el("p", {}, "Can't reach the J.O.B.S. core.")));
    return;
  }
  windowMode = prefs.window;
  setLettering(prefs.lettering);
  setTextSize(prefs.text_size);
  const guess = (navigator.language || "en").toLowerCase().startsWith("pt") ? "pt-PT" : "en";
  await loadLanguage(prefs.language || guess);
  onLock.handler = () => start();

  if (!status.setup_done) {
    return centered(runWizard({ status, prefs, onDone: openApp }));
  }
  if (!status.unlocked) {
    // Unlocking counts as opening the app: the start-up animation may play again.
    return centered(el("div", { className: "panel card" }, unlockScreen(status, () => { sessionStorage.removeItem("jobsBooted"); openApp(); })));
  }
  openApp();
}

// Setup, unlock and other screens before the app: the "Exit full screen" button sits in a corner.
function centered(node) {
  root.replaceChildren(el("div", { className: "center" }, el("div", { className: "corner" }, exitFullButton()),
    el("p", { className: "center-brand" }, "J.O.B.S."), node));
}

let counting = false;
async function openApp() {
  if (!counting) { counting = true; startTimeCounter(); }  // time in use (ticks are refused while locked)
  const status = await api("status");
  const settings = await api("settings");
  if (settings.language) await loadLanguage(settings.language);
  if (!settings.setup_complete) {
    return centered(runWizard({ status, settings, onDone: openApp }));
  }
  shell(status);
}

async function lock() {
  window.onhashchange = null; // stop the page from asking for data while locking
  try { await api("lock", {}); } catch { /* already locked */ }
  location.hash = "";
  start();
}

// -- the app frame -------------------------------------------------------------------------

const NAV = [["home", "nav.home"], ["add", "nav.add"], ["pipeline", "nav.pipeline"], ["cv", "nav.cv"], ["prep", "nav.prep"], ["sources", "nav.sources"], ["profile", "nav.profile"], ["settings", "nav.settings"]];

// F11 switches between full screen and a maximised window (and saves the choice). Every
// "Exit full screen" button shows only while the window is in full screen.
let windowMode = "fullscreen";
function exitFullButton() {
  const b = button(t("nav.exit_fullscreen"), () => setWindow("maximized"), "btn btn-small exit-full", { title: "F11" });
  b.hidden = windowMode !== "fullscreen";
  return b;
}
window.addEventListener("jobs-window", (ev) => {
  windowMode = ev.detail;
  document.querySelectorAll(".exit-full").forEach((b) => { b.hidden = windowMode !== "fullscreen"; });
});
async function setWindow(mode) {
  try { await api("prefs", { window: mode }, "PUT"); } catch (err) { showError(err); }
  window.dispatchEvent(new CustomEvent("jobs-window", { detail: mode }));
}
document.addEventListener("keydown", async (ev) => {
  if (ev.key !== "F11") return;
  ev.preventDefault();
  const now = (await api("prefs")).window;
  setWindow(now === "fullscreen" ? "maximized" : "fullscreen");
});

async function shell(status) {
  const prefs = await api("prefs");
  const nav = el("nav", { "aria-label": t("nav.label"), className: "nav" });
  let page = el("main", { id: "page", className: "page", tabindex: "-1" });
  windowMode = prefs.window;
  const exitFull = exitFullButton();
  root.replaceChildren(
    el("header", { className: "topbar" },
      el("a", { href: "#/home", className: "brand" }, "J.O.B.S."),
      nav,
      el("div", { className: "topbar-right" }, exitFull, button(t("nav.lock"), lock, "btn btn-small"))),
    page);

  const route = async () => {
    const [name, arg] = (location.hash.replace(/^#\/?/, "") || "home").split("/");
    const isAdd = name === "add";
    nav.replaceChildren(...NAV.map(([key, label]) =>
      el("a", { href: `#/${key}`, className: "nav-link", "aria-current": name === key || (name === "job" && key === "pipeline") ? "page" : null }, t(label))));
    // Each visit draws into a fresh <main>: a slow page that finishes after the user moved on draws
    // into the old one, out of sight (it drew over the new page before).
    const here = page.cloneNode(false);
    page.replaceWith(here);
    page = here;
    here.replaceChildren(el("p", { className: "loading" }, t("common.loading")));
    try {
      const views = { home: renderDashboard, pipeline: renderPipeline, profile: renderProfile,
        settings: renderSettings, import: renderImport, ai: renderAI, job: (p) => renderDetail(p, Number(arg)),
        add: (p) => renderAddJob(p, isAdd && arg === "manual"), cv: (p) => renderCvPage(p, { readCv, rewriteLines, cvPrompt, translateLines }), prep: renderPrep, sources: renderSources, review: (p) => renderReview(p) };
      await (views[name] || renderDashboard)(here);
      if (here === page && !document.querySelector(".tour")) here.focus({ preventScroll: true });  // the tour keeps its focus
    } catch (err) {
      if (err.status === 423) return; // locked: start() takes over
      if (here !== page) return;
      here.replaceChildren(el("p", { className: "warn" }, err.message));
      showError(err);
    }
  };
  window.onhashchange = route;
  route();
}

start();
