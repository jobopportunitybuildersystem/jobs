// SPDX-License-Identifier: AGPL-3.0-or-later
// Practice interview: the core picks the questions and checks each answer; with an AI, the coach adds
// one honest tip and words the follow-up the core asked for (at most one per question).

import { api, busy, button, el, fmtDate, select, t, toast } from "./core.js";
import { mockCoachAi } from "./ai.js";

const STORY = { star_problem: "problem", star_pressure: "pressure", star_mistake: "mistake", star_conflict: "conflict",
  star_customer: "customer", star_team: "team", star_improve: "improve", star_learn: "learn" };

// -- speaking: the microphone recorded here as 16 kHz mono WAV, turned into text by the core ------------

const MAX_SECONDS = 230;

function toWav(chunks, rate) {
  const len = chunks.reduce((n, c) => n + c.length, 0);
  const all = new Float32Array(len);
  let at = 0;
  for (const c of chunks) { all.set(c, at); at += c.length; }
  const step = rate / 16000;
  const n = Math.floor(len / step);
  const pcm = new Int16Array(n);
  for (let i = 0; i < n; i++) {  // average each step's samples (a simple low-pass before going down to 16 kHz)
    const a = Math.floor(i * step), b = Math.min(len, Math.floor((i + 1) * step));
    let sum = 0;
    for (let j = a; j < b; j++) sum += all[j];
    pcm[i] = Math.max(-1, Math.min(1, sum / Math.max(1, b - a))) * 0x7fff;
  }
  const buf = new ArrayBuffer(44 + n * 2);
  const v = new DataView(buf);
  const text = (o, str) => [...str].forEach((ch, k) => v.setUint8(o + k, ch.charCodeAt(0)));
  text(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); text(8, "WAVE"); text(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, 16000, true);
  v.setUint32(28, 32000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); text(36, "data"); v.setUint32(40, n * 2, true);
  new Int16Array(buf, 44).set(pcm);
  return new Uint8Array(buf);
}

function base64(bytes) {
  let out = "";
  for (let i = 0; i < bytes.length; i += 0x8000) out += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(out);
}

async function startRecording() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  const ctx = new AudioContext();
  const src = ctx.createMediaStreamSource(stream);
  const node = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  node.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
  src.connect(node);
  node.connect(ctx.destination);
  return async () => {
    node.disconnect(); src.disconnect();
    stream.getTracks().forEach((tr) => tr.stop());
    const rate = ctx.sampleRate;
    await ctx.close();
    return toWav(chunks, rate);
  };
}

// The "Speak" button for an answer box: records, then adds the text to the box (the user can edit it).
function speakButton(box) {
  const state = el("span", { className: "hint", "aria-live": "polite" });
  let stop = null, timer = null, secs = 0;
  const b = button(t("mock.speak.start"), async () => {
    if (!stop) {
      try {
        stop = await startRecording();
      } catch (err) {
        toast(t(err?.name === "NotFoundError" ? "mock.speak.no_mic" : "mock.speak.blocked"), "error");
        return;
      }
      secs = 0;
      b.textContent = t("mock.speak.stop");
      b.classList.add("recording");
      state.textContent = t("mock.speak.listening", { s: 0 });
      timer = setInterval(() => { secs += 1; state.textContent = t("mock.speak.listening", { s: secs }); if (secs >= MAX_SECONDS) b.click(); }, 1000);
      return;
    }
    clearInterval(timer);
    const finish = stop;
    stop = null;
    b.textContent = t("mock.speak.start");
    b.classList.remove("recording");
    b.disabled = true;
    state.textContent = t("mock.speak.working");
    try {
      const wav = await finish();
      const { text } = await api("speech/transcribe", { data: base64(wav) });
      if (text) box.value = (box.value.trim() ? box.value.trim() + " " : "") + text;
      state.textContent = text ? t("mock.speak.done") : t("mock.speak.nothing");
    } catch (err) {
      state.textContent = "";
      toast(err.message, "error");
    } finally {
      b.disabled = false;
    }
  }, "btn");
  return el("span", { className: "speak" }, b, " ", state);
}

const checkList = (checks) => el("ul", { className: "mock-checks" }, checks.map((c) =>
  el("li", { className: c.ok ? "ok" : "no" }, el("span", { className: "fit-mark" }, c.ok ? "✓" : "✗"), " ",
    t(`mock.check.${c.id}.${c.ok ? "ok" : "no"}`, c.vars || {}))));

