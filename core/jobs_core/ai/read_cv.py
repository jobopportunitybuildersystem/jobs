# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading the user's own CV (PDF or Word) into their profile, the same honest way as job ads.

Code does what code can: the text from the file, email, phone, links, dates, gaps in the work
history and achievements with numbers. The AI does three small steps (basics; jobs; education and
skills), and every item must quote the CV: code drops anything it can't find there and lists what it
dropped and why. Names, titles, companies, schools and skills are kept exactly as the CV writes them.

Playbook (Tiago): skills written in the CV, plus at most 5 suggested ones, each with the sentence it
comes from and never certifications, years or seniority; suggestions are unused until the user
confirms them. Kept for interviews, visible to the user: achievements with numbers and gaps to explain.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date
from xml.etree import ElementTree

from .providers import AIError, Target, complete_json
from .read_ad import STR, Ad, _fact, _items, prepare, schema_for, tokens

MAX_FILE = 10 * 1024 * 1024
GAP_MONTHS = 6  # Tiago: from 6 months a gap is worth explaining

SYSTEM = """You help a person read their own CV. Follow these rules exactly:
1. Use ONLY what the CV says. Never guess. Never add anything that isn't written in the CV.
2. For every item, copy into "quote" the exact words from the CV that say it: a short part of the CV, copied character for character (at most 30 words). Do not change, shorten or translate the quote.
3. Copy names, job titles, companies, schools, degrees, certifications and skills exactly as the CV writes them. Do not translate or improve them.
4. If the CV does not say something, write null (for a fact) or give an empty list.
5. Answer with one JSON object only. No other words."""

_NSTR = {"anyOf": [STR, {"type": "null"}]}  # a text, or null when the CV doesn't say
_JOB = {"type": "object", "additionalProperties": False,
        "required": ["title", "company", "place", "start", "end", "bullets", "quote"],
        "properties": {"title": STR, "company": STR, "place": _NSTR, "start": _NSTR,
                       "end": _NSTR, "bullets": {"type": "array", "maxItems": 12, "items": STR}, "quote": STR}}
_SCHOOL = {"type": "object", "additionalProperties": False, "required": ["degree", "school", "start", "end", "quote"],
           "properties": {"degree": STR, "school": STR, "start": _NSTR, "end": _NSTR, "quote": STR}}

STEPS = [
    {"name": "basics", "schema": {
        "type": "object", "additionalProperties": False,
        "required": ["cv_language", "name", "headline", "city", "summary", "languages", "certifications"],
        "properties": {
            "cv_language": {"type": "string", "enum": ["en", "pt", "es", "fr", "de", "other"]},
            "name": _fact(STR), "headline": _fact(STR), "city": _fact(STR), "summary": _fact(STR),
            "languages": _items({"level": STR}, 10), "certifications": _items(None, 20)}},
     "task": """TASK: Find these in the CV. For each fact give {{"value": ..., "quote": ...}}, or null if the CV doesn't say it.
- name: the person's full name.
- headline: the job title or one-line description the person gives themselves near the top (for example "IT Technician" or "Cybersecurity Analyst").
- city: the city or region where the person lives.
- summary: the profile or summary paragraph, if there is one. "value" is the whole paragraph copied exactly; "quote" is its first sentence.
- languages: the languages the person speaks: {{"text": the language as written, "level": the level as written (or "" if none), "quote": ...}}.
- certifications: certificates and certifications: {{"text": the name as written, "quote": ...}}.
Also give "cv_language": the language the CV is written in: "en", "pt", "es", "fr", "de" or "other".
Example: "headline": {{"value": "Warehouse Supervisor", "quote": "Warehouse Supervisor | Logistics"}}"""},
    {"name": "experience", "schema": {
        "type": "object", "additionalProperties": False, "required": ["jobs"],
        "properties": {"jobs": {"type": "array", "maxItems": 15, "items": _JOB}}},
     "task": """TASK: List every job in the CV's work experience, newest first. For each job give:
{{"title": the job title as written, "company": the company as written, "place": the city or country (or null), "start": the start date exactly as written (or null), "end": the end date exactly as written, or "present" if the person still works there (or null), "bullets": the lines that describe the job, each copied exactly (at most 12), "quote": the line that names the job and company, copied exactly}}.
Do not include education, courses or volunteering unless the CV lists them as jobs.
Example: {{"title": "Warehouse Supervisor", "company": "Lojas Norte", "place": "Porto", "start": "09/2020", "end": "present", "bullets": ["Led a team of 6 in the night shift"], "quote": "Warehouse Supervisor – Lojas Norte, Porto"}}"""},
    {"name": "education_skills", "schema": {
        "type": "object", "additionalProperties": False, "required": ["education", "skills", "suggested_skills"],
        "properties": {"education": {"type": "array", "maxItems": 10, "items": _SCHOOL},
                       "skills": _items(None, 40), "suggested_skills": _items(None, 5)}},
     "task": """TASK: From the CV, give three lists.
- education: degrees, courses and schools: {{"degree": as written, "school": as written, "start": as written (or null), "end": as written (or null), "quote": the line that names them}}.
- skills: every skill, tool or technology the CV names, one per item: {{"text": as written, "quote": the exact words where it appears}}. At most 40.
- suggested_skills: at most 5 skills the CV clearly shows but never names as a skill: {{"text": the skill, short, "quote": the exact sentence that shows it}}. Never suggest certifications, years of experience or seniority (like "senior" or "expert"). If unsure, give none.
Example of a skill: {{"text": "Python", "quote": "Skills: Python, SQL, Linux"}}"""},
]

