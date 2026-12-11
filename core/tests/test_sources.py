# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding jobs: careers pages (Greenhouse, Lever, any page), feeds, web search, alert emails, duplicates."""

import json
import os

import httpx
import pytest
from test_ai import app_client  # noqa: F401  (fixture)
from test_mail import FakeImap, msg

from jobs_core import mail, sources, store
from jobs_core.db import Database

PAGE = """<html><body>
<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [
 {"@type": "JobPosting", "title": "Analista SOC", "url": "/vagas/1", "hiringOrganization": {"name": "Lusotech"},
  "jobLocation": {"address": {"addressLocality": "Braga"}}}]}</script></body></html>"""
LINKS = """<a href="/careers/soc-analyst-123">SOC Analyst (Braga)</a> <a href="/careers">All careers</a>
<a href="https://other.example/about">About us here</a> <a href="/jobs/cook-9">Kitchen cook, Porto</a>"""
RSS = """<?xml version="1.0"?><rss><channel><item><title>Técnico de suporte informático</title>
<link>https://feed.example/j/5?utm_source=rss</link><description>&lt;p&gt;Braga, presencial&lt;/p&gt;</description></item>
<item><title>Cozinheiro</title><link>https://feed.example/j/6</link></item></channel></rss>"""


def transport(seen):
    def handle(req: httpx.Request):
        seen.append(req)
        u = str(req.url)
        if "boards-api.greenhouse.io/v1/boards/acme/jobs" in u:
            return httpx.Response(200, json={"jobs": [{"title": "SOC Analyst", "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/1",
                                                      "location": {"name": "Lisbon"}}, {"title": "Chef", "absolute_url": "https://x/2"}]})
        if "api.lever.co/v0/postings/beta" in u:
            return httpx.Response(200, json=[{"text": "Security Analyst", "hostedUrl": "https://jobs.lever.co/beta/abc",
                                              "categories": {"location": "Porto"}}])
        if u.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        if u == "https://ld.example/jobs":
            return httpx.Response(200, text=PAGE)
        if u == "https://links.example/careers":
            return httpx.Response(200, text=LINKS)
        if u == "https://feed.example/rss":
            return httpx.Response(200, text=RSS)
        if u == "https://api.tavily.com/search":
            assert req.headers["Authorization"] == "Bearer tvly-123"
            return httpx.Response(200, json={"results": [{"title": "Analista SOC - Braga", "url": "https://www.net-empregos.com/123/analista-soc/"},
                                                         {"title": "What is a SOC analyst?", "url": "https://blog.example/soc"}]})
        return httpx.Response(404)
    return httpx.MockTransport(handle)


def test_matching_and_links():
    targets = ["SOC Analyst", "Técnico de suporte"]
    assert sources.wanted("Analista SOC (m/f)", targets) and sources.wanted("Junior SOC Analyst - Lisboa", targets)
    assert sources.wanted("Técnico de Suporte Informático", targets) and not sources.wanted("Cozinheiro", targets)
    assert sources.clean_url("https://www.Example.com/job/1/?utm_source=x&id=7#top") == "https://example.com/job/1?id=7"
    jobs = sources.alert_jobs([("https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=abc", "SOC Analyst"),
                               ("https://pt.indeed.com/rc/clk?jk=a1b2c3&from=ja", "Técnico de Suporte"),
                               ("https://www.linkedin.com/comm/jobs/view/4012345678/?refId=z", "SOC Analyst"),
                               ("https://www.linkedin.com/comm/jobs/search?x", "See all jobs")])
    assert [j["url"] for j in jobs] == ["https://www.linkedin.com/jobs/view/4012345678", "https://pt.indeed.com/viewjob?jk=a1b2c3"]
    assert jobs[0]["company"] == ""     # the second link to the same job only repeats its title


