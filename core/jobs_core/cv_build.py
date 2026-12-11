# SPDX-License-Identifier: AGPL-3.0-or-later
"""The CV builder: the user's own data, laid out in one of 3 templates, as PDF and Word.

Everything here is code (the same with any AI or none):
* recommend(): which template suits the user, and why (playbook: classic chronological for steady
  careers, skills-first for career changers and juniors, Europass-style for other EU countries);
* content(): every section and item from the profile and the CV reading, pre-ticked or not, each with
  the reason ("why") the user sees; the user can change every choice;
* pdf() / docx(): the files. Only what the user ticked, and only their own words: the builder never
  writes new facts. Free text (headline, summary, a gap's explanation) is what the user typed.
"""

from __future__ import annotations

import io
import re
import unicodedata
from datetime import date
from pathlib import Path

from . import store
from .ai.read_ad import tokens

TEMPLATES = ["classic", "skills", "europass"]
FONTS = Path(__file__).parent / "cv_fonts"
OLD_YEARS = 15                       # jobs that ended longer ago are left out by default
CAPS = {1: {"jobs": 3, "bullets": [4, 3, 2], "skills": 10, "education": 2, "certs": 5, "achievements": 3},
        2: {"jobs": 6, "bullets": [5, 4, 3, 3, 2, 2], "skills": 15, "education": 3, "certs": 8, "achievements": 4}}

LABELS = {
    "en": {"profile": "Profile", "experience": "Work experience", "education": "Education", "skills": "Skills",
           "key_skills": "Key skills", "achievements": "Key achievements", "certifications": "Certifications",
           "languages": "Languages", "personal": "Personal information", "links": "Links", "present": "present",
           "birth_date": "Date of birth", "nationality": "Nationality", "driving_licence": "Driving licence",
           "break": "Career break", "contact": "Contact"},
    "pt": {"profile": "Perfil", "experience": "Experiência profissional", "education": "Educação e formação",
           "skills": "Competências", "key_skills": "Principais competências", "achievements": "Principais resultados",
           "certifications": "Certificações", "languages": "Línguas", "personal": "Informação pessoal", "links": "Links",
           "present": "atual", "birth_date": "Data de nascimento", "nationality": "Nacionalidade",
           "driving_licence": "Carta de condução", "break": "Pausa na carreira", "contact": "Contactos"},
}