# What a suggested skill must never be (playbook): a certification, years or a seniority.
_NOT_SUGGESTED = re.compile(r"\d|\b(years?|anos?|senior|sénior|junior|júnior|lead|expert|especialista|"
                            r"certif\w*|certificad\w*|diploma\w*|licen[cç]\w*)\b", re.I)


# ---------------------------------------------------------------------------
# Text from the file
# ---------------------------------------------------------------------------
MAX_XML = 50_000_000   # the text of a Word file, unpacked: far more than any CV


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"


def _pick(alt):
    """Of Word's two copies of a text box (mc:Choice, mc:Fallback), the first that has text."""
    for option in [c for c in alt if c.tag == f"{_MC}Choice"] + [c for c in alt if c.tag == f"{_MC}Fallback"]:
        if any(t.text for t in option.iter(f"{_W}t")):
            return [option]
    return []


def _docx_text(z: zipfile.ZipFile) -> str:
    """The text of a Word file, line by line: the page header first (many CV templates put the
    name, email and phone there, and they were lost), then the body, then the footer. A line
    break inside a paragraph (Shift+Enter) is a new line (the words were glued together). Text
    boxes are read once: Word keeps two copies of each (mc:Choice and an old-style mc:Fallback),
    and the text of a box was counted both in its own paragraph and in the one around it."""
    names = z.namelist()
    parts = ([n for n in sorted(names) if re.fullmatch(r"word/header\d*\.xml", n)] + ["word/document.xml"]
             + [n for n in sorted(names) if re.fullmatch(r"word/footer\d*\.xml", n)])
    lines: list[str] = []
    seen_edges: set[str] = set()   # the same header is often kept 3 times (first page, odd, even)
    for part in parts:
        if z.getinfo(part).file_size > MAX_XML:   # a small file that unpacks into gigabytes
            raise AIError("That Word file is too big to read.", "file_big")
        found: list[str] = []
        _docx_walk(ElementTree.fromstring(z.read(part)), found)
        for line in "\n".join(found).split("\n"):
            if part != "word/document.xml":
                if not line.strip() or line in seen_edges:
                    continue
                seen_edges.add(line)
            lines.append(line)
    return "\n".join(lines)


def _docx_walk(node, out: list[str]) -> None:
    for child in node:
        if child.tag == f"{_MC}AlternateContent":
            for option in _pick(child):
                _docx_walk(option, out)
            continue
        if child.tag == f"{_W}p":
            line: list[str] = []
            _docx_para(child, line, out)
            out.append("".join(line))
        else:
            _docx_walk(child, out)


def _docx_para(node, line: list[str], out: list[str]) -> None:
    for child in node:
        tag = child.tag
        if tag == f"{_MC}AlternateContent":
            for option in _pick(child):
                _docx_para(option, line, out)
            continue
        if tag == f"{_W}p":   # a paragraph inside this one: a text box
            inner: list[str] = []
            _docx_para(child, inner, out)
            out.append("".join(inner))
            continue
        if tag == f"{_W}t" and child.text:
            line.append(child.text)
        elif tag == f"{_W}tab":
            line.append(" ")
        elif tag in (f"{_W}br", f"{_W}cr"):
            line.append("\n")
        _docx_para(child, line, out)


