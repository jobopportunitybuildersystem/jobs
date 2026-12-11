# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fit check, dealbreakers and Ask the AI (step 4 of the CV/AI part)."""

import time
from datetime import date

import pytest
from test_ai import app_client  # noqa: F401  (fixture)
from test_cv import CV, _profile

from jobs_core import fit
from jobs_core.ai import ask, fit_check

TODAY = date(2026, 11, 27)


def ad_read(**facts):
    """An ad reading as read_ad saves it (only what the fit check uses)."""
    f = {k: {"value": v, "quote": str(v)} for k, v in facts.items()}
    if "salary" in facts:
        f["salary"]["quote"] = facts["salary"]
    return {"ad_text": "Analista SOC\nTrabalho por turnos, incluindo noites\nCall center de suporte\n", "result": {
        "facts": f,
        "requirements": {"must": [{"text": "Python", "quote": "Python", "kind": "skill"},
                                  {"text": "Splunk SIEM", "quote": "Experiência com Splunk", "kind": "skill"},
                                  {"text": "Fluent English", "quote": "Inglês fluente", "kind": "language"}],
                         "nice": [{"text": "Docker", "quote": "Docker", "kind": "skill"}],
                         "unmarked": [{"text": "Good communication", "quote": "Boa comunicação", "kind": "other"}]},
        "flags": [], "dealbreaker_facts": {"shifts": ["Trabalho por turnos, incluindo noites"]}}}


def test_salary_amounts_and_periods():
    assert fit._amounts("€30,000 - €36,000 per year") == [30000, 36000]
    assert fit._amounts("1.200 € x 14 meses") == [1200]
    assert fit._amounts("1 250,50 €/mês") == [1250.5]
    assert fit._amounts("30k a year") == [30000]
    assert fit.salary_period("1.200 € por mês") == "month" and fit.salary_period("30k per year") == "year"
    assert fit.salary_period("1200") == ""
    p = {"salary_min": "1300", "salary_period": "month"}
    assert fit.salary_check("1.200 € por mês", p)["reason"] == "salary_below"
    assert fit.salary_check("1.200 € a 1.400 € por mês", p)["reason"] == "salary_ok"
    assert fit.salary_check("30k per year", p)["reason"] == "salary_period"          # never converted
    assert fit.salary_check("", p)["reason"] == "salary_none"
    assert fit.salary_check("1.400 €/mês", {"salary_min": ""})["reason"] == "salary_no_target"


def test_places_match_whole_names_only():
    assert fit.place_match("Ponte de Lima, Viana do Castelo", ["Braga", "Ponte de Lima"]) == "Ponte de Lima"
    assert fit.place_match("Lisboa", ["Ponte de Lima"]) is None
    assert fit.place_match("Vila Nova de Gaia", ["Ponte de Lima"]) is None   # "de" alone isn't a place
    assert fit.place_match("BRAGA (híbrido)", ["braga"]) == "braga"


def test_dealbreakers_hit_only_on_known_facts():
    profile = dict(_profile(), region="Ponte de Lima")
    rules = {"on": ["too_far", "onsite_only", "shifts", "too_much_experience", "words"], "places": ["Braga"],
             "words": ["call center"], "years_over": 3}
    app = {"location": "", "work_type": "", "salary": "", "description": ""}
    job = fit.job_facts(app, ad_read(work_mode="onsite", location="Lisboa", experience_years=12))
    hits = {h["id"]: h for h in fit.dealbreaker_hits(job, profile, rules, 6.0)}
    assert set(hits) == {"too_far", "onsite_only", "shifts", "too_much_experience", "words"}
    assert hits["words"]["quote"] == "Call center de suporte" and hits["shifts"]["quote"].startswith("Trabalho por turnos")
    remote = fit.job_facts(app, ad_read(work_mode="remote", location="Lisboa", experience_years=5))
    assert {h["id"] for h in fit.dealbreaker_hits(remote, profile, rules, 6.0)} == {"shifts", "words"}
    unknown = fit.job_facts({"location": "", "work_type": "", "salary": "", "description": ""}, None)
    assert fit.dealbreaker_hits(unknown, profile, rules, 6.0) == []           # nothing known: nothing to skip


