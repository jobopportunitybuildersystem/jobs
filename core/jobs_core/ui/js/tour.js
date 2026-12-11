// SPDX-License-Identifier: AGPL-3.0-or-later
// The short tutorial after setup: a guided tour that points at the real parts of the dashboard,
// one at a time. Back / Next / Skip; Esc skips. It can be shown again from Settings.

import { el, t } from "./core.js";

// What each step points at (null = no target, a card in the middle) and its text keys tour.<key>.title / .text.
const STEPS = [
  [null, "intro"],
  [".overview", "overview"],
  [".chart-panel", "chart"],
  [".queues", "queues"],
  [".ask-panel", "ask"],
  ["section[aria-labelledby=goals-h]", "goals"],
  [".review-link", "review"],
  ["section[aria-labelledby=next-h]", "coming"],
  ['.nav a[href="#/add"]', "add"],
  ['.nav a[href="#/pipeline"]', "pipeline"],
  [null, "job"],
  ['.nav a[href="#/cv"]', "cv"],
  ['.nav a[href="#/prep"]', "prep"],
  ['.nav a[href="#/sources"]', "sources"],
  ['.nav a[href="#/profile"]', "profile"],
  ['.nav a[href="#/settings"]', "settings"],
  [null, "done"],
];

export function startTour() {
  document.querySelector(".tour")?.remove();
  const before = document.activeElement;
  let i = 0;
  const layer = el("div", { className: "tour", role: "dialog", "aria-modal": "true", "aria-labelledby": "tour-title" });
  const close = (refocus = true) => {
    document.querySelectorAll(".tour-focus").forEach((n) => n.classList.remove("tour-focus"));
    layer.remove();
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("focusin", keepIn);
    window.removeEventListener("hashchange", onMove);
    if (refocus) before?.focus?.();
  };
  // A modal for the keyboard too: Tab stays in the card (it walked the dashboard hidden behind it,
  // and a menu link reached that way left the tour on top of the next page, blocking clicks).
  const buttons = () => [...layer.querySelectorAll("button")];
  const onKey = (ev) => {
    if (ev.key === "Escape") close();
    else if (ev.key === "Tab") {
      const b = buttons(), at = b.indexOf(document.activeElement);
      ev.preventDefault();
      b[(at + (ev.shiftKey ? -1 : 1) + b.length) % b.length]?.focus();
    }
  };
  const keepIn = (ev) => { if (!layer.contains(ev.target)) layer.querySelector(".btn-primary")?.focus(); };
  const onMove = () => close(false);   // another page: the tour can't point at this one's parts any more
  document.addEventListener("keydown", onKey);
  document.addEventListener("focusin", keepIn);
  window.addEventListener("hashchange", onMove);

  const draw = () => {
    const [selector, key] = STEPS[i];
    document.querySelectorAll(".tour-focus").forEach((n) => n.classList.remove("tour-focus"));
    const target = selector ? document.querySelector(selector) : null;
    const last = i === STEPS.length - 1;
    const card = el("div", { className: "tour-card panel" },
      el("p", { className: "tour-count muted" }, t("tour.count", { n: i + 1, total: STEPS.length })),
      el("h2", { id: "tour-title" }, t(`tour.${key}.title`)),
      el("p", {}, t(`tour.${key}.text`)),
      el("div", { className: "actions" },
        last ? null : el("button", { type: "button", className: "btn btn-small", on: { click: () => close() } }, t("tour.skip")),
        i > 0 ? el("button", { type: "button", className: "btn", on: { click: () => { i -= 1; draw(); } } }, t("tour.back")) : null,
        el("button", { type: "button", className: "btn btn-primary", on: { click: () => { if (last) close(); else { i += 1; draw(); } } } },
          last ? t("tour.finish") : t("tour.next"))));
    layer.replaceChildren(card);
    if (target) {
      target.classList.add("tour-focus");
      target.scrollIntoView({ block: "center" });  // instant, so the position below is right
      // The card goes below the part it explains, or above it; if neither fits, in a corner.
      const r = target.getBoundingClientRect();
      const h = card.offsetHeight + 16;
      const fits = window.innerHeight - r.bottom >= h || r.top >= h;
      const top = window.innerHeight - r.bottom >= h ? r.bottom + 16 : r.top >= h ? r.top - h : window.innerHeight - h;
      const maxLeft = window.innerWidth - card.offsetWidth - 12;
      card.style.top = `${Math.max(12, top)}px`;
      card.style.left = `${fits ? Math.min(Math.max(12, r.left), maxLeft) : maxLeft}px`;  // no room: bottom-right corner
      card.classList.add("placed");
    }
    card.querySelector(".btn-primary").focus();
  };
  document.body.append(layer);
  draw();
}
