# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bringing existing data in, without AI.

* CSV of applications (a spreadsheet, another tracker): columns are matched by name in
  English and Portuguese; the user checks the match before importing.
* LinkedIn data export (the .zip from Settings > Data privacy > Get a copy of your data):
  profile, positions, education, skills, languages, certifications, and the jobs you
  applied to on LinkedIn.
* Europass CV: the XML file, or the Europass PDF (which carries the same XML inside).

The LinkedIn and Europass readers follow the published file layouts (LinkedIn's export
help page, Europass XML schema v3 docs). They have not yet been checked against a real
export: test them with a fake profile first, and report anything that comes out wrong.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from datetime import date, datetime
from xml.etree import ElementTree

from . import store

MAX_FILE = 20_000_000
MAX_ROWS = 5_000


class ImportError_(ValueError):
    """Why a file couldn't be read. Shown to the user."""


def norm(text: str) -> str:
    """'Data da candidatura' -> 'datadacandidatura' (no accents, case, spaces, symbols)."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", text.lower())


# ---------------------------------------------------------------------------
# CSV of applications
# ---------------------------------------------------------------------------

CSV_FIELDS = {
    "company": ["company", "companyname", "empresa", "employer", "organization", "organisation", "entidade"],
    "role": ["role", "title", "jobtitle", "position", "cargo", "funcao", "posicao", "vaga", "titulo"],
    "url": ["url", "link", "joburl", "joblink", "anuncio", "ligacao"],
    "stage": ["stage", "status", "estado", "fase", "etapa"],
    "applied": ["applied", "appliedon", "applicationdate", "dateapplied", "date", "data", "datacandidatura",
                "datadacandidatura", "datadecandidatura", "dataenvio", "datadeenvio", "datadoenvio",
                "candidatura", "candidatadoem", "enviadoem", "sent", "senton", "enviado"],
    "location": ["location", "local", "localizacao", "cidade", "city"],
    "salary": ["salary", "salario", "remuneracao", "pay", "vencimento"],
    "source": ["source", "fonte", "origem", "site", "portal"],
    "contact": ["contact", "contacto", "contato", "recruiter", "recrutador", "contactemail"],
    "notes": ["notes", "notas", "observacoes", "comments", "comentarios", "obs"],
    "close_reason": ["closereason", "motivo", "motivodefecho", "razao", "reason"],   # the app's own export has it
}
STAGE_WORDS = {
    ("lead", ""): ["lead"],
    ("closed", ""): ["closed", "fechado", "fechada", "encerrado", "encerrada", "arquivado", "arquivada"],
    ("saved", ""): ["saved", "guardado", "guardada", "interessado", "wishlist", "totry", "aenviar"],
    ("applied", ""): ["applied", "aplicado", "candidatado", "candidaturaenviada", "enviado", "enviada", "sent",
                      "submitted", "pending", "pendente", "waiting", "aaguardar", "emespera"],
    ("replied", ""): ["replied", "resposta", "respondeu", "contacted", "contactado", "screening", "triagem"],
    ("interview", ""): ["interview", "interviewing", "entrevista", "entrevistas"],
    ("offer", ""): ["offer", "oferta", "proposta"],
    ("closed", "rejected"): ["rejected", "rejeitado", "rejeitada", "recusado", "recusada", "rejeicao", "notselected",
                             "naoselecionado"],
    ("closed", "withdrew"): ["withdrew", "withdrawn", "desisti", "desistencia", "retirada"],
    ("closed", "no_reply"): ["noreply", "ghosted", "semresposta"],
    ("closed", "accepted"): ["accepted", "aceite", "aceito", "hired", "contratado"],
}
_STAGE_LOOKUP = {w: key for key, words in STAGE_WORDS.items() for w in words}


def _read_csv(text: str) -> list[list[str]]:
    if len(text) > MAX_FILE:
        raise ImportError_("That file is too big.")
    text = text.lstrip("﻿")
    # Excel on old Macs ends lines with "\r" alone: the reader stopped with an error.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t")
    except csv.Error:
        # Not sure (a title line above the table has no separators): the separator found on
        # the most lines.
        lines = [x for x in text[:5000].split("\n") if x.strip()]
        sep = max(",;\t", key=lambda c: sum(c in x for x in lines))

        class dialect(csv.excel):  # noqa: N801  (csv's own naming)
            delimiter = sep
    try:
        rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    except csv.Error:
        raise ImportError_("That file couldn't be read as a table. Save it again as CSV and try again.") from None
    # A title above the table ("My job search 2026"): the header is the first of the first rows
    # with at least two known column names. The title was taken as the header, and the real
    # header was imported as a job.
    for i, row in enumerate(rows[:10]):
        if sum(v is not None for v in guess_mapping(row).values()) >= 2:
            rows = rows[i:]
            break
    if len(rows) < 2:
        raise ImportError_("The file needs a header row and at least one row of data.")
    if len(rows) > MAX_ROWS + 1:
        raise ImportError_(f"The file has more than {MAX_ROWS} rows.")
    return rows


def guess_mapping(header: list[str]) -> dict:
    """field -> column index (or None)."""
    normed = [norm(h) for h in header]
    mapping = {}
    for field, names in CSV_FIELDS.items():
        mapping[field] = next((i for i, h in enumerate(normed) if h in names), None)
    return mapping


def guess_date_order(values: list[str]) -> str:
    """'dmy' or 'mdy' for dates like 03/04/2026. Day-first unless the data proves otherwise."""
    for v in values:
        m = re.match(r"\s*(\d{1,2})[/.-](\d{1,2})[/.-]\d{2,4}", v or "")
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > 12:
                return "dmy"
            if b > 12:
                return "mdy"
    return "dmy"


MONTHS = {k: i for i, names in enumerate([("jan",), ("fev", "feb"), ("mar",), ("abr", "apr"), ("mai", "may"), ("jun",),
                                          ("jul",), ("ago", "aug"), ("set", "sep"), ("out", "oct"), ("nov",), ("dez", "dec")], 1)
          for k in names}


def parse_date(value: str, order: str = "dmy") -> str:
    """Many date styles -> YYYY-MM-DD, or '' if it isn't a date."""
    v = (value or "").strip()
    if not v:
        return ""
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", v)
    if m:
        y, mo, d = map(int, m.groups())
    elif m := re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", v):
        a, b, y = map(int, m.groups())
        d, mo = (a, b) if order == "dmy" else (b, a)
        y += 2000 if y < 100 else 0
    else:
        # Month names, Portuguese or English: "15 out 2026", "15-out-2026", "3 de novembro de 2026",
        # "Nov 3, 2026", "November 3 2026" (they were left without a date).
        word = r"([^\W\d_]{3,})\.?"
        if m := re.match(r"(\d{1,2})(?:\s+de)?[\s./-]*" + word + r"(?:\s+de)?[\s./,-]*(\d{2,4})\b", v):
            d, name, y = int(m.group(1)), m.group(2), int(m.group(3))
        elif m := re.match(word + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{2,4})\b", v):
            name, d, y = m.group(1), int(m.group(2)), int(m.group(3))
        else:
            return ""
        mo = MONTHS.get(norm(name)[:3])
        if not mo:
            return ""
        y += 2000 if y < 100 else 0
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def preview_csv(text: str) -> dict:
    rows = _read_csv(text)
    header, data = rows[0], rows[1:]
    mapping = guess_mapping(header)
    col = mapping.get("applied")
    order = guess_date_order([r[col] for r in data if col is not None and col < len(r)])
    return {"columns": header, "sample": data[:5], "rows": len(data), "mapping": mapping, "date_order": order,
            "fields": list(CSV_FIELDS)}


