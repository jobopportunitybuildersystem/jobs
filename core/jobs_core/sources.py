# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding jobs: the user's sources, checked by code, new jobs added to "Your call".

Tiago's choices (27 Nov 2026): job-site alert emails, company careers pages, job feeds and web search; checked
when the app is open, how often the user chooses (twice a day recommended); new jobs go to Your call with the
fit verdict and any dealbreaker ("Skip?"); duplicates merged.

* Alert emails (LinkedIn, Indeed, Net-Empregos, ITJobs...): read during the mail check (mail.py); their job
  links become leads. The alert itself isn't stored.
* Careers pages: Greenhouse and Lever boards through their public job APIs (no key needed); any other page:
  schema.org JobPosting data in the page, or its job links, when robots.txt allows.
* Feeds: RSS or Atom.
* Web search: Tavily (free key, no card) or the user's own SearXNG. Google's search API is closed to new
  users and Brave needs a card (checked 27 Nov 2026), so neither is offered.
* Only jobs whose title matches one of the user's target jobs are kept (unless the source says "all jobs"),
  so a big company's 200 openings don't flood Your call. Nothing is ever applied to automatically.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.robotparser
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from html import unescape
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from . import fit, store
from .ai.read_ad import tokens

KINDS = ["careers", "feed", "search"]
SCAN_EVERY = {"6h": 6, "12h": 12, "24h": 24, "manual": 0}
UA = "J.O.B.S. job-search app (checks a page the user added; at most a few times a day)"
TIMEOUT = 20
MAX_BYTES = 3_000_000
MAX_NEW_PER_SOURCE = 30
TRACKING = re.compile(r"^(utm_|trk|tracking|refid|ref$|src$|source$|campaign|fbclid|gclid|mc_|_hs|lipi|midtoken|midsig|eid$)", re.I)
JOBISH = re.compile(r"/(jobs?|vagas?|ofertas?|emprego|careers?|carreiras?|posi[cç][aã]o|positions?|openings?|recrutamento)(/|$|\?|-)", re.I)
# Words that are the same job in English and Portuguese (titles are compared after these).
SAME = {"analista": "analyst", "tecnico": "technician", "tecnica": "technician", "engenheiro": "engineer",
        "engenheira": "engineer", "programador": "developer", "programadora": "developer", "desenvolvedor": "developer",
        "suporte": "support", "gestor": "manager", "gestora": "manager", "seguranca": "security", "ciberseguranca": "cybersecurity",
        "administrador": "administrator", "operador": "operator", "assistente": "assistant", "comercial": "sales",
        "vendedor": "sales", "contabilista": "accountant", "enfermeiro": "nurse", "enfermeira": "nurse", "redes": "network",
        "sistemas": "systems", "informatica": "it", "dados": "data", "armazem": "warehouse", "motorista": "driver"}


class SourceError(Exception):
    """A problem the user should see, in plain words."""


# -- stored lists -----------------------------------------------------------------------------------------

def listing(db) -> list[dict]:
    return json.loads(db.get("sources.list") or "[]")


def _save(db, items: list[dict]) -> None:
    db.set("sources.list", json.dumps(items[:100]))


