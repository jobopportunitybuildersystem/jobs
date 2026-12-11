# SPDX-License-Identifier: AGPL-3.0-or-later
"""Job links, CSV / LinkedIn / Europass imports and the data export. No real network:
websites are simulated with httpx.MockTransport."""

import base64
import io
import json
import zipfile
from datetime import date
from pathlib import Path

import httpx
import pytest

from jobs_core import export, imports, leads

from test_api import setup

JOB_HTML = """<html><head><title>Analyst | Acme Careers</title>
<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "WebPage"},
 {"@type": ["JobPosting"], "title": "SOC Analyst L1", "hiringOrganization": {"@type": "Organization", "name": "Acme"},
  "jobLocation": [{"@type": "Place", "address": {"addressLocality": "Braga", "addressCountry": {"name": "PT"}}}],
  "baseSalary": {"currency": "EUR", "value": {"minValue": 1200, "maxValue": 1500, "unitText": "MONTH"}},
  "validThrough": "2026-12-31T23:59", "jobLocationType": "TELECOMMUTE",
  "description": "<p>Watch <b>alerts</b></p><ul><li>SIEM</li><li>Shifts</li></ul>"}]}</script>
</head><body>x</body></html>"""


# -- parsing ----------------------------------------------------------------------

def test_job_posting_is_read():
    r = leads.parse_job_page(JOB_HTML)
    assert r["found"]
    f = r["fields"]
    assert (f["role"], f["company"], f["location"]) == ("SOC Analyst L1", "Acme", "Braga, PT")
    assert f["salary"] == "1200–1500 EUR / month" and f["deadline"] == "2026-12-31" and f["work_type"] == "remote"
    assert f["description"] == "Watch alerts\n\n- SIEM\n- Shifts"


def test_page_without_job_data_copies_heading_and_text():
    page = ("<html><head><title>Careers | Beta</title><script type='application/ld+json'>{bad json</script></head><body>"
            "<nav>Home Jobs About</nav><main><h1>Helpdesk Technician</h1><p>We need someone for <b>shifts</b>.</p>"
            "<ul><li>Windows</li><li>Tickets</li></ul></main><footer>Cookies</footer></body></html>")
    r = leads.parse_job_page(page)
    assert (r["found"], r["partial"], r["blocked"]) == (False, True, False)
    assert r["fields"] == {"role": "Helpdesk Technician",
                           "description": "Helpdesk Technician\n\nWe need someone for shifts.\n\nWindows\n\nTickets"}


@pytest.mark.parametrize("page", [
    "<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>",
    "<html><head><title>LinkedIn Login, Sign in | LinkedIn</title></head><body><form>Email</form></body></html>"])
def test_robot_check_and_login_pages_are_recognised(page):
    r = leads.parse_job_page(page)
    assert r["blocked"] and r["fields"] == {}


MICRODATA = """<html><head><title>Statistician | Careers</title></head><body><nav>Jobs</nav>
<div itemscope itemtype="http://schema.org/JobPosting">
 <h1 itemprop="title">Home-Based Roster for ICT Statistics</h1>
 <span itemprop="hiringOrganization" itemscope itemtype="http://schema.org/Organization"><meta itemprop="name" content="ITU"></span>
 <span itemprop="jobLocation" itemscope itemtype="http://schema.org/Place"><span itemprop="address" itemscope
   itemtype="http://schema.org/PostalAddress"><span itemprop="addressLocality">Geneva</span>,
   <span itemprop="addressCountry">CH</span></span></span>
 <meta itemprop="validThrough" content="2027-01-15">
 <div itemprop="description"><p>Collect <b>data</b>.</p><ul><li>Excel</li><li>Reports</li></ul></div>
</div><footer>(c)</footer></body></html>"""


def test_job_posting_microdata_is_read():
    r = leads.parse_job_page(MICRODATA)
    assert r["found"] and not r["partial"]
    f = r["fields"]
    assert (f["role"], f["company"], f["location"], f["deadline"]) == ("Home-Based Roster for ICT Statistics", "ITU",
                                                                       "Geneva, CH", "2027-01-15")
    assert f["description"] == "Collect data.\n\nExcel\nReports"


@pytest.mark.parametrize("url", ["ftp://x.example/job", "https://user:pw@x.example/", "not a url", "https://"])
def test_bad_addresses_are_refused(url):
    with pytest.raises(leads.LeadError):
        leads.check_url(url)


@pytest.mark.parametrize("host", ["127.0.0.1", "10.1.2.3", "192.168.1.1", "169.254.1.1", "::1", "localhost"])
def test_private_addresses_are_refused(host):
    with pytest.raises(leads.LeadError):
        leads.check_public(host, 443)


# -- fetching (simulated websites) -------------------------------------------------------