// One question: answer, checks, coach tip, follow-up. done() moves on.
function questionView(s, q, n, hasAi, done, canSpeak) {
  const box = el("div", { className: "mock-q" });
  const progress = el("div", { className: "ai-progress" });
  const head = [el("p", { className: "hint" }, t("mock.progress", { n, total: s.questions.length })),
    el("p", { className: "mock-question" }, q.text)];
  const draw = (rec) => {
    const parts = [...head];
    if (!rec?.answer) {
      const text = el("textarea", { id: "mock-a", rows: 6, maxLength: 4000, placeholder: t("mock.answer_hint") });
      const go = button(t("mock.answer"), () => busy(go, async () => {
        const r = await api(`mock/${s.id}/answer`, { qid: q.id, text: text.value });
        draw(r);
        if (hasAi) {
          const coached = await mockCoachAi(s.id, q.id, progress).catch((err) => { toast(err.message, "error"); return null; });
          if (coached) draw(coached);
        }
      }), "btn btn-primary");
      parts.push(el("label", { for: "mock-a", className: "visually-hidden" }, t("mock.answer")), text,
        el("div", { className: "actions left" }, go, canSpeak ? speakButton(text) : null));
    } else {
      parts.push(el("blockquote", { className: "mock-answer" }, rec.answer), checkList(rec.checks), progress);
      if (rec.tip) parts.push(el("p", { className: "mock-tip" }, el("strong", {}, t("mock.tip")), " ", rec.tip));
      if (rec.tip_dropped) parts.push(el("p", { className: "hint" }, t("mock.tip_dropped")));
      if (rec.follow_kind && !rec.follow_answer) {
        const f = el("textarea", { id: "mock-f", rows: 4, maxLength: 4000 });
        const goF = button(t("mock.answer"), () => busy(goF, async () => {
          draw(await api(`mock/${s.id}/answer`, { qid: q.id, text: f.value, follow: true }));
        }), "btn btn-primary");
        parts.push(el("p", { className: "mock-question follow" }, el("span", { className: "hint" }, t("mock.follow")), " ", rec.follow_text),
          el("label", { for: "mock-f", className: "visually-hidden" }, t("mock.answer")), f,
          el("div", { className: "actions left" }, goF, canSpeak ? speakButton(f) : null, button(t("mock.skip_follow"), () => done(), "btn")));
      } else {
        if (rec.follow_answer) parts.push(el("p", { className: "mock-question follow" }, rec.follow_text),
          el("blockquote", { className: "mock-answer" }, rec.follow_answer), checkList(rec.follow_checks || []));
        parts.push(el("div", { className: "actions left" }, button(t(n < s.questions.length ? "mock.next" : "mock.finish"), () => done(), "btn btn-primary")));
      }
    }
    box.replaceChildren(...parts);
  };
  draw(s.answers[q.id]);
  return box;
}

function summaryView(s, onClose) {
  const sum = s.summary;
  const saveStory = (q, rec) => button(t("mock.save_story"), async (ev) => busy(ev.target, async () => {
    await api("prep/story", { question: STORY[q.kind] || q.text, notes: rec.answer + (rec.follow_answer ? "\n" + rec.follow_answer : "") }, "PUT");
    toast(t("mock.story_saved"));
  }), "btn btn-small");
  return el("div", { className: "mock-summary" },
    el("h3", {}, t("mock.summary.title")),
    el("p", {}, t("mock.summary.answered", { n: sum.answered, total: sum.total })),
    Object.keys(sum.failed).length ? el("ul", {}, Object.entries(sum.failed).map(([id, n]) => el("li", {}, t(`mock.summary.${id}`, { n }))))
      : el("p", { className: "good" }, t("mock.summary.clean")),
    el("ol", { className: "mock-review" }, s.questions.filter((q) => s.answers[q.id]).map((q) => {
      const rec = s.answers[q.id];
      return el("li", {}, el("p", { className: "mock-question" }, q.text, " ", sum.practise.includes(q.id) ? el("span", { className: "tag" }, t("mock.practise")) : null),
        el("blockquote", { className: "mock-answer" }, rec.answer), rec.tip ? el("p", { className: "mock-tip" }, el("strong", {}, t("mock.tip")), " ", rec.tip) : null,
        q.kind in STORY || ["must", "weak", "duty"].includes(q.kind) ? saveStory(q, rec) : null);
    })),
    el("div", { className: "actions left" }, button(t("mock.close"), onClose, "btn")));
}

