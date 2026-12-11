// SPDX-License-Identifier: AGPL-3.0-or-later
// AI setup (where the AI runs, with honest pros and cons), usage, the self-test,
// and running AI tasks: consent before sending anything online, progress, and the results.
import { api, button, busy, confirmBox, coreText, dialog, el, field, fmtDate, fmtNumber, input, readFile, select, t, toast } from "./core.js";

const MAIN = ["local", "free", "chatgpt", "openrouter", "none"];
const FREE = ["openrouter", "groq", "mistral", "cloudflare"];  // services with a free plan, on the "Free AI" page
const PAID = ["openai", "anthropic", "gemini"];  // every request costs money
// OpenRouter's free models end in ":free"; "openrouter/free" is its router that picks one of them
// (the same rule as openrouter_free() in ai/providers.py).
const openRouterFree = (model) => model.endsWith(":free") || model === "openrouter/free";
// A paid model: every request costs money.
const isPaid = (id, model) => PAID.includes(id) || (id === "openrouter" && !!model && !openRouterFree(model));
let preferFree = false;  // opened from the "Free AI" page: OpenRouter lists only free models
const MORE = ["openai", "anthropic", "gemini", "mistral", "groq", "cloudflare", "ollama", "lmstudio", "custom"];
const NAMES = { local: null, chatgpt: "ChatGPT", openrouter: "OpenRouter", none: null, openai: "OpenAI",
  anthropic: "Anthropic (Claude)", gemini: "Google Gemini", mistral: "Mistral", groq: "Groq", ollama: "Ollama",
  lmstudio: "LM Studio", cloudflare: "Cloudflare Workers AI", custom: null };
export const providerName = (id) => NAMES[id] || t(`ai.name.${id}`);
const gb = (bytes) => fmtNumber(bytes / 1024 ** 3);
const mb = (bytes) => fmtNumber(bytes / 1024 ** 2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// replaceChildren() would show null as the text "null": leave out empty parts.
const fill = (node, ...kids) => node.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));

// The error message to show for an AI problem: a translation by code, plus the details for technical ones.
export function aiError(err) {
  const code = err?.data?.code || err?.code;
  if (!code) return err.message || String(err);
  const known = t(`ai.err.${code}`);
  if (known.startsWith("ai.err.")) return err.message || err.error;
  return ["engine", "error", "key", "network", "credit", "rate"].includes(code) ? `${known} (${err.message || err.error})` : known;
}

function prosCons(id, vars = {}) {
  const list = (key, cls) => el("ul", { className: cls }, t(key, vars).split("|").map((line) => el("li", {}, line)));
  const generic = MORE.includes(id) && !["ollama", "lmstudio", "custom", "cloudflare"].includes(id);
  const base = generic ? "ai.p.key" : `ai.p.${id}`;
  return el("div", { className: "proscons" }, list(`${base}.pros`, "pros"), list(`${base}.cons`, "cons"),
    ["gemini", "groq", "mistral"].includes(id) ? el("p", { className: "hint" }, t(`ai.p.${id}.note`)) : null);
}

// -- the setup panel (AI setup page and wizard step) ---------------------------------------------------

export async function aiSetup(holder, { onSaved, wizard = false } = {}) {
  holder.id = "ai-holder";  // sign-out redraws it
  const info = await api("ai");
  const cfg = info.config;
  let choice = cfg.provider;
  let fromFree = false;
  const detail = el("div", {});
  const cards = el("div", { className: "ai-cards", role: "radiogroup", "aria-label": t("ai.where") });
  const more = el("details", { className: "ai-more" }, el("summary", {}, t("ai.more_options")));
  const moreCards = el("div", { className: "ai-cards" });
  more.append(el("p", { className: "hint" }, t("ai.more_hint")), moreCards);
  if (MORE.includes(choice)) more.open = true;

  const card = (id) => el("label", { className: "ai-card" + (id === choice ? " on" : "") },
    el("input", { type: "radio", name: "ai-choice", value: id, checked: id === choice,
      on: { change: () => { choice = id; draw(); } } }),
    el("strong", {}, providerName(id)), el("span", { className: "hint" }, t(`ai.short.${id}`, { name: providerName(id) })));

  // "Free AI": one page with every free option and its catches; picking one opens its own panel.
  const freePanel = () => el("section", { className: "panel ai-detail" }, el("h2", {}, t("ai.name.free")),
    el("p", {}, t("ai.free.intro")),
    el("div", { className: "ai-free" }, FREE.map((id) => el("div", { className: "ai-free-opt" },
      el("h3", {}, providerName(id)), el("p", { className: "hint" }, t(`ai.free.${id}`)),
      button(t("ai.free.pick", { name: providerName(id) }), () => { choice = id; fromFree = true; preferFree = true; draw(); }, "btn")))),
    el("p", { className: "hint" }, t("ai.free.waits")));

  function draw() {
    fill(cards, ...MAIN.map(card));
    fill(moreCards, ...MORE.map(card));
    if (choice === "free") return fill(detail, freePanel());
    const back = fromFree && FREE.includes(choice)
      ? el("p", {}, button(t("ai.free.back"), () => { choice = "free"; fromFree = false; draw(); }, "btn btn-small")) : null;
    const risk = choice === cfg.provider ? cfg.may_train : ["mistral", "gemini"].includes(choice) ? choice : "";
    fill(detail, back, el("section", { className: "panel ai-detail" }, el("h2", {}, providerName(choice)),
      prosCons(choice, { name: providerName(choice), size: localSize(info) }),
      risk ? el("p", { className: "warn" }, t(`ai.train.${risk}`), " ", t("ai.train.cv_rule")) : null,
      ...panelFor(choice, info, save)));
  }

  async function save(extra = {}) {
    await api("ai", { provider: choice, ...extra }, "PUT");
    toast(t("ai.saved", { name: providerName(choice) }));
    if (onSaved) onSaved(choice);
    return aiSetup(holder, { onSaved, wizard });
  }

  fill(holder, ...[
    el("p", {}, t("ai.intro")), el("p", { className: "hint" }, t("ai.framework")),
    cards, more, detail,
    cfg.provider !== "none" ? selfTestPanel(info) : null,
    privacyPanel(cfg), wizard ? null : usagePanel(info)].filter(Boolean));
  draw();
}

