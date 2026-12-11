# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading a CV into the profile: the honesty checks, dates, gaps, contacts and the file readers."""

import base64
import io
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest

from test_ai import app_client  # noqa: F401  (fixture)

from jobs_core.ai import read_cv
from jobs_core.ai.providers import AIError, Target

CV = """Ana Testerson
IT Technician | Industrial Automation
Ponte de Lima, Portugal · ana.testerson@example.com · +351 912 345 678 · linkedin.com/in/ana-testerson

PROFILE
Technician with six years in industrial automation, moving into cybersecurity.
I keep production systems running and safe.

EXPERIENCE
Automation Technician - Minhotec, Braga
03/2019 - present
Maintained PLC systems on 4 production lines
Cut unplanned downtime by 20% in 2023
Trained new colleagues on safety procedures

IT Support - Lusotech Solutions, Porto
Jan 2016 - Jun 2018
Answered helpdesk tickets for 300 users

EDUCATION
Professional course in Electronics - Escola Profissional do Minho, 2013 - 2016

SKILLS
Python, Linux, Siemens TIA Portal, networking

LANGUAGES
Portuguese (native), English (C1)

CERTIFICATIONS
CompTIA Security+
"""


def raw_answers(**override):
    raw = {
        "basics": {"cv_language": "en",
                   "name": {"value": "Ana Testerson", "quote": "Ana Testerson"},
                   "headline": {"value": "IT Technician", "quote": "IT Technician | Industrial Automation"},
                   "city": {"value": "Ponte de Lima", "quote": "Ponte de Lima, Portugal"},
                   "summary": {"value": "Technician with six years in industrial automation", "quote": "Technician with six years"},
                   "languages": [{"text": "Portuguese", "level": "native", "quote": "Portuguese (native)"},
                                 {"text": "Klingon", "level": "C2", "quote": "Klingon (C2)"}],
                   "certifications": [{"text": "CompTIA Security+", "quote": "CompTIA Security+"},
                                      {"text": "CISSP", "quote": "CISSP"}]},
        "experience": {"jobs": [
            {"title": "Automation Technician", "company": "Minhotec", "place": "Braga", "start": "03/2019", "end": "present",
             "bullets": ["Maintained PLC systems on 4 production lines", "Cut unplanned downtime by 20% in 2023",
                         "Led a team of 12 engineers"],
             "quote": "Automation Technician - Minhotec, Braga"},
            {"title": "IT Support", "company": "Lusotech Solutions", "place": "Porto", "start": "Jan 2016", "end": "Jun 2018",
             "bullets": ["Answered helpdesk tickets for 300 users"], "quote": "IT Support - Lusotech Solutions, Porto"},
            {"title": "CTO", "company": "Google", "place": None, "start": "2010", "end": "2012", "bullets": [], "quote": "CTO at Google"}]},
        "education_skills": {
            "education": [{"degree": "Professional course in Electronics", "school": "Escola Profissional do Minho",
                           "start": "2013", "end": "2016", "quote": "Professional course in Electronics"}],
            "skills": [{"text": "Python", "quote": "Python, Linux"}, {"text": "Linux", "quote": "Python, Linux"},
                       {"text": "Kubernetes", "quote": "Kubernetes"}],
            "suggested_skills": [{"text": "PLC programming", "quote": "Maintained PLC systems on 4 production lines"},
                                 {"text": "Senior engineer", "quote": "Maintained PLC systems on 4 production lines"},
                                 {"text": "5 years of SCADA", "quote": "Maintained PLC systems"},
                                 {"text": "Team leadership", "quote": "Led a team of 12 engineers"},
                                 {"text": "Python", "quote": "Python, Linux"}]},
    }
    raw.update(override)
    return raw