def test_alert_jobs_keep_the_company_and_place():
    """Leads from a LinkedIn alert had no company, though the alert names it."""
    jobs = sources.alert_jobs([("https://www.linkedin.com/jobs/view/1", "SOC Analyst", " Lusotech · Porto"),
                               ("https://www.linkedin.com/jobs/view/2", "Cybersecurity Analyst - Minhotec - Braga", ""),
                               ("https://www.linkedin.com/jobs/view/3", "SOC Analyst - Level 1", "")])
    assert [(j["title"], j["company"], j["location"]) for j in jobs] == [
        ("SOC Analyst", "Lusotech", "Porto"), ("Cybersecurity Analyst", "Minhotec", "Braga"), ("SOC Analyst - Level 1", "", "")]
    from email.message import EmailMessage
    from jobs_core import mail
    msg = EmailMessage()
    msg.set_content("SOC Analyst - Lusotech - Porto\nhttps://www.linkedin.com/jobs/view/4012345678\n")
    assert sources.alert_jobs(mail.links(msg))[0]["company"] == "Lusotech"
    msg.add_alternative('<p><a href="https://www.linkedin.com/jobs/view/4012345678">SOC Analyst</a> Lusotech · Porto</p>', subtype="html")
    assert sources.alert_jobs(mail.links(msg))[0]["location"] == "Porto"


def test_readers():
    seen = []
    with httpx.Client(transport=transport(seen)) as c:
        gh = sources.careers(c, "https://job-boards.greenhouse.io/acme", "Acme")
        assert gh[0] == {"title": "SOC Analyst", "url": "https://job-boards.greenhouse.io/acme/jobs/1", "company": "Acme", "location": "Lisbon"}
        assert sources.careers(c, "https://jobs.lever.co/beta", "Beta")[0]["title"] == "Security Analyst"
        ld = sources.careers(c, "https://ld.example/jobs", "LD")
        assert ld == [{"title": "Analista SOC", "url": "https://ld.example/vagas/1", "company": "Lusotech", "location": "Braga"}]
        links = sources.careers(c, "https://links.example/careers", "Links")
        assert [j["title"] for j in links] == ["SOC Analyst (Braga)", "Kitchen cook, Porto"]
        with pytest.raises(sources.SourceError, match="robots"):
            sources.careers(c, "https://links.example/private/jobs", "X")
        items = sources.feed(c, "https://feed.example/rss", "Feed")
        assert items[0]["title"] == "Técnico de suporte informático" and items[0]["text"] == "Braga, presencial"
        found = sources.web_search(c, {"provider": "tavily", "key": "tvly-123"}, "analista SOC vaga Braga")
        assert [j["url"] for j in found] == ["https://www.net-empregos.com/123/analista-soc/"]   # a blog isn't a job


def _db(tmp_path):
    db = Database(tmp_path / "t.db", os.urandom(32))
    store.put_profile(db, {"name": "Ana", "target_titles": ["SOC Analyst", "Técnico de suporte"]})
    return db


def test_scan_adds_matching_leads_once(tmp_path):
    db = _db(tmp_path)
    sources.add(db, {"kind": "careers", "url": "https://job-boards.greenhouse.io/acme", "name": "Acme"})
    sources.add(db, {"kind": "feed", "url": "https://feed.example/rss"})
    db.set("search.config", json.dumps({"provider": "tavily", "key": "tvly-123"}))
    sources.add(db, {"kind": "search", "query": "analista SOC vaga Braga"})
    with pytest.raises(sources.SourceError, match="already"):
        sources.add(db, {"kind": "feed", "url": "https://feed.example/rss"})
    seen = []
    factory = lambda: httpx.Client(transport=transport(seen))
    assert sources.scan(db, client_factory=factory) == {"checked": 3, "found": 5, "added": 3, "failed": 0}
    leads = {a["role"]: a for a in store.list_applications(db)}
    assert set(leads) == {"SOC Analyst", "Técnico de suporte informático", "Analista SOC - Braga"}   # no chef, no cook
    assert all(a["stage"] == "lead" for a in leads.values()) and leads["SOC Analyst"]["source"] == "careers:Acme"
    assert sources.scan(db, client_factory=factory)["added"] == 0       # nothing twice
    store.set_stage(db, leads["SOC Analyst"]["id"], "closed", close_reason="skipped")
    assert sources.scan(db, client_factory=factory)["added"] == 0       # a skipped job doesn't come back