def import_rows(db, rows: list[dict]) -> dict:
    """rows: dicts with CSV_FIELDS keys, 'applied' already YYYY-MM-DD or ''. Duplicates are skipped.
    Only the 'applied' date becomes a chart event: other dates aren't known."""
    imported = skipped = 0
    unknown_stages = set()
    now = store._now()
    with db.transaction() as conn:
        for r in rows:
            fields = store.clean_fields({k: r.get(k, "") for k in ("company", "role", "url", "location", "salary",
                                                                   "source", "contact", "notes")})
            if not (fields.get("company") or fields.get("role")):
                skipped += 1
                continue
            stage_word = norm(r.get("stage", ""))
            stage, reason = _STAGE_LOOKUP.get(stage_word, (None, ""))
            unknown = stage is None and stage_word
            if stage is None:
                stage = "applied" if r.get("applied") else "saved"
            if stage == "closed" and not reason:   # the app's own export: stage "closed" + close_reason
                reason = norm(r.get("close_reason", "")).replace("noreply", "no_reply")
                reason = reason if reason in store.CLOSE_REASONS else ""
            # Duplicate check inside the same transaction (sees rows added above).
            dup = (fields.get("url") and conn.execute("SELECT 1 FROM applications WHERE url = ?", (fields["url"],)).fetchone()) or \
                conn.execute("SELECT 1 FROM applications WHERE lower(company) = lower(?) AND lower(role) = lower(?)",
                             (fields.get("company", ""), fields.get("role", ""))).fetchone()
            if dup:
                skipped += 1
                continue
            if unknown:   # only for rows really added (a second import listed them again)
                unknown_stages.add(r.get("stage", "").strip())
            cols = list(fields)
            app_id = conn.execute(
                f"INSERT INTO applications ({', '.join(cols + ['stage', 'close_reason', 'created_at', 'updated_at'])}) "
                f"VALUES ({', '.join('?' * (len(cols) + 4))})", [fields[c] for c in cols] + [stage, reason, now, now]).lastrowid
            # Only a job past "saved" was sent: a saved row with a date counted as a CV sent.
            if r.get("applied") and stage not in ("lead", "saved"):
                conn.execute("INSERT INTO events (application_id, kind, day) VALUES (?, 'applied', ?)", (app_id, r["applied"]))
            imported += 1
    return {"imported": imported, "skipped": skipped, "unknown_stages": sorted(unknown_stages)}


