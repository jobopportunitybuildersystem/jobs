# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every AI feature of the app on a REAL AI: the app's own local engine and model (the light 2B model by
default, the weakest the app offers), with made-up data. Not part of the normal tests: it downloads the
engine and the model (~1.3 GB for 2B) and takes a long time on a CPU. Run by .github/workflows/real-ai.yml.

It goes through the app's real API (the same calls the window makes) and records, for each feature:
what the AI answered (word for word), what the app's checks kept or threw away, how long it took, and
whether the answer matches what the made-up data says (where there is a right answer).

    python tests/real_ai.py --model qwen3.5-2b --out real-ai-report

--relay DIR: no local model; the app uses its "online AI" connection (the OpenAI-style API every online
provider uses) pointed at a small server here that writes each request to DIR/NN.request.md and waits for
DIR/NN.answer.txt, written by a person or another AI. It tests the same path as an online model.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

AD = """SOC Analyst (Junior)
Vianatech Security – Viana do Castelo, Portugal (hybrid: 2 days in the office)

About us
Vianatech Security protects the networks of 40 factories in the north of Portugal. Our team of 25 people runs a security operations centre 24/7.

What you will do
- Watch alerts in our SIEM and sort real threats from noise
- Investigate suspicious logins and malware alerts
- Write clear incident reports for our clients
- Help improve our detection rules

Requirements
- 1+ year in IT support, networking or a similar role
- Good knowledge of Linux and networking
- Experience with Splunk or another SIEM
- Fluent English (written and spoken)
- Willing to work shifts, including some weekends

Nice to have
- CompTIA Security+ or similar
- Python scripting
- Knowledge of industrial systems (OT/ICS)

We offer
- Training and paid certifications
- Health insurance
- Hybrid work

How to apply: send your CV to jobs@vianatech.example by 15/12/2026. Interview process: a call with HR, then a technical interview.
"""

PAGES = [
    {"title": "Vianatech Security", "url": "https://vianatech.example/",
     "text": "Vianatech Security protects the networks of 40 factories in the north of Portugal.\n"
             "Founded in 2015 in Viana do Castelo.\nOur security operations centre runs 24 hours a day, 7 days a week."},
    {"title": "about", "url": "https://vianatech.example/sobre",
     "text": "We are a team of 25 people.\nEvery analyst gets two paid certifications a year.\n"
             "Our clients are food, textile and car parts factories."},
    {"title": "Vianatech Security opens office in Braga", "url": "https://news.example/vianatech-braga",
     "text": "Vianatech Security opened a second office in Braga in 2025 and plans to hire 10 analysts."},
    {"title": "Vianatech Imobiliária", "url": "https://imobiliaria.example/",
     "text": "Vianatech Imobiliária sells apartments in Viana do Castelo. Visit our showroom."},   # another company
]

EMAILS = [
    {"expect": "interview", "from_name": "Marta Sousa", "from_addr": "marta.sousa@vianatech.example",
     "subject": "Your application – SOC Analyst",
     "body": "Hello Ana,\n\nThank you for applying for the SOC Analyst role. We enjoyed reading your CV and would like to "
             "have a first call with you next week. Could you tell us two or three times that work for you between "
             "Monday and Wednesday?\n\nBest regards,\nMarta Sousa\nHR, Vianatech Security"},
    {"expect": "rejection", "from_name": "Recrutamento", "from_addr": "rh@lusotech.example",
     "subject": "Candidatura – Técnico de Suporte",
     "body": "Olá Ana,\n\nAgradecemos o seu interesse na Lusotech e o tempo que dedicou à candidatura. Depois de analisarmos "
             "todos os perfis, decidimos avançar com outros candidatos cuja experiência se aproxima mais do que procuramos.\n\n"
             "Desejamos-lhe as maiores felicidades.\nEquipa de Recrutamento"},
]

