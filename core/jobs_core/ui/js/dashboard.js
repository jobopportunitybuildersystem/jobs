// SPDX-License-Identifier: AGPL-3.0-or-later
// Home: overview, progress chart, Needs you / Your call, goals, Coming up.
// Every number comes from the core's database counts, never from the AI.
import { startTour } from "./tour.js";
import { askPanel, skipLine } from "./fit.js";
import { autoSync, emailCard, followUpDialog, syncButton } from "./mail.js";
import { autoScan } from "./sources.js";
import { setDesktop, wellbeingBanner } from "./wellbeing.js";
import { calendarDialog } from "./people.js";
import { api, busy, button, confirmBox, dateInput, dialog, el, field, fmtDate, fmtNumber, fmtWeekday, input, pixelBar, select,
  svg, t, toast, toastUndo, todayISO } from "./core.js";

const SERIES = [["applied", "#257de0"], ["replied", "#f47230"], ["interview", "#00b894"], ["offer", "#f2a600"], ["rejected", "#ee7fac"]];
const hidden = new Set(); // legend toggles, kept while the app is open
let period = "weeks";

export async function renderDashboard(page) {
  const firstVisit = !!sessionStorage.getItem("jobsWelcome");  // just finished setup: welcome, then the tutorial
  const [d, profile, settings, ai, apps] = await Promise.all([api(`dashboard?period=${period}`), api("profile"), api("settings"), api("ai"),
    api("applications")]);
  const redraw = () => renderDashboard(page);
  autoSync(d.mail, redraw);
  autoScan(d.sources_due, redraw);
  setDesktop(d.wellbeing?.notify?.desktop);
  page.replaceChildren(...[
    wellbeingBanner(d.wellbeing),
    overview(d, profile, settings),
    el("div", { className: "dash" },
      el("div", { className: "dash-main" }, chartPanel(d.stats, redraw),
        el("div", { className: "queues" }, needsYou(d.needs_you, redraw, d.emails, apps.filter((a) => a.stage !== "closed"), ai.config.provider !== "none", d.mail), yourCall(d.your_call, redraw))),
      el("div", { className: "dash-side" }, el("a", { href: "#/review", className: d.review_due ? "btn btn-primary review-link" : "btn btn-small review-link" },
          t(d.review_due ? "wb.review.due" : "wb.review.link")), askPanel(ai.config.provider, settings, redraw), goalsPanel(d.goals, redraw), comingUp(d.coming_up, redraw)))].filter(Boolean));
  if (firstVisit) startTour();
}

// -- overview -----------------------------------------------------------------------------

function greeting(name) {
  const first = (name || "").split(/\s+/)[0];
  if (sessionStorage.getItem("jobsWelcome")) {  // just finished setup: a one-time welcome
    sessionStorage.removeItem("jobsWelcome");
    return first ? t("dash.welcome_name", { name: first }) : t("dash.welcome");
  }
  const h = new Date().getHours();
  const part = h < 12 ? "morning" : h < 20 ? "afternoon" : "evening";
  return first ? t(`dash.good_${part}_name`, { name: first }) : t(`dash.good_${part}`);
}

function bootArt(settings) {
  // Plays the boot animation according to the setting; the still picture otherwise.
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const today = todayISO();
  let play = false;
  if (!reduced) {
    if (settings.animation === "every") play = !sessionStorage.getItem("jobsBooted");
    else if (settings.animation === "daily") play = settings.animation_last !== today;
    else if (settings.animation === "once") play = !settings.animation_last;
  }
  if (play) {
    sessionStorage.setItem("jobsBooted", "1");
    api("settings", { animation_last: today }, "PUT").catch(() => {});
  }
  return el("div", { className: "overview-art" },
    el("img", { src: play ? "/img/monitor.svg" : "/img/monitor-still.svg", alt: t("dash.art_alt") }));
}

