# SPDX-License-Identifier: AGPL-3.0-or-later
"""Research and people: contacts with each job, calendar files, company research (code gathers, AI checked)."""

import os
import time
from pathlib import Path

import httpx
import pytest
from test_ai import app_client  # noqa: F401  (fixture)
from test_fit import ad_read

from jobs_core import people, sources, store
from jobs_core.ai import research, service
from jobs_core.ai.providers import Target
from jobs_core.db import Database

T = Target("openrouter", "openai", "https://ai.example/v1", "vendor/big", "k", True)
HOME = """<html><head><script>var x=1</script></head><body><nav>Menu</nav>
<h1>Minhotec</h1><p>We build software for factories in Viana do Castelo since 2009.</p>
<a href="/sobre-nos">Sobre nós</a> <a href="https://other.example/about">Partner</a></body></html>"""
ABOUT = "<html><body><p>Minhotec has 120 people in Viana do Castelo and Porto.</p></body></html>"


def transport(robots="User-agent: *\nAllow: /\n"):
    def handle(req):
        u = str(req.url)
        if u.endswith("/robots.txt"):
            return httpx.Response(200, text=robots)
        if u == "https://minhotec.example/":
            return httpx.Response(200, text=HOME)
        if u == "https://minhotec.example/sobre-nos":
            return httpx.Response(200, text=ABOUT)
        if u == "https://api.tavily.com/search":
            return httpx.Response(200, json={"results": [
                {"title": "Minhotec opens Braga office", "url": "https://news.example/minhotec", "content": "Minhotec opened an office in Braga in 2025."},
                {"title": "Empty", "url": "https://x.example/", "content": ""}]})
        return httpx.Response(404)
    return httpx.MockTransport(handle)


def _db(tmp_path):
    db = Database(tmp_path / "t.db", os.urandom(32))
    a = store.create_application(db, {"company": "Minhotec", "role": "SOC Analyst", "url": "https://minhotec.example/jobs/7"}, stage="saved")
    r = ad_read()
    service.save_ad_read(db, r["ad_text"], r["result"], a["id"])
    return db, a["id"]


def test_contacts_stay_with_their_job(tmp_path):
    db, aid = _db(tmp_path)
    c = people.save_contact(db, {"application_id": aid, "name": " Rita Lopes ", "role": "Recruiter", "email": "rita@minhotec.example",
                                 "last_contact": "2026-11-20"})
    assert c["name"] == "Rita Lopes" and people.contacts(db, aid)[0]["id"] == c["id"]
    people.save_contact(db, {"application_id": aid, "name": "Rita Lopes", "notes": "Called on Monday"}, c["id"])
    assert people.contacts(db, aid)[0]["notes"] == "Called on Monday" and people.contacts(db, aid)[0]["email"] == ""
    for bad in ({"name": ""}, {"name": "X", "email": "not-an-email"}, {"name": "X", "last_contact": "20/11/2026"}):
        with pytest.raises((store.StoreError, ValueError)):
            people.save_contact(db, dict(bad, application_id=aid))
    with pytest.raises(KeyError):
        people.save_contact(db, {"name": "X", "application_id": 999})
    people.save_research(db, aid, {"company": "Minhotec", "sources": []})
    store.delete_application(db, aid)
    assert people.contacts(db) == [] and people.research(db, aid) is None   # deleting the job deletes what was kept with it


def test_calendar_file():
    from datetime import datetime
    timed = people.ics("Interview, Minhotec; 2nd round", "2026-12-03", "14:30", 45, "Rua Nova 1, Viana", "Ask for Rita\nBring CV",
                       now=datetime(2026, 11, 27, 10, 0))
    assert timed.endswith("\r\n") and "\n" not in timed.replace("\r\n", "")
    assert "DTSTART:20261203T143000\r\nDTEND:20261203T151500" in timed and "DTSTAMP:20261127T100000Z" in timed
    assert "SUMMARY:Interview\\, Minhotec\\; 2nd round" in timed and "DESCRIPTION:Ask for Rita\\nBring CV" in timed
    assert "TRIGGER:-PT1H" in timed
    allday = people.ics("Prazo: candidatura à Minhotec — " + "é" * 60, "2026-12-31")
    assert "DTSTART;VALUE=DATE:20261231\r\nDTEND;VALUE=DATE:20270101" in allday
    assert all(len(line.encode()) <= 75 for line in allday.split("\r\n"))   # folded without breaking a letter
    assert "".join(x[1:] if x.startswith(" ") else "\n" + x for x in allday.split("\r\n")).count("é" * 60) == 2   # summary and reminder
    assert people.ics_name("Entrevista: Minhotec / 2ª", "2026-12-03") == "Entrevista-Minhotec-2a-2026-12-03.ics"
    with pytest.raises(ValueError):
        people.ics("X", "2026-12-03", "25:00")


def test_gather_reads_ad_site_about_and_web(tmp_path):
    db, aid = _db(tmp_path)
    assert people.guess_site(store.get_application(db, aid)) == "https://minhotec.example/"
    assert people.guess_site({"url": "https://www.linkedin.com/jobs/view/1"}) == ""
    sources.set_search(db, {"provider": "tavily", "key": "tvly-123"})
    with httpx.Client(transport=transport()) as client:
        data = people.gather(db, aid, "https://minhotec.example/", client)
    titles = [s["title"] for s in data["sources"]]
    assert titles[0] == "ad" and titles[1:3] == ["Minhotec", "about"] and titles[3] == "Minhotec opens Braga office"
    assert len(data["sources"]) == 4 and [s["id"] for s in data["sources"]] == ["S1", "S2", "S3", "S4"]
    assert "var x" not in data["sources"][1]["text"] and "Menu" not in data["sources"][1]["text"]
    assert "since 2009" in data["sources"][1]["text"] and data["errors"] == [] and data["search"]
    with httpx.Client(transport=transport("User-agent: *\nDisallow: /\n")) as client:
        blocked = people.gather(db, aid, "https://minhotec.example/", client)
    assert blocked["errors"][0]["where"] == "site" and "robots" in blocked["errors"][0]["error"]
    assert [s["title"] for s in blocked["sources"]][0] == "ad"             # the rest still read