def _covers(words: list[str], text: str) -> bool:
    have = set(tokens(text))
    return bool(words) and sum(w in have for w in words) >= max(1, -(-len(words) * 2 // 3))


def recommend(profile: dict, years: float, prefs: dict) -> dict:
    """The template for this user, and the reason shown to them."""
    if prefs.get("country") == "eu":
        return {"template": "europass", "why": "eu"}
    targets = [tokens(t) for t in profile.get("target_titles", []) if tokens(t)]
    recent = " ".join(e.get("title", "") for e in (profile.get("experience") or [])[:2])
    if years < 2:
        return {"template": "skills", "why": "junior"}
    if targets and not any(_covers(t, recent) for t in targets):
        return {"template": "skills", "why": "career_change"}
    return {"template": "classic", "why": "steady"}


def _ended_long_ago(e: dict, today: date) -> bool:
    end = e.get("end") or ""
    return bool(end) and end[:4].isdigit() and int(end[:4]) < today.year - OLD_YEARS


def content(profile: dict, cv_read: dict, prefs: dict, answers: dict, ad: dict | None = None,
            today: date | None = None) -> dict:
    """Everything the CV could show, with the app's pre-selection and its reasons."""
    today = today or date.today()
    from .cv_review import _years
    jobs_raw = profile.get("experience") or []
    years = _years([{"start": e.get("start", ""), "end": e.get("end", "")} for e in jobs_raw], today)
    limit = prefs.get("pages") or (1 if years < 5 else 2)
    cap = CAPS[limit]
    wanted = set(prefs.get("personal", []))
    # What the target (a saved job's must-haves, or the jobs the user wants) is about: skills that
    # name it go first.
    focus = set()
    for r in ((ad or {}).get("requirements") or {}).get("must", []):
        focus |= set(tokens(r.get("quote", "") + " " + r.get("text", "")))
    for t in profile.get("target_titles", []):
        focus |= set(tokens(t))

    experience = []
    for i, e in enumerate(jobs_raw):
        old = _ended_long_ago(e, today)
        on = i < cap["jobs"] and not old
        lines = [b.strip() for b in (e.get("description") or "").splitlines() if b.strip()]
        ranked = sorted(range(len(lines)), key=lambda k: (not re.search(r"\d|%|€|\$", lines[k]), k))
        keep = cap["bullets"][i] if i < len(cap["bullets"]) else 2
        bullets = [{"text": lines[k], "on": on and n < keep,
                    "why": "result" if re.search(r"\d|%|€|\$", lines[k]) else ("duty" if n < keep else "space")}
                   for n, k in enumerate(ranked)]
        bullets.sort(key=lambda b: lines.index(b["text"]))  # back in the user's order
        experience.append({"title": e.get("title", ""), "company": e.get("company", ""), "location": e.get("location", ""),
                           "start": e.get("start", ""), "end": e.get("end", ""), "on": on,
                           "why": "old" if old else ("recent" if on else "space"), "bullets": bullets})
    explained = answers.get("explained_gaps") or {}
    gaps = [{"from": g["from"], "to": g["to"], "text": explained[g["from"]], "on": True, "why": "explains_gap"}
            for g in ((cv_read.get("result") or {}).get("notes") or {}).get("gaps", []) if explained.get(g["from"])]
    skills_all = profile.get("skills") or []
    ranked_skills = sorted(skills_all, key=lambda s: (not (set(tokens(s)) & focus), skills_all.index(s)))
    skills = [{"text": s, "on": n < cap["skills"], "why": "target" if set(tokens(s)) & focus else ("listed" if n < cap["skills"] else "space")}
              for n, s in enumerate(ranked_skills)]
    achievements = [{"text": b["text"], "on": n < cap["achievements"], "why": "result"}
                    for n, b in enumerate(x for j in experience for x in j["bullets"] if x["why"] == "result")]
    summary = profile.get("summary", "")
    headline = profile.get("headline", "")
    targets = profile.get("target_titles", [])
    return {
        "name": profile.get("name", ""),
        "headline": {"text": headline, "on": bool(headline),
                     "why": "names_target" if any(_covers(tokens(t), headline) for t in targets) else "check_target",
                     "suggestions": [x for x in [headline, *targets] if x]},
        "summary": {"text": summary, "on": bool(summary), "why": "long" if len(summary.split()) > 80 else "short"},
        "contact": {"email": profile.get("email", ""), "phone": profile.get("phone", ""),
                    "city": profile.get("region", "") if "city" in wanted else "",
                    "links": [{"url": u, "on": True} for u in profile.get("links", [])]},
        "personal": {k: {"on": k in wanted, "text": ""} for k in ("birth_date", "nationality", "driving_licence")}
        | {"photo": {"on": "photo" in wanted}},
        "experience": experience, "gaps": gaps,
        "education": [{"degree": e.get("degree", ""), "school": e.get("school", ""), "start": e.get("start", ""),
                       "end": e.get("end", ""), "on": n < cap["education"], "why": "listed" if n < cap["education"] else "space"}
                      for n, e in enumerate(profile.get("education") or [])],
        "skills": skills, "achievements": achievements,
        "certifications": [{"text": c, "on": n < cap["certs"]} for n, c in enumerate(profile.get("certifications") or [])],
        "languages": [{"name": x.get("name", ""), "level": x.get("level", ""), "on": True} for x in profile.get("languages") or []],
        "limit": limit, "years": round(years, 1),
        "recommended": recommend(profile, years, prefs),
    }


# ---------------------------------------------------------------------------
# Checking what comes back from the screen (never trusted blindly)
# ---------------------------------------------------------------------------
def _date(d: str, lang: str) -> str:
    if not d:
        return LABELS[lang]["present"]
    return f"{d[5:7]}/{d[:4]}" if len(d) >= 7 else d[:4]


def _span(start: str, end: str, lang: str) -> str:
    if not start and not end:
        return ""
    return f"{_date(start, lang) if start else ''} – {_date(end, lang)}"


def selected(model: dict) -> dict:
    """Only the ticked items, as plain text, length-limited."""
    def s(x, n=600):
        return store.plain(str(x or "")).strip()[:n]   # no control characters: Word files can't hold them
    on = lambda items: [x for x in (items or []) if isinstance(x, dict) and x.get("on")]
    out = {"name": s(model.get("name"), 120),
           "headline": s(model["headline"]["text"], 160) if (model.get("headline") or {}).get("on") else "",
           "summary": s(model["summary"]["text"], 1500) if (model.get("summary") or {}).get("on") else "",
           "contact": {k: s((model.get("contact") or {}).get(k), 160) for k in ("email", "phone", "city")},
           "links": [s(x["url"], 200) for x in on((model.get("contact") or {}).get("links"))],
           "personal": {k: s(v.get("text"), 80) for k, v in (model.get("personal") or {}).items()
                        if k != "photo" and isinstance(v, dict) and v.get("on") and s(v.get("text"), 80)},
           "photo": bool(((model.get("personal") or {}).get("photo") or {}).get("on")),
           "experience": [{**{k: s(e.get(k), 160) for k in ("title", "company", "location", "start", "end")},
                           "bullets": [s(b["text"], 400) for b in on(e.get("bullets"))]} for e in on(model.get("experience"))],
           "gaps": [{"from": s(g.get("from"), 7), "to": s(g.get("to"), 7), "text": s(g.get("text"), 200)} for g in on(model.get("gaps"))],
           "education": [{k: s(e.get(k), 200) for k in ("degree", "school", "start", "end")} for e in on(model.get("education"))],
           "skills": [s(x["text"], 80) for x in on(model.get("skills"))],
           "achievements": [s(x["text"], 400) for x in on(model.get("achievements"))],
           "certifications": [s(x["text"], 160) for x in on(model.get("certifications"))],
           "languages": [{"name": s(x.get("name"), 60), "level": s(x.get("level"), 60)} for x in on(model.get("languages"))]}
    return out


# Small words that only one of the two languages uses, to tell which language the CV's own
# sentences are in (names of schools, companies and tools are left out: "Escola Profissional do Minho").
_WORDS = {"en": {"the", "and", "with", "of", "for", "to", "on", "in", "by", "my", "as", "at", "from"},
          "pt": {"de", "e", "com", "em", "para", "do", "da", "dos", "das", "no", "na", "nos", "nas", "pelo", "pela", "uma", "um", "ao"}}


def text_language(cv: dict) -> str | None:
    """"en" or "pt": the language of the CV's own sentences (headline, summary, job lines,
    results), or None when there are too few words to tell."""
    text = " ".join([cv.get("headline", ""), cv.get("summary", "")] + cv.get("achievements", [])
                    + [b for e in cv.get("experience", []) for b in e.get("bullets", [])]).lower()
    words = re.findall(r"[a-zà-ÿ]+", text)
    hits = {lang: sum(w in small for w in words) for lang, small in _WORDS.items()}
    best = max(hits, key=hits.get)
    other = "pt" if best == "en" else "en"
    return best if hits[best] >= 3 and hits[best] >= 2 * hits[other] else None


def _lines(cv: dict, job: dict, template: str) -> list[str]:
    """A job's lines. Skills first shows the key results at the top, so they aren't repeated under the job."""
    if template != "skills":
        return job["bullets"]
    return [b for b in job["bullets"] if b not in cv["achievements"]][:3]


# ---------------------------------------------------------------------------
# PDF (ReportLab)
# ---------------------------------------------------------------------------
INK, MUTED, ACCENT, EU_BLUE = "#111827", "#4b5563", "#1d4ed8", "#1f4e79"


def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "Carlito" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Carlito", str(FONTS / "Carlito-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("Carlito-Bold", str(FONTS / "Carlito-Bold.ttf")))
        pdfmetrics.registerFont(TTFont("Carlito-Italic", str(FONTS / "Carlito-Italic.ttf")))
        from reportlab.lib.fonts import addMapping
        addMapping("Carlito", 0, 0, "Carlito")
        addMapping("Carlito", 1, 0, "Carlito-Bold")
        addMapping("Carlito", 0, 1, "Carlito-Italic")
        addMapping("Carlito", 1, 1, "Carlito-Bold")


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def pdf(cv: dict, template: str, lang: str, photo: bytes | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (HRFlowable, Image, KeepTogether, ListFlowable, ListItem, Paragraph,
                                    SimpleDocTemplate, Spacer, Table, TableStyle)
    _fonts()
    L = LABELS[lang]
    head_colour = EU_BLUE if template == "europass" else ACCENT
    st = {
        "name": ParagraphStyle("name", fontName="Carlito-Bold", fontSize=22, leading=26, textColor=INK),
        "headline": ParagraphStyle("headline", fontName="Carlito", fontSize=12.5, leading=16, textColor=head_colour),
        "contact": ParagraphStyle("contact", fontName="Carlito", fontSize=9.5, leading=12, textColor=MUTED),
        "h": ParagraphStyle("h", fontName="Carlito-Bold", fontSize=11.5, leading=14, textColor=head_colour, spaceBefore=8, spaceAfter=2),
        "body": ParagraphStyle("body", fontName="Carlito", fontSize=10.5, leading=13.5, textColor=INK),
        "job": ParagraphStyle("job", fontName="Carlito-Bold", fontSize=10.5, leading=13.5, textColor=INK),
        "date": ParagraphStyle("date", fontName="Carlito", fontSize=9.5, leading=13.5, textColor=MUTED, alignment=2),
        "label": ParagraphStyle("label", fontName="Carlito", fontSize=9.5, leading=13.5, textColor=EU_BLUE, alignment=2),
    }
    W = A4[0] - 36 * mm - 12  # the page frame keeps 6 pt of padding on each side
    story = []

    def bullets(items):
        return ListFlowable([ListItem(Paragraph(_esc(b), st["body"]), leftIndent=10) for b in items],
                            bulletType="bullet", start="•", leftIndent=10, bulletFontName="Carlito", bulletFontSize=9)

    def heading(text):
        if template == "europass":
            return [Spacer(1, 4)]
        return [Paragraph(_esc(text.upper()), st["h"]), HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cbd5e1"), spaceAfter=3)]

    def section(label, flows):
        """Europass-style: label on the left, content on the right; the others: a heading above."""
        if not flows:
            return
        if template == "europass":
            # One row per item, the label on the first: a table can break between rows, not inside one.
            rows = [[Paragraph(_esc(label), st["label"]) if i == 0 else "", f] for i, f in enumerate(flows)]
            t = Table(rows, colWidths=[42 * mm, W - 42 * mm])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("RIGHTPADDING", (0, 0), (0, -1), 8), ("TOPPADDING", (0, 0), (-1, 0), 6),
                                   ("TOPPADDING", (0, 1), (-1, -1), 0)]))
            story.append(t)
        else:
            story.extend(heading(label))
            story.extend(flows)

    inner = W - 42 * mm if template == "europass" else W  # Europass-style: the right-hand column

    def row(left, right):
        t = Table([[left, right]], colWidths=[inner * 0.72, inner * 0.28])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0)]))
        return t

    # Top: name, headline, contact (and the photo, when chosen).
    contact = [x for x in (cv["contact"]["email"], cv["contact"]["phone"], cv["contact"]["city"]) if x] + cv["links"]
    top = [Paragraph(_esc(cv["name"]), st["name"])]
    if cv["headline"]:
        top.append(Paragraph(_esc(cv["headline"]), st["headline"]))
    if contact:
        top.append(Paragraph(_esc("  ·  ".join(contact)), st["contact"]))
    if photo and cv["photo"]:
        img = Image(io.BytesIO(photo), width=28 * mm, height=35 * mm, kind="proportional")
        t = Table([[top, img]], colWidths=[W - 32 * mm, 32 * mm])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        story.append(t)
    else:
        story.extend(top)
    story.append(Spacer(1, 6))
    if cv["personal"]:
        story.append(Paragraph(_esc("  ·  ".join(f"{L[k]}: {v}" if v else L[k] for k, v in cv["personal"].items())), st["contact"]))

    if cv["summary"]:
        section(L["profile"], [Paragraph(_esc(cv["summary"]), st["body"])])
    if template == "skills":
        if cv["skills"]:
            section(L["key_skills"], [Paragraph(_esc("  ·  ".join(cv["skills"])), st["body"])])
        if cv["achievements"]:
            section(L["achievements"], [bullets(cv["achievements"])])
    jobs = []
    for e in cv["experience"]:
        title = " — ".join(x for x in (e["title"], e["company"]) if x)
        block = [row(Paragraph(_esc(title), st["job"]), Paragraph(_esc(_span(e["start"], e["end"], lang)), st["date"]))]
        if e["location"]:
            block.append(Paragraph(_esc(e["location"]), st["contact"]))
        if _lines(cv, e, template):
            block.append(bullets(_lines(cv, e, template)))
        block.append(Spacer(1, 4))
        # Keep a job on one page where possible; Europass-style puts it in a table cell instead.
        jobs.append(block if template == "europass" else KeepTogether(block))
    for g in cv["gaps"]:
        jobs.append(row(Paragraph(_esc(f"{L['break']}: {g['text']}"), st["body"]),
                        Paragraph(_esc(_span(g["from"], g["to"], lang)), st["date"])))
    section(L["experience"], jobs)
    edu = [row(Paragraph(_esc(" — ".join(x for x in (e["degree"], e["school"]) if x)), st["body"]),
               Paragraph(_esc(_span(e["start"], e["end"], lang)), st["date"])) for e in cv["education"]]
    section(L["education"], edu)
    if template != "skills" and cv["skills"]:
        section(L["skills"], [Paragraph(_esc("  ·  ".join(cv["skills"])), st["body"])])
    if cv["certifications"]:
        section(L["certifications"], [bullets(cv["certifications"])])
    if cv["languages"]:
        section(L["languages"], [Paragraph(_esc("  ·  ".join(f"{x['name']} ({x['level']})" if x["level"] else x["name"]
                                                             for x in cv["languages"])), st["body"])])
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                      title=f"CV — {cv['name']}", author=cv["name"], creator="J.O.B.S.").build(story)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Word (python-docx)
# ---------------------------------------------------------------------------
def docx(cv: dict, template: str, lang: str, photo: bytes | None = None) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt, RGBColor
    L = LABELS[lang]
    head = RGBColor.from_string((EU_BLUE if template == "europass" else ACCENT)[1:])
    muted = RGBColor.from_string(MUTED[1:])
    doc = Document()
    for s in doc.sections:
        s.left_margin = s.right_margin = Mm(18)
        s.top_margin = s.bottom_margin = Mm(16)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10.5)
    normal.paragraph_format.space_after = Pt(2)

    def para(text, size=10.5, bold=False, colour=None, align=None, style=None):
        p = doc.add_paragraph(style=style)
        r = p.add_run(text)
        r.font.size, r.bold = Pt(size), bold
        if colour is not None:
            r.font.color.rgb = colour
        if align:
            p.alignment = align
        return p

    def heading(text):
        p = para(text if template == "europass" else text.upper(), 11.5, True, head)
        p.paragraph_format.space_before = Pt(8)

    def job_line(left, right, bold=True):
        t = doc.add_table(rows=1, cols=2)
        t.autofit = True
        a, b = t.rows[0].cells
        a.width, b.width = Mm(125), Mm(49)
        ra = a.paragraphs[0].add_run(left)
        ra.bold, ra.font.size = bold, Pt(10.5)
        rb = b.paragraphs[0].add_run(right)
        rb.font.size, rb.font.color.rgb = Pt(9.5), muted
        b.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

    if photo and cv["photo"]:
        doc.add_picture(io.BytesIO(photo), width=Mm(28))
    para(cv["name"], 22, True)
    if cv["headline"]:
        para(cv["headline"], 12.5, False, head)
    contact = [x for x in (cv["contact"]["email"], cv["contact"]["phone"], cv["contact"]["city"]) if x] + cv["links"]
    if contact:
        para("  ·  ".join(contact), 9.5, False, muted)
    if cv["personal"]:
        para("  ·  ".join(f"{L[k]}: {v}" if v else L[k] for k, v in cv["personal"].items()), 9.5, False, muted)
    if cv["summary"]:
        heading(L["profile"])
        para(cv["summary"])
    if template == "skills":
        if cv["skills"]:
            heading(L["key_skills"])
            para("  ·  ".join(cv["skills"]))
        if cv["achievements"]:
            heading(L["achievements"])
            for a in cv["achievements"]:
                para(a, style="List Bullet")
    if cv["experience"] or cv["gaps"]:
        heading(L["experience"])
        for e in cv["experience"]:
            job_line(" — ".join(x for x in (e["title"], e["company"]) if x), _span(e["start"], e["end"], lang))
            if e["location"]:
                para(e["location"], 9.5, False, muted)
            for b in _lines(cv, e, template):
                para(b, style="List Bullet")
        for g in cv["gaps"]:
            job_line(f"{L['break']}: {g['text']}", _span(g["from"], g["to"], lang), bold=False)
    if cv["education"]:
        heading(L["education"])
        for e in cv["education"]:
            job_line(" — ".join(x for x in (e["degree"], e["school"]) if x), _span(e["start"], e["end"], lang), bold=False)
    if template != "skills" and cv["skills"]:
        heading(L["skills"])
        para("  ·  ".join(cv["skills"]))
    if cv["certifications"]:
        heading(L["certifications"])
        for c in cv["certifications"]:
            para(c, style="List Bullet")
    if cv["languages"]:
        heading(L["languages"])
        para("  ·  ".join(f"{x['name']} ({x['level']})" if x["level"] else x["name"] for x in cv["languages"]))
    doc.core_properties.author = cv["name"]
    doc.core_properties.title = f"CV — {cv['name']}"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def pdf_pages(data: bytes) -> int:
    from pypdf import PdfReader
    return len(PdfReader(io.BytesIO(data)).pages)


def file_name(name: str, template: str, lang: str, ext: str) -> str:
    """"CV-Ana-Testerson-classic-en.pdf": plain letters only, so every system and email accepts it."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9]+", "-", plain).strip("-")[:60] or "CV"
    return f"CV-{base}-{template}-{lang}.{ext}"