def add(db, data: dict) -> dict:
    kind = data.get("kind")
    if kind not in KINDS:
        raise SourceError("Pick what kind of source it is.")
    src = {"id": uuid.uuid4().hex[:10], "kind": kind, "name": str(data.get("name", "")).strip()[:80],
           "url": "", "query": "", "all_jobs": bool(data.get("all_jobs")), "on": True,
           "last": "", "count": 0, "error": ""}
    if kind in ("careers", "feed"):
        url = str(data.get("url", "")).strip()
        # "www.company.pt/careers" was refused: an address without its start gets https://.
        if re.match(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(/\S*)?$", url):
            url = "https://" + url
        if not re.match(r"^https?://[^\s/]+\.[^\s]+", url):
            raise SourceError("Paste the full web address (starting with https://).")
        src["url"] = url[:500]
        src["name"] = src["name"] or urlsplit(url).hostname or url
    else:
        q = str(data.get("query", "")).strip()
        if len(q) < 3:
            raise SourceError("Write what to search for.")
        src["query"] = q[:200]
        src["name"] = src["name"] or q[:80]
    items = listing(db)
    if any(s["kind"] == kind and (s["url"] or s["query"]) == (src["url"] or src["query"]) for s in items):
        raise SourceError("That source is already in your list.")
    _save(db, [*items, src])
    return src


def update(db, source_id: str, data: dict) -> dict:
    items = listing(db)
    for s in items:
        if s["id"] == source_id:
            if "on" in data:
                s["on"] = bool(data["on"])
            if "all_jobs" in data:
                s["all_jobs"] = bool(data["all_jobs"])
            _save(db, items)
            return s
    raise KeyError(source_id)


def remove(db, source_id: str) -> None:
    _save(db, [s for s in listing(db) if s["id"] != source_id])


def search_config(db) -> dict:
    return json.loads(db.get("search.config") or '{"provider": "none"}')


def set_search(db, data: dict) -> dict:
    p = data.get("provider")
    if p == "none":
        cfg = {"provider": "none"}
    elif p == "tavily":
        key = str(data.get("key") or search_config(db).get("key", "")).strip()
        if not key.startswith("tvly-"):
            raise SourceError("Paste your Tavily API key (it starts with tvly-).")
        cfg = {"provider": "tavily", "key": key}
    elif p == "searxng":
        url = str(data.get("url", "")).strip().rstrip("/")
        if not re.match(r"^https?://", url):
            raise SourceError("Write your SearXNG address (for example http://192.168.1.20:8080).")
        cfg = {"provider": "searxng", "url": url}
    else:
        raise SourceError("Pick a search service.")
    db.set("search.config", json.dumps(cfg))
    return public_search(cfg)


def public_search(cfg: dict) -> dict:
    return {k: v for k, v in cfg.items() if k != "key"} | {"has_key": bool(cfg.get("key"))}


# -- matching what the user wants -----------------------------------------------------------------------

def _words(text: str) -> set[str]:
    out = set()
    for w in tokens(fit.plain(text)):
        w = SAME.get(w, w)
        if len(w) >= 2 and w not in fit.STOP:
            out.add(w)
    return out


def wanted(title: str, targets: list[str]) -> bool:
    """A job title matches a target job: all its main words, or (for long targets) most of them."""
    have = _words(title)
    for t in targets:
        want = _words(t)
        if want and (want <= have or (len(want) >= 3 and len(want & have) >= len(want) - 1)):
            return True
    return False


def clean_url(url: str) -> str:
    """The same job link however it was shared: no tracking parts, no #, lower-case host."""
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    q = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=False) if not TRACKING.match(k)])
    host = (p.hostname or "").lower().removeprefix("www.")
    return urlunsplit((p.scheme.lower() or "https", host, p.path.rstrip("/"), q, ""))


def add_lead(db, item: dict, source: str, seen: set[str]) -> int | None:
    """Adds one job to Your call unless it's already known (by link, or same company and title lately)."""
    url = clean_url(item.get("url", ""))
    if url and url in seen:
        return None
    role, company = item.get("title", "").strip()[:200], item.get("company", "").strip()[:200]
    if not role:
        return None
    for a in db.rows("SELECT id, url, company, role FROM applications"):
        if url and a["url"] and clean_url(a["url"]) == url:
            seen.add(url)
            return None
        if company and fit.plain(a["company"] or "") == fit.plain(company) and fit.plain(a["role"] or "") == fit.plain(role):
            seen.add(url)
            return None
    data = {"role": role, "company": company, "url": item.get("url", "")[:1000], "source": source[:100],
            "location": item.get("location", "")[:200], "description": item.get("text", "")[:20000]}
    app = store.create_application(db, {k: v for k, v in data.items() if v}, stage="lead")
    if url:
        seen.add(url)
    return app["id"]


def _seen(db) -> set[str]:
    return set(json.loads(db.get("sources.seen") or "[]"))


def _keep_seen(db, seen: set[str]) -> None:
    db.set("sources.seen", json.dumps(sorted(seen)[-5000:]))


# -- reading sources ------------------------------------------------------------------------------------

MAX_REDIRECTS = 5


def _status_text(code: int) -> str:
    """What an error answer means, in words a non-technical person understands."""
    if code in (401, 403, 429):
        return "The site refused the app (some sites block automatic visits). Open it in your browser instead."
    if code in (404, 410):
        return "That page wasn't found: check the address."
    if code >= 500:
        return "The site had a problem on its side. Try again later."
    return f"The site answered with an error ({code})."


def explain(exc: Exception) -> str:
    """A check's failure in plain words ("[Errno 111] Connection refused" meant nothing to most users)."""
    if isinstance(exc, SourceError):
        return str(exc)
    if isinstance(exc, httpx.TimeoutException):
        return "The site took too long to answer. Try again later."
    if isinstance(exc, httpx.ProxyError):
        return "A proxy on this network didn't let the app reach the site."
    if isinstance(exc, httpx.TransportError):
        return "Couldn't reach the site: check your internet connection and the address."
    return "The site's answer couldn't be read."


