// SPDX-License-Identifier: AGPL-3.0-or-later
// Time in the app, daily limit and rest days (reminders, never blocks), notifications, the weekly review.

import { api, busy, button, el, fmtDate, fmtNumber, select, t, toast } from "./core.js";

const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

// One minute of use is counted while the window is visible and was touched in the last 2 minutes.
export function startTimeCounter() {
  let lastInput = Date.now();
  for (const ev of ["keydown", "pointerdown", "pointermove", "wheel", "scroll"]) {
    addEventListener(ev, () => { lastInput = Date.now(); }, { passive: true });
  }
  setInterval(() => {
    if (document.visibilityState === "visible" && Date.now() - lastInput < 120000) api("time/tick", {}).catch(() => {});
  }, 60000);
}

// A desktop pop-up, when the user turned them on and the system allowed it.
let desktopOn = false;
export function setDesktop(on) { desktopOn = !!on; }
export function notifyDesktop(title, body) {
  try {
    if (desktopOn && "Notification" in window && Notification.permission === "granted") new Notification(title, { body });
  } catch { /* some windows have no notifications: the app shows everything inside anyway */ }
}

// The settings form (setup's Notifications step and Settings).
export function wellbeingForm(settings, onSaved) {
  const n = settings.notify || { desktop: false, digest: false };
  const desktop = el("input", { type: "checkbox", checked: n.desktop, id: "wb-desktop" });
  const digest = el("input", { type: "checkbox", checked: n.digest, id: "wb-digest" });
  const limit = select([["0", t("wb.limit.off")], ...[60, 90, 120, 180, 240].map((m) => [String(m), t("wb.limit.h", { h: fmtNumber(m / 60) })])],
    String(settings.daily_limit ?? 120), { id: "wb-limit" });
  const rest = DAYS.map((d) => [d, el("input", { type: "checkbox", checked: (settings.rest_days || []).includes(d) })]);
  const review = select(DAYS.map((d) => [d, t(`wb.day.${d}`)]), settings.review_day || "sun", { id: "wb-review" });
  const save = button(t("common.save"), () => busy(save, async () => {
    if (desktop.checked && "Notification" in window && Notification.permission === "default") {
      try { await Notification.requestPermission(); } catch { /* answered by the system */ }
    }
    if (desktop.checked && (!("Notification" in window) || Notification.permission !== "granted")) toast(t("wb.desktop_blocked"), "error");
    const body = { notify: { desktop: desktop.checked, digest: digest.checked }, daily_limit: Number(limit.value),
      rest_days: rest.filter(([, b]) => b.checked).map(([d]) => d), review_day: review.value };
    await api("settings", body, "PUT");
    setDesktop(desktop.checked);
    toast(t("common.saved"));
    onSaved?.(body);
  }), "btn btn-primary");
  return el("div", { className: "wb-form" },
    el("h3", {}, t("wb.notify.title")), el("p", { className: "hint" }, t("wb.notify.in_app")),
    el("label", { className: "option" }, desktop, " ", t("wb.notify.desktop")),
    el("label", { className: "option" }, digest, " ", t("wb.notify.digest")),
    el("h3", {}, t("wb.limits.title")), el("p", { className: "hint" }, t("wb.limits.text")),
    el("div", { className: "field" }, el("label", { for: "wb-limit" }, t("wb.limit.label")), limit),
    el("p", {}, t("wb.rest.label")), el("div", { className: "wb-days" }, rest.map(([d, b]) => el("label", { className: "option" }, b, " ", t(`wb.day.${d}`)))),
    el("div", { className: "field" }, el("label", { for: "wb-review" }, t("wb.review_day")), review),
    el("div", { className: "actions left" }, save));
}

// The gentle reminder on the dashboard (once a day; never blocks anything).
export function wellbeingBanner(w) {
  if (!w) return null;
  const key = `jobsWb-${new Date().toISOString().slice(0, 10)}`;
  const which = w.rest_day ? "rest" : w.over ? "over" : null;
  if (!which || sessionStorage.getItem(key) === which) return null;
  const box = el("div", { className: "panel wb-banner", role: "status" },
    el("p", {}, t(`wb.banner.${which}`, { h: Math.floor(w.minutes / 60), m: w.minutes % 60 })),
    button(t("wb.banner.ok"), () => { sessionStorage.setItem(key, which); box.remove(); }, "btn btn-small"));
  return box;
}

export async function renderReview(page, day) {
  const r = await api(`review${day ? `?day=${day}` : ""}`);
  const start = new Date(r.week + "T12:00:00");
  const shift = (n) => new Date(start.getTime() + n * 7 * 864e5).toISOString().slice(0, 10);
  const go = (d) => renderReview(page, d);
  const c = r.counts;
  page.replaceChildren(el("section", { className: "panel" },
    el("h1", {}, t("wb.review.title", { day: fmtDate(r.week) })),
    el("div", { className: "actions left" }, button(t("wb.review.prev"), () => go(shift(-1)), "btn btn-small"),
      button(t("wb.review.next"), () => go(shift(1)), "btn btn-small")),
    el("div", { className: "stat-row" }, ["applied", "replied", "interview", "offer", "rejected"].map((k) =>
      el("div", { className: "stat" }, el("strong", {}, String(c[k])), el("span", {}, t(`wb.count.${k}`))))),
    el("p", {}, t("wb.review.new_jobs", { n: r.new_jobs }), " · ",
      t("wb.review.time", { h: Math.floor(r.minutes / 60), m: r.minutes % 60 }),
      r.over_days ? " · " + t("wb.review.over_days", { n: r.over_days }) : ""),
    r.notes.length ? el("ul", { className: "wb-notes" }, r.notes.map((n) => el("li", {}, t(`wb.note.${n.id}`, n)))) : null,
    r.goals.length ? el("div", {}, el("h2", {}, t("wb.review.goals")), el("ul", {}, r.goals.map((g) =>
      el("li", {}, `${g.name}: ${g.done} / ${g.target} ${g.unit}`)))) : null,
    el("h2", {}, t("wb.review.coming")),
    r.next.length ? el("ul", {}, r.next.map((x) => el("li", {}, `${fmtDate(x.day)} · ${x.step} · `,
      el("a", { href: `#/job/${x.id}` }, x.company || x.role)))) : el("p", { className: "muted" }, t("wb.review.nothing"))));
}