def test_only_what_the_cv_says_reaches_the_profile():
    res = read_cv.analyse(CV, raw_answers())
    p = res["profile"]
    assert p["name"] == "Ana Testerson" and p["headline"] == "IT Technician" and p["region"] == "Ponte de Lima"
    assert p["email"] == "ana.testerson@example.com" and p["phone"] == "+351 912 345 678"
    assert p["links"] == ["https://linkedin.com/in/ana-testerson"]
    # The whole summary paragraph comes from the CV, not the AI's (possibly cut) copy.
    assert p["summary"] == "Technician with six years in industrial automation, moving into cybersecurity. I keep production systems running and safe."
    assert p["languages"] == [{"name": "Portuguese", "level": "native"}]          # Klingon: not in the CV
    assert p["certifications"] == ["CompTIA Security+"]                             # CISSP: not in the CV
    assert [e["company"] for e in p["experience"]] == ["Minhotec", "Lusotech Solutions"]  # Google: invented
    assert p["experience"][0]["start"] == "2019-03" and p["experience"][0]["end"] == ""   # current job
    assert "Led a team" not in p["experience"][0]["description"]                    # invented bullet dropped
    assert p["experience"][1]["start"] == "2016-01" and p["experience"][1]["end"] == "2018-06"
    assert p["skills"] == ["Python", "Linux"]                                       # Kubernetes: not in the CV
    assert p["education"][0]["school"] == "Escola Profissional do Minho"
    # Suggestions: with their source sentence; never seniority, years, invented sources or duplicates.
    assert res["suggested_skills"] == [{"text": "PLC programming", "quote": "Maintained PLC systems on 4 production lines"}]
    reasons = {(r["where"], r["value"]): r["reason"] for r in res["removed"]}
    assert reasons[("suggested_skills", "Senior engineer")] == "not_allowed"
    assert reasons[("suggested_skills", "5 years of SCADA")] == "not_allowed"
    assert reasons[("suggested_skills", "Team leadership")] == "quote_not_in_cv"
    assert reasons[("experience", "CTO — Google")] == "not_in_cv"


def test_interview_notes_achievements_and_gaps():
    res = read_cv.analyse(CV, raw_answers())
    assert res["notes"]["achievements"] == ["Maintained PLC systems on 4 production lines",
                                            "Cut unplanned downtime by 20% in 2023", "Answered helpdesk tickets for 300 users"]
    assert res["notes"]["gaps"] == [{"from": "2018-07", "to": "2019-02", "months": 8}]  # Jul 2018 – Feb 2019
    jobs = [{"start": "2015-01", "end": "2019-12"}]
    assert read_cv.gaps(jobs, today=date(2026, 11, 27)) == [{"from": "2020-01", "to": "", "months": 83}]
    assert read_cv.gaps([{"start": "2020-01", "end": "2020-06"}, {"start": "2020-10", "end": "2021-01"}],
                        today=date(2021, 3, 1)) == []  # a 3-month gap isn't flagged (6 months or more)


@pytest.mark.parametrize("raw, expected", [
    ("03/2019", ("2019-03", False)), ("2019-03", ("2019-03", False)), ("Jan 2016", ("2016-01", False)),
    ("setembro de 2020", ("2020-09", False)), ("2016", ("2016", False)), ("present", ("", True)),
    ("Atual", ("", True)), ("", ("", False)), (None, ("", False)), ("soon", ("", False)),
])
def test_dates_as_cvs_write_them(raw, expected):
    assert read_cv.parse_date(raw) == expected


def test_word_file_text_and_unreadable_files():
    xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           '<w:p><w:r><w:t>Ana Testerson</w:t></w:r></w:p><w:p><w:r><w:t>IT</w:t></w:r><w:r><w:tab/><w:t>Technician</w:t></w:r></w:p>'
           '</w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    assert read_cv.text_from_file(buf.getvalue(), "cv.docx") == "Ana Testerson\nIT Technician"
    for data, name, code in [(b"hello", "cv.txt", "file_type"), (b"PK\x03\x04broken", "cv.docx", "file_docx"),
                             (b"%PDF-1.4 broken", "cv.pdf", "file_pdf"), (b"x" * (read_cv.MAX_FILE + 1), "cv.pdf", "file_big")]:
        with pytest.raises(AIError) as exc:
            read_cv.text_from_file(data, name)
        assert exc.value.code == code


def test_three_steps_with_a_fake_ai(monkeypatch):
    answers = raw_answers()
    seen = []

    def fake(target, system, user, schema, name, client=None, waiter=None):
        step = name.removeprefix("jobs_cv_")
        seen.append(step)
        assert "Never guess" in system and "CV:\n-----\nAna Testerson" in user
        return answers[step], None
    monkeypatch.setattr(read_cv, "complete_json", fake)
    res = read_cv.run(Target("local", "openai", "http://127.0.0.1:1/v1", "m", "", False), CV)
    assert seen == ["basics", "experience", "education_skills"] and res["failed_steps"] == []
    assert res["profile"]["name"] == "Ana Testerson" and res["provider"] == "local"