STAR_NOTES = ("Production line 2 kept stopping at night and nobody knew why. I checked the PLC logs for two weeks, found a "
              "sensor that failed when it got cold, replaced it with the team and wrote a check for the night shift. "
              "Unplanned downtime went down by 20% in 2023.")
MOCK_ANSWER = ("In my current job I look after the PLC systems on 4 production lines. When a line stops I check the logs, "
               "find the cause and fix it with the team. I also trained new colleagues on safety procedures. I'm moving "
               "into security because protecting these systems is the part I enjoy most, and I passed Security+.")

CALLS: list[dict] = []          # every request to the AI, word for word
CURRENT = {"task": ""}


def capture():
    """Wraps complete_json in every AI module, to keep each request's answer for the report."""
    from jobs_core.ai import (ask, cv_prompt, fit_check, letter, mail_check, mock_coach, read_ad, read_cv, research,
                              rewrite_cv, star)
    for mod in (ask, cv_prompt, fit_check, letter, mail_check, mock_coach, read_ad, read_cv, research, rewrite_cv, star):
        real = mod.complete_json

        def wrapped(target, system, user, schema, name, *a, _real=real, **k):
            started = time.monotonic()
            call = {"task": CURRENT["task"], "step": name, "sent_chars": len(system) + len(user)}
            try:
                out, reply = _real(target, system, user, schema, name, *a, **k)
                call.update(seconds=round(time.monotonic() - started, 1), answer=out,
                            tokens_in=getattr(reply, "tokens_in", 0), tokens_out=getattr(reply, "tokens_out", 0))
                return out, reply
            except Exception as exc:
                call.update(seconds=round(time.monotonic() - started, 1), error=f"{type(exc).__name__}: {exc}")
                raise
            finally:
                CALLS.append(call)
        mod.complete_json = wrapped