function localSize(info) {
  const rec = info.catalog.models.find((m) => m.id === info.hardware.recommended);
  const eng = info.catalog.engine.options.cpu;
  return rec && eng ? gb(rec.bytes + eng.bytes) : "?";
}

function panelFor(id, info, save) {
  if (id === "none") return [el("p", {}, t("ai.none_text")), el("div", { className: "actions" },
    button(t("ai.use_none"), (ev) => busy(ev.target, () => save()), "btn btn-primary"))];
  if (id === "local") return localPanel(info, save);
  if (id === "chatgpt") return chatgptPanel(info, save);
  return keyPanel(id, info, save);
}

// The AI on this computer: model and engine choice with explicit sizes, download, remove.
function localPanel(info, save) {
  const hw = info.hardware;
  const cfg = info.config.local;
  if (!hw.platform) return [el("p", { className: "warn" }, t("ai.local.unsupported"))];
  const rec = () => info.config.card_check?.recommended;
  // Nothing set up yet: follow the graphics card check, if there was one; else the memory-based pick.
  const fresh = !cfg.model;
  let model = fresh ? rec()?.model || hw.recommended : cfg.model;
  let accel = fresh ? rec()?.accel || cfg.accel || "cpu" : cfg.accel || "cpu";
  const box = el("div", {});
  const progress = el("div", { className: "ai-progress" });

  // The graphics card check: the AI engine's own list of the chips it can use (needs its small
  // graphics engine). Then the recommended setting and model fill in.
  const cardCheck = () => {
    const vk = info.catalog.engine.options.vulkan;
    if (!vk) return null;
    const have = info.installed.engines.includes("vulkan");
    const r = rec();
    const found = !r ? null
      : r.accel === "vulkan" ? el("p", { className: "ok-note" }, t("ai.card.found", { card: r.card, gb: r.card_gb }))
        : r.card ? el("p", { className: "warn" }, t("ai.card.too_small", { card: r.card, gb: r.card_gb }))
          : el("p", { className: "hint" }, t("ai.card.none"));
    const btn = button(have ? t("ai.card.check") : t("ai.card.check_dl", { size: mb(vk.bytes) }), (ev) => busy(ev.target, async () => {
      if (!have) {
        await api("ai/local/download", { model: null, accel: "vulkan" });
        await watchDownload(progress);
        info.installed.engines.push("vulkan");
      }
      info.config.card_check = await api("ai/local/check", {}, "POST");
      model = rec().model; accel = rec().accel;
      draw();
    }), r ? "btn" : "btn btn-primary");
    return el("div", { className: "ai-card-check" }, el("h3", {}, t("ai.card.title")),
      found, el("p", { className: "hint" }, t("ai.card.hint")), el("div", { className: "actions left" }, btn));
  };

  const draw = () => {
    const recommended = rec()?.model || hw.recommended;
    const eng = info.catalog.engine.options[accel];
    const engineHave = info.installed.engines.includes(accel);
    const modelHave = info.installed.models.includes(model);
    const m = info.catalog.models.find((x) => x.id === model);
    const total = (engineHave ? 0 : eng.bytes) + (modelHave ? 0 : m.bytes);
    const rows = info.catalog.models.map((x) => el("label", { className: "ai-model" + (x.id === model ? " on" : "") },
      el("input", { type: "radio", name: "ai-model", value: x.id, checked: x.id === model, on: { change: () => { model = x.id; draw(); } } }),
      el("strong", {}, x.label), " ", el("span", { className: "num" }, `${gb(x.bytes)} GB`),
      x.id === recommended ? el("span", { className: "tag tag-ok" }, t("ai.local.recommended")) : null,
      info.installed.models.includes(x.id) ? el("span", { className: "tag" }, t("ai.local.downloaded")) : null,
      el("span", { className: "hint block" }, t(`ai.local.tier.${x.tier}`, { ram: x.min_ram_gb }), " ",
        t("ai.local.licence", { licence: x.licence }))));
    const accelSel = select(Object.keys(info.catalog.engine.options).map((a) => [a, t(`ai.local.accel.${a}`)]), accel);
    accelSel.addEventListener("change", () => { accel = accelSel.value; draw(); });
    const dl = button(total ? t("ai.local.download", { size: gb(total) }) : t("ai.local.use"), (ev) => busy(ev.target, async () => {
      if (!total) return save({ local: { model, accel } });
      await api("ai/local/download", { model, accel });
      await watchDownload(progress);
      await save({ local: { model, accel } });
    }), "btn btn-primary");
    const removeModel = info.installed.models.includes(model) ? button(t("ai.local.remove_model"), (ev) => busy(ev.target, async () => {
      info.installed = await api(`ai/local/model/${model}`, undefined, "DELETE"); draw();
    }), "btn") : null;
    fill(box, 
      el("p", {}, t("ai.local.this_computer", { ram: hw.ram_gb ?? "?", threads: hw.cpu_threads })),
      hw.too_small ? el("p", { className: "warn" }, t("ai.local.too_small")) : null,
      cardCheck(),
      el("h3", {}, t("ai.local.model")), el("div", { className: "ai-models" }, rows),
      field(t("ai.local.accel"), accelSel, t(`ai.local.accel.${accel}.hint`)),
      el("p", { className: "ai-sizes" }, t("ai.local.sizes", {
        engine: engineHave ? t("ai.local.have") : `${mb(eng.bytes)} MB`,
        model: modelHave ? t("ai.local.have") : `${gb(m.bytes)} GB`, total: gb(total) })),
      el("p", { className: "hint" }, t("ai.local.where", { version: info.catalog.engine.version })),
      el("div", { className: "actions left" }, dl, removeModel), progress);
  };
  draw();
  if (info.download.state === "downloading" || info.download.state === "unpacking") watchDownload(progress);
  return [box];
}