def test_read_cv_without_ai_finds_contacts_and_keeps_the_text(app_client):
    import json
    c = app_client
    c.put("/api/ai", json={"provider": "none"})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   + "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in CV.splitlines()) + "</w:body></w:document>")
    r = c.post("/api/ai/read-cv", json={"data": base64.b64encode(buf.getvalue()).decode(), "filename": "cv.docx"})
    assert r.status_code == 200 and r.json()["state"] == "done"
    found = r.json()["result"]
    assert found["code_only"] and found["profile"]["email"] == "ana.testerson@example.com"
    assert c.get("/api/profile").json().get("email") in (None, "")  # nothing changes until the user picks
    r = c.post("/api/ai/read-cv", json={"data": "!!!", "filename": "cv.docx"})
    assert r.status_code == 400 and r.json()["code"] == "file_type"
    assert json.loads(json.dumps(found))  # the result is plain JSON


def test_cv_preferences_are_checked(app_client):
    c = app_client
    good = {"country": "pt", "pages": 0, "language": "both", "personal": ["driving_licence", "city"]}
    assert c.put("/api/settings", json={"cv_prefs": good}).json()["cv_prefs"] == good
    for bad in [dict(good, country="mars"), dict(good, pages=3), dict(good, personal=["shoe size"]), {"country": "pt"}]:
        assert c.put("/api/settings", json={"cv_prefs": bad}).status_code == 400, bad
    assert c.put("/api/settings", json={"cv_rejected_skills": ["Team leadership"]}).json()["cv_rejected_skills"] == ["Team leadership"]


# -- the review --------------------------------------------------------------------------------------

from jobs_core import cv_review  # noqa: E402

PREFS = {"country": "pt", "pages": 0, "language": "en", "personal": ["driving_licence", "city"]}


def _read():
    return {"result": read_cv.analyse(CV, raw_answers()), "info": {"pages": 1, "images": False}}


def ids(r, ok=None):
    return [c["id"] for c in r["checks"] if ok is None or c["ok"] is ok]


def test_review_follows_the_playbook():
    profile = {"target_titles": ["SOC Analyst"], "skills": ["Python"]}
    r = cv_review.review(CV, _read(), PREFS, profile, {"explained_gaps": {}, "words": []}, today=date(2026, 11, 27))
    failed = ids(r, False)
    assert "no_target" in failed            # wants SOC Analyst; the top third says IT Technician
    assert "gaps" in failed                 # 07/2018–02/2019, not explained yet
    assert "personal_missing" in failed     # wants the driving licence shown; the CV doesn't say
    assert "dates_mixed" in failed          # "03/2019" and "Jan 2016"
    assert "too_long" not in failed and "contact" not in failed and "typos" not in failed
    assert r["verdict"] == "needs_work" and r["top"][0] == "no_target" and len(r["top"]) == 3
    assert r["limit"] == 2                  # over 5 years of experience: 2 pages


def test_answers_make_checks_pass_and_typos_are_found():
    profile = {"target_titles": ["Automation Technician"]}
    answers = {"explained_gaps": {"2018-07": "Electronics course"}, "words": []}
    r = cv_review.review(CV, _read(), dict(PREFS, personal=["city"]), profile, answers, today=date(2026, 11, 27))
    assert "gaps" in ids(r, True) and "no_target" in ids(r, True) and "personal_missing" in ids(r, True)
    typo_cv = CV.replace("Maintained", "Maintaned").replace("colleagues", "collegues")
    words = next(c for c in cv_review.review(typo_cv, _read(), PREFS, profile, answers, today=date(2026, 11, 27))["checks"]
                 if c["id"] == "typos")["words"]
    assert {"word": "collegues", "fix": "colleagues"} in words
    ok = cv_review.review(typo_cv, _read(), PREFS, profile, dict(answers, words=["collegues", "maintaned"]),
                          today=date(2026, 11, 27))
    assert "typos" in ids(ok, True)       # "it's spelled right" answers silence a word