def test_alert_email_becomes_leads_not_stored(tmp_path):
    db = _db(tmp_path)
    db.set("mail.account", json.dumps({"provider": "gmail", "address": "ana@example.com", "username": "a", "password": "x",
                                       **mail.PROVIDERS["gmail"], "folder": ""}))
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"], m["Message-ID"] = "LinkedIn <jobalerts-noreply@linkedin.com>", "3 new jobs", "Mon, 23 Nov 2026 10:00:00 +0000", "<a1@x>"
    m.set_content("jobs")
    m.add_alternative('<a href="https://www.linkedin.com/comm/jobs/view/111/?trk=x">SOC Analyst</a>'
                      '<a href="https://www.linkedin.com/comm/jobs/view/222/">Cozinheiro</a>', subtype="html")
    fake = FakeImap({"INBOX": {1: m.as_bytes()}, "[Gmail]/Spam": {}})
    counts = mail.sync(db, connect=lambda acc: fake)
    assert counts["leads"] == 1 and counts["kept"] == 0
    assert [(a["role"], a["source"]) for a in store.list_applications(db)] == [("SOC Analyst", "alert:linkedin")]
    assert db.row("SELECT count(*) AS n FROM emails")["n"] == 0


def test_routes(app_client):
    c = app_client
    assert c.post("/api/sources", json={"kind": "careers", "url": "not a url"}).status_code == 400
    s = c.post("/api/sources", json={"kind": "careers", "url": "https://jobs.lever.co/beta"}).json()
    assert c.patch(f"/api/sources/{s['id']}", json={"on": False}).json()["on"] is False
    assert c.put("/api/sources/search", json={"provider": "tavily", "key": "nope"}).status_code == 400
    assert c.put("/api/sources/search", json={"provider": "tavily", "key": "tvly-abc"}).json() == {"provider": "tavily", "has_key": True}
    got = c.get("/api/sources").json()
    assert got["search"]["has_key"] and "key" not in got["search"] and got["scan_every"] == "12h"
    assert c.delete(f"/api/sources/{s['id']}").json() == {"ok": True} and c.get("/api/sources").json()["sources"] == []


def test_reading_a_page_refuses_redirects_inside_and_stops_big_pages():
    """Redirects into this computer or a private network are refused (not the person's own search
    server); a page bigger than MAX_BYTES is stopped while it downloads."""

    def handle(req):
        if req.url.host == "jobs.example":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8080/admin"})
        if req.url.host == "moved.example":
            return httpx.Response(301, headers={"location": "https://93.184.215.14/careers"})
        if req.url.host == "searx.example":
            return httpx.Response(302, headers={"location": "http://192.168.1.5/search?q=x"})
        if req.url.host == "big.example":
            return httpx.Response(200, content=b"x" * (sources.MAX_BYTES + 10))
        return httpx.Response(200, text=f"page at {req.url}")
    with httpx.Client(transport=httpx.MockTransport(handle)) as c:
        with pytest.raises(sources.SourceError, match="private network"):
            sources._get(c, "https://jobs.example/careers")
        with pytest.raises(sources.SourceError, match="too big"):
            sources._get(c, "https://big.example/feed")
        assert sources._get(c, "https://moved.example/").text == "page at https://93.184.215.14/careers"
        assert "192.168.1.5" in sources._get(c, "https://searx.example/search", own_server=True).text



def test_failures_are_explained_in_plain_words():
    """Rows showed "[Errno 111] Connection refused"; a 403 or 404 said only its number."""
    req = httpx.Request("GET", "https://x.example")
    assert sources.explain(httpx.ConnectError("[Errno 111] Connection refused", request=req)).startswith("Couldn't reach the site")
    assert sources.explain(httpx.ReadTimeout("timed out", request=req)).startswith("The site took too long")
    assert sources._status_text(403).startswith("The site refused the app") and sources._status_text(404).startswith("That page wasn't found")


def test_an_address_without_https_is_completed(tmp_path):
    db = _db(tmp_path)
    assert sources.add(db, {"kind": "careers", "url": "www.vianatech.pt/careers"})["url"] == "https://www.vianatech.pt/careers"