async function watchDownload(progress) {
  const cancel = button(t("common.cancel"), () => api("ai/local/cancel", {}), "btn btn-small");
  for (;;) {
    const s = await api("ai/local/download");
    if (s.state === "downloading" || s.state === "unpacking") {
      const pct = s.total_bytes ? Math.floor((100 * s.done_bytes) / s.total_bytes) : 0;
      fill(progress, 
        el("div", { className: "segbar big", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 },
          Array.from({ length: 20 }, (_, i) => el("span", { className: i < pct / 5 ? "on" : "" }))),
        el("p", {}, s.state === "unpacking" ? t("ai.local.unpacking")
          : t("ai.local.progress", { done: gb(s.done_bytes), total: gb(s.total_bytes), pct })), cancel);
      await sleep(1000);
      continue;
    }
    fill(progress);
    if (s.state === "done") return s;
    throw new Error(s.state === "cancelled" ? t("ai.local.cancelled") : s.error);
  }
}

function chatgptPanel(info, save) {
  const c = info.config.chatgpt;
  const box = el("div", {});
  const status = el("div", {});
  if (!c.signed_in) {
    const go = button(t("ai.chatgpt.continue"), (ev) => busy(ev.target, async () => {
      const r = await api("ai/chatgpt/start", {});
      const show = (text, url) => fill(status, el("p", {}, text), el("p", { className: "url muted" }, url),
        button(t("ai.chatgpt.copy"), async () => {
          try { await navigator.clipboard.writeText(url); toast(t("jobs.link_copied")); } catch { /* shown above */ }
        }, "btn btn-small"));
      let shown = r.url;
      show(t(r.opened ? "ai.chatgpt.waiting" : "ai.chatgpt.open_yourself"), r.url);
      // The core waits up to 30 minutes (making a new ChatGPT account takes a while); this polls a bit longer.
      // How it ended stays on screen in place of "Waiting…" (not only in a toast that goes away).
      const ended = (text) => fill(status, el("p", { className: "warn", role: "alert" }, text));
      for (let i = 0; i < 960; i++) {
        await sleep(2000);
        const s = await api("ai/chatgpt/status");
        // OpenAI asked for one more sign-in (its recovery for a refused code): the browser went there.
        if (s.state === "waiting" && s.url && s.url !== shown) { shown = s.url; show(t("ai.chatgpt.again"), s.url); }
        if (s.state === "done") { toast(t("ai.chatgpt.signed_in", { email: s.email })); return save(); }
        if (s.state === "error") {
          const known = t(`ai.chatgpt.error.${s.error}`);
          return ended(known.startsWith("ai.") ? t("ai.chatgpt.error.other", { code: s.error }) : known);
        }
        if (s.state === "idle") return ended(t("ai.chatgpt.stopped"));
      }
      return ended(t("ai.chatgpt.error.timeout"));
    }), "btn btn-primary btn-chatgpt");
    box.append(el("p", { className: "hint" }, t("ai.chatgpt.how")), el("div", { className: "actions left" }, go), status);
    return [box];
  }
  const out = button(t("ai.chatgpt.sign_out"), (ev) => busy(ev.target, async () => {
    await api("ai/chatgpt", undefined, "DELETE"); await aiSetup(document.getElementById("ai-holder"));  // same page, signed out
  }), "btn");
  box.append(el("p", { className: "ok-note" }, t("ai.chatgpt.signed_in", { email: c.email || "?" })),
    el("p", { className: "hint" }, t("ai.chatgpt.usage", { url: c.usage_url })));
  return [box, modelPicker("chatgpt", info, save), el("div", { className: "actions left" }, out)];
}