def _pdf_page_text(page) -> str:
    """A PDF page's text in reading order, with a line break wherever the text moves to another
    line. pypdf alone joined a big name and the smaller headline under it ("Ana TestersonIT
    Technician", even in the app's own CVs), so the headline's quote was no longer found. Only
    line breaks are added: the order stays pypdf's, so columns are not mixed (its layout mode
    would put two columns side by side on each line)."""
    out: list[str] = []
    last = {"y": None}

    def visit(text, cm, tm, _font, _size):
        if not text:
            return
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]   # where the text sits on the page
        if text.strip():
            if last["y"] is not None and abs(y - last["y"]) > 4 and out and not out[-1].endswith("\n") \
                    and not text.startswith("\n"):
                out.append("\n")
            last["y"] = y
        out.append(text)
    page.extract_text(visitor_text=visit)
    return "".join(out)


def text_from_file(data: bytes, filename: str) -> str:
    """The text of a PDF or Word (.docx) CV. AIError("file") when it can't be read."""
    if len(data) > MAX_FILE:
        raise AIError("That file is too big (10 MB at most).", "file_big")
    name = filename.lower()
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join(_pdf_page_text(page) for page in reader.pages[:10])
        except Exception:  # pypdf raises many kinds of errors on broken files
            raise AIError("That PDF couldn't be read. Try saving it again, or use the Word version.", "file_pdf") from None
        if len(tokens(text)) < 30:
            raise AIError("That PDF has almost no text in it: it's probably a scanned picture. "
                          "Use the Word version, or a PDF saved from a text editor.", "file_scan")
        return text
    if name.endswith(".docx") or data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return _docx_text(z)
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
            raise AIError("That Word file couldn't be read. Save it as .docx or PDF and try again.", "file_docx") from None
    raise AIError("Use a PDF or a Word (.docx) file.", "file_type")


def file_info(data: bytes, filename: str) -> dict:
    """Pages and whether there are pictures (a photo, usually): for the review's length and
    personal-data checks. None when the file doesn't say."""
    pages, images = None, None
    try:
        if filename.lower().endswith(".pdf") or data[:5] == b"%PDF-":
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            pages = len(reader.pages)
            images = any(len(p.images) for p in reader.pages[:3])
        else:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                images = any(n.startswith("word/media/") for n in names)
                if "docProps/app.xml" in names:  # Word writes its page count here when saving
                    m = re.search(rb"<Pages>(\d+)</Pages>", z.read("docProps/app.xml"))
                    pages = int(m.group(1)) if m else None
    except Exception:  # only extra information: never a reason to fail
        pass
    return {"pages": pages, "images": images}


# ---------------------------------------------------------------------------
# What code finds by itself
# ---------------------------------------------------------------------------
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w/.-])(\+\d{1,3}[\s.]?)?\(?\d{2,4}\)?(?:[\s.]?\d{2,4}){2,3}(?![\w/-])")
_URL = re.compile(r"(?:https?://|www\.)\S+|\b(?:linkedin\.com|github\.com|gitlab\.com)/\S+", re.I)

MONTHS = {m: i for i, names in enumerate([
    ("jan", "january", "janeiro"), ("feb", "february", "fev", "fevereiro"), ("mar", "march", "março", "marco"),
    ("apr", "april", "abr", "abril"), ("may", "mai", "maio"), ("jun", "june", "junho"), ("jul", "july", "julho"),
    ("aug", "august", "ago", "agosto"), ("sep", "sept", "september", "set", "setembro"),
    ("oct", "october", "out", "outubro"), ("nov", "november", "novembro"), ("dec", "december", "dez", "dezembro"),
], start=1) for m in names}
PRESENT = {"present", "current", "now", "today", "presente", "atual", "actual", "atualmente", "actualmente", "hoje"}


def contacts(text: str) -> dict:
    """Email, phone and links, by code."""
    out = {}
    email = _EMAIL.search(text)
    if email:
        out["email"] = email.group(0).rstrip(".")
    for m in _PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 9 <= len(digits) <= 15 and not re.fullmatch(r"(19|20)\d{2}(19|20)\d{2}", digits):
            out["phone"] = m.group(0).strip()
            break
    links = []
    for m in _URL.finditer(text):
        url = m.group(0).rstrip(".,;)")
        if "@" in url:
            continue
        url = url if url.lower().startswith("http") else "https://" + url
        if url not in links:
            links.append(url)
    if links:
        out["links"] = links[:10]
    return out


def parse_date(raw: str | None) -> tuple[str, bool]:
    """("YYYY-MM" or "YYYY" or "", is_present) from dates as CVs write them."""
    if not raw:
        return "", False
    s = raw.strip().lower()
    if any(w in s for w in PRESENT):
        return "", True
    year = re.search(r"\b(19[5-9]\d|20\d{2})\b", s)
    if not year:
        return "", False
    month = None
    m = re.search(r"\b(0?[1-9]|1[0-2])\s*[/.-]\s*(?:19|20)\d{2}\b", s) or re.search(r"\b(?:19|20)\d{2}\s*[/.-]\s*(0?[1-9]|1[0-2])\b", s)
    if m:
        month = int(m.group(1))
    else:
        for word in re.findall(r"[a-zç]+", s):
            if word in MONTHS:
                month = MONTHS[word]
                break
    return (f"{year.group(1)}-{month:02d}" if month else year.group(1)), False


