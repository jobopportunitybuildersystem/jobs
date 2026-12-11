# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading a pasted job link without AI.

Many job sites put a hidden, standard description of the job in the page
(schema.org "JobPosting" in JSON-LD; Google's job search needs it). When it is there,
we copy title, company, location, salary, deadline and description from it. When it
isn't, nothing is guessed: the form stays empty and the user types (or, from
milestone 2, the AI reads the page).

Being a good guest on other people's websites:
  * robots.txt is respected (RFC 9309); if the site says no, we don't read the page.
  * One request per website every few seconds, a clear User-Agent, small timeouts.
  * Only public internet addresses: links to this computer or the home network
    (router pages, other local services) are refused.
Honest limit: the address is checked, then connected to separately, so a hostile
DNS server could still switch it in between ("DNS rebinding"). The request is a plain
GET whose answer only goes into a form the user sees, which keeps the risk small.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
from html.parser import HTMLParser
from threading import Lock
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

USER_AGENT = "JOBS-job-search-assistant/0.1 (personal use; reads one job page the user pasted)"
ROBOTS_AGENT = "JOBS-job-search-assistant"
TIMEOUT = 10.0
MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
MIN_GAP = 3.0  # seconds between requests to the same website

_last_request: dict[str, float] = {}
_gap_lock = Lock()


class LeadError(Exception):
    """Why a page couldn't be read. Shown to the user."""


# ---------------------------------------------------------------------------
# Fetching safely
# ---------------------------------------------------------------------------