def test_verdict_start_over_and_too_long():
    long_cv = CV + ("\n" + "word " * 70) * 40          # walls of text, about 6 pages
    r = cv_review.review(long_cv, {"result": read_cv.analyse(CV, raw_answers()), "info": {}}, dict(PREFS, pages=1),
                         {"target_titles": ["Nurse"]}, {}, today=date(2026, 11, 27))
    assert {"too_long", "walls", "no_target"} <= set(ids(r, False)) and r["verdict"] == "start_over"
    check = next(c for c in r["checks"] if c["id"] == "too_long")
    assert check["estimated"] and check["pages"] > 1 and check["limit"] == 1


def test_tailored_review_lists_must_haves_the_cv_does_not_mention():
    ad = {"requirements": {"must": [{"text": "Python", "quote": "Python"}, {"text": "Splunk SIEM", "quote": "experience with Splunk"}],
                           "nice": [{"text": "Azure", "quote": "Azure is a plus"}], "unmarked": []}}
    r = cv_review.review(CV, _read(), PREFS, {"target_titles": ["IT Technician"]}, {}, ad=ad, today=date(2026, 11, 27))
    miss = next(c for c in r["checks"] if c["id"] == "missing_must")
    assert [x["text"] for x in miss["items"]] == ["Splunk SIEM"] and miss["nice"] == ["Azure"] and r["tailored"]


def test_review_route(app_client):
    c = app_client
    assert c.post("/api/cv/review", json={}).status_code == 409   # no CV yet
    c.put("/api/ai", json={"provider": "none"})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   + "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in CV.splitlines()) + "</w:body></w:document>")
    c.post("/api/ai/read-cv", json={"data": base64.b64encode(buf.getvalue()).decode(), "filename": "cv.docx"})
    assert c.get("/api/cv").json()["has_cv"] is True
    r = c.post("/api/cv/review", json={})
    assert r.status_code == 200 and r.json()["verdict"] in ("ready", "needs_work", "start_over")


def test_rewrite_suggestions_never_invent():
    from jobs_core.ai import rewrite_cv
    orig = "Responsible for helpdesk tickets for 300 users"
    assert rewrite_cv.check(orig, "Resolved [number] helpdesk tickets a week for 300 users") is None
    assert rewrite_cv.check(orig, "Resolved 50 helpdesk tickets a week for 300 users") == "new_number"
    assert rewrite_cv.check(orig, "Resolved helpdesk tickets in ServiceNow for 300 users") == "new_name"
    assert rewrite_cv.check(orig, "Responsible for helpdesk tickets for 300 users") == "same"
    assert rewrite_cv.check(orig, "word " * 40) == "too_long"
    assert rewrite_cv.check("Trabalhei com o SAP na produção", "Melhorei o uso do SAP na produção em [%]") is None


def test_rewrite_runs_one_request_per_line(monkeypatch):
    from jobs_core.ai import rewrite_cv
    answers = iter([{"line": "Resolved [number] tickets a week"}, {"line": "Cut costs by 30% with AWS"}])
    monkeypatch.setattr(rewrite_cv, "complete_json", lambda *a, **k: (next(answers), None))
    res = rewrite_cv.run(Target("local", "openai", "http://127.0.0.1:1/v1", "m", "", False),
                         ["Answered tickets", "Worked on costs"])
    assert res["lines"][0]["line"] == "Resolved [number] tickets a week"
    assert res["lines"][1] == {"original": "Worked on costs", "line": None, "dropped": "new_number"}


def test_line_start_typos_and_city_from_profile():
    profile = {"target_titles": ["Automation Technician"], "region": "Ponte de Lima"}
    cv = CV.replace("Maintained", "Maintaned")
    code_only = {"result": read_cv.code_only(cv), "info": {}}
    r = cv_review.review(cv, code_only, PREFS, profile, {}, today=date(2026, 11, 27))
    typo = next(c for c in r["checks"] if c["id"] == "typos")
    assert {"word": "maintaned", "fix": "maintained"} in typo["words"]
    assert "Siemens" not in [w["word"] for w in typo["words"]]          # names mid-line are left alone
    assert "personal_missing" in ids(r, False) and next(c for c in r["checks"] if c["id"] == "personal_missing")["items"] == ["driving_licence"]
    assert r["partial"] is True