def _months(d: str, end: bool) -> int | None:
    if not d:
        return None
    y = int(d[:4])
    m = int(d[5:7]) if len(d) >= 7 else (12 if end else 1)
    return y * 12 + m


def gaps(jobs: list[dict], today: date | None = None) -> list[dict]:
    """Gaps of GAP_MONTHS or more between jobs, and since the last one (no current job)."""
    today = today or date.today()
    spans = []
    for j in jobs:
        s = _months(j.get("start", ""), False)
        e = today.year * 12 + today.month if j.get("current") else _months(j.get("end", ""), True)
        if s and e and e >= s:
            spans.append((s, e))
    spans.sort()
    out, last_end = [], None
    for s, e in spans:
        if last_end is not None and s - last_end - 1 >= GAP_MONTHS:
            out.append({"from": _ym(last_end + 1), "to": _ym(s - 1), "months": s - last_end - 1})
        last_end = e if last_end is None else max(last_end, e)
    now = today.year * 12 + today.month
    if last_end is not None and now - last_end >= GAP_MONTHS:
        out.append({"from": _ym(last_end + 1), "to": "", "months": now - last_end})
    return out


def _ym(n: int) -> str:
    y, m = divmod(n - 1, 12)
    return f"{y}-{m + 1:02d}"


def achievements(jobs: list[dict]) -> list[str]:
    """Lines with numbers (results): kept as interview examples."""
    out = []
    for j in jobs:
        for b in j.get("bullets", []):
            if re.search(r"\d|%|€|\$", b) and b not in out:
                out.append(b)
    return out[:20]


# ---------------------------------------------------------------------------
# Checking the AI's answers against the CV
# ---------------------------------------------------------------------------
def _in_cv(value, cv: Ad) -> bool:
    return isinstance(value, str) and bool(tokens(value)) and cv.locate(value) is not None


def paragraph(cv: Ad, start: str) -> str:
    """The whole paragraph that starts where `start` is, copied from the CV (the AI's copy can be
    cut short: small models get 400 characters per answer)."""
    line = cv.locate(start)
    if line is None:
        return start
    out = []
    for text in cv.lines[line:line + 15]:
        if not text.strip():
            break
        out.append(text.strip())
    return " ".join(out) or start