def _get(client, url: str, own_server: bool = False, **kw) -> httpx.Response:
    """GET a page or feed. Read in pieces and stopped past MAX_BYTES (the whole answer was read
    first, so an endless page could fill the memory). Redirects are followed one by one, and a
    redirect to this computer or a private network is refused, as when reading a job link (the
    address the person typed is theirs to choose). own_server: the person's own SearXNG, which may
    well be on their network."""
    from . import leads
    headers = {"User-Agent": UA, **kw.pop("headers", {})}
    for hop in range(MAX_REDIRECTS + 1):
        if hop and not own_server:
            try:
                _, host, port = leads.check_url(url)
                leads.check_public(host, port)
            except leads.LeadError as exc:
                raise SourceError(str(exc)) from None
        with client.stream("GET", url, headers=headers, timeout=TIMEOUT, follow_redirects=False, **kw) as r:
            if r.is_redirect and "location" in r.headers:
                url = urljoin(str(r.url), r.headers["location"])
                kw.pop("params", None)   # already part of the address the server sent back
                continue
            if r.status_code >= 400:
                raise SourceError(_status_text(r.status_code))
            body = bytearray()
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise SourceError("That page is too big to read.")
            return httpx.Response(r.status_code, headers=r.headers, content=bytes(body), request=r.request)
    raise SourceError("The site sent the app from address to address too many times.")


def _robots_ok(client, url: str) -> bool:
    p = urlsplit(url)
    rp = urllib.robotparser.RobotFileParser()
    try:
        r = client.get(f"{p.scheme}://{p.netloc}/robots.txt", headers={"User-Agent": UA}, timeout=TIMEOUT)
        if r.status_code >= 400:
            return True  # no robots.txt: allowed
        rp.parse(r.text.splitlines())
    except httpx.HTTPError:
        return True
    return rp.can_fetch(UA, url)