# -- the builder -------------------------------------------------------------------------------------

from jobs_core import cv_build  # noqa: E402


def _profile():
    p = read_cv.analyse(CV, raw_answers())["profile"]
    return dict(p, target_titles=["SOC Analyst"])


def test_template_recommendation_follows_the_playbook():
    assert cv_build.recommend(_profile(), 9.0, PREFS) == {"template": "skills", "why": "career_change"}
    steady = dict(_profile(), target_titles=["Automation Technician"])
    assert cv_build.recommend(steady, 9.0, PREFS) == {"template": "classic", "why": "steady"}
    assert cv_build.recommend(steady, 1.0, PREFS)["why"] == "junior"
    assert cv_build.recommend(steady, 9.0, dict(PREFS, country="eu"))["template"] == "europass"


def test_preselection_fits_the_page_limit_and_explains_itself():
    m = cv_build.content(_profile(), _read(), dict(PREFS, pages=1), {"explained_gaps": {"2018-07": "Electronics course"}},
                         today=date(2026, 11, 27))
    assert m["limit"] == 1 and m["recommended"]["template"] == "skills"
    jobs = m["experience"]
    assert [j["on"] for j in jobs] == [True, True] and jobs[0]["why"] == "recent"
    first = {b["text"]: (b["on"], b["why"]) for b in jobs[0]["bullets"]}
    assert first["Cut unplanned downtime by 20% in 2023"] == (True, "result")
    assert m["gaps"] == [{"from": "2018-07", "to": "2019-02", "text": "Electronics course", "on": True, "why": "explains_gap"}]
    assert m["headline"]["why"] == "check_target"  # "IT Technician" doesn't name "SOC Analyst": the user decides
    assert m["personal"]["driving_licence"]["on"] and not m["personal"]["photo"]["on"]
    assert m["contact"]["city"] == "Ponte de Lima"


@pytest.mark.parametrize("template", cv_build.TEMPLATES)
def test_pdf_and_word_files_have_only_the_ticked_items(template):
    from pypdf import PdfReader
    m = cv_build.content(_profile(), _read(), PREFS, {}, today=date(2026, 11, 27))
    m["experience"][1]["on"] = False                       # untick a job
    m["skills"][0]["on"] = False                           # and a skill
    cv = cv_build.selected(m)
    data = cv_build.pdf(cv, template, "pt")
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)
    assert "Ana Testerson" in text and "Minhotec" in text and "Experiência profissional".upper()[:5] in text.upper()
    assert "Lusotech" not in text and "Python" not in text
    doc = cv_build.docx(cv, template, "en")
    with zipfile.ZipFile(io.BytesIO(doc)) as z:
        xml = z.read("word/document.xml").decode()
    assert "Ana Testerson" in xml and "Minhotec" in xml and "Lusotech" not in xml
    assert cv_build.pdf_pages(data) == 1


def test_file_names_are_plain():
    assert cv_build.file_name("João Ção", "classic", "pt", "pdf") == "CV-Joao-Cao-classic-pt.pdf"


def test_build_routes(app_client, monkeypatch, tmp_path):
    from jobs_core import export
    c = app_client
    monkeypatch.setattr(export, "downloads_folder", lambda fallback: tmp_path)
    c.put("/api/profile", json=_profile())
    m = c.get("/api/cv/build").json()
    assert m["recommended"]["template"] == "skills" and m["can_prompt"] is False
    r = c.post("/api/cv/build/files", json={"model": m, "template": "classic", "language": "both", "formats": ["pdf", "docx"]})
    assert r.status_code == 200 and len(r.json()["files"]) == 4 and all(Path(f).is_file() for f in r.json()["files"])
    again = c.post("/api/cv/build/files", json={"model": m, "template": "classic", "language": "en", "formats": ["docx"]}).json()["files"]
    assert again[0].endswith("CV-Ana-Testerson-classic-en-2.docx")   # the first one (maybe edited in Word) stays
    assert c.post("/api/cv/build/files", json={"model": m, "template": "fancy", "language": "en", "formats": ["pdf"]}).status_code == 400
    assert c.put("/api/cv/photo", json={"data": base64.b64encode(b"GIF89a....").decode()}).status_code == 400