function keyPanel(id, info, save) {
  const p = info.config.providers[id];
  const parts = [];
  if (id === "custom") {
    const url = input({ type: "url", value: info.config.custom_url, placeholder: "https://…/v1" });
    const saveUrl = button(t("common.save"), (ev) => busy(ev.target, async () => {
      await api("ai", { custom_url: url.value.trim() }, "PUT"); toast(t("common.saved"));
    }), "btn");
    parts.push(field(t("ai.custom.url"), url, t("ai.custom.url_hint")), el("div", { className: "actions left" }, saveUrl));
  }
  if (id === "ollama" || id === "lmstudio") parts.push(el("p", { className: "hint" }, t(`ai.${id}.how`)));
  if (id === "cloudflare") {  // its address includes the account ID
    const acc = input({ value: info.config.cloudflare_account, placeholder: "0123456789abcdef0123456789abcdef", autocomplete: "off" });
    const saveAcc = button(t("common.save"), (ev) => busy(ev.target, async () => {
      await api("ai", { cloudflare_account: acc.value.trim() }, "PUT"); info.config.cloudflare_account = acc.value.trim(); toast(t("common.saved"));
    }), "btn");
    parts.push(field(t("ai.cloudflare.account"), acc, t("ai.cloudflare.account_hint")), el("div", { className: "actions left" }, saveAcc));
  }
  if (p.key) {
    const have = info.config.keys[id];
    const key = input({ type: "password", autocomplete: "off", placeholder: have ? t("ai.key.saved") : t("ai.key.paste") });
    const saveKey = button(t("ai.key.save"), (ev) => busy(ev.target, async () => {
      // An empty box erased the saved key and still said "Key saved."
      if (!key.value.trim()) { key.focus(); throw new Error(t(info.config.keys[id] ? "ai.key.empty_have" : "ai.key.empty")); }
      // The service is asked if it takes the key: a wrong one was "saved" and only failed at the first task.
      const res = await api("ai/key", { provider: id, key: key.value }, "PUT"); key.value = "";
      const name = providerName(id), detail = coreText(res.detail || "");
      if (res.check === "ok") toast(t("ai.key.checked", { name }));
      else if (res.check === "refused") toast(t("ai.key.refused", { name, detail }), "error");
      else toast(t("ai.key.unchecked", { detail }));
      info.config.keys[id] = true;
      key.placeholder = t("ai.key.saved");   // the box kept saying "Paste the key here"
    }), "btn");
    parts.push(field(t("ai.key.label", { name: providerName(id) }), key, t(`ai.key.where.${id}`).startsWith("ai.") ? t("ai.key.hint") : t(`ai.key.where.${id}`)),
      el("div", { className: "actions left" }, saveKey), el("p", { className: "hint" }, t("ai.key.kept")));
  }
  parts.push(modelPicker(id, info, save));
  return parts;
}

// Lists the models the key can use (with prices when the service publishes them) and saves the choice.
function modelPicker(id, info, save) {
  const current = info.config.models[id] || "";
  const box = el("div", { className: "ai-model-pick" });
  const manual = input({ value: current, placeholder: t("ai.model.type") });
  const paidNote = el("p", { className: "warn" }, t("ai.paid.warning", { name: providerName(id) }));
  const showPaid = () => { paidNote.hidden = !isPaid(id, manual.value.trim()); };
  manual.addEventListener("input", showPaid);
  const useBtn = button(t("ai.model.use"), (ev) => busy(ev.target, () => {
    if (!manual.value.trim()) throw new Error(t("ai.model.pick_first"));
    return save({ model: manual.value.trim() });
  }), "btn btn-primary");
  const load = button(t("ai.model.load"), (ev) => busy(ev.target, async () => {
    const r = await api("ai/models", { provider: id }).catch((err) => { throw new Error(aiError(err)); });
    if (!r.models.length) return toast(t("ai.model.none"), "error");
    const label = (m) => m.free ? `${m.name} — ${t("ai.model.free")}`
      : m.price_in !== undefined ? `${m.name} — ${t("ai.model.price", { in: m.price_in, out: m.price_out })}` : m.name;
    const anyFree = r.models.some((m) => m.free);
    const onlyFree = el("input", { type: "checkbox", checked: preferFree && id === "openrouter" });
    const sel = select([], "");
    const drawList = () => {
      const shown = r.models.filter((m) => !onlyFree.checked || m.free);
      sel.replaceChildren(...shown.map((m) => el("option", { value: m.id }, label(m))));
      sel.value = shown.some((m) => m.id === manual.value) ? manual.value : (shown[0]?.id || "");
      manual.value = sel.value;
      showPaid();
    };
    sel.addEventListener("change", () => { manual.value = sel.value; showPaid(); });
    onlyFree.addEventListener("change", drawList);
    manual.value = current || r.models[0].id;
    drawList();
    fill(list, anyFree ? el("label", { className: "option" }, onlyFree, " ", t("ai.model.only_free")) : null,
      field(t("ai.model.label"), sel, id === "openrouter" ? t("ai.model.price_hint") : null),
      anyFree && id === "openrouter" ? el("p", { className: "hint" }, t("ai.model.free_hint")) : null);
  }), "btn");
  const list = el("div", {});
  box.append(el("h3", {}, t("ai.model.title")), el("p", { className: "hint" }, t("ai.model.hint")),
    el("div", { className: "actions left" }, load), list, field(t("ai.model.or_type"), manual), paidNote, el("div", { className: "actions" }, useBtn));
  showPaid();
  return box;
}