function overview(d, profile, settings) {
  const needs = d.tiles.your_move;
  const dateLine = new Intl.DateTimeFormat(document.documentElement.lang, { weekday: "long", day: "numeric", month: "long" }).format(new Date());
  const tile = (n, key, href) => el("a", { href, className: "tile" }, el("span", { className: "tile-n" }, String(n)), el("span", {}, t(key)));
  return el("section", { className: "panel overview", "aria-label": t("dash.overview") },
    el("div", { className: "overview-text" },
      el("p", { className: "muted" }, dateLine, d.search_week ? ` · ${t("dash.search_week", { n: d.search_week })}` : ""),
      el("h1", { className: "headline" }, "Job Opportunity Builder System."),
      el("p", { className: "greet" }, greeting(profile.name), " ",
        needs ? el("strong", {}, t("dash.things_need_you", { n: needs })) : t("dash.nothing_needs_you")),
      el("div", { className: "tiles" },
        tile(d.tiles.your_move, "dash.tile.your_move", "#/home"), tile(d.tiles.waiting, "dash.tile.waiting", "#/pipeline"),
        tile(d.tiles.in_conversation, "dash.tile.in_conversation", "#/pipeline"),
        tile(d.tiles.replies_this_month, "dash.tile.replies_this_month", "#/pipeline"))),
    bootArt(settings));
}

// -- progress chart -------------------------------------------------------------------------

function chartPanel(stats, redraw) {
  const body = el("div", {});
  let asTable = false;
  const legend = el("div", { className: "legend", role: "group", "aria-label": t("chart.show_hide") });
  const drawLegend = () => legend.replaceChildren(...SERIES.map(([key, colour]) => {
    const b = el("button", { type: "button", className: "legend-item", "aria-pressed": String(!hidden.has(key)) },
      el("span", { className: "swatch", "aria-hidden": "true" }), `${t(`chart.${key}`)} ${stats.totals[key]}`);
    b.querySelector(".swatch").style.background = colour;
    b.addEventListener("click", () => { hidden.has(key) ? hidden.delete(key) : hidden.add(key); drawLegend(); drawBody(); });
    return b;
  }));
  const periodBtn = (p) => el("button", { type: "button", className: "seg" + (p === period ? " on" : ""), "aria-pressed": String(p === period),
    on: { click: () => { period = p; redraw(); } } }, t(`chart.${p}`));
  const tableBtn = button(t("chart.as_table"), () => { asTable = !asTable; tableBtn.textContent = t(asTable ? "chart.as_chart" : "chart.as_table"); drawBody(); }, "link");
  const drawBody = () => body.replaceChildren(asTable ? chartTable(stats) : blockChart(stats));
  drawLegend();
  drawBody();
  const best = stats.best !== null ? stats.buckets[stats.best] : null;
  return el("section", { className: "panel chart-panel", "aria-labelledby": "chart-h" },
    el("div", { className: "panel-head" }, el("h2", { id: "chart-h" }, t("chart.title")), legend,
      el("div", { className: "segmented", role: "group", "aria-label": t("chart.period") }, periodBtn("weeks"), periodBtn("months"))),
    body,
    el("div", { className: "panel-foot" },
      el("span", {}, t("chart.explain"), best ? " · " : "",
        best ? t(`chart.best_${period}`, { when: bucketLabel(best.start, true), sent: best.applied, replies: best.replied }) : ""),
      tableBtn));
}

const bucketLabel = (start, long) => period === "weeks" ? fmtDate(start, long ? undefined : "short")
  : fmtDate(start, long ? { month: "long", year: "numeric" } : { month: "short" });