def test_fit_checklist_and_verdict():
    profile = dict(_profile(), region="Braga", work_types=["hybrid", "remote"], salary_min="1300", salary_period="month",
                   languages=[{"name": "English", "level": "C1"}])
    res = fit.check(profile, CV, {"location": "", "work_type": "", "salary": "", "description": ""},
                    ad_read(work_mode="hybrid", location="Braga", salary="1.500 € por mês", experience_years=2), None, TODAY)
    by = {(i["group"], i["text"]): i for i in res["items"]}
    assert by[("required", "Python")]["status"] == "met" and "Python" in by[("required", "Python")]["evidence"]
    assert by[("required", "Splunk SIEM")]["status"] == "missing" and by[("required", "Splunk SIEM")]["tip"]
    assert by[("required", "Fluent English")]["status"] == "met"
    assert by[("unmarked", "Good communication")]["reason"] == "common_words"
    assert by[("plus", "Docker")]["status"] == "missing" and not by[("plus", "Docker")]["tip"]
    assert by[("experience", "")]["status"] == "met" and by[("location", "")]["reason"] == "place_ok"
    assert by[("salary", "")]["reason"] == "salary_ok" and by[("shifts", "")]["status"] == "unclear"
    assert res["verdict"]["level"] == "maybe"                  # one required skill missing
    assert res["dealbreakers"] == []                           # the user set none


def test_fit_ai_step_only_upgrades_with_the_users_own_line():
    profile = _profile()
    res = fit.check(profile, CV, {"location": "", "work_type": "", "salary": "", "description": ""},
                    ad_read(work_mode="remote"), None, TODAY)
    lines = fit._source(profile, CV)
    asked = {i["text"]: i["id"] for i in fit_check.to_check(res)}
    answer = {"items": [
        {"id": asked["Splunk SIEM"], "status": "met", "evidence": "5 years running Splunk at Google", "related": "Linux"},
        {"id": asked["Good communication"], "status": "met", "evidence": "Trained new colleagues on safety procedures", "related": None},
        {"id": asked["Docker"], "status": "missing", "evidence": None, "related": "Maintained PLC systems on 4 production lines"}]}
    fit_check.apply(res, answer, lines)
    by = {i["text"]: i for i in res["items"]}
    assert by["Splunk SIEM"]["status"] == "missing"            # invented evidence: ignored
    assert by["Good communication"]["status"] == "met" and by["Good communication"]["reason"] == "ai_found"
    assert by["Docker"]["related"] == "Maintained PLC systems on 4 production lines"
    assert res["ai"] == {"checked": len(asked), "met": 1, "related": 1}


def test_ask_answer_checks():
    recs = [("T", "Today is Friday 27/11/2026."), ("A3", "Job: SOC Analyst at Minhotec; stage: applied; history: applied 20/11/2026")]
    apps = {3: {"id": 3, "company": "Minhotec", "role": "SOC Analyst", "stage": "applied"}}
    good = ask.check({"answer": "You applied to Minhotec on 20/11/2026.", "sources": ["A3", "Z9"], "in_data": True,
                      "general": False, "missing": "", "change_code": "A3", "change_stage": "closed", "change_reason": "",
                      "change_next_step": "", "change_date": ""}, recs, "when did I apply to minhotec?", apps, TODAY)
    assert [s["code"] for s in good["sources"]] == ["A3"] and good["warnings"] == []
    assert good["change"] == {"application_id": 3, "company": "Minhotec", "role": "SOC Analyst", "stage": "closed",
                              "close_reason": "rejected", "next_step": "", "next_step_date": ""}
    bad = ask.check({"answer": "You applied to Siemens on 12/10/2026.", "sources": [], "in_data": True, "general": False,
                     "missing": "", "change_code": "A99", "change_stage": "offer"}, recs, "when?", apps, TODAY)
    assert {w["key"] for w in bad["warnings"]} == {"no_sources", "unchecked"} and bad["change"] is None
    assert "Siemens" in bad["warnings"][1]["words"] and "12" in bad["warnings"][1]["words"]


