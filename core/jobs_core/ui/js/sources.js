// SPDX-License-Identifier: AGPL-3.0-or-later
// Finding jobs: the user's sources (careers pages, feeds, web searches, job-site alert emails), how often
// they're checked, and the web search service. New jobs go to "Your call" (sources.py does the work).

import { api, busy, button, confirmBox, coreText, el, fmtDate, prosCons, select, t, toast } from "./core.js";
import { notifyDesktop } from "./wellbeing.js";

const TAVILY = "https://tavily.com";

// The web search service form (setup and the Sources page).
export function searchForm(cfg, onSaved) {
  const provider = select([["none", t("src.search.none")], ["tavily", "Tavily"], ["searxng", "SearXNG"]], cfg.provider || "none", { id: "src-provider" });
  const key = el("input", { type: "password", id: "src-key", autocomplete: "off", placeholder: cfg.has_key ? t("mail.password_kept") : "tvly-…" });
  const url = el("input", { type: "text", id: "src-url", value: cfg.url || "", placeholder: "http://192.168.1.20:8080" });
  const keyRow = el("div", { className: "field" }, el("label", { for: "src-key" }, t("src.search.key")), key,
    el("p", { className: "hint" }, t("src.search.tavily_help"), " ", el("a", { href: TAVILY, target: "_blank", rel: "noopener" }, TAVILY)));
  const urlRow = el("div", { className: "field" }, el("label", { for: "src-url" }, t("src.search.url")), url,
    el("p", { className: "hint" }, t("src.search.searxng_help")));
  const pc = el("div", {});   // pros and cons of the chosen search (a fixed rule: every choice shows them)
  const show = () => {
    keyRow.hidden = provider.value !== "tavily"; urlRow.hidden = provider.value !== "searxng";
    pc.replaceChildren(prosCons(`src.p.${provider.value}`));
  };
  provider.addEventListener("change", show);
  show();
  const save = button(t("common.save"), () => busy(save, async () => {
    const r = await api("sources/search", { provider: provider.value, key: key.value, url: url.value }, "PUT");
    toast(t("common.saved")); onSaved?.(r);
  }), "btn btn-primary");
  return el("div", { className: "src-search" }, el("p", { className: "hint" }, t("src.search.text")),
    el("div", { className: "field" }, el("label", { for: "src-provider" }, t("src.search.provider")), provider), pc, keyRow, urlRow,
    el("div", { className: "actions left" }, save));
}

export function addForm(onAdded) {
  const kind = select([["careers", t("src.kind.careers")], ["feed", t("src.kind.feed")], ["search", t("src.kind.search")]], "careers", { id: "src-kind" });
  const what = el("input", { type: "text", id: "src-what", maxLength: 500 });
  const name = el("input", { type: "text", id: "src-name", maxLength: 80 });
  const all = el("input", { type: "checkbox", id: "src-all" });
  const label = el("label", { for: "src-what" }, t("src.add.url"));
  const hint = el("p", { className: "hint" });
  const show = () => {
    label.textContent = t(kind.value === "search" ? "src.add.query" : "src.add.url");
    hint.textContent = t(`src.add.hint.${kind.value}`);
  };
  kind.addEventListener("change", show);
  show();
  const add = button(t("src.add.button"), () => busy(add, async () => {
    const body = { kind: kind.value, name: name.value, all_jobs: all.checked, [kind.value === "search" ? "query" : "url"]: what.value };
    await api("sources", body);
    what.value = ""; name.value = ""; toast(t("src.added")); onAdded();
  }), "btn btn-primary");
  return el("div", { className: "src-add" }, el("div", { className: "field" }, el("label", { for: "src-kind" }, t("src.add.kind")), kind),
    el("div", { className: "field" }, label, what, hint),
    el("div", { className: "field" }, el("label", { for: "src-name" }, t("src.add.name")), name),
    el("label", { className: "option" }, all, " ", t("src.add.all")), el("div", { className: "actions left" }, add));
}