def import_csv(db, text: str, mapping: dict, date_order: str = "dmy") -> dict:
    rows = _read_csv(text)
    if date_order not in ("dmy", "mdy"):
        raise ImportError_("Unknown date order.")
    for field, idx in mapping.items():
        if field not in CSV_FIELDS or (idx is not None and not (isinstance(idx, int) and 0 <= idx < len(rows[0]))):
            raise ImportError_("The column choice doesn't match the file.")
    out, bad = [], []
    today = date.today().isoformat()
    for raw in rows[1:]:
        r = {f: (raw[i].strip() if i is not None and i < len(raw) else "") for f, i in mapping.items()}
        typed = r.get("applied", "")
        r["applied"] = parse_date(typed, date_order)
        # A date that can't be read, or is in the future or before 2000, was dropped without a word.
        if typed and not ("2000-01-01" <= r["applied"] <= today):
            bad.append(f"{r.get('company') or r.get('role') or '?'}: {typed}")
            r["applied"] = ""
        out.append(r)
    return import_rows(db, out) | {"bad_dates": bad[:20]}


# ---------------------------------------------------------------------------
# LinkedIn data export (.zip of CSV files)
# ---------------------------------------------------------------------------

def _zip_csv(z: zipfile.ZipFile, wanted: str, must_have: str) -> list[dict]:
    """Rows of the CSV whose file name matches `wanted` (any folder, any case). LinkedIn
    sometimes puts notes above the header, so the header is the first line that has
    the column `must_have`."""
    name = next((n for n in z.namelist() if norm(n.rsplit("/", 1)[-1].removesuffix(".csv")) == norm(wanted)), None)
    if not name:
        return []
    if z.getinfo(name).file_size > 50_000_000:   # a small .zip can unpack into gigabytes
        raise ImportError_("That file is too big to read.")
    text = z.read(name).decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if norm(must_have) in norm(ln)), None)
    if start is None:
        return []
    reader = csv.reader(io.StringIO("\n".join(lines[start:])))
    header = [norm(h) for h in next(reader)]
    return [dict(zip(header, (c.strip() for c in row))) for row in reader if any(c.strip() for c in row)]