def _make_job(c, **data):
    r = c.post("/api/applications", json={"company": "Minhotec", "role": "SOC Analyst", **data})
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_fit_route_dealbreaker_setting_and_your_call(app_client):
    c = app_client
    c.put("/api/profile", json=dict(_profile(), region="Ponte de Lima"))
    assert c.put("/api/settings", json={"dealbreakers": {"on": ["nope"]}}).status_code == 400
    assert c.put("/api/settings", json={"dealbreakers": {"on": ["onsite_only", "words"], "words": ["call center"]}}).status_code == 200
    job = _make_job(c, work_type="onsite", location="Braga", description="Apoio em call center")
    call = {a["id"]: a for a in c.get("/api/dashboard").json()["your_call"]}
    assert {h["id"] for h in call[job["id"]]["skip"]} == {"onsite_only", "words"}
    assert c.get(f"/api/applications/{job['id']}/fit").json()["fit"] is None
    res = c.post(f"/api/applications/{job['id']}/fit").json()["fit"]
    assert res["result"]["verdict"]["level"] == "poor" and res["result"]["partial"] is True
    assert c.get(f"/api/applications/{job['id']}/fit").json()["fit"]["at"] == res["at"]


def test_ask_job_end_to_end(app_client, monkeypatch):
    c = app_client
    c.put("/api/profile", json=_profile())
    job = _make_job(c)
    c.put("/api/ai", json={"provider": "openrouter", "model": "vendor/big"})
    c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-123"})
    seen = {}

    def fake(target, system, user, schema, name, client=None, waiter=None):
        seen["system"], seen["user"] = system, user
        return {"answer": "It's at the saved stage.", "sources": [f"A{job['id']}"], "in_data": True, "general": False,
                "missing": "", "change_code": f"A{job['id']}", "change_stage": "applied", "change_reason": "",
                "change_next_step": "", "change_date": ""}, None
    monkeypatch.setattr(ask, "complete_json", fake)
    assert c.post("/api/ai/ask", json={"question": "hi"}).json()["code"] == "too_short"
    r = c.post("/api/ai/ask", json={"question": "Where is my Minhotec application?"})
    assert r.status_code == 428 and "Minhotec" in r.json()["preview"]["sent"]
    j = c.post("/api/ai/ask", json={"question": "Where is my Minhotec application?", "consent": "once"}).json()
    for _ in range(600):  # up to 30 s: CI runners (Windows) can be slow
        j = c.get(f"/api/ai/jobs/{j['id']}").json()
        if j["state"] != "running":
            break
        time.sleep(0.05)
    assert j["state"] == "done", j
    assert j["result"]["change"]["stage"] == "applied" and j["result"]["sources"][0]["code"] == f"A{job['id']}"
    assert "2 to 4 sentences" in seen["system"] and "QUESTION:\nWhere is my Minhotec application?" in seen["user"]
    assert f"J{job['id']}" in seen["user"]                     # the job named in the question gets its notes


def test_ask_sees_what_the_ad_says(app_client):
    """Pay, contract, hours and the deadline from the ad reach Ask; the job's own fields win."""
    from jobs_core.ai import service
    c = app_client
    db = c.app.state.core.db
    job = _make_job(c, salary="1 400 €")
    r = ad_read(salary="1.100 € a 1.300 € por mês", contract="Contrato sem termo", hours="9h-18h", deadline="2026-12-31")
    service.save_ad_read(db, r["ad_text"], r["result"], job["id"])
    notes = dict(ask.records(db, "salário e contrato da Minhotec?", TODAY, 8000))[f"J{job['id']}"]
    assert "contract: Contrato sem termo" in notes and "hours: 9h-18h" in notes and "apply by: 31/12/2026" in notes
    assert "1.100" not in notes   # the job's own pay (1 400 €) is in its A record


def test_the_job_wanted_is_not_evidence():
    prof = {"target_titles": ["SOC Analyst"], "skills": ["Python"]}
    lines = fit._source(prof, "Automation Technician\nMaintained PLC systems")
    assert fit.check_requirement("Experience in a SOC", "experience", lines, prof, 6)["status"] != "met"
    assert fit.check_requirement("Python", "skill", lines, prof, 6)["status"] == "met"


def test_list_marks_are_not_part_of_cv_lines():
    lines = fit._source({}, "• Answered helpdesk tickets for 300 users\n- Linux\n▪ Python")
    assert lines == ["Answered helpdesk tickets for 300 users", "Linux", "Python"]