def analyse(cv_text: str, raw: dict) -> dict:
    cv = Ad(cv_text)
    removed: list[dict] = []
    profile: dict = dict(contacts(cv_text))

    def drop(where, value, reason):
        removed.append({"where": where, "value": value if isinstance(value, str) else str(value), "reason": reason})

    basics = raw.get("basics") or {}
    for key, field in (("name", "name"), ("headline", "headline"), ("city", "region"), ("summary", "summary")):
        item = basics.get(key)
        if not isinstance(item, dict) or not item.get("value"):
            continue
        value = str(item["value"]).strip()
        if _in_cv(value, cv):
            profile[field] = paragraph(cv, value) if key == "summary" else value
        else:
            drop(key, value, "not_in_cv")
    langs = []
    for x in basics.get("languages") or []:
        if isinstance(x, dict) and _in_cv(x.get("text"), cv) and cv.locate(x.get("quote", "")) is not None:
            level = x.get("level") or ""
            langs.append({"name": x["text"].strip(), "level": level.strip() if _in_cv(level, cv) else ""})
        elif isinstance(x, dict):
            drop("languages", x.get("text", ""), "not_in_cv")
    if langs:
        profile["languages"] = langs
    certs = []
    for x in basics.get("certifications") or []:
        if isinstance(x, dict) and _in_cv(x.get("text"), cv):
            certs.append(x["text"].strip())
        elif isinstance(x, dict):
            drop("certifications", x.get("text", ""), "not_in_cv")
    if certs:
        profile["certifications"] = certs

    jobs = []
    for j in (raw.get("experience") or {}).get("jobs") or []:
        if not isinstance(j, dict):
            continue
        title, company = (j.get("title") or "").strip(), (j.get("company") or "").strip()
        if not (_in_cv(title, cv) and _in_cv(company, cv)):
            drop("experience", f"{title} — {company}", "not_in_cv")
            continue
        start, _ = parse_date(j.get("start") if _in_cv(j.get("start"), cv) else None)
        end, current = parse_date(j.get("end") if (_in_cv(j.get("end"), cv) or str(j.get("end", "")).lower() in PRESENT) else None)
        bullets = []
        for b in j.get("bullets") or []:
            if _in_cv(b, cv):
                bullets.append(b.strip())
            else:
                drop("experience", b, "not_in_cv")
        place = (j.get("place") or "").strip()
        jobs.append({"title": title, "company": company, "location": place if _in_cv(place, cv) else "",
                     "start": start, "end": end, "current": current, "bullets": bullets})
    if jobs:
        profile["experience"] = [{"company": j["company"], "title": j["title"], "location": j["location"],
                                  "start": j["start"], "end": "" if j["current"] else j["end"],
                                  "description": "\n".join(j["bullets"])} for j in jobs]

    es = raw.get("education_skills") or {}
    schools = []
    for e in es.get("education") or []:
        if not isinstance(e, dict):
            continue
        degree, school = (e.get("degree") or "").strip(), (e.get("school") or "").strip()
        if (degree and not _in_cv(degree, cv)) or (school and not _in_cv(school, cv)) or not (degree or school):
            drop("education", f"{degree} — {school}", "not_in_cv")
            continue
        schools.append({"school": school, "degree": degree,
                        "start": parse_date(e.get("start") if _in_cv(e.get("start"), cv) else None)[0],
                        "end": parse_date(e.get("end") if _in_cv(e.get("end"), cv) else None)[0]})
    if schools:
        profile["education"] = schools
    skills = []
    for s in es.get("skills") or []:
        text = (s.get("text") or "").strip() if isinstance(s, dict) else ""
        if text and _in_cv(text, cv):
            if text.lower() not in (x.lower() for x in skills):
                skills.append(text)
        elif text:
            drop("skills", text, "not_in_cv")
    if skills:
        profile["skills"] = skills
    suggested = []
    for s in es.get("suggested_skills") or []:
        if not isinstance(s, dict):
            continue
        text, quote = (s.get("text") or "").strip(), (s.get("quote") or "").strip()
        if not text or len(text) > 60:
            continue
        if _NOT_SUGGESTED.search(text):
            drop("suggested_skills", text, "not_allowed")
        elif cv.locate(quote) is None:
            drop("suggested_skills", text, "quote_not_in_cv")
        elif text.lower() in (x.lower() for x in skills) or text.lower() in (x["text"].lower() for x in suggested):
            continue
        else:
            suggested.append({"text": text, "quote": quote})

    return {"profile": profile, "suggested_skills": suggested[:5],
            "notes": {"achievements": achievements(jobs), "gaps": gaps(jobs)},
            "removed": removed, "cv_language": basics.get("cv_language") or ""}


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------
def messages(cv_text: str, step: dict) -> tuple[str, str]:
    return SYSTEM, f"CV:\n-----\n{cv_text}\n-----\n\n" + step["task"].format()


def run(target: Target, cv_text: str, on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    """The three steps, like reading an ad: an unusable answer is tried once more."""
    text, cut = prepare(cv_text, target.online)
    if len(tokens(text)) < 30:
        raise AIError("There is too little text in that CV to read.", "too_short")
    raw: dict = {}
    failed = []
    for i, step in enumerate(STEPS):
        if on_step:
            on_step(i)
        system, user = messages(text, step)
        for attempt in range(2):
            try:
                answer, reply = complete_json(target, system, user if attempt == 0 else user +
                                              "\n\nYour last answer was not valid. Answer with the JSON object only.",
                                              schema_for(step["schema"], not target.online), f"jobs_cv_{step['name']}",
                                              client=client, waiter=waiter)
                if on_reply:
                    on_reply(step["name"], reply, True)
                raw[step["name"]] = answer
                break
            except AIError as exc:
                if exc.code != "format":
                    raise
                if on_reply:
                    on_reply(step["name"], None, False)
        else:
            failed.append(step["name"])
    if len(failed) == len(STEPS):
        raise AIError("The AI couldn't give a usable answer. Try again, or run the AI self-test in AI setup.", "format")
    result = analyse(text, raw)
    result["failed_steps"], result["cut"] = failed, cut
    result["provider"], result["model"] = target.provider, target.model
    return result


def code_only(cv_text: str) -> dict:
    """With no AI: what code finds (contacts and links); the rest is filled in by hand."""
    return {"profile": contacts(cv_text), "suggested_skills": [], "notes": {"achievements": [], "gaps": []},
            "removed": [], "cv_language": "", "failed_steps": [], "cut": False, "code_only": True}