def linkedin(data: bytes) -> dict:
    if len(data) > MAX_FILE:
        raise ImportError_("That file is too big. LinkedIn's smaller export (without media) is enough.")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ImportError_("That isn't a .zip file. Upload the file LinkedIn sent you, without unpacking it.") from None
    with z:
        prof = (_zip_csv(z, "Profile", "First Name") or [{}])[0]
        emails = _zip_csv(z, "Email Addresses", "Email Address")
        phones = _zip_csv(z, "PhoneNumbers", "Number")
        positions = _zip_csv(z, "Positions", "Company Name")
        education = _zip_csv(z, "Education", "School Name")
        skills = _zip_csv(z, "Skills", "Name")
        langs = _zip_csv(z, "Languages", "Name")
        certs = _zip_csv(z, "Certifications", "Name")
        applied = _zip_csv(z, "Job Applications", "Company Name")
    if not any([prof, positions, education, skills, applied]):
        raise ImportError_("No LinkedIn profile files were found in that .zip.")
    primary = next((e for e in emails if e.get("primary", "").lower() == "yes"), emails[0] if emails else {})
    websites = re.findall(r"https?://[^\s,\]\[]+", prof.get("websites", ""))
    profile = {
        "name": " ".join(x for x in [prof.get("firstname", ""), prof.get("lastname", "")] if x),
        "email": primary.get("emailaddress", ""),
        "phone": phones[0].get("number", "") if phones else "",
        "region": prof.get("geolocation", ""),
        "headline": prof.get("headline", ""),
        "summary": prof.get("summary", ""),
        "links": websites,
        "skills": [s["name"] for s in skills if s.get("name")],
        "certifications": [c["name"] for c in certs if c.get("name")],
        "languages": [{"name": x["name"], "level": x.get("proficiency", "")} for x in langs if x.get("name")],
        "experience": [{"company": p.get("companyname", ""), "title": p.get("title", ""), "location": p.get("location", ""),
                        "start": p.get("startedon", ""), "end": p.get("finishedon", ""), "description": p.get("description", "")}
                       for p in positions],
        "education": [{"school": e.get("schoolname", ""), "degree": e.get("degreename", ""), "start": e.get("startdate", ""),
                       "end": e.get("enddate", ""), "notes": e.get("notes", "")} for e in education],
    }
    profile = store.clean_profile({k: v for k, v in profile.items() if v})
    apps = []
    for a in applied:
        day = ""
        raw = a.get("applicationdate", "")
        for fmt in ("%m/%d/%y, %I:%M %p", "%m/%d/%Y, %I:%M %p", "%m/%d/%y", "%m/%d/%Y", "%Y-%m-%d"):
            try:
                day = datetime.strptime(raw.strip(), fmt).date().isoformat()
                break
            except ValueError:
                continue
        apps.append({"company": a.get("companyname", ""), "role": a.get("jobtitle", ""), "url": a.get("joburl", ""),
                     "source": "linkedin.com", "applied": day, "stage": "applied" if day else "saved"})
    return {"profile": profile, "applications": apps}


# ---------------------------------------------------------------------------
# Europass (XML, or the PDF with the XML inside)
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _first(node, name: str) -> str:
    for el in node.iter():
        if _local(el.tag) == name and (el.text or "").strip():
            return el.text.strip()
    return ""