// -- privacy and usage -------------------------------------------------------------------------

function privacyPanel(cfg) {
  const sel = select([["ask", t("ai.privacy.ask")], ["always", t("ai.privacy.always")]], cfg.consent.read_ad);
  sel.addEventListener("change", () => busy(null, async () => { await api("ai", { consent: { read_ad: sel.value } }, "PUT"); toast(t("common.saved")); }));
  // "Send and don't ask again" for personal data said it could be changed here, and it couldn't.
  const always = Object.keys(cfg.consent).filter((k) => k !== "read_ad" && cfg.consent[k] === "always");
  const again = always.length ? el("div", {}, el("p", {}, t("ai.privacy.personal_always")),
    el("div", { className: "actions left" }, button(t("ai.privacy.ask_again"), (ev) => busy(ev.target, async () => {
      await api("ai", { consent: Object.fromEntries(always.map((k) => [k, "ask"])) }, "PUT");
      again.replaceChildren(el("p", { className: "ok-note" }, t("ai.privacy.will_ask")));
    }), "btn"))) : null;
  return el("section", { className: "panel" }, el("h2", {}, t("ai.privacy.title")), el("p", {}, t("ai.privacy.text")),
    field(t("ai.privacy.read_ad"), sel), again, el("p", { className: "hint" }, t("ai.privacy.local")));
}

function usagePanel(info) {
  const u = info.usage;
  const p = info.config.provider;
  return el("section", { className: "panel", id: "ai-usage" }, el("h2", {}, t("ai.usage.title")),
    isPaid(p, info.config.models[p]) ? el("p", { className: "warn" }, t("ai.paid.warning", { name: providerName(p) })) : null,
    el("p", {}, t("ai.usage.summary", { since: fmtDate(u.since), n: u.requests, online: u.online, tin: fmtNumber(u.tokens_in), tout: fmtNumber(u.tokens_out) })),
    el("p", {}, u.with_cost ? t("ai.usage.cost", { cost: u.cost.toFixed(4) }) : t("ai.usage.no_cost")),
    u.by_model.length ? el("div", { className: "table-wrap" }, el("table", { className: "grid-table" },
      el("thead", {}, el("tr", {}, ["ai.usage.service", "ai.usage.model", "ai.usage.requests", "ai.usage.cost_col"].map((k) => el("th", { scope: "col" }, t(k))))),
      el("tbody", {}, u.by_model.map((r) => el("tr", {}, el("td", {}, providerName(r.provider)), el("td", {}, r.model),
        el("td", { className: "num" }, String(r.requests)), el("td", { className: "num" }, r.cost == null ? "—" : `US$ ${r.cost.toFixed(4)}`)))))) : null);
}

function selfTestPanel(info) {
  const cfg = info.config;
  const model = cfg.provider === "local" ? cfg.local.model : cfg.models[cfg.provider];
  const last = cfg.selftest[`${cfg.provider}|${model}`];
  const out = el("div", {});
  const run = button(t("ai.test.run"), (ev) => busy(ev.target, async () => {
    const job = await startJob("ai/selftest", {}, cfg);
    if (!job) return;
    const res = await followJob(job, out, "ai.test.step");
    if (!res) return;
    fill(out, testReport(res));
    // The usage panel said "0 AI requests" right after a 12-step test, until a reload.
    const panel = document.getElementById("ai-usage");
    if (panel) panel.replaceWith(usagePanel(await api("ai")));
  }), "btn btn-primary");
  return el("section", { className: "panel" }, el("h2", {}, t("ai.test.title")), el("p", {}, t("ai.test.text")),
    last ? el("p", { className: `verdict ${last.level}` }, t(`ai.test.level.${last.level}`), " ",
      t("ai.test.score", { passed: last.passed, total: last.total, score: last.score })) : null,
    el("p", { className: "hint" }, t("ai.test.time")), el("div", { className: "actions left" }, run), out);
}

const CHECK_KEYS = { fact_equals: "found", fact_contains: "found", fact_present: "found", fact_null: "not_invented",
  language: "language", must_has: "must", nice_has: "nice", list_any: "list", flag: "flag", removed_max: "honest" };

// Where the AI ran, in plain words: the chip (from the AI engine's own start-up messages) or the service.
function ranOnText(r) {
  if (!r) return "";
  if (r.service) return t("ai.ran.online", { name: providerName(r.service), model: r.model || "?" });
  if (r.layers && r.layers[0] > 0) {
    const device = r.devices.join(", ") || "?";
    return r.layers[0] >= r.layers[1] ? t("ai.ran.gpu", { device })
      : t("ai.ran.partial", { device, n: r.layers[0], total: r.layers[1] });
  }
  return t(r.accel === "vulkan" ? "ai.ran.card_unused" : "ai.ran.cpu");
}