function blockChart(stats) {
  const show = SERIES.filter(([k]) => !hidden.has(k));
  const up = show.filter(([k]) => k !== "rejected"), down = show.find(([k]) => k === "rejected");
  const n = stats.buckets.length;
  const max = Math.max(1, ...stats.buckets.flatMap((b) => show.map(([k]) => b[k])));
  const per = Math.ceil(max / 10); // items per block; 1 unless a bucket has more than 10
  const W = 900, left = 30, unit = 13, blk = 11, bw = 14, gap = 3, base = 6 + 10 * unit, gw = (W - left) / n;
  const nodes = [svg("rect", { x: left + gw * (n - 1) + 3, y: 2, width: gw - 6, height: base + 58, fill: "#E8ECF8" })];
  for (const v of [5, 10]) {
    const y = base - v * unit;
    nodes.push(svg("line", { x1: left, y1: y, x2: W, y2: y, stroke: "#C9D1DE", "stroke-dasharray": "2 4" }),
      svg("text", { x: left - 8, y: y + 4, "text-anchor": "end", class: "axis" }, fmtNumber(v * per)));
  }
  stats.buckets.forEach((b, i) => {
    const gx = left + gw * i + (gw - (up.length * bw + Math.max(0, up.length - 1) * gap)) / 2;
    const label = i === n - 1 ? t(`chart.this_${period === "weeks" ? "week" : "month"}`) : bucketLabel(b.start);
    up.forEach(([key, colour], j) => {
      if (b[key]) nodes.push(blocks(gx + j * (bw + gap), b[key], per, false, colour, `${label}: ${t(`chart.count.${key}`, { n: b[key] })}`));
    });
    if (down && b.rejected) nodes.push(blocks(left + gw * i + (gw - bw) / 2, b.rejected, per, true, down[1], `${label}: ${t("chart.count.rejected", { n: b.rejected })}`));
    nodes.push(svg("text", { x: left + gw * i + gw / 2, y: base + 56, "text-anchor": "middle", class: i === n - 1 ? "axis now" : "axis" }, label));
  });
  nodes.push(svg("rect", { x: left, y: base, width: W - left, height: 2, fill: "#1C2430" }));
  const summary = SERIES.map(([k]) => t(`chart.count.${k}`, { n: stats.totals[k] })).join(", ")   // "25 cvs sent", "1 replies" before;
  return el("div", {},
    el("p", { className: "hint" }, per > 1 ? t("chart.per_block", { n: per }) : t("chart.per_one")),   // the footer no longer says "1 block = 1 item" under "1 block = 3 items"
    svg("svg", { viewBox: `0 0 ${W} ${base + 64}`, class: "blockchart", role: "img", "shape-rendering": "crispEdges",
      "aria-label": t("chart.aria", { summary }) }, ...nodes));

  function blocks(x, value, per, downwards, colour, tip) {
    const count = Math.ceil(value / per);
    return svg("g", {}, svg("title", {}, tip), ...Array.from({ length: count }, (_, k) =>
      svg("rect", { x, y: downwards ? base + 2 + k * unit : base - 1 - blk - k * unit, width: bw, height: blk, fill: colour })));
  }
}

function chartTable(stats) {
  return el("div", { className: "table-wrap" }, el("table", { className: "grid-table" },
    el("caption", { className: "visually-hidden" }, t("chart.title")),
    el("thead", {}, el("tr", {}, el("th", { scope: "col" }, t(`chart.${period === "weeks" ? "week_of" : "month"}`)),
      SERIES.map(([k]) => el("th", { scope: "col" }, t(`chart.${k}`))))),
    el("tbody", {}, stats.buckets.map((b) => el("tr", {}, el("th", { scope: "row" }, bucketLabel(b.start, true)),
      SERIES.map(([k]) => el("td", {}, String(b[k]))))))));
}

// -- queues -------------------------------------------------------------------------------------

function queue(id, title, count, hint, items, empty, accent) {
  return el("section", { className: "panel queue" + (accent ? " accent" : ""), "aria-labelledby": id },
    el("div", { className: "queue-head" }, el("h2", { id }, title, " ", el("span", { className: "count" }, String(count))),
      el("p", { className: "muted" }, hint)),
    el("div", { className: "scroll queue-list" }, items.length ? items : el("p", { className: "muted empty" }, empty)));
}