def test_the_apps_own_pdf_cv_reads_back_line_by_line(app_client, monkeypatch, tmp_path):
    """The big name and the headline under it were read as one line ("Ana TestersonIT
    Technician"), so the headline's quote wasn't found and it was thrown away."""
    from jobs_core import export
    c = app_client
    monkeypatch.setattr(export, "downloads_folder", lambda fallback: tmp_path)
    c.put("/api/profile", json=_profile())
    m = c.get("/api/cv/build").json()
    for template in cv_build.TEMPLATES:
        files = c.post("/api/cv/build/files", json={"model": m, "template": template, "language": "en", "formats": ["pdf"]}).json()["files"]
        lines = read_cv.text_from_file(Path(files[0]).read_bytes(), "cv.pdf").splitlines()
        assert lines[:2] == ["Ana Testerson", "IT Technician"], (template, lines[:3])


def test_cv_prompt_picks_by_code_and_drops_invented_text():
    from jobs_core.ai import cv_prompt
    m = cv_build.content(_profile(), _read(), PREFS, {}, today=date(2026, 11, 27))
    source = CV + "\n" + json.dumps(_profile())
    listing = cv_prompt.listing(m)
    assert "J1: Automation Technician — Minhotec" in listing and "J1.B2: Cut unplanned downtime by 20% in 2023" in listing
    answer = {"template": "classic", "headline": "SOC Analyst with 20 years at Google",
              "summary": "Automation technician moving into cybersecurity, keeping production systems running and safe.",
              "jobs": ["J1", "J9"], "bullets": ["J1.B2"], "skills": ["S2", "S99"], "achievements": []}
    new, dropped = cv_prompt.apply(m, answer, source)
    assert [j["on"] for j in new["experience"]] == [True, False]           # J9 doesn't exist: ignored
    assert [b["on"] for b in new["experience"][0]["bullets"]][:2] == [False, True]
    assert [s["on"] for s in new["skills"]][:2] == [False, True]
    assert new["achievements"] == m["achievements"]                        # nothing valid chosen: left as it was
    assert dropped == [{"what": "headline", "text": "SOC Analyst with 20 years at Google", "reason": "new_name"}]
    assert new["headline"] == m["headline"] and new["summary"]["why"] == "ai" and new["chosen_template"] == "classic"
    assert m["experience"][1]["on"] is True                                # the original is untouched
    assert cv_prompt.free_text_problem("SOC Analyst with 30 years", source, 12) == "new_number"
    assert cv_prompt.free_text_problem("SOC Analyst, Python and Linux", source, 12) is None
    assert cv_prompt.free_text_problem("word " * 13, source, 12) == "too_long"


def test_cv_prompt_needs_a_capable_ai(app_client):
    c = app_client
    c.put("/api/profile", json=_profile())
    m = c.get("/api/cv/build").json()
    r = c.post("/api/ai/cv-prompt", json={"model": m, "wish": "One page for SOC jobs"})
    assert r.status_code == 400 and r.json()["code"] == "no_ai"


def test_cv_prompt_job_returns_checked_choices(app_client, monkeypatch):
    import time
    from jobs_core.ai import cv_prompt, service
    c = app_client
    c.put("/api/profile", json=_profile())
    c.put("/api/ai", json={"provider": "openrouter", "model": "vendor/big"})
    c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-123"})
    monkeypatch.setattr(service, "can_prompt", lambda cfg: True)
    seen = {}

    def fake(target, system, user, schema, name, client=None, waiter=None):
        seen["user"] = user
        return {"template": "skills", "headline": "SOC Analyst", "summary": "Python and Linux, 6 years in automation.",
                "jobs": ["J1"], "bullets": [], "skills": ["S1"], "achievements": ["A2"]}, None
    monkeypatch.setattr(cv_prompt, "complete_json", fake)
    m = c.get("/api/cv/build").json()
    r = c.post("/api/ai/cv-prompt", json={"model": m, "wish": "One page for SOC jobs"})
    assert r.status_code == 428 and r.json()["code"] == "consent" and "J1:" in r.json()["preview"]["sent"]
    job = c.post("/api/ai/cv-prompt", json={"model": m, "wish": "One page for SOC jobs", "consent": "once"}).json()
    for _ in range(600):  # up to 30 s: CI runners (Windows) can be slow
        job = c.get(f"/api/ai/jobs/{job['id']}").json()
        if job["state"] != "running":
            break
        time.sleep(0.05)
    assert job["state"] == "done", job
    res = job["result"]
    assert "One page for SOC jobs" in seen["user"]
    assert res["model"]["headline"]["text"] == "SOC Analyst" and res["model"]["chosen_template"] == "skills"
    assert [d["reason"] for d in res["dropped"]] == ["new_number"]   # "6 years": six is written as a word in the CV
    assert [j["on"] for j in res["model"]["experience"]] == [True, False]