function testReport(res) {
  const unused = res.ran_on && !res.ran_on.service && res.ran_on.accel === "vulkan" && !(res.ran_on.layers?.[0] > 0);
  return el("div", {},
    el("p", { className: `verdict ${res.level}` }, t(`ai.test.level.${res.level}`), " ", t("ai.test.score", { passed: res.passed, total: res.total, score: res.score })),
    res.ran_on ? el("p", { className: unused ? "warn" : "" }, ranOnText(res.ran_on),
      res.seconds_per_ad ? ` ${t("ai.ran.per_ad", { time: duration(res.seconds_per_ad, true) })}` : "") : null,
    el("p", { className: "hint" }, t(`ai.test.level.${res.level}.text`)),
    el("details", {}, el("summary", {}, t("ai.test.details")), ...res.cases.map((c) => el("div", { className: "test-case" },
      el("h4", {}, t(`ai.test.case.${c.id}`)), c.error ? el("p", { className: "warn" }, c.error) : null,
      el("ul", { className: "checks" }, c.checks.map((ch) => {
        const [kind, rest] = ch.check.split(":");
        const label = t(`ai.check.${CHECK_KEYS[kind] || "found"}`, { what: rest.replace(/_/g, " ") });
        return el("li", { className: ch.ok ? "ok" : "bad" }, ch.ok ? "✓ " : "✗ ", label, ch.critical ? el("span", { className: "tag" }, t("ai.test.critical")) : null,
          !ch.ok && ch.got !== null && ch.got !== undefined ? el("span", { className: "muted" }, ` — ${t("ai.test.got")}: ${Array.isArray(ch.got) ? ch.got.join(", ") || "—" : ch.got}`) : null);
      }))))));
}

// -- running a task -------------------------------------------------------------------------------------

// "45 s", "1 min 20 s". round: to 5 s above a minute (for estimates; the time so far ticks by 1 s).
function duration(s, round) {
  s = Math.max(0, Math.round(s));
  if (s < 60) return t("ai.time.s", { s });
  let m = Math.floor(s / 60), r = s % 60;
  if (round) { r = Math.round(r / 5) * 5; if (r === 60) { m += 1; r = 0; } }
  return r ? t("ai.time.ms", { m, s: r }) : t("ai.time.m", { m });
}

const BAR_BLOCKS = 24;

// Polls a background job and shows a pixel progress bar in `where`, with the time so far and,
// once this AI's speed is known (after its first run), about how long is left. The next block
// blinks and the time ticks every second, so nobody thinks the app froze. Returns the result.
// Screen readers heard nothing while an AI task ran or when it ended: one hidden live line says the
// steps (only when they change, not the clock every second) and the end.
function announce(text) {
  let live = document.getElementById("ai-live");
  if (!live) {
    live = el("p", { id: "ai-live", className: "visually-hidden", role: "status", "aria-live": "polite" });
    document.body.append(live);
  }
  if (live.textContent !== text) live.textContent = text;
}

export async function followJob(job, where, stepKey) {
  // Cancel: the task stops (there was no way to stop it once started). Returns null, like Cancel
  // in the consent dialog, which every caller already handles.
  const stop = button(t("common.cancel"), async () => { stop.disabled = true; await api(`ai/jobs/${job.id}/cancel`, {}); }, "btn btn-small");
  for (;;) {
    if (job.state === "cancelled") { fill(where); announce(t("ai.cancelled")); toast(t("ai.cancelled")); return null; }
    if (job.state === "done") { fill(where); announce(t("ai.done")); return job.result; }
    if (job.state === "error") { fill(where); announce(""); throw new Error(aiError(job)); }
    const total = job.total || 1;
    const fraction = job.fraction ?? Math.min(job.done / total, 0.99);  // first time: by steps only
    const on = Math.floor(fraction * BAR_BLOCKS);
    const label = job.phase === "engine" ? t("ai.phase.engine")
      : t(stepKey, { n: job.n || Math.min(job.done + 1, total), total: job.of || total });
    announce(label);
    // Past the estimate: no "almost done" next to "taking longer than usual", just the time so far.
    const left = job.left == null ? t("ai.measuring") : job.left > 0 ? t("ai.left", { time: duration(job.left, true) })
      : job.slow ? null : t("ai.almost");
    fill(where, el("div", { className: "ai-progress" },
      el("div", { className: "segbar big", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.round(fraction * 100), "aria-label": label },
        Array.from({ length: BAR_BLOCKS }, (_, i) => el("span", { className: i < on ? "on" : i === on ? "now" : "" }))),
      el("p", {}, label),
      el("p", { className: "ai-time" }, left ? `${left} · ` : "", t("ai.elapsed", { time: duration(job.elapsed || 0, false) })),
      job.slow ? el("p", { className: "hint" }, t("ai.slow")) : job.local ? el("p", { className: "muted" }, t("ai.wait")) : null,
      // The service said "too many requests": the app waits as asked (at most 2 minutes) and says so.
      job.wait > 0 ? el("p", { className: "warn", role: "status" }, t("ai.rate_wait", { s: job.wait })) : null,
      el("div", { className: "actions left" }, stop)));
    await sleep(1000);
    job = await api(`ai/jobs/${job.id}`);
  }
}