function needsYou(list, redraw, emails = [], apps = [], hasAi = false, mailInfo = null) {
  const items = list.map((a) => {
    if (a.kind === "cv") {
      return el("article", { className: "card" }, el("a", { href: "#/cv", className: "card-title" }, t("dash.cv_title")),
        el("p", {}, t("dash.cv_detail")),
        el("div", { className: "actions left" }, el("a", { href: "#/cv", className: "btn btn-primary btn-small" }, t("dash.cv_open"))));
    }
    const title = a.kind === "due"
      ? (a.next_step || t("dash.next_step")) + " · " + (a.company || a.role)
      : t("dash.no_reply_for", { company: a.company || a.role, n: a.quiet_days });
    const detail = a.kind === "due"
      ? (a.late_days ? t("dash.late_by", { n: a.late_days }) : t("dash.due_today"))
      : [a.role, t(`stage.${a.stage}`)].filter(Boolean).join(" · ");
    const done = a.kind === "due"
      ? button(t("dash.mark_done"), () => busy(done, async () => {
        await api(`applications/${a.id}`, { next_step: "", next_step_date: "" }, "PATCH"); redraw();
      }), "btn btn-primary btn-small")
      : button(t("mail.follow_up"), () => followUpDialog(a.id, redraw), "btn btn-primary btn-small");
    const close = a.kind === "silent" && a.suggest_close ? button(t("dash.close_no_reply"), () => busy(close, async () => {
      const moved = await api(`applications/${a.id}/stage`, { stage: "closed", close_reason: "no_reply" });
      toastUndo(t("dash.closed_one", { name: a.company || a.role }), moved.undo, redraw); redraw();
    }), "btn btn-small") : null;
    return el("article", { className: "card" }, el("a", { href: `#/job/${a.id}`, className: "card-title" }, title),
      el("p", {}, detail), a.suggest_close ? el("p", { className: "hint" }, t("mail.close_hint")) : null,
      el("div", { className: "actions left" }, done, close));
  });
  // Many jobs silent for weeks: close them all at once (one by one was a long chore), with Undo.
  const stale = list.filter((a) => a.kind === "silent" && a.suggest_close);
  if (stale.length >= 2) {
    const all = button(t("dash.close_all", { n: stale.length }), () => busy(all, async () => {
      const names = stale.map((a) => [a.company, a.role].filter(Boolean).join(" · ")).join("\n");
      if (!(await confirmBox(t("dash.close_all_title", { n: stale.length }), names, t("dash.close_all", { n: stale.length })))) return;
      const res = await api("applications/close-silent", { ids: stale.map((a) => a.id) });
      toastUndo(t("dash.closed_all", { n: res.closed }), res.undo, redraw); redraw();
    }), "btn btn-small");
    items.unshift(el("article", { className: "card" }, el("p", { className: "card-title" }, t("dash.stale_title", { n: stale.length })),
      el("p", { className: "hint" }, t("dash.stale_hint")), el("div", { className: "actions left" }, all)));
  }
  if (mailInfo) items.unshift(...emails.map((e) => emailCard(e, apps, hasAi, redraw)));
  const q = queue("q-needs", t("dash.needs_you"), items.length, t("dash.needs_you_hint"), items, t("dash.needs_you_empty"), true);
  const sync = syncButton(mailInfo, redraw);
  if (sync) q.querySelector(".queue-head").append(sync);
  return q;
}

export function leadCard(a, redraw) {
  const accept = button(t("leads.accept"), () => busy(accept, async () => {
    const moved = await api(`applications/${a.id}/stage`, { stage: "saved" }); toastUndo(t("leads.accepted"), moved.undo, redraw); redraw();
  }), "btn btn-primary btn-small");
  const skip = button(t("leads.skip"), () => busy(skip, async () => {
    const moved = await api(`applications/${a.id}/stage`, { stage: "closed", close_reason: "skipped" });
    toastUndo(t("leads.skipped"), moved.undo, redraw); redraw();
  }), "btn btn-small");
  const meta = [a.location, a.work_type ? t(`work.${a.work_type}`) : "", a.salary, a.deadline ? t("leads.closes", { date: fmtDate(a.deadline) }) : ""]
    .filter(Boolean).join(" · ");
  return el("article", { className: "card" }, el("a", { href: `#/job/${a.id}`, className: "card-title" },
    [a.role, a.company].filter(Boolean).join(" · ") || a.url || t("leads.untitled")), meta ? el("p", {}, meta) : null,
    a.fit || a.source ? el("p", {}, a.fit ? el("span", { className: `tag fit-${a.fit}` }, t(`fit.verdict.${a.fit}`)) : null, " ",
      a.source ? el("span", { className: "hint" }, t("src.from", { source: a.source.replace(/^[a-z]+:/, "") })) : null) : null,
    skipLine(a.skip), el("div", { className: "actions left" }, accept, skip));
}