def test_a_cv_in_one_language_with_lines_in_the_other_is_flagged(app_client, monkeypatch, tmp_path):
    """"Both" translates the headings only: the Portuguese CV of an English profile says so."""
    from jobs_core import export
    c = app_client
    monkeypatch.setattr(export, "downloads_folder", lambda fallback: tmp_path)
    c.put("/api/profile", json=_profile())
    m = c.get("/api/cv/build").json()
    r = c.post("/api/cv/build/files", json={"model": m, "template": "classic", "language": "both", "formats": ["pdf"]}).json()
    assert r["text_language"] == "en" and r["mixed"] == ["pt"]
    pt = {"headline": "Técnico de Redes", "summary": "Técnico de redes com 4 anos de experiência em suporte.",
          "achievements": [], "experience": [{"bullets": ["Migração do correio para o Microsoft 365 em 3 meses"]}]}
    assert cv_build.text_language(pt) == "pt" and cv_build.text_language({"headline": "Python"}) is None


def test_a_word_file_that_unpacks_into_gigabytes_is_refused(monkeypatch):
    monkeypatch.setattr(read_cv, "MAX_XML", 1000)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<w:document>" + "a" * 5000 + "</w:document>")
    with pytest.raises(AIError) as e:
        read_cv.text_from_file(buf.getvalue(), "cv.docx")
    assert e.value.code == "file_big"


def test_word_cv_header_line_breaks_and_text_boxes():
    """Contact details in the page header were lost, Shift+Enter glued lines together, and a text
    box was read two or three times (Word keeps two copies of it)."""
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    mc = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
    box = '<w:txbxContent><w:p><w:r><w:t>CCNA (2023)</w:t></w:r></w:p></w:txbxContent>'
    body = (f'<w:document {w} {mc}><w:body>'
            '<w:p><w:r><w:t>Técnico de Sistemas – Câmara</w:t><w:br/><w:t>set. 2022 – atual</w:t></w:r></w:p>'
            f'<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps">{box}</mc:Choice>'
            f'<mc:Fallback>{box}</mc:Fallback></mc:AlternateContent></w:r></w:p></w:body></w:document>')
    head = f'<w:hdr {w}><w:p><w:r><w:t>Rui Martins · rui@example.pt</w:t></w:r></w:p></w:hdr>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", body)
        for n in (1, 2, 3):   # first page, odd and even pages: the same header three times
            z.writestr(f"word/header{n}.xml", head)
    lines = [x for x in read_cv.text_from_file(buf.getvalue(), "cv.docx").splitlines() if x]
    assert lines == ["Rui Martins · rui@example.pt", "Técnico de Sistemas – Câmara", "set. 2022 – atual", "CCNA (2023)"]


def test_control_characters_from_copied_text_do_not_break_the_word_cv(app_client, monkeypatch, tmp_path):
    """Text copied from a PDF can hold invisible control characters; the Word file couldn't be made."""
    from jobs_core import export
    c = app_client
    monkeypatch.setattr(export, "downloads_folder", lambda fallback: tmp_path)
    c.put("/api/profile", json=dict(_profile(), name="Ana\x00 Testerson\x0c", summary="Line\x0bone"))
    assert c.get("/api/profile").json()["name"] == "Ana Testerson"
    m = c.get("/api/cv/build").json()
    m["name"] = "Ana\x01 Testerson"   # the screen sends the model back: cleaned there too
    r = c.post("/api/cv/build/files", json={"model": m, "template": "classic", "language": "en", "formats": ["docx"]})
    assert r.status_code == 200