// Shows exactly what will be sent to an online AI, and asks. Returns "once", "always" or null.
function askConsent(preview) {
  // Personal data to a service that may keep it: the same choices, with a warning, asked the first time.
  const personal = preview.personal && preview.training;
  return dialog(t(personal ? "ai.consent.title_personal" : "ai.consent.title"), (c) => {
    return el("div", {},
      el("p", {}, t(preview.requests === 1 ? "ai.consent.text_one" : "ai.consent.text", { name: providerName(preview.provider), model: preview.model, n: preview.requests })),
      preview.training ? el("p", { className: "warn" }, t(`ai.train.${preview.training}`)) : null,
      personal ? el("p", { className: "warn" }, t("ai.consent.personal")) : el("p", { className: "hint" }, t("ai.consent.not_sent")),
      preview.cut ? el("p", { className: "warn" }, t("ai.consent.cut")) : null,
      el("pre", { className: "sent", tabindex: "0" }, preview.sent),
      el("div", { className: "actions" },
        button(t("common.cancel"), () => c(null), "btn"),
        button(t("ai.consent.always"), () => c("always"), "btn"),
        button(t("ai.consent.once"), () => c("once"), "btn btn-primary")));
  });
}

// Starts an AI job. Shows exactly what will be sent before it goes to an online AI.
// Returns the job, or null when the user cancels.
async function startJob(path, body, cfg) {
  let consent = "";
  for (let i = 0; i < 3; i++) {
    try {
      return await api(path, consent ? { ...body, consent } : body);
    } catch (err) {
      const code = err.data?.code;
      if (code === "consent") {
        consent = await askConsent(err.data.preview);
        if (!consent) return null;
      } else {
        throw new Error(aiError(err));
      }
    }
  }
  return null;
}

// Reads a job ad and shows progress in `where`. Returns the result, or null when cancelled.
// A job's ad still being read (the page was reloaded meanwhile): follows it. Resolves to the
// result, or null when nothing is running for this job.
export async function pendingAdRead(applicationId, where) {
  const { job } = await api("ai/running");
  if (!job || job.kind !== "read_ad" || job.about !== applicationId) return null;
  return followJob(job, where, "ai.read.step");
}

export async function readAd(text, where, applicationId) {
  const job = await startJob("ai/read-ad", { text, ...(applicationId ? { application_id: applicationId } : {}) });
  return job ? followJob(job, where, "ai.read.step") : null;
}

// Reads the user's CV (PDF or Word) with progress in `where`. Returns what was found, or null when cancelled.
export async function readCv(file, where) {
  const data = await readFile(file, true);
  const job = await startJob("ai/read-cv", { data, filename: file.name });
  return job ? followJob(job, where, "ai.cv.step") : null;
}

// CV review: suggested result-style versions of duty lines. Returns the result, or null when cancelled.
export async function rewriteLines(lines, where) {
  const job = await startJob("ai/cv-rewrites", { lines });
  return job ? followJob(job, where, "ai.rewrite.step") : null;
}

// CV builder, "write my CV from a prompt" (capable AIs only). Returns { model, dropped } or null.
export async function translateLines(lines, to, where) {
  const job = await startJob("ai/cv-translation", { lines, to });
  return job ? followJob(job, where, "ai.translate.step") : null;
}

export async function cvPrompt(model, wish, where) {
  const job = await startJob("ai/cv-prompt", { model, wish });
  return job ? followJob(job, where, "ai.cv_prompt.step") : null;
}

// Fit check with AI: the AI may only confirm requirements with a line of the user's CV. Returns the result.
export async function fitCheckAi(applicationId, where) {
  const job = await startJob("ai/fit-check", { application_id: applicationId });
  if (!job) return null;
  return job.done_now ? job.result : (await followJob(job, where, "ai.fit.step"))?.result;
}

// Interview prep: the user's own words in STAR order. Returns { star, dropped } or null.
export async function starAi(body, where) {
  const job = await startJob("ai/star", body);
  return job ? followJob(job, where, "ai.star.step") : null;
}

// Practice interview: the coach's tip (and the follow-up worded). Returns the answer's record or null.
export async function mockCoachAi(sessionId, qid, where) {
  const job = await startJob("ai/mock-coach", { session_id: sessionId, qid });
  return job ? followJob(job, where, "ai.mock.step") : null;
}

// Cover letter worded by the AI. Returns { letter, warnings, dropped } or null.
export async function letterAi(applicationId, lang, gapMode, where) {
  const job = await startJob("ai/letter", { application_id: applicationId, lang, gap_mode: gapMode });
  return job ? followJob(job, where, "ai.letter.step") : null;
}

// Company research: short facts from the pages code gathered (the core checks each one's quote).
export async function researchAi(applicationId, where) {
  const job = await startJob("ai/research", { application_id: applicationId });
  return job ? followJob(job, where, "ai.research.step") : null;
}

// One unclear email: what kind of reply it is (the core checks the AI's quote).
export async function mailCheckAi(emailId, where) {
  const job = await startJob("ai/mail-check", { email_id: emailId });
  return job ? followJob(job, where || document.createElement("div"), "ai.mail.step") : null;
}

// Ask the AI about your own job search. Returns { answer, sources, change, warnings, ... } or null.
export async function askAi(question, where) {
  const job = await startJob("ai/ask", { question });
  return job ? followJob(job, where, "ai.ask.step") : null;
}