function yourCall(list, redraw) {
  const sec = queue("q-call", t("dash.your_call"), list.length, t("dash.your_call_hint"), list.map((a) => leadCard(a, redraw)), t("dash.your_call_empty"));
  sec.querySelector(".queue-list").append(el("a", { href: "#/add", className: "btn btn-small add-link" }, t("nav.add")));
  return sec;
}

// -- goals --------------------------------------------------------------------------------------------

function goalsPanel(goals, redraw) {
  const rows = goals.map((g) => {
    const unit = g.unit ? ` ${g.unit}` : "";
    const label = `${g.name}: ${fmtNumber(g.done)} / ${fmtNumber(g.target)}${unit}`;
    const plus = g.counts === "manual" ? button("+1", () => busy(plus, async () => { await api(`goals/${g.id}/log`, { amount: 1 }); redraw(); }),
      "btn btn-tiny", { "aria-label": t("goals.add_one", { name: g.name }) }) : null;
    return el("div", { className: "goal" }, el("div", { className: "goal-top" }, el("span", {}, g.name),
      el("span", {}, el("strong", {}, `${fmtNumber(g.done)}/${fmtNumber(g.target)}`), unit, plus ? " " : "", plus)),
    pixelBar(g.done, g.target, label));
  });
  return el("section", { className: "panel side-panel", "aria-labelledby": "goals-h" },
    el("div", { className: "panel-head" }, el("h2", { id: "goals-h" }, t("goals.this_week")),
      button(t("goals.edit"), () => editGoals(goals, redraw), "link")),
    rows.length ? rows : el("p", { className: "muted" }, t("goals.none")));
}

async function editGoals(goals, redraw) {
  const rows = goals.map((g) => ({ g, name: input({ value: g.name }), target: input({ type: "number", min: 1, max: 1000, value: g.target, className: "short" }),
    unit: input({ value: g.unit, className: "short" }), del: el("input", { type: "checkbox" }) }));
  const add = { name: input({ placeholder: t("goals.new_name") }), target: input({ type: "number", min: 1, max: 1000, value: 3, className: "short" }),
    unit: input({ className: "short", placeholder: t("goals.unit") }), counts: select([["manual", t("goals.counts.manual")], ["applications", t("goals.counts.applications")]], "manual") };
  // Everything is checked before anything is saved, and a problem keeps the dialog open: one bad
  // target saved the rows before it, lost the rest and closed the dialog.
  const problem = el("p", { className: "warn", role: "alert", hidden: true });
  const okTarget = (v) => Number.isInteger(Number(v)) && Number(v) >= 1 && Number(v) <= 1000;
  const save = (close) => { const b = button(t("common.save"), () => busy(b, async () => {
    const kept = rows.filter((r) => !r.del.checked);
    const bad = kept.find((r) => !r.name.value.trim() || !okTarget(r.target.value))
      || (add.name.value.trim() && !okTarget(add.target.value) ? add : null);
    problem.hidden = !bad;
    if (bad) { problem.textContent = t("goals.check"); (bad.name.value.trim() ? bad.target : bad.name).focus(); return; }
    for (const r of rows) {
      if (r.del.checked) await api(`goals/${r.g.id}`, undefined, "DELETE");
      else await api(`goals/${r.g.id}`, { name: r.name.value, target: Number(r.target.value), unit: r.unit.value }, "PATCH");
    }
    if (add.name.value.trim()) await api("goals", { name: add.name.value, target: Number(add.target.value), unit: add.unit.value, counts: add.counts.value });
    close(true);
  }), "btn btn-primary"); return b; };
  const ok = await dialog(t("goals.edit_title"), (close) => el("div", {},
    el("table", { className: "grid-table" }, el("thead", {}, el("tr", {}, ["goals.name", "goals.target_per_week", "goals.unit", "common.delete"]
      .map((k) => el("th", { scope: "col" }, t(k))))),
    el("tbody", {}, rows.map((r) => el("tr", {}, el("td", {}, r.name), el("td", {}, r.target), el("td", {}, r.unit), el("td", {}, r.del))))),
    el("h3", {}, t("goals.add")), el("div", { className: "row wrap" }, field(t("goals.name"), add.name), field(t("goals.target_per_week"), add.target),
      field(t("goals.unit"), add.unit), field(t("goals.counts"), add.counts)),
    problem, el("div", { className: "actions" }, button(t("common.cancel"), () => close(false), "btn"), save(close))));
  if (ok) redraw();
}