// Shows the next unanswered question, or the summary when all are answered.
async function runSessionFrom(holder, sid, hasAi, onEnd, canSpeak) {
  const s = await api(`mock/${sid}`);
  const k = s.questions.findIndex((x) => !s.answers[x.id]);
  if (k === -1) { holder.replaceChildren(summaryView(s, onEnd)); return; }
  holder.replaceChildren(questionView(s, s.questions[k], k + 1, hasAi, () => runSessionFrom(holder, sid, hasAi, onEnd, canSpeak), canSpeak));
}

// Setting up speaking: the engine comes with the app; the model is downloaded only if the user wants it.
// Redraws only itself (a download must not wipe a practice interview going on below it).
function speechSetup(sp, speak) {
  const box = el("div", { className: "speech-setup" });
  const draw = (st) => {
    speak.ready = st.ready;
    const d = st.download || {};
    const refresh = async () => draw(await api("speech"));
    if (!st.engine) return box.replaceChildren(el("p", { className: "hint" }, t("mock.speak.no_engine")));
    if (st.ready) return box.replaceChildren(el("p", { className: "hint" }, t("mock.speak.ready")));
    if (d.state === "downloading") {
      setTimeout(refresh, 1500);
      const pct = d.total_bytes ? Math.floor((100 * d.done_bytes) / d.total_bytes) : 0;
      return box.replaceChildren(el("p", {}, t("mock.speak.downloading", { pct })), el("progress", { max: 100, value: pct }),
        button(t("common.cancel"), async () => { await api("speech/cancel", {}); refresh(); }, "btn btn-small"));
    }
    const offered = st.models.filter((m) => m.offered);
    if (!offered.length) return box.replaceChildren(el("p", { className: "hint" }, t("mock.speak.not_yet")));
    box.replaceChildren(...[el("p", {}, t("mock.speak.setup")), d.state === "error" ? el("p", { className: "warn" }, d.error) : null,
      el("div", { className: "actions left" }, offered.map((m) => button(t(`mock.speak.model.${m.id}`, { mb: Math.round(m.size / 1024 ** 2) }),
        async (ev) => busy(ev.target, async () => draw(await api("speech/download", { model: m.id }).then(() => api("speech")))), "btn btn-small")))]
      .filter(Boolean));
  };
  draw(sp);
  return box;
}

export async function mockPanel(hasAi) {
  const [list, apps, sp] = await Promise.all([api("mock"), api("applications"), api("speech")]);
  const speak = { ready: sp.ready };  // kept current by the speech setup box
  const holder = el("div", { className: "mock-live", "aria-live": "polite" });
  const section = el("section", { className: "panel", id: "mock" });
  const jobs = select([["", t("mock.general")], ...apps.filter((a) => a.stage !== "closed" && (a.role || a.company))
    .map((a) => [String(a.id), [a.role, a.company].filter(Boolean).join(" · ")])], "", { id: "mock-job" });
  const length = select(list.lengths.map((n) => [String(n), t("mock.length", { n })]), String(list.lengths[0]), { id: "mock-len" });
  const reload = async () => section.replaceWith(await mockPanel(hasAi));
  const start = button(t("mock.start"), () => busy(start, async () => {
    const s = await api("mock", { application_id: jobs.value || null, length: Number(length.value) });
    runSessionFrom(holder, s.id, hasAi, reload, speak.ready);
    holder.scrollIntoView({ block: "start" });
  }), "btn btn-primary");
  const past = list.sessions.length ? el("details", { className: "help" }, el("summary", {}, t("mock.past", { n: list.sessions.length })),
    el("ul", { className: "mock-past" }, list.sessions.map((s) => el("li", {},
      `${fmtDate(s.at.slice(0, 10))} · ${s.job ? [s.job.role, s.job.company].filter(Boolean).join(" · ") : t("mock.general")} · ${t("mock.answered", { n: s.answered, total: s.total })} `,
      button(t(s.done ? "mock.open" : "mock.continue"), () => runSessionFrom(holder, s.id, hasAi, reload, speak.ready), "btn btn-tiny"), " ",
      button(t("common.delete"), async () => { await api(`mock/${s.id}`, undefined, "DELETE"); reload(); }, "btn btn-tiny"))))) : null;
  section.append(...[el("h2", {}, t("mock.title")), el("p", { className: "hint" }, t("mock.text")),
    hasAi ? null : el("p", { className: "hint" }, t("mock.no_ai")),
    speechSetup(sp, speak),
    el("div", { className: "mock-start" }, el("label", { for: "mock-job" }, t("mock.for")), jobs, el("label", { for: "mock-len" }, t("mock.how_long")), length,
      el("div", { className: "actions left" }, start)), past, holder].filter(Boolean));  // append() would print "null"
  return section;
}