// -- what the AI found in an ad ---------------------------------------------------------------------------

const FACTS = ["title", "company", "location", "work_mode", "contract", "hours", "salary", "experience_years",
  "start_date", "deadline", "how_to_apply"];
const quote = (q) => (q ? el("span", { className: "quote", lang: "" }, `“${q}”`) : null);
const items = (list) => el("ul", { className: "ad-items" }, list.map((x) => el("li", {}, el("span", {}, x.text), " ", quote(x.quote))));

export function adNotes(res, adText) {
  const parts = [];
  const where = res.provider === "none" ? t("ai.notes.by_code") : t("ai.notes.by", { name: providerName(res.provider), model: res.model });
  parts.push(el("p", { className: "hint" }, where));
  if (res.translated) parts.push(el("p", { className: "hint" }, t("ai.notes.translated")));
  if (res.cut) parts.push(el("p", { className: "warn" }, t("ai.notes.cut")));
  if (res.failed_steps?.length) parts.push(el("p", { className: "warn" }, t("ai.notes.failed", { steps: res.failed_steps.map((s) => t(`ai.step.${s}`)).join(", ") })));

  const flags = res.flags || [];
  if (flags.length) parts.push(el("div", { className: "ad-flags" }, el("h3", {}, t("ai.notes.flags")),
    el("ul", {}, flags.map((f) => el("li", {}, f.source === "ai" ? f.text : t(`ai.flag.${f.key}`, { n: f.n ?? "" }), " ", quote(f.quote))))));

  const facts = FACTS.filter((k) => res.facts[k]);
  if (facts.length) parts.push(el("h3", {}, t("ai.notes.facts")), el("table", { className: "grid-table facts" }, el("tbody", {},
    facts.map((k) => {
      const v = res.facts[k].value;
      const shown = k === "work_mode" ? t(`work.${v}`) : k === "deadline" ? v.split("-").reverse().join("/") : String(v);
      return el("tr", {}, el("th", { scope: "row" }, t(`ai.fact.${k}`)), el("td", {}, shown, " ", quote(res.facts[k].quote)));
    }))));
  if (res.not_stated?.length) parts.push(el("p", {}, el("strong", {}, t("ai.notes.not_stated")), " ",
    res.not_stated.map((k) => t(`ai.fact.${k}`)).join(", ")));

  const req = res.requirements || { must: [], nice: [], unmarked: [] };
  if (req.must.length || req.nice.length || req.unmarked.length) {
    parts.push(el("h3", {}, t("ai.notes.requirements")), el("div", { className: "req-cols" },
      ["must", "nice", "unmarked"].filter((g) => req[g].length).map((g) => el("div", {}, el("h4", {}, t(`ai.req.${g}`)), items(req[g])))));
  }
  if (res.dealbreaker_facts?.shifts?.length) parts.push(el("p", {}, el("strong", {}, t("ai.notes.shifts")), " ",
    ...res.dealbreaker_facts.shifts.map((s) => quote(s))));
  for (const k of ["duties", "benefits", "tools", "company_info", "interview_process"]) {
    if (res[k]?.length) parts.push(el("details", { className: "ad-list" }, el("summary", {}, `${t(`ai.list.${k}`)} (${res[k].length})`), items(res[k])));
  }
  if (res.questions?.length) parts.push(el("h3", {}, t("ai.notes.ask")), el("ul", {}, res.questions.map((q) => el("li", {}, t(`ai.ask.${q}`)))));

  const prep = res.prep || {};
  if (prep.examples_for?.length || prep.brush_up?.length || prep.company?.length) {
    parts.push(el("section", { className: "prep" }, el("h3", {}, t("ai.notes.prep")), el("p", { className: "hint" }, t("ai.notes.prep_hint")),
      prep.examples_for?.length ? el("div", {}, el("h4", {}, t("ai.prep.examples")), el("ul", {}, prep.examples_for.map((x) => el("li", {}, x)))) : null,
      prep.brush_up?.length ? el("div", {}, el("h4", {}, t("ai.prep.brush_up")), el("ul", {}, prep.brush_up.map((x) => el("li", {}, x)))) : null,
      prep.company?.length ? el("div", {}, el("h4", {}, t("ai.prep.company")), el("ul", {}, prep.company.map((x) => el("li", {}, x)))) : null));
  }
  if (res.removed?.length) parts.push(el("details", { className: "removed" }, el("summary", {}, t("ai.notes.removed", { n: res.removed.length })),
    el("p", { className: "hint" }, t("ai.notes.removed_hint")),
    el("ul", {}, res.removed.map((r) => el("li", {}, `${r.text || "—"} `, quote(r.quote), el("span", { className: "muted" }, ` (${t(`ai.removed.${r.reason}`)})`))))));
  if (adText) parts.push(el("details", { className: "ad-original" }, el("summary", {}, t("ai.notes.original")), el("pre", { className: "sent" }, adText)));
  return el("div", { className: "ad-notes" }, ...parts);
}

// -- the AI setup page -------------------------------------------------------------------------------------

export async function renderAI(page) {
  const holder = el("div", { id: "ai-holder" });
  fill(page, el("h1", {}, t("ai.title")), holder);
  await aiSetup(holder);
}