// -- coming up -----------------------------------------------------------------------------------------

// "today", "tomorrow", "in 14 days": the countdown Tiago asked for (exams above all).
function countdown(day) {
  const days = Math.round((Date.parse(day) - Date.parse(todayISO())) / 86400000);
  return days <= 0 ? t("dash.today") : days === 1 ? t("dash.tomorrow") : t("dash.in_days", { n: days });
}

function comingUp(items, redraw) {
  const list = items.map((it, i) => {
    const title = it.kind === "date" ? it.title
      : it.kind === "deadline" ? t("dash.deadline", { company: it.company || it.role })
        : `${it.title || t(`stage.${it.stage}`)} · ${it.company || it.role}`;
    const sub = it.kind === "date" ? it.note : it.kind === "deadline" ? it.role : it.role;
    const del = it.kind === "date" ? button("×", async () => {
      if (await confirmBox(t("dash.remove_date"), it.title, t("common.delete"), true)) { await api(`dates/${it.date_id}`, undefined, "DELETE"); redraw(); }
    }, "btn btn-tiny", { "aria-label": t("dash.remove_date_named", { title: it.title }) }) : null;
    const cal = button("📅", () => calendarDialog({ title, day: it.day, notes: sub || "" }), "btn btn-tiny",
      { "aria-label": t("cal.add_named", { title }), title: t("cal.add") });
    return el("li", { className: "event" },
      el("div", { className: "datebox" + (i === 0 ? " first" : "") }, el("span", {}, fmtWeekday(it.day)), el("strong", {}, it.day.slice(8).replace(/^0/, ""))),
      el("div", { className: "event-text" }, it.application_id ? el("a", { href: `#/job/${it.application_id}` }, title) : el("span", { className: "strong" }, title),
        el("span", { className: "countdown" }, countdown(it.day)),
        el("span", { className: "muted" }, [fmtDate(it.day), sub].filter(Boolean).join(" · "))), cal, del);
  });
  return el("section", { className: "panel side-panel grow", "aria-labelledby": "next-h" },
    el("div", { className: "panel-head" }, el("h2", { id: "next-h" }, t("dash.coming_up")), button(t("dash.add_date"), () => addDate(redraw), "link")),
    el("ol", { className: "scroll events" }, list.length ? list : el("li", { className: "muted" }, t("dash.coming_up_empty"))));
}

async function addDate(redraw) {
  const title = input({ placeholder: t("dash.date_example") }), day = dateInput(), note = input();
  // Saved inside the dialog: a wrong date keeps it open with what was typed (it closed and lost it all).
  const ok = await dialog(t("dash.add_date"), (close) => {
    const save = button(t("common.save"), () => busy(save, async () => {
      await api("dates", { title: title.value, day: day.iso(), note: note.value });
      close(true);
    }), "btn btn-primary");
    return el("div", {}, field(t("dash.date_what"), title), field(t("dash.date_when") + " " + t("date.format"), day),
      field(t("dash.date_note"), note), el("div", { className: "actions" }, button(t("common.cancel"), () => close(false), "btn"), save));
  });
  if (ok) redraw();
}