function sourceRow(s, reload) {
  const on = el("input", { type: "checkbox", checked: s.on, "aria-label": t("src.on"),
    on: { change: async () => { await api(`sources/${s.id}`, { on: on.checked }, "PATCH"); } } });
  const state = s.error ? el("p", { className: "warn", title: s.detail || null }, coreText(s.error))
    : s.last ? el("p", { className: "hint" }, t("src.last", { day: fmtDate(s.last.slice(0, 10)), time: s.last.slice(11, 16), found: s.found ?? 0, added: s.count }))
      : el("p", { className: "hint" }, t("src.never"));
  const check = button(t("src.check_one"), () => busy(check, async () => { await runScan(s.id); reload(); }), "btn btn-tiny");
  const del = button(t("common.delete"), () => busy(del, async () => {
    if (!(await confirmBox(t("src.delete_title"), s.name, t("common.delete"), true))) return;
    await api(`sources/${s.id}`, undefined, "DELETE"); reload();
  }), "btn btn-tiny");
  return el("li", { className: "src-row" }, el("label", { className: "option" }, on, " ", el("strong", {}, s.name)), " ",
    el("span", { className: "tag" }, t(`src.kind.${s.kind}`)), s.all_jobs ? el("span", { className: "tag" }, t("src.all_jobs")) : null,
    el("p", { className: "hint" }, s.url || s.query), state, el("div", { className: "actions left" }, check, del));
}

async function runScan(only) {
  let st = (await api("sources/scan", only ? { only } : {})).status;
  for (let i = 0; i < 300 && st.state === "running"; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    st = (await api("sources")).status;
  }
  if (st.state === "error") toast(coreText(st.error), "error");
  else if (st.counts) {
    // "Checked 17 sources: 0 jobs seen" sounded like success when all 17 had failed.
    toast(st.counts.failed ? t(st.counts.failed === st.counts.checked ? "src.scanned_all_failed" : "src.scanned_failed", st.counts) : t("src.scanned", st.counts),
      st.counts.failed ? "error" : undefined);
    if (st.counts.added) notifyDesktop("J.O.B.S.", t("src.scanned", st.counts));
  }
}

// Checks the sources when the dashboard opens, if they're due (at most once every 30 minutes per session).
let autoAt = 0;
export function autoScan(due, redraw) {
  if (!due || Date.now() - autoAt < 30 * 60 * 1000) return;
  autoAt = Date.now();
  runScan(null).then(redraw).catch(() => {});
}

export async function renderSources(page) {
  const d = await api("sources");
  const reload = () => renderSources(page);
  const every = select(["6h", "12h", "24h", "manual"].map((v) => [v, t(`src.every.${v}`)]), d.scan_every, { id: "src-every" });
  every.addEventListener("change", async () => { await api("settings", { scan_every: every.value }, "PUT"); toast(t("common.saved")); });
  const checkAll = button(t("src.check_all"), () => busy(checkAll, async () => { await runScan(null); reload(); }), "btn btn-primary");
  const alerts = el("input", { type: "checkbox", checked: d.alerts, id: "src-alerts",
    on: { change: async () => { await api("sources/alerts", { on: alerts.checked }, "PUT"); } } });
  page.replaceChildren(
    el("section", { className: "panel" }, el("h1", {}, t("src.title")), el("p", { className: "hint" }, t("src.text")),
      d.targets.length ? el("p", {}, t("src.targets", { list: d.targets.join(", ") })) : el("p", { className: "warn" }, t("src.no_targets")),
      el("div", { className: "field" }, el("label", { for: "src-every" }, t("src.every.label")), every),
      el("div", { className: "actions left" }, checkAll,
        el("span", { className: "hint" }, d.last_scan ? t("src.last_scan", { day: fmtDate(d.last_scan.slice(0, 10)), time: d.last_scan.slice(11, 16) }) : ""))),
    el("section", { className: "panel" }, el("h2", {}, t("src.alerts.title")),
      el("label", { className: "option" }, alerts, " ", t("src.alerts.on")),
      el("p", { className: "hint" }, t(d.mail_set_up ? "src.alerts.text" : "src.alerts.no_mail"))),
    el("section", { className: "panel" }, el("h2", {}, t("src.list.title")),
      d.sources.length ? el("ul", { className: "src-list" }, d.sources.map((s) => sourceRow(s, reload))) : el("p", { className: "muted" }, t("src.list.none")),
      el("h3", {}, t("src.add.title")), addForm(reload),
      d.suggestions.length ? el("div", {}, el("h3", {}, t("src.suggest.title")), el("ul", {}, d.suggestions.map((sg) => el("li", {}, sg.query, " ",
        button(t("src.add.button"), async (ev) => busy(ev.target, async () => { await api("sources", sg); reload(); }), "btn btn-tiny"))))) : null),
    el("section", { className: "panel" }, el("h2", {}, t("src.search.title")), searchForm(d.search, reload)));
}