@pytest.fixture
def web(monkeypatch):
    """routes: {url: (status, headers, body)}; every other URL answers 404."""
    routes = {}

    def handler(request):
        status, headers, body = routes.get(str(request.url), (404, {}, b""))
        return httpx.Response(status, headers=headers, content=body)

    real = httpx.Client
    monkeypatch.setattr(leads.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(leads, "check_public", lambda host, port: None if host.endswith(".example") else
                        (_ for _ in ()).throw(leads.LeadError("private")))
    monkeypatch.setattr(leads, "MIN_GAP", 0)
    return routes


HTML = {"content-type": "text/html; charset=utf-8"}


def test_page_read_when_robots_allows(web):
    web["https://jobs.example/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /private\n")
    web["https://jobs.example/j/1"] = (200, HTML, JOB_HTML.encode())
    r = leads.read_job_page("https://jobs.example/j/1")
    assert r["fields"]["company"] == "Acme" and r["fields"]["source"] == "jobs.example"


def test_robots_no_means_no(web):
    web["https://jobs.example/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /\n")
    web["https://jobs.example/j/1"] = (200, HTML, JOB_HTML.encode())
    with pytest.raises(leads.LeadError, match="robots"):
        leads.read_job_page("https://jobs.example/j/1")


def test_robots_server_error_means_no_but_missing_robots_means_yes(web):
    web["https://jobs.example/robots.txt"] = (503, {}, b"")
    with pytest.raises(leads.LeadError, match="robots"):
        leads.read_job_page("https://jobs.example/j/1")
    web["https://jobs.example/robots.txt"] = (404, {}, b"")
    web["https://jobs.example/j/1"] = (200, HTML, b"<title>Hi</title><p>Short.</p>")
    assert leads.read_job_page("https://jobs.example/j/1")["found"] is False


def test_redirect_to_private_address_is_refused(web):
    web["https://jobs.example/robots.txt"] = (404, {}, b"")
    web["https://jobs.example/go"] = (302, {"location": "http://router.local/admin"}, b"")
    with pytest.raises(leads.LeadError):
        leads.read_job_page("https://jobs.example/go")


def test_reading_pages_needs_the_setting(client):
    setup(client, "password")
    r = client.post("/api/leads/read", json={"url": "https://jobs.example/1"})
    assert r.status_code == 403
    client.put("/api/settings", json={"link_reading": "read"})
    r = client.post("/api/leads/read", json={"url": "https://127.0.0.1/x"})
    assert r.status_code == 400  # real address check: this computer is refused


# -- CSV --------------------------------------------------------------------------------

CSV_PT = ("Empresa;Função;Estado;Data da candidatura;Notas\n"
          "Acme;Analista SOC;Enviada;13/11/2026;turnos\n"
          "Beta;Técnico;Rejeitado;02/11/2026;\n"
          "Gama;Helpdesk;Algo estranho;;\n"
          ";;;;\n")


def test_csv_preview_guesses_columns_and_dates(client):
    setup(client, "password")
    p = client.post("/api/import/csv/preview", json={"text": CSV_PT}).json()
    assert p["rows"] == 3 and p["date_order"] == "dmy"
    m = p["mapping"]
    assert (m["company"], m["role"], m["stage"], m["applied"], m["notes"], m["url"]) == (0, 1, 2, 3, 4, None)


def test_csv_date_column_names_in_portuguese():
    for header in ("Data de candidatura", "Data da candidatura", "Data de envio", "Candidatado em", "Date applied"):
        assert imports.guess_mapping(["Empresa", header])["applied"] == 1, header


def test_csv_import_and_reimport_skips_duplicates(client):
    setup(client, "password")
    m = client.post("/api/import/csv/preview", json={"text": CSV_PT}).json()["mapping"]
    r = client.post("/api/import/csv", json={"text": CSV_PT, "mapping": m, "date_order": "dmy"}).json()
    assert r == {"imported": 3, "skipped": 0, "unknown_stages": ["Algo estranho"], "bad_dates": []}
    apps = {a["company"]: a for a in client.get("/api/applications").json()}
    assert (apps["Acme"]["stage"], apps["Beta"]["stage"], apps["Beta"]["close_reason"]) == ("applied", "closed", "rejected")
    assert apps["Gama"]["stage"] == "saved"
    acme = client.get(f"/api/applications/{apps['Acme']['id']}").json()
    assert acme["events"] == [{"id": acme["events"][0]["id"], "kind": "applied", "day": "2026-11-13"}]
    again = client.post("/api/import/csv", json={"text": CSV_PT, "mapping": m}).json()
    assert again["imported"] == 0 and again["skipped"] == 3
    bad = client.post("/api/import/csv", json={"text": CSV_PT, "mapping": {"company": 99}})
    assert bad.status_code == 400


def test_dates_in_many_styles():
    assert imports.parse_date("2026-11-03") == "2026-11-03"
    assert imports.parse_date("03/11/2026") == "2026-11-03"
    assert imports.parse_date("11/03/26", "mdy") == "2026-11-03"
    assert imports.parse_date("31/02/2026") == "" and imports.parse_date("soon") == ""
    assert imports.guess_date_order(["11/25/2026"]) == "mdy"


# -- LinkedIn ---------------------------------------------------------------------------------

def linkedin_zip() -> bytes:
    files = {
        "Profile.csv": "First Name,Last Name,Headline,Summary,Geo Location,Websites\nAlex,Doe,Junior SOC Analyst,Hi,\"Braga, Portugal\",[PORTFOLIO:https://alex.example]\n",
        "Email Addresses.csv": "Email Address,Confirmed,Primary,Updated On\nold@x.example,Yes,No,\nalex@x.example,Yes,Yes,\n",
        "Positions.csv": "Company Name,Title,Description,Location,Started On,Finished On\nPlant,Automation Tech,PLCs,Braga,Jan 2020,\n",
        "Skills.csv": "Name\nSIEM\nPython\n",
        "Languages.csv": "Name,Proficiency\nEnglish,Full professional proficiency\n",
        "Jobs/Job Applications.csv": "Application Date,Contact Email,Company Name,Job Title,Job Url\n\"11/20/26, 9:15 AM\",,Acme,SOC Analyst,https://linkedin.example/jobs/1\n",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def test_linkedin_export_is_read(client):
    setup(client, "password")
    data = base64.b64encode(linkedin_zip()).decode()
    r = client.post("/api/import/linkedin", json={"data": data}).json()
    p = r["profile"]
    assert (p["name"], p["email"], p["region"], p["links"]) == ("Alex Doe", "alex@x.example", "Braga, Portugal", ["https://alex.example"])
    assert p["skills"] == ["SIEM", "Python"] and p["experience"][0]["company"] == "Plant"
    assert r["applications"] == [{"company": "Acme", "role": "SOC Analyst", "url": "https://linkedin.example/jobs/1",
                                  "source": "linkedin.com", "applied": "2026-11-20", "stage": "applied"}]
    assert client.get("/api/profile").json() == {}  # reading changes nothing
    done = client.post("/api/import/linkedin/applications", json={"data": data}).json()
    assert done["imported"] == 1
    assert client.post("/api/import/linkedin", json={"data": "!!!"}).status_code == 400
    assert client.post("/api/import/linkedin", json={"data": base64.b64encode(b"nope").decode()}).status_code == 400


# -- Europass -----------------------------------------------------------------------------------

EUROPASS = b"""<?xml version="1.0" encoding="UTF-8"?>
<Candidate xmlns="http://www.europass.eu/1.0" xmlns:oa="http://www.openapplications.org/oagis/9" xmlns:hr="http://www.hr-xml.org/3">
 <CandidatePerson><PersonName><oa:GivenName>Alex</oa:GivenName><hr:FamilyName>Doe</hr:FamilyName></PersonName>
  <Communication><ChannelCode>Email</ChannelCode><oa:URI>alex@x.example</oa:URI></Communication>
  <Communication><ChannelCode>Telephone</ChannelCode><CountryDialing>351</CountryDialing><oa:DialNumber>912345678</oa:DialNumber></Communication>
  <Communication><Address><CityName>Braga</CityName><CountryCode>pt</CountryCode></Address></Communication></CandidatePerson>
 <CandidateProfile><EmploymentHistory><EmployerHistory><hr:OrganizationName>Plant</hr:OrganizationName>
  <PositionHistory><PositionTitle>Automation Tech</PositionTitle><eures:EmploymentPeriod xmlns:eures="http://www.europass_eures.eu/1.0">
  <eures:StartDate><hr:FormattedDateTime>2020-01-01</hr:FormattedDateTime></eures:StartDate></eures:EmploymentPeriod>
  <oa:Description>PLCs</oa:Description></PositionHistory></EmployerHistory></EmploymentHistory>
  <PersonQualifications><PersonCompetency><CompetencyID>pt</CompetencyID><hr:TaxonomyID>language</hr:TaxonomyID></PersonCompetency>
  <PersonCompetency><CompetencyID>SIEM</CompetencyID><hr:TaxonomyID>other</hr:TaxonomyID></PersonCompetency></PersonQualifications>
 </CandidateProfile></Candidate>"""


def test_europass_xml_and_pdf():
    p = imports.europass(EUROPASS)["profile"]
    assert (p["name"], p["email"], p["phone"], p["region"]) == ("Alex Doe", "alex@x.example", "351 912345678", "Braga, pt")
    assert p["experience"][0] == {"company": "Plant", "title": "Automation Tech", "location": "", "start": "2020-01-01",
                                  "end": "", "description": "PLCs"}
    assert p["languages"] == [{"name": "pt", "level": ""}] and p["skills"] == ["SIEM"]
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.add_attachment("europass.xml", EUROPASS)
    buf = io.BytesIO()
    w.write(buf)
    assert imports.europass(buf.getvalue())["profile"]["name"] == "Alex Doe"


@pytest.mark.parametrize("bad", [b"<x/>", b"not xml", b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><Candidate/>'])
def test_europass_rejects_other_files(bad):
    with pytest.raises(imports.ImportError_):
        imports.europass(bad)


# -- export ---------------------------------------------------------------------------------------

def test_export_zip_has_everything(client, tmp_path, monkeypatch):
    setup(client, "password")
    monkeypatch.setattr(export.Path, "home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()
    client.put("/api/profile", json={"name": "Alex"})
    a = client.post("/api/applications", json={"company": "Ação Lda", "role": "Analyst", "stage": "applied"}).json()
    path = client.post("/api/export").json()["path"]
    assert path.startswith(str(tmp_path / "Downloads"))
    with zipfile.ZipFile(path) as z:
        data = json.loads(z.read("jobs-export.json"))
        csv_text = z.read("applications.csv").decode("utf-8-sig")
        assert "README.txt" in z.namelist()
    assert data["profile"] == {"name": "Alex"} and data["applications"][0]["company"] == "Ação Lda"
    assert f"{a['id']},applied" in csv_text and date.today().isoformat() in csv_text


def test_two_exports_in_the_same_second_are_both_kept(client, tmp_path, monkeypatch):
    """Export files are named to the second: a second export in the same second replaced the first."""
    setup(client, "password")
    monkeypatch.setattr(export.Path, "home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()

    class SameSecond(export.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 12, 10, 0, 0)
    monkeypatch.setattr(export, "datetime", SameSecond)
    paths = [client.post("/api/export").json()["path"] for _ in range(2)]
    assert paths[0] != paths[1] and all(Path(p).exists() for p in paths)


def test_csv_from_old_mac_excel_with_a_title_row_and_month_names():
    text = "Minhas candidaturas 2026\r\rEmpresa;Função;Estado;Data\rSonae;Analista;Enviada;15 out 2026\rCTT;Assistente;Entrevista;Nov 3, 2026\r"
    p = imports.preview_csv(text)
    assert p["columns"] == ["Empresa", "Função", "Estado", "Data"] and p["rows"] == 2
    assert [imports.parse_date(r[3]) for r in p["sample"]] == ["2026-10-15", "2026-11-03"]
    assert imports.parse_date("3 de novembro de 2026") == "2026-11-03" and imports.parse_date("Total 12 pedidos 2026") == ""


def test_the_apps_own_export_comes_back(client):
    """Closed jobs came back as "Applied" (the word "closed" wasn't known) and saved rows with a
    date counted as CVs sent; a date that couldn't be read was dropped without a word."""
    from jobs_core import export
    setup(client, "password")
    apps = [{"id": 1, "stage": "closed", "close_reason": "no_reply", "company": "Sonae", "role": "Analista",
             "events": [{"kind": "applied", "day": "2026-10-01"}], "created_at": "", "updated_at": ""},
            {"id": 2, "stage": "saved", "close_reason": "", "company": "CTT", "role": "Técnico",
             "events": [], "created_at": "", "updated_at": ""}]
    text = export.applications_csv(apps, "pt-PT")
    assert "01/10/2026" in text and ";" in text.splitlines()[0]
    p = client.post("/api/import/csv/preview", json={"text": text}).json()
    r = client.post("/api/import/csv", json={"text": text + "3;applied;;Natixis;Dev" + ";" * 20 + "\n",
                                             "mapping": p["mapping"], "date_order": "dmy"}).json()
    assert r["imported"] == 3 and r["unknown_stages"] == []
    jobs = {a["company"]: a for a in client.get("/api/applications").json()}
    assert (jobs["Sonae"]["stage"], jobs["Sonae"]["close_reason"]) == ("closed", "no_reply")
    assert jobs["CTT"]["stage"] == "saved" and client.get(f"/api/applications/{jobs['CTT']['id']}").json()["events"] == []
    bad = client.post("/api/import/csv", json={"text": "Empresa;Função;Data\nNOS;Dev;15/13/2026\n",
                                               "mapping": {"company": 0, "role": 1, "applied": 2}, "date_order": "dmy"}).json()
    assert bad["bad_dates"] == ["NOS: 15/13/2026"]
