# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cover letters, by code first (works with any AI or none).

Tiago's choices (27 Nov 2026): a short letter (250 words at most: why them, proof with 2 of the user's
results, close) plus an email version to paste; modern and direct, no clichés; in the ad's language. When the
job asks for something the user lacks, the user picks per letter: show the closest real experience
(default) or don't mention it. Never claims what the user hasn't got (fixed rule).

Code picks every fact (from the profile, the CV, the fit check and the ad) and writes a complete letter from
fixed sentences. The AI (ai/letter.py) may only reword each part; a part with a number or a name that isn't in
the facts is thrown away and the code's sentence stays.
"""

from __future__ import annotations

import io
import json
import re
from datetime import date, datetime

from . import fit, prep, store
from .ai.read_ad import tokens

PARTS = ["greeting", "opening", "proof", "gap", "closing", "signoff"]
GAP_MODES = ["closest", "skip"]
MAX_WORDS = {"letter": 250, "email": 120}
# Clichés the playbook bans ("modern and direct"); flagged so the user can rewrite them.
CLICHES = {"en": ["passionate", "dynamic", "synergy", "go-getter", "team player", "hard-working", "hardworking",
                  "i am writing to apply", "think outside the box", "results-driven", "self-starter", "detail-oriented"],
           "pt": ["dinâmico", "dinâmica", "proativo", "proativa", "apaixonado", "apaixonada", "venho por este meio",
                  "sinergia", "espírito de equipa", "pensar fora da caixa", "orientado para resultados"]}

T = {
    "en": {
        "greeting_name": "Dear {contact},", "greeting": "Dear hiring team,",
        "opening": "I'm applying for the {role} role at {company}.",
        "opening_duty": " The focus on {duty} matches the work I've been doing.",
        "proof_results": "Two results from my experience: {r1}; and {r2}.",
        "proof_one": "One result from my experience: {r1}.",
        "proof_musts": " You ask for {musts}: both are part of my experience, as my CV shows.",
        "proof_must": " You ask for {musts}: it's part of my experience, as my CV shows.",
        "gap": "For {missing}, the closest I have done is: {related}.",
        "closing_notice": "I can start {notice}. ",
        "closing": "I'd welcome a conversation about how I can help {company}.",
        "signoff": "Best regards,",
        "email": "{greeting}\n\nI'm applying for the {role} role at {company}; my CV and a short letter are attached. {result}"
                 "I'd welcome a conversation.\n\nBest regards,\n{name}",
        "email_result": "One result from my work: {r1}. ",
    },
    "pt": {
        "greeting_name": "Caro(a) {contact},", "greeting": "Caros responsáveis pelo recrutamento,",
        "opening": "Candidato-me à função de {role} na {company}.",
        "opening_duty": " O foco em {duty} corresponde ao trabalho que tenho feito.",
        "proof_results": "Dois resultados da minha experiência: {r1}; e {r2}.",
        "proof_one": "Um resultado da minha experiência: {r1}.",
        "proof_musts": " Pedem {musts}: ambos fazem parte da minha experiência, como mostra o meu CV.",
        "proof_must": " Pedem {musts}: faz parte da minha experiência, como mostra o meu CV.",
        "gap": "Quanto a {missing}, o mais parecido que já fiz foi: {related}.",
        "closing_notice": "Posso começar {notice}. ",
        "closing": "Gostaria de conversar sobre como posso ajudar a {company}.",
        "signoff": "Com os melhores cumprimentos,",
        "email": "{greeting}\n\nCandidato-me à função de {role} na {company}; seguem em anexo o meu CV e uma carta curta. {result}"
                 "Gostaria de conversar.\n\nCom os melhores cumprimentos,\n{name}",
        "email_result": "Um resultado do meu trabalho: {r1}. ",
    },
}


def _low_first(text: str) -> str:
    text = text.strip().rstrip(".")
    first = text.split(" ", 1)[0]
    # Only a plain word loses its capital: "Maintained" → "maintained"; "PLC", "CompTIA", "Linux" stay.
    return text[:1].lower() + text[1:] if first[1:] == first[1:].lower() and first.lower() not in NAMES_KEPT else text


def _overlap(a: str, b: str) -> int:
    return len(set(tokens(a)) & set(tokens(b)) - fit.STOP)


def facts(db, application_id: int, lang: str, gap_mode: str = "closest", today: date | None = None) -> dict:
    """Every fact the letter may use, picked by code. Nothing else may appear in it."""
    from .ai import service as ai_service
    profile = store.get_profile(db)
    a = store.get_application(db, application_id)
    row = ai_service.ad_read_for(db, application_id)
    cv_read = json.loads(db.get("cv.read") or "{}")
    cv_text = db.get("cv.text") or ""
    res = fit.check(profile, cv_text, a, row, store.get_settings(db).get("dealbreakers"), today)
    saved = json.loads(db.get(f"fit.{application_id}") or "null")
    related = {prep.weak_key(i["text"] or i["quote"]): i.get("related", "") for i in
               ((saved or {}).get("result") or {}).get("items", []) if i.get("related")}
    musts = [i["text"] for i in res["items"] if i["group"] == "required" and i["status"] == "met" and i["text"]][:2]
    missing = [i for i in res["items"] if i["group"] == "required" and i["status"] == "missing" and i["text"]]
    ad = (row or {}).get("result") or {}
    want = " ".join(r.get("text", "") for k in ("must", "nice") for r in (ad.get("requirements") or {}).get(k, []))
    want += " " + " ".join(d.get("text", "") for d in ad.get("duties") or [])
    results = sorted(prep._results(profile, cv_read), key=lambda r: -_overlap(r, want))[:2]
    duties = [d.get("text", "") for d in ad.get("duties") or [] if d.get("text")]
    mine = " ".join(fit._source(profile, cv_text))
    duty = next((d for d in duties if _overlap(d, mine) >= 1), "")
    gap = None
    if gap_mode == "closest" and missing:
        k = prep.weak_key(missing[0]["text"])
        if related.get(k):
            gap = {"missing": missing[0]["text"], "related": related[k]}
    return {"lang": lang, "name": profile.get("name", ""), "email": profile.get("email", ""), "phone": profile.get("phone", ""),
            "city": profile.get("region", ""), "role": a["role"] or "", "company": a["company"] or "",
            "contact": a["contact"] or "", "duty": duty, "musts": musts, "results": results, "gap": gap,
            "missing": [m["text"] for m in missing], "notice": profile.get("notice_period", ""),
            "recent": ((profile.get("experience") or [{}])[0] or {}).get("title", ""), "gap_mode": gap_mode}


def default_lang(db, application_id: int, app_lang: str) -> str:
    from .ai import service as ai_service
    row = ai_service.ad_read_for(db, application_id)
    ad_lang = ((row or {}).get("result") or {}).get("ad_language")
    return ad_lang if ad_lang in ("en", "pt") else app_lang


def template(f: dict) -> dict:
    """The complete letter and email from fixed sentences: what code alone writes."""
    t = T[f["lang"]]
    role, company = f["role"] or ("this role" if f["lang"] == "en" else "esta função"), f["company"] or (
        "your company" if f["lang"] == "en" else "vossa empresa")
    greeting = t["greeting_name"].format(contact=f["contact"]) if f["contact"] else t["greeting"]
    opening = t["opening"].format(role=role, company=company) + (t["opening_duty"].format(duty=_low_first(f["duty"])) if f["duty"] else "")
    r = [_low_first(x) for x in f["results"]]
    proof = (t["proof_results"].format(r1=r[0], r2=r[1]) if len(r) == 2 else t["proof_one"].format(r1=r[0]) if r else "")
    if f["musts"]:
        and_ = " and " if f["lang"] == "en" else " e "
        proof += (t["proof_musts"] if len(f["musts"]) == 2 else t["proof_must"]).format(musts=and_.join(f["musts"]))
    gap = t["gap"].format(missing=f["gap"]["missing"], related=_low_first(f["gap"]["related"])) if f["gap"] else ""
    closing = (t["closing_notice"].format(notice=f["notice"]) if f["notice"] else "") + t["closing"].format(company=company)
    email = t["email"].format(greeting=greeting, role=role, company=company, name=f["name"],
                              result=t["email_result"].format(r1=r[0]) if r else "")
    return {"greeting": greeting, "opening": opening, "proof": proof.strip(), "gap": gap, "closing": closing,
            "signoff": t["signoff"], "email": email}


def letter_text(parts: dict, name: str) -> str:
    body = [parts.get(k, "").strip() for k in ("greeting", "opening", "proof", "gap", "closing")]
    return "\n\n".join(x for x in body if x) + "\n\n" + parts.get("signoff", "").strip() + "\n" + name


# Names that start a fact and must keep their capital (code can't tell "Linux" from "Maintained" otherwise).
NAMES_KEPT = {"linux", "windows", "python", "java", "excel", "splunk", "cisco", "azure", "aws", "google", "microsoft", "siemens"}

# Small words of the other language: a few of them mean CV text was pasted in as it is (no AI to translate).
OTHER_LANGUAGE = {"pt": ("the", "and", "with", "of", "for", "to", "on", "in", "by", "or", "another"), "en": ("para", "com", "não", "uma", "dos", "das", "pela", "pelo")}


def names(db, application_id: int) -> list[str]:
    """Names a letter keeps as they are: the job's title and company, and the person's past job
    titles and employers. Job titles in Portugal are often in English ("Head of Data and Analytics"),
    so their words must not count as "another language"."""
    a = store.get_application(db, application_id)
    out = [a.get("role") or "", a.get("company") or ""]
    for e in store.get_profile(db).get("experience") or []:
        out += [str(e.get(k) or "") for k in ("title", "company", "employer")]
    return [n for n in out if n.strip()]


def warnings(parts: dict, lang: str, keep: list[str] | tuple = ()) -> list[dict]:
    """Code's checks on the final text: length, clichés and another language (the user decides what to change).
    keep: names (see names()) left out of the other-language count."""
    letter = " ".join(parts.get(k, "") for k in ("opening", "proof", "gap", "closing"))
    out = []
    n = len(letter.split())
    if n > MAX_WORDS["letter"]:
        out.append({"id": "long", "n": n, "max": MAX_WORDS["letter"]})
    if len(parts.get("email", "").split()) > MAX_WORDS["email"]:
        out.append({"id": "email_long", "n": len(parts["email"].split()), "max": MAX_WORDS["email"]})
    low = (letter + " " + parts.get("email", "")).lower()
    found = [c for c in CLICHES[lang] if re.search(r"(?<!\w)" + re.escape(c) + r"(?!\w)", low)]
    if found:
        out.append({"id": "cliches", "words": ", ".join(found)})
    for name in sorted(keep, key=len, reverse=True):
        low = low.replace(name.lower(), " ")
    if sum(len(re.findall(rf"(?<!\w){w}(?!\w)", low)) for w in OTHER_LANGUAGE[lang]) >= 2:
        out.append({"id": "other_language"})
    return out


# -- saved per job: the latest letter, so edits aren't lost ---------------------------------------

def saved(db, application_id: int) -> dict | None:
    return json.loads(db.get(f"letter.{application_id}") or "null")


def save(db, application_id: int, data: dict) -> dict:
    store.get_application(db, application_id)
    parts = {k: store.plain(str((data.get("parts") or {}).get(k, ""))).strip()[:2000] for k in [*PARTS, "email"]}
    lang = data.get("lang") if data.get("lang") in ("en", "pt") else "en"
    out = {"lang": lang, "gap_mode": data.get("gap_mode") if data.get("gap_mode") in GAP_MODES else "closest",
           "parts": parts, "at": datetime.now().isoformat(timespec="seconds"), "by": str(data.get("by", "code"))[:20]}
    db.set(f"letter.{application_id}", json.dumps(out))
    return out


# -- files ------------------------------------------------------------------------------------------

def file_name(name: str, company: str, lang: str, ext: str) -> str:
    import unicodedata
    clean = lambda s: re.sub(r"[^A-Za-z0-9]+", "-", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()).strip("-")[:40]
    word = "Carta" if lang == "pt" else "Letter"
    return f"{word}-{clean(name) or 'J'}-{clean(company) or 'job'}.{ext}"


def pdf(parts: dict, f: dict, today: date | None = None) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape

    from .cv_build import _fonts
    _fonts()
    body = ParagraphStyle("b", fontName="Carlito", fontSize=11, leading=15, spaceAfter=8)
    head = ParagraphStyle("h", fontName="Carlito-Bold", fontSize=15, leading=19)
    small = ParagraphStyle("s", fontName="Carlito", fontSize=9.5, leading=13, textColor="#444444")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=20 * mm, bottomMargin=20 * mm,
                            title=f"{f['name']} — {f['company']}", author=f["name"])
    contact = " · ".join(x for x in (f["email"], f["phone"], f["city"]) if x)
    d = today or date.today()
    flow = [Paragraph(escape(f["name"]), head), Paragraph(escape(contact), small), Spacer(1, 10),
            Paragraph(d.strftime("%d/%m/%Y"), small), Spacer(1, 10)]
    for k in ("greeting", "opening", "proof", "gap", "closing"):
        if parts.get(k, "").strip():
            flow.append(Paragraph(escape(parts[k]).replace("\n", "<br/>"), body))
    flow += [Spacer(1, 6), Paragraph(escape(parts.get("signoff", "")), body), Paragraph(escape(f["name"]), body)]
    doc.build(flow)
    return buf.getvalue()


def docx(parts: dict, f: dict, today: date | None = None) -> bytes:
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(11)
    h = doc.add_paragraph()
    run = h.add_run(f["name"])
    run.bold, run.font.size = True, Pt(15)
    doc.add_paragraph(" · ".join(x for x in (f["email"], f["phone"], f["city"]) if x))
    doc.add_paragraph((today or date.today()).strftime("%d/%m/%Y"))
    for k in ("greeting", "opening", "proof", "gap", "closing"):
        if parts.get(k, "").strip():
            doc.add_paragraph(parts[k])
    doc.add_paragraph(parts.get("signoff", ""))
    doc.add_paragraph(f["name"])
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