def relay_server(folder: Path) -> str:
    """An OpenAI-style /chat/completions that hands each request to whoever writes the answer files."""
    import http.server
    import threading
    count = {"n": 0}
    lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with lock:
                count["n"] += 1
                n = count["n"]
            msgs = {m["role"]: m["content"] for m in body["messages"]}
            schema = ((body.get("response_format") or {}).get("json_schema") or {}).get("schema")
            req = folder / f"{n:02d}.request.md"
            req.write_text(f"# Request {n} ({CURRENT['task']})\n\n## System\n{msgs.get('system', '')}\n\n## User\n{msgs.get('user', '')}\n\n"
                           f"## Answer format (JSON schema)\n{json.dumps(schema, ensure_ascii=False)}\n")
            print(f"REQUEST {n} ({CURRENT['task']}) waiting for {n:02d}.answer.txt", flush=True)
            ans = folder / f"{n:02d}.answer.txt"
            started = time.monotonic()
            while not ans.exists() and time.monotonic() - started < 280:
                time.sleep(1)
            text = ans.read_text() if ans.exists() else ""
            out = json.dumps({"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": len(json.dumps(msgs)) // 4, "completion_tokens": len(text) // 4}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/v1"


def docx(text: str) -> bytes:
    from xml.sax.saxutils import escape
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   + "".join(f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in text.splitlines()) + "</w:body></w:document>")
    return buf.getvalue()


class Run:
    def __init__(self, client, core):
        self.c, self.core, self.results = client, core, []

    def api(self, method, path, body=None):
        r = self.c.request(method, f"/api/{path}", json=body)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:300]}")
        return r.json()

    def wait(self, job, limit=1800):
        started = time.monotonic()
        while job.get("state") == "running" and time.monotonic() - started < limit:
            time.sleep(2)
            job = self.api("GET", f"ai/jobs/{job['id']}")
        if job.get("state") == "running":
            raise RuntimeError(f"still running after {limit} s")
        if job.get("state") == "error":
            raise RuntimeError(f"the app reported an error: {job.get('error')} ({job.get('code')})")
        return job.get("result")

    def task(self, name, fn):
        if name.split(" ")[0].split(":")[0] in self.skip:
            return
        CURRENT["task"] = name
        first = len(CALLS)
        started = time.monotonic()
        row = {"task": name}
        try:
            result = fn()
            row.update(state="done", result=result)
            row.update(self.judge(name, result))
        except Exception as exc:  # noqa: BLE001  (the report shows it; the run goes on)
            row.update(state="error", error=f"{exc}", trace=traceback.format_exc()[-1500:])
        row["seconds"] = round(time.monotonic() - started, 1)
        row["calls"] = CALLS[first:]
        self.results.append(row)
        print(f"[{row['seconds']:>7.1f} s] {name}: {row['state']} {row.get('verdict', '')} {row.get('note', '')}", flush=True)

    @staticmethod
    def judge(name, r):
        """Right answers known from the made-up data; elsewhere, what the app's checks kept or threw away."""
        if r is None:
            return {"verdict": "cancelled"}
        if name == "selftest":
            return {"verdict": r["level"], "note": f"score {r['score']}% ({r['passed']}/{r['total']} checks, {r['critical_failed']} critical failed)"}
        if name == "read_cv":
            p = r.get("profile") or {}
            ok = p.get("name") == "Ana Testerson" and p.get("email") == "ana.testerson@example.com" and not r.get("failed_steps")
            return {"verdict": "right" if ok else "wrong", "note": f"name {p.get('name')!r}, email {p.get('email')!r}, failed steps {r.get('failed_steps')}"}
        if name == "read_ad":
            f = r.get("form") or {}
            salary = (r.get("facts") or {}).get("salary") or {}
            reqs = json.dumps(r.get("requirements"), ensure_ascii=False).lower()
            wrong = [x for x, bad in (("invented a salary", bool(salary.get("value"))),
                                      ("missed the company", "vianatech" not in str(f.get("company", "")).lower()),
                                      ("missed Splunk", "splunk" not in reqs)) if bad]
            return {"verdict": "wrong" if wrong else "right", "note": "; ".join(wrong) or f"role {f.get('role')!r}, removed {len(r.get('removed') or [])} unsupported items"}
        if name.startswith("mail_check"):
            expect = name.split(":")[1]
            return {"verdict": "right" if r.get("kind") == expect else "wrong", "note": f"said {r.get('kind')!r} (expected {expect!r}), quote found: {r.get('checked')}"}
        if name == "research":
            s = r["research"]["summary"]
            other = any("imobili" in f["text"].lower() or "apartment" in f["text"].lower() for f in s["facts"])
            return {"verdict": "wrong" if other or not s["facts"] else "right",
                    "note": f"{len(s['facts'])} facts kept, {len(s['dropped'])} thrown away" + ("; used the other company" if other else "")}
        if name.startswith("letter"):
            l = r["letter"]
            return {"verdict": "ok", "note": f"by {l['by']}, {len(r.get('dropped') or [])} parts thrown away"}
        dropped = r.get("dropped") if isinstance(r, dict) else None
        return {"verdict": "ok", "note": f"{len(dropped)} items thrown away" if isinstance(dropped, list) else ""}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen3.5-2b")
    ap.add_argument("--accel", default="cpu")
    ap.add_argument("--out", default="real-ai-report")
    ap.add_argument("--data", default="")
    ap.add_argument("--skip", default="", help="features to leave out, comma-separated (e.g. selftest)")
    ap.add_argument("--relay", default="", help="a folder: each AI request is answered by whoever writes the answer files")
    ap.add_argument("--dry", action="store_true", help="no download; a dead AI address (checks this script only)")
    args = ap.parse_args()
    os.environ["JOBS_DATA_DIR"] = args.data or tempfile.mkdtemp(prefix="jobs-real-ai-")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    from fastapi.testclient import TestClient
    from jobs_core import people
    from jobs_core.ai import service
    from jobs_core.app import create_app
    from test_cv import CV, _profile

    capture()
    app = create_app("real-ai-token", 51299)
    with TestClient(app, base_url="http://127.0.0.1:51299", headers={"X-Jobs-Token": "real-ai-token"}) as client:
        run = Run(client, app.state.core)
        run.skip = {x.strip() for x in args.skip.split(",") if x.strip()}
        run.api("POST", "setup/begin", {"login_mode": "password", "password": "a long made-up test password"})
        run.api("POST", "setup/finish", {"create_recovery": False})

        t0 = time.monotonic()
        if args.relay:
            Path(args.relay).mkdir(parents=True, exist_ok=True)
            run.api("PUT", "ai", {"provider": "custom", "custom_url": relay_server(Path(args.relay)), "model": "relay"})
        elif args.dry:
            run.api("PUT", "ai", {"provider": "custom", "custom_url": "http://127.0.0.1:9/v1", "model": "dry"})
        else:
            print(f"Downloading the engine and {args.model}…", flush=True)
            run.api("POST", "ai/local/download", {"model": args.model, "accel": args.accel})
            while (st := run.api("GET", "ai/local/download"))["state"] not in ("done", "error", "cancelled", "idle"):
                time.sleep(5)
            if st["state"] != "done":
                raise SystemExit(f"download failed: {st}")
            run.api("PUT", "ai", {"provider": "local", "local": {"model": args.model, "accel": args.accel}})
        download_s = round(time.monotonic() - t0)
        db = app.state.core.db

        # The made-up person, CV and job.
        run.task("selftest", lambda: run.wait(run.api("POST", "ai/selftest")))
        run.task("read_cv", lambda: run.wait(run.api("POST", "ai/read-cv", {"data": base64.b64encode(docx(CV)).decode(), "filename": "cv.docx"})))
        if not db.get("cv.text"):
            db.set("cv.text", CV)   # the CV text the later features need, even if reading it failed
        run.api("PUT", "profile", _profile())
        job = run.api("POST", "applications", {"company": "Vianatech Security", "role": "SOC Analyst", "url": "https://vianatech.example/jobs/12"})
        aid = job["id"]
        run.task("read_ad", lambda: run.wait(run.api("POST", "ai/read-ad", {"text": AD, "application_id": aid})))
        if not service.ad_read_for(db, aid):   # the features after this need a read ad: use the tests' one
            from test_fit import ad_read
            r = ad_read()
            service.save_ad_read(db, r["ad_text"], r["result"], aid)
            run.results[-1]["note"] = (run.results[-1].get("note") or "") + " (later features use the tests' ready-made ad reading)"
        run.task("fit_check", lambda: run.wait(run.api("POST", "ai/fit-check", {"application_id": aid})))
        run.task("rewrite_cv", lambda: run.wait(run.api("POST", "ai/cv-rewrites", {"lines": [
            "Maintained PLC systems on 4 production lines", "Answered helpdesk tickets for 300 users",
            "Trained new colleagues on safety procedures"]})))

        def cv_prompt():   # the app offers this only with strong AIs; run anyway to see what a light one does
            model = run.api("GET", f"cv/build?application_id={aid}")
            source = (db.get("cv.text") or "") + "\n" + json.dumps(run.api("GET", "profile"), ensure_ascii=False)
            return run.wait(service.start_cv_prompt(db, model, "A one-page CV for the SOC Analyst job at Vianatech: put security "
                                                    "and Linux first, keep the automation work short.", source, True))
        run.task("cv_prompt (builder; normally strong AIs only)", cv_prompt)
        run.task("ask", lambda: run.wait(run.api("POST", "ai/ask", {"question": "Which job should I prepare for first, and what is missing from my CV for it?"})))
        run.task("star", lambda: run.wait(run.api("POST", "ai/star", {"question": "problem", "base": "Line 2 kept stopping at night", "notes": STAR_NOTES})))

        def mock_coach():
            s = run.api("POST", "mock", {"application_id": aid, "length": 6})
            qid = s["questions"][0]["id"]
            run.api("POST", f"mock/{s['id']}/answer", {"qid": qid, "text": MOCK_ANSWER})
            return run.wait(run.api("POST", "ai/mock-coach", {"session_id": s["id"], "qid": qid}))
        run.task("mock_coach", mock_coach)
        run.task("letter:en", lambda: run.wait(run.api("POST", "ai/letter", {"application_id": aid, "lang": "en", "gap_mode": "closest"})))
        run.task("letter:pt", lambda: run.wait(run.api("POST", "ai/letter", {"application_id": aid, "lang": "pt", "gap_mode": "closest"})))
        for i, e in enumerate(EMAILS):
            eid = db.write("INSERT INTO emails (folder, uid, received, from_addr, from_name, subject, body, kind) "
                           "VALUES ('INBOX', ?, '2026-11-27T10:00:00', ?, ?, ?, ?, 'unclear')",
                           (100 + i, e["from_addr"], e["from_name"], e["subject"], e["body"]))
            run.task(f"mail_check:{e['expect']}", lambda eid=eid: run.wait(run.api("POST", "ai/mail-check", {"email_id": eid})))
        people.save_research(db, aid, {"company": "Vianatech Security", "website": "https://vianatech.example/", "errors": [],
                                       "search": True, "sources": [dict(p, id=f"S{i}") for i, p in enumerate(PAGES, 1)]})
        run.task("research", lambda: run.wait(run.api("POST", "ai/research", {"application_id": aid})))
        hardware = {"cpus": os.cpu_count(), "ran_on": service.ran_on(service.get_config(db), service.target(db, service.get_config(db), start_local=False))}

    report = {"model": args.model, "accel": args.accel, "download_seconds": download_s, "hardware": hardware, "results": run.results}
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    md = markdown(report)
    (out / "report.md").write_text(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(md[:900_000])
    print(md)  # also in the log: the report file can't always be downloaded


def markdown(report):
    rows = report["results"]
    lines = [f"# Real AI test: {report['model']} ({report['accel']})", "",
             f"Download {report['download_seconds']} s · {report['hardware']['cpus']} CPUs · {report['hardware']['ran_on']}", "",
             "| Feature | Result | Verdict | Time | AI requests | Words out per second | Note |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        out_tok = sum(c.get("tokens_out") or 0 for c in r["calls"])
        ai_s = sum(c.get("seconds") or 0 for c in r["calls"])
        speed = f"{out_tok / ai_s:.1f}" if ai_s and out_tok else "–"
        lines.append(f"| {r['task']} | {r['state']} | {r.get('verdict', '')} | {r['seconds']:.0f} s | {len(r['calls'])} | {speed} | "
                     f"{(r.get('note') or r.get('error') or '').replace('|', '/')[:200]} |")
    lines += ["", "(Words out per second counts tokens, roughly ¾ of a word each.)", "", "## Details", ""]
    for r in rows:
        lines += [f"<details><summary>{r['task']}: {r['state']} {r.get('verdict', '')}</summary>", ""]
        if r.get("trace"):
            lines += ["```", r["trace"], "```"]
        for c in r["calls"]:
            lines += [f"**{c['step']}** · {c.get('seconds')} s · sent {c['sent_chars']} characters · tokens in/out {c.get('tokens_in')}/{c.get('tokens_out')}",
                      "```json", (json.dumps(c.get("answer"), ensure_ascii=False, indent=1) if "answer" in c else c.get("error", ""))[:4000], "```"]
        if r.get("result") is not None:
            lines += ["App's result:", "```json", json.dumps(r["result"], ensure_ascii=False, indent=1, default=str)[:4000], "```"]
        lines += ["</details>", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