def check_url(url: str) -> tuple[str, str, int]:
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise LeadError("That doesn't look like a web address.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise LeadError("Paste a full web address that starts with http:// or https://")
    if parts.username or parts.password:
        raise LeadError("Web addresses with a user name or password in them aren't opened.")
    return parts.scheme, parts.hostname, port or (443 if parts.scheme == "https" else 80)


def check_public(host: str, port: int) -> None:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise LeadError("That website couldn't be found. Check the address and your internet connection.") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            raise LeadError("This address points to this computer or a private network, so the app won't open it.")


def _polite_wait(host: str) -> None:
    with _gap_lock:
        wait = _last_request.get(host, 0) + MIN_GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request[host] = time.monotonic()


def fetch(client: httpx.Client, url: str) -> tuple[int, httpx.Headers, bytes, str]:
    """GET with every redirect checked again. Returns status, headers, body, final URL."""
    for _ in range(MAX_REDIRECTS + 1):
        _, host, port = check_url(url)
        check_public(host, port)
        _polite_wait(host)
        try:
            with client.stream("GET", url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.5"}) as r:
                if r.is_redirect and "location" in r.headers:
                    url = urljoin(url, r.headers["location"])
                    continue
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise LeadError("That page is too big to read.")
                return r.status_code, r.headers, bytes(body), url
        except httpx.TimeoutException:
            raise LeadError("The website took too long to answer.") from None
        except httpx.HTTPError:
            raise LeadError("The website couldn't be reached.") from None
    raise LeadError("The link sends you around too many times (redirects).")


def robots_allows(client: httpx.Client, url: str) -> bool:
    """RFC 9309: 4xx = no rules (allowed); 5xx = treat as 'not allowed'. When the site can't be
    reached at all (no internet, a mistyped address), that is the reason given: it was reported
    as "this website asks apps not to read its pages", which sent people looking for the wrong fix."""
    parts = urlsplit(url)
    status, _, body, _ = fetch(client, f"{parts.scheme}://{parts.netloc}/robots.txt")
    if 400 <= status < 500:
        return True
    if status >= 500:
        return False
    rp = RobotFileParser()
    rp.parse(body.decode("utf-8", errors="replace").splitlines())
    return rp.can_fetch(ROBOTS_AGENT, url)


def read_job_page(url: str) -> dict:
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
        if not robots_allows(client, url):
            raise LeadError("This website asks apps not to read its pages (robots.txt), so the app didn't. "
                            "Save the link only and fill in the details yourself.")
        status, headers, body, final_url = fetch(client, url)
    if status >= 400:
        raise LeadError(f"The website answered with an error ({status}).")
    if "html" not in headers.get("content-type", "html").lower():
        raise LeadError("That link isn't a web page.")
    charset = "utf-8"
    m = re.search(r"charset=([\w-]+)", headers.get("content-type", ""))
    if m:
        charset = m.group(1)
    try:
        html = body.decode(charset, errors="replace")
    except LookupError:
        html = body.decode("utf-8", errors="replace")
    result = parse_job_page(html)
    result["fields"]["url"] = url
    result["fields"]["source"] = (urlsplit(final_url).hostname or "").removeprefix("www.")
    return result


# ---------------------------------------------------------------------------
# Parsing (pure functions, tested without the network)
# ---------------------------------------------------------------------------

class _PageParser(HTMLParser):
    """Collects the JSON-LD blocks, the title, the first <h1>, the meta description and
    the page's readable text (inside <main>/<article> when the page has them)."""
    SKIP = {"head", "title", "script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg", "button", "select"}
    BREAKS = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr", "section", "ul", "ol"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.json_ld: list[str] = []
        self.title = self.h1 = self.meta_description = ""
        self._in_ld = self._in_title = self._in_h1 = False
        self._buf: list[str] = []
        self._skip = 0       # depth inside tags whose text isn't page content
        self._main = 0       # depth inside <main>/<article>
        self.text: list[str] = []
        self.main_text: list[str] = []
        # Microdata: itemprop path -> value for the first itemtype=".../JobPosting" on the page.
        self.microdata: dict[str, str] | None = None
        self._md: list[list] = []  # open elements inside it: [tag, path, is_scope, text parts or None]
        self._md_done = False

    VOID = {"meta", "link", "img", "br", "hr", "input", "source", "wbr"}

    def _md_start(self, tag, a):
        if self.microdata is None:
            if not self._md_done and "itemscope" in a and "jobposting" in (a.get("itemtype") or "").lower():
                self.microdata = {}
                self._md = [[tag, [], True, None]]
            return
        if not self._md:
            return
        if tag in self.BREAKS:
            for entry in self._md:
                if entry[3] is not None:
                    entry[3].append("\n")
        scope = next(e[1] for e in reversed(self._md) if e[2])
        prop = (a.get("itemprop") or "").split()
        if prop:
            path = scope + [prop[0]]
            key = ".".join(path)
            direct = a.get("content") or a.get("datetime") or (a.get("href") if tag in ("a", "link") else None)
            if direct and key not in self.microdata:
                self.microdata[key] = direct.strip()
            if tag in self.VOID:
                return
            if "itemscope" in a:
                self._md.append([tag, path, True, None])
            else:
                self._md.append([tag, path, False, None if direct else []])
        elif tag not in self.VOID:
            self._md.append([tag, None, False, None])

    def _md_end(self, tag):
        if not self._md or tag not in [e[0] for e in self._md]:
            return
        while self._md:
            entry = self._md.pop()
            if entry[3] is not None:
                text = _clean_lines(entry[3])
                if text:
                    self.microdata.setdefault(".".join(entry[1]), text)
            if entry[0] == tag:
                break
        if not self._md:
            self._md_done = True

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self._md_start(tag, a)
        if tag == "script" and (a.get("type") or "").lower().strip() == "application/ld+json":
            self._in_ld, self._buf = True, []
        elif tag == "title":
            self._in_title = True
        elif tag == "h1" and not self.h1:
            self._in_h1 = True
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key == "og:title" and not self.title:
                self.title = (a.get("content") or "").strip()
            elif key in ("description", "og:description") and not self.meta_description:
                self.meta_description = (a.get("content") or "").strip()
        if tag in self.SKIP:
            self._skip += 1
        if tag in ("main", "article"):
            self._main += 1
        if tag in self.BREAKS:
            self._add("\n")

    def handle_endtag(self, tag):
        self._md_end(tag)
        if tag == "script" and self._in_ld:
            self.json_ld.append("".join(self._buf))
            self._in_ld = False
        elif tag == "title":
            self._in_title = False
        elif tag == "h1":
            self._in_h1 = False
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag in ("main", "article") and self._main:
            self._main -= 1
        if tag in self.BREAKS:
            self._add("\n")

    def _add(self, data):
        if self._skip:
            return
        self.text.append(data)
        if self._main:
            self.main_text.append(data)

    def handle_data(self, data):
        if self._in_ld:
            self._buf.append(data)
            return
        for entry in self._md:
            if entry[3] is not None:
                entry[3].append(data)
        if self._in_title and not self.title:
            self.title = data.strip()
        if self._in_h1:
            self.h1 = (self.h1 + " " + data.strip()).strip()
        self._add(data)


class _TextParser(HTMLParser):
    """HTML description -> plain text with line breaks."""
    BREAKS = {"br", "p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "tr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BREAKS:
            self.out.append("\n")
        if tag == "li":
            self.out.append("- ")

    def handle_data(self, data):
        self.out.append(data)


def html_to_text(html: str) -> str:
    p = _TextParser()
    p.feed(html)
    text = "".join(p.out)
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _is_type(node: dict, name: str) -> bool:
    t = node.get("@type")
    return t == name or (isinstance(t, list) and name in t)


def _find_job(node):
    if isinstance(node, list):
        for item in node:
            found = _find_job(item)
            if found:
                return found
    elif isinstance(node, dict):
        if _is_type(node, "JobPosting"):
            return node
        return _find_job(node.get("@graph"))
    return None


def _name(value) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or "").strip()
    return str(value or "").strip()


def _location(job: dict) -> str:
    places = job.get("jobLocation") or []
    places = places if isinstance(places, list) else [places]
    out = []
    for place in places:
        addr = place.get("address") if isinstance(place, dict) else None
        if isinstance(addr, dict):
            bits = [addr.get("addressLocality"), addr.get("addressRegion"), _name(addr.get("addressCountry"))]
            text = ", ".join(dict.fromkeys(str(b).strip() for b in bits if b and str(b).strip()))
        else:
            text = _name(addr) or _name(place)
        if text and text not in out:
            out.append(text)
    return "; ".join(out)


def _salary(job: dict) -> str:
    base = job.get("baseSalary")
    if not isinstance(base, dict):
        return str(base or "").strip()
    currency = str(base.get("currency") or "")
    value = base.get("value")
    if isinstance(value, dict):
        lo, hi, one = value.get("minValue"), value.get("maxValue"), value.get("value")
        amount = f"{lo}–{hi}" if lo is not None and hi is not None else str(one if one is not None else lo or hi or "")
        unit = str(value.get("unitText") or "").lower()
    else:
        amount, unit = str(value or ""), ""
    return " ".join(x for x in [amount, currency, f"/ {unit}" if unit else ""] if x).strip()


# Words on robot-check and login pages: then the page isn't the job ad at all.
BLOCK_MARKERS = ["just a moment", "attention required", "access denied", "captcha", "are you a robot", "are you human",
                 "verify you are human", "enable javascript and cookies", "unusual traffic", "sign in", "log in", "login",
                 "iniciar sessão", "inicie sessão"]


def _from_microdata(md: dict) -> dict:
    get = md.get
    address = {k: get(f"jobLocation.address.{k}") for k in ("addressLocality", "addressRegion", "addressCountry")}
    location = {"address": address} if any(address.values()) else (get("jobLocation.name") or get("jobLocation.address")
                                                                  or get("jobLocation"))
    return {"title": get("title"), "hiringOrganization": get("hiringOrganization.name") or get("hiringOrganization"),
            "jobLocation": location, "baseSalary": get("baseSalary"), "validThrough": get("validThrough"),
            "description": get("description"), "jobLocationType": get("jobLocationType")}


def _clean_lines(parts: list[str]) -> str:
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in "".join(parts).splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def parse_job_page(html: str) -> dict:
    """Returns {"found", "partial", "blocked", "fields", "page_title"}.

    found:   the page had schema.org JobPosting data (exact fields).
    partial: no such data; the page's heading and text were copied instead (the user checks them).
    blocked: the page is a robot check or a login page, not the job ad."""
    p = _PageParser()
    p.feed(html)
    job = None
    for raw in p.json_ld:
        try:
            job = _find_job(json.loads(raw))
        except ValueError:
            continue
        if job:
            break
    if not job and p.microdata and p.microdata.get("title"):
        job = _from_microdata(p.microdata)
    if not job:
        title = p.title[:300]
        text = _clean_lines(p.main_text)
        if len(text) < 40:  # no real <main>/<article>: use the whole page's text
            text = _clean_lines(p.text)
        head = (title + " " + p.h1).lower()
        if len(text) < 400 and any(m in head or m in text.lower()[:500] for m in BLOCK_MARKERS):
            return {"found": False, "partial": False, "blocked": True, "fields": {}, "page_title": title}
        fields = {"role": (p.h1 or title)[:300], "description": text[:50_000] or p.meta_description[:5_000]}
        fields = {k: v for k, v in fields.items() if v}
        return {"found": False, "partial": bool(fields), "blocked": False, "fields": fields, "page_title": title}
    fields = {
        "role": _name(job.get("title")),
        "company": _name(job.get("hiringOrganization")),
        "location": _location(job),
        "salary": _salary(job),
        "description": html_to_text(str(job.get("description") or ""))[:50_000],
    }
    if str(job.get("jobLocationType") or "").upper() == "TELECOMMUTE":
        fields["work_type"] = "remote"
    deadline = str(job.get("validThrough") or "")[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", deadline):
        fields["deadline"] = deadline
    return {"found": True, "partial": False, "blocked": False, "fields": {k: v for k, v in fields.items() if v},
            "page_title": p.title[:300]}