def test_ai_facts_are_checked_against_the_pages():
    data = {"company": "Minhotec", "sources": [
        {"id": "S1", "title": "about", "url": "https://minhotec.example/sobre-nos", "text": "Minhotec has 120 people in Viana do Castelo and Porto."},
        {"id": "S2", "title": "News", "url": "https://news.example/m", "text": "Minhotec opened an office in Braga in 2025."}]}
    facts = [
        {"text": "It has 120 people in Viana do Castelo and Porto.", "topic": "size", "source": "S1", "quote": "has 120 people in Viana do Castelo"},
        {"text": "It has 300 people.", "topic": "size", "source": "S1", "quote": "Minhotec has 120 people"},          # new number
        {"text": "It opened an office in Braga.", "topic": "places", "source": "S1", "quote": "opened an office in Braga"},  # wrong page
        {"text": "It works with Siemens.", "topic": "other", "source": "S2", "quote": "opened an office in Braga"},       # new name
        {"text": "Nice place.", "topic": "culture", "source": "S9", "quote": "whatever words"}]
    kept, dropped = research.check(facts, data)
    assert [k["text"] for k in kept] == ["It has 120 people in Viana do Castelo and Porto."] and kept[0]["url"].endswith("sobre-nos")
    assert [d["reason"] for d in dropped] == ["new_number", "quote_not_found", "new_name", "no_source"]
    assert research.sources_text(data).startswith("COMPANY: Minhotec\n\n[S1] about (https://minhotec.example/sobre-nos)")
    assert service.TASK_INFO["research"]["personal"] is False


def test_routes(app_client, monkeypatch, tmp_path):
    c = app_client
    job = c.post("/api/applications", json={"company": "Minhotec", "role": "SOC Analyst", "url": "https://minhotec.example/jobs/7"}).json()
    g = c.get(f"/api/applications/{job['id']}/people").json()
    assert g == {"contacts": [], "research": None, "site": "https://minhotec.example/", "search": False}
    p = c.post("/api/contacts", json={"application_id": job["id"], "name": "Rita"}).json()
    assert c.put(f"/api/contacts/{p['id']}", json={"application_id": job["id"], "name": "Rita", "role": "HR"}).json()["role"] == "HR"
    assert c.post("/api/contacts", json={"application_id": job["id"], "name": ""}).status_code == 400
    assert c.post("/api/contacts", json={"application_id": 999, "name": "X"}).status_code == 404
    c.delete(f"/api/contacts/{p['id']}")
    assert c.get(f"/api/applications/{job['id']}/people").json()["contacts"] == []
    cal = c.post("/api/calendar", json={"title": "Interview · Minhotec", "day": "2026-12-03", "start": "10:00", "minutes": 30})
    assert cal.status_code == 200 and cal.json()["file"].endswith("Interview-Minhotec-2026-12-03.ics")
    assert open(cal.json()["file"], newline="").read().startswith("BEGIN:VCALENDAR\r\n")
    assert c.post("/api/calendar", json={"title": "X", "day": "03/12/2026"}).status_code == 400
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(transport=transport()))
    r = c.post(f"/api/applications/{job['id']}/research", json={"website": "minhotec.example/"}).json()
    assert r["website"] == "https://minhotec.example/" and [s["title"] for s in r["sources"]] == ["Minhotec", "about"]
    assert c.post(f"/api/applications/{job['id']}/research", json={"website": "https://"}).status_code == 400
    # The AI summary job, with a fake AI
    c.put("/api/ai", json={"provider": "openrouter", "model": "vendor/big"})
    c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-123"})
    monkeypatch.setattr(research, "complete_json", lambda *a, **k: ({"facts": [
        {"text": "It builds software for factories.", "topic": "what_they_do", "source": "S1", "quote": "We build software for factories"}]}, None))
    j = c.post("/api/ai/research", json={"application_id": job["id"], "consent": "once"}).json()
    for _ in range(600):  # up to 30 s: CI runners (Windows) can be slow
        j = c.get(f"/api/ai/jobs/{j['id']}").json()
        if j["state"] != "running":
            break
        time.sleep(0.05)
    assert j["state"] == "done" and j["result"]["research"]["summary"]["facts"][0]["source"] == "S1"
    assert c.get(f"/api/applications/{job['id']}/people").json()["research"]["summary"]["dropped"] == []


def test_calendar_file_for_a_far_away_year_is_refused_not_a_crash(client):
    from test_api import setup
    setup(client, "password")
    r = client.post("/api/calendar", json={"title": "Exam", "day": "9999-12-31"})
    assert r.status_code == 400


def test_two_calendar_files_for_the_same_title_and_day_are_both_kept(client, tmp_path, monkeypatch):
    """The second .ics (an interview and its follow-up on the same day, both "Interview") replaced the first."""
    from test_api import setup

    from jobs_core import export
    setup(client, "password")
    monkeypatch.setattr(export.Path, "home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()
    first = client.post("/api/calendar", json={"title": "Interview", "day": "2027-01-12", "start": "10:00"}).json()["file"]
    second = client.post("/api/calendar", json={"title": "Interview", "day": "2027-01-12", "start": "15:00"}).json()["file"]
    assert first != second
    assert "T100000" in Path(first).read_text(encoding="utf-8") and "T150000" in Path(second).read_text(encoding="utf-8")