def _children(node, name: str):
    return [el for el in node.iter() if _local(el.tag) == name]


def _date_text(node, name: str) -> str:
    for el in _children(node, name):
        text = " ".join(t.strip() for t in el.itertext() if t.strip())
        if text:
            return text[:20]
    return ""


def _xml_from_pdf(data: bytes) -> bytes:
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - pypdf ships with the app
        raise ImportError_("Reading Europass PDFs isn't available in this build. Use the XML file.") from None
    try:
        reader = PdfReader(io.BytesIO(data))
        for name, contents in reader.attachments.items():
            if name.lower().endswith(".xml") and contents:
                return contents[0]
    except Exception:  # pypdf raises many kinds of errors on damaged files
        raise ImportError_("That PDF couldn't be read.") from None
    raise ImportError_("That PDF has no Europass data inside. Is it a PDF made with the Europass editor?")


def europass(data: bytes) -> dict:
    if len(data) > MAX_FILE:
        raise ImportError_("That file is too big.")
    if data[:5] == b"%PDF-":
        data = _xml_from_pdf(data)
    if b"<!DOCTYPE" in data[:2000] or b"<!ENTITY" in data[:5000]:
        raise ImportError_("That XML file uses features the app doesn't accept.")  # blocks entity tricks
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        raise ImportError_("That isn't a Europass XML file.") from None
    if _local(root.tag) != "Candidate":
        raise ImportError_("That XML file isn't a Europass CV (it has no <Candidate>).")
    person = next(iter(_children(root, "CandidatePerson")), root)
    uris = [el.text.strip() for el in _children(person, "URI") if (el.text or "").strip()]
    emails = [u.removeprefix("mailto:") for u in uris if "@" in u and "/" not in u.removeprefix("mailto:")]
    links = [u for u in uris if u.startswith(("http://", "https://"))]
    phone = " ".join(x for x in [_first(person, "CountryDialing") or _first(person, "CountryDialling"),
                                 _first(person, "AreaDialing"), _first(person, "DialNumber")] if x)
    region = ", ".join(x for x in [_first(person, "CityName"), _first(person, "CountryCode")] if x)
    experience = []
    for job in _children(root, "EmployerHistory"):
        for pos in _children(job, "PositionHistory") or [job]:
            experience.append({"company": _first(job, "OrganizationName"), "title": _first(pos, "PositionTitle"),
                               "location": ", ".join(x for x in [_first(pos, "City"), _first(pos, "Country")] if x),
                               "start": _date_text(pos, "StartDate"), "end": _date_text(pos, "EndDate"),
                               "description": _first(pos, "Description")})
    education = []
    for att in _children(root, "EducationOrganizationAttendance"):
        education.append({"school": _first(att, "OrganizationName"),
                          "degree": _first(att, "DegreeName") or _first(att, "EducationLevelCode"),
                          "start": _date_text(att, "StartDate"), "end": _date_text(att, "EndDate")})
    languages, skills = [], []
    for comp in _children(root, "PersonCompetency"):
        name, taxonomy = _first(comp, "CompetencyID"), _first(comp, "TaxonomyID").lower()
        if not name:
            continue
        if "language" in taxonomy:
            languages.append({"name": name, "level": _first(comp, "ScoreText")})
        else:
            skills.append(name)
    certs = [c for c in (_first(c, "CertificationName") or _first(c, "Name") for c in _children(root, "Certification")) if c]
    profile = {
        "name": " ".join(x for x in [_first(person, "GivenName"), _first(person, "FamilyName")] if x),
        "email": emails[0] if emails else "", "phone": phone, "region": region, "links": links,
        "summary": _first(root, "ExecutiveSummary"), "experience": experience, "education": education,
        "languages": languages, "skills": skills, "certifications": certs,
    }
    return {"profile": store.clean_profile({k: v for k, v in profile.items() if v})}