def careers(client, url: str, name: str) -> list[dict]:
    """The openings on a careers page."""
    p = urlsplit(url)
    host, parts = (p.hostname or "").lower(), [x for x in p.path.split("/") if x]
    if host.endswith("greenhouse.io") and parts:
        token = parts[-1] if "boards" in parts and parts[0] == "v1" else parts[0]
        data = _get(client, f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs").json()
        return [{"title": j.get("title", ""), "url": j.get("absolute_url", ""), "company": name,
                 "location": (j.get("location") or {}).get("name", "")} for j in data.get("jobs", [])]
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and parts:
        api = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
        data = _get(client, f"https://{api}/v0/postings/{parts[0]}?mode=json").json()
        return [{"title": j.get("text", ""), "url": j.get("hostedUrl", ""), "company": name,
                 "location": (j.get("categories") or {}).get("location", "")} for j in data]
    if not _robots_ok(client, url):
        raise SourceError("This site asks apps not to read that page (robots.txt).")
    html = _get(client, url).text
    found = job_postings(html, url, name)
    return found or job_links(html, url, name)


def job_postings(html: str, base: str, name: str) -> list[dict]:
    """schema.org JobPosting data in the page (how Google for Jobs reads it)."""
    out = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                if d.get("@type") == "JobPosting" or d.get("@type") == ["JobPosting"]:
                    org = d.get("hiringOrganization") or {}
                    loc = d.get("jobLocation") or {}
                    loc = loc[0] if isinstance(loc, list) and loc else loc
                    addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
                    out.append({"title": unescape(str(d.get("title", ""))), "url": urljoin(base, str(d.get("url") or base)),
                                "company": (org.get("name") if isinstance(org, dict) else "") or name,
                                "location": addr.get("addressLocality", "") if isinstance(addr, dict) else ""})
                stack.extend(v for k, v in d.items() if k in ("@graph", "itemListElement", "item") or isinstance(v, list))
            elif isinstance(d, list):
                stack.extend(d)
    return out


def job_links(html: str, base: str, name: str) -> list[dict]:
    """Links on the page that look like single job openings (title = the link's text)."""
    out, seen = [], set()
    for href, text in re.findall(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
        text = " ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split())
        url = urljoin(base, unescape(href))
        if not (8 <= len(text) <= 120) or not JOBISH.search(urlsplit(url).path + "/") or url in seen:
            continue
        if urlsplit(url).path.rstrip("/") == urlsplit(base).path.rstrip("/"):
            continue
        seen.add(url)
        out.append({"title": text, "url": url, "company": name, "location": ""})
    return out


def feed(client, url: str, name: str) -> list[dict]:
    raw = _get(client, url).content
    if b"<!ENTITY" in raw[:5000]:
        raise SourceError("That feed can't be read safely.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise SourceError("That address isn't a feed (RSS or Atom).") from None
    out = []
    for it in root.iter():
        tag = it.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        get = lambda n: next((c for c in it if c.tag.rsplit("}", 1)[-1] == n), None)
        title, link = get("title"), get("link")
        desc = next((x for x in (get("description"), get("summary"), get("content")) if x is not None), None)  # (an empty Element is falsy)
        href = (link.get("href") or link.text or "") if link is not None else ""
        text = re.sub(r"<[^>]+>", " ", unescape(desc.text or "")) if desc is not None else ""
        out.append({"title": " ".join((title.text or "").split()) if title is not None else "", "url": href.strip(),
                    "company": "", "location": "", "text": " ".join(text.split())[:3000]})
    return out


def web_search(client, cfg: dict, query: str) -> list[dict]:
    if cfg.get("provider") == "tavily":
        r = client.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {cfg['key']}", "User-Agent": UA},
                        json={"query": query, "max_results": 10, "time_range": "week", "topic": "general"}, timeout=TIMEOUT)
        if r.status_code == 401:
            raise SourceError("Tavily refused the key: check it in Sources → Web search.")
        if r.status_code >= 400:
            raise SourceError("The web search service had a problem. Try again later." if r.status_code >= 500 or r.status_code == 429
                              else f"Tavily answered with an error ({r.status_code}).")
        results = r.json().get("results", [])
    elif cfg.get("provider") == "searxng":
        r = _get(client, f"{cfg['url']}/search", own_server=True, params={"q": query, "format": "json", "time_range": "week"})
        try:
            results = r.json().get("results", [])
        except ValueError:
            raise SourceError("SearXNG didn't answer in JSON: turn on the json format in its settings.yml.") from None
    else:
        raise SourceError("Set up a web search service first.")
    out = []
    for x in results:
        url = x.get("url", "")
        if JOBISH.search(urlsplit(url).path + "/") or any(b in (urlsplit(url).hostname or "") for b in ("linkedin", "indeed", "net-empregos", "itjobs", "glassdoor", "landing.jobs")):
            out.append({"title": " ".join(str(x.get("title", "")).split())[:200], "url": url, "company": "",
                        "location": "", "text": str(x.get("content", ""))[:2000]})
    return out


# -- job-site alert emails (called by mail.py) ----------------------------------------------------------

ALERT_PATTERNS = [
    ("linkedin", re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(\d+)"), "https://www.linkedin.com/jobs/view/{0}"),
    ("indeed", re.compile(r"indeed\.[a-z.]+/(?:rc/clk|viewjob|pagead/clk)\?[^\"']*?\bjk=([0-9a-f]+)"), "https://pt.indeed.com/viewjob?jk={0}"),
    ("net-empregos", re.compile(r"net-empregos\.com/(\d+)/"), "https://www.net-empregos.com/{0}/"),
    ("itjobs", re.compile(r"itjobs\.pt/oferta/(\d+)"), "https://www.itjobs.pt/oferta/{0}"),
]


def _split_job(text: str, title: bool) -> list[str]:
    """ "SOC Analyst · Lusotech · Porto" / "Lusotech - Porto" -> its parts. In a title a dash splits only
    when it gives exactly title, company and place ("SOC Analyst - Level 1" stays one title)."""
    parts = [p.strip() for p in re.split(r"\s+[·|•]\s+|\s+at\s+", text) if p.strip()]
    if len(parts) == 1:
        dashed = [p.strip() for p in re.split(r"\s+[-–—]\s+", text) if p.strip()]
        if not title or len(dashed) == 3:
            parts = dashed
    return parts


def alert_jobs(links: list[tuple]) -> list[dict]:
    """The jobs in a job-site alert email, from its links: (href, link text[, text after the link]).
    The company and place come from the link text ("Title - Company - Place") or the text after it
    (they were left empty, so leads showed no company)."""
    out, by_url = [], {}
    for href, text, *rest in links:
        text = " ".join(unescape(text).split())
        after = " ".join(unescape(rest[0]).split()) if rest else ""
        for site, rx, canon in ALERT_PATTERNS:
            m = rx.search(href)
            if m:
                url = canon.format(m.group(1))
                job = by_url.get(url)
                if job is None and 4 <= len(text) <= 150 and not re.search(r"(?i)unsubscribe|cancelar|ver todas|see all|view all", text):
                    parts = _split_job(text, True)
                    job = {"title": parts[0], "url": url, "company": parts[1] if len(parts) > 1 else "",
                           "location": parts[2] if len(parts) > 2 else "", "site": site}
                    by_url[url] = job
                    out.append(job)
                    text = ""
                if job is not None and not job["company"]:
                    # A second link to the same job (often the company's name), or the text after the link.
                    extra = _split_job(text or after, False)[:2]
                    if extra and len(extra[0]) <= 80 and extra[0].lower() != job["title"].lower():
                        job["company"] = extra[0]
                        job["location"] = job["location"] or (extra[1] if len(extra) > 1 and len(extra[1]) <= 80 else "")
                break
    return out


def from_alert(db, links: list[tuple[str, str]], sender: str) -> int:
    """Called for an email from a job site: its matching jobs become leads. Returns how many were added."""
    if not alerts_on(db):
        return 0
    targets = store.get_profile(db).get("target_titles") or []
    seen, added = _seen(db), 0
    for job in alert_jobs(links):
        if targets and not wanted(job["title"], targets):
            continue
        if add_lead(db, job, f"alert:{job['site']}", seen):
            added += 1
    _keep_seen(db, seen)
    return added


def alerts_on(db) -> bool:
    return json.loads(db.get("sources.alerts") or "true")


# -- checking all sources ----------------------------------------------------------------------------

_LOCK = threading.Lock()
STATUS = {"state": "idle"}


def due(db) -> bool:
    every = SCAN_EVERY.get(store.get_settings(db).get("scan_every", "12h"), 12)
    if not every or not any(s["on"] for s in listing(db)):
        return False
    last = db.get("sources.last_scan") or ""
    return not last or (datetime.now() - datetime.fromisoformat(last)).total_seconds() > every * 3600


def scan(db, client_factory=httpx.Client, only: str | None = None) -> dict:
    """Checks every source that is on (or one); returns {checked, found, added}."""
    if not _LOCK.acquire(blocking=False):
        raise SourceError("Your sources are already being checked.")
    STATUS.update(state="running", started=time.time())
    try:
        profile = store.get_profile(db)
        targets = profile.get("target_titles") or []
        items, seen = listing(db), _seen(db)
        cfg = search_config(db)
        totals = {"checked": 0, "found": 0, "added": 0, "failed": 0}
        with client_factory() as client:
            for s in items:
                if not s["on"] or (only and s["id"] != only):
                    continue
                totals["checked"] += 1
                try:
                    if s["kind"] == "careers":
                        jobs = careers(client, s["url"], s["name"])
                    elif s["kind"] == "feed":
                        jobs = feed(client, s["url"], s["name"])
                    else:
                        jobs = web_search(client, cfg, s["query"])
                    keep = [j for j in jobs if s.get("all_jobs") or not targets or wanted(j["title"], targets)]
                    added = sum(1 for j in keep[:MAX_NEW_PER_SOURCE] if add_lead(db, j, f"{s['kind']}:{s['name']}", seen))
                    s.update(last=datetime.now().isoformat(timespec="minutes"), count=added, error="", found=len(jobs))
                    totals["found"] += len(jobs)
                    totals["added"] += added
                except (SourceError, httpx.HTTPError, ValueError) as exc:
                    # Plain words for everyone, the technical text kept for whoever wants it.
                    totals["failed"] += 1
                    s.update(last=datetime.now().isoformat(timespec="minutes"), error=explain(exc),
                             detail="" if isinstance(exc, SourceError) else (str(exc)[:200] or type(exc).__name__))
        _save(db, items)
        _keep_seen(db, seen)
        if not only:
            db.set("sources.last_scan", datetime.now().isoformat(timespec="seconds"))
        STATUS.update(state="done", counts=totals)
        return totals
    finally:
        _LOCK.release()


def suggestions(db) -> list[dict]:
    """Web searches made from the profile (the user adds the ones they want)."""
    p = store.get_profile(db)
    pt = store.get_settings(db).get("language") == "pt-PT"
    region = p.get("region", "")
    have = {s["query"] for s in listing(db)}
    out = []
    for t in (p.get("target_titles") or [])[:3]:
        q = f"{t} {'vaga' if pt else 'job'} {region}".strip()
        if q not in have:
            out.append({"kind": "search", "query": q})
    return out
