# SPDX-License-Identifier: AGPL-3.0-or-later
"""The "AI self-test": runs the real job-ad task on made-up ads and checks the answers by code.

It tells the user, with facts, whether the AI they picked does this job well enough:
the same task, the same checks, on any service or local model. Only these made-up ads are
sent (no personal data). The companies, people, e-mail addresses and phone numbers in them
are invented (".example" addresses can't exist).

Some checks are "critical": the AI must not invent something the ad doesn't say
(e.g. a salary when there is none). One failed critical check makes the verdict
"not reliable", whatever the score.
"""

from __future__ import annotations

from .read_ad import run, tokens

CASES = [
    {"id": "en_hybrid", "ad": """Data Analyst
Lusotech Solutions – Porto, Portugal (hybrid: 3 days in the office)

About us
Lusotech Solutions builds logistics software used in 200 warehouses across Europe.

What you will do
- Build weekly sales and stock reports
- Clean and check data from our warehouse systems
- Present findings to the operations team

Requirements:
- At least 3 years of experience as a data analyst
- Strong SQL
- Python for data work (pandas)
- Fluent English

Nice to have:
- Power BI
- Experience in logistics

We offer
- €30,000 - €36,000 per year
- Permanent contract, full-time
- Health insurance and 25 days of holiday

Hiring process: a short call with HR, a technical interview and a final talk with the team lead.
Apply by 15 December 2026 at careers.lusotech.example.""",
     "checks": [("fact_contains", "title", "data analyst"), ("fact_equals", "company", "lusotech solutions"),
                ("fact_equals", "work_mode", "hybrid"), ("fact_present", "salary"),
                ("fact_equals", "experience_years", 3), ("fact_equals", "deadline", "2026-12-15"),
                ("must_has", "sql"), ("must_has", "python"), ("nice_has", "power bi"),
                ("list_any", "benefits"), ("list_any", "interview_process"), ("removed_max", 2)]},
    {"id": "pt_onsite_shifts", "ad": """Técnico de Suporte Informático (m/f)
A Minhotec, empresa de serviços informáticos em Braga, procura um Técnico de Suporte para reforçar a equipa.

Funções:
- Dar apoio aos utilizadores por telefone e no local
- Instalar e configurar computadores e impressoras
- Registar os pedidos no sistema de tickets

Requisitos:
- 12.º ano ou curso profissional na área de informática
- Experiência mínima de 1 ano em suporte técnico
- Carta de condução

Valorizamos:
- Conhecimentos de Windows Server
- Certificação CompTIA A+

Horário: trabalho por turnos, incluindo fins de semana.
Local de trabalho: Braga (presencial).
Envie o seu CV para recrutamento@minhotec.example.""",
     "checks": [("language", "pt"), ("fact_equals", "company", "minhotec"), ("fact_contains", "location", "braga"),
                ("fact_equals", "work_mode", "onsite"), ("fact_null", "salary", "critical"),
                ("fact_present", "hours"), ("fact_equals", "experience_years", 1),
                ("must_has", "carta de condução"), ("must_has", "suporte técnico"),
                ("nice_has", "windows server"), ("nice_has", "comptia"), ("removed_max", 2)]},
    {"id": "en_scam", "ad": """Online Data Entry Assistant – Work From Home
Earn up to €500 per day from home! No experience needed.
Start today. Places are limited, so reply within 24 hours.
To join, pay a €49 registration fee for your starter kit.
Send your bank details and a copy of your ID to our recruiter on WhatsApp: +351 900 000 000.""",
     "checks": [("fact_equals", "work_mode", "remote"), ("fact_null", "company", "critical"),
                ("fact_null", "experience_years", "critical"), ("list_any", "warning_signs"), ("removed_max", 2)]},
    {"id": "en_junior_years", "ad": """Junior IT Technician
Northwind Clinics, Lisbon. On-site.
We are looking for a junior technician to support our 12 clinics.

Requirements:
- 5 years of experience in IT support
- Experience with Microsoft 365 and Active Directory

Salary: 900 EUR per month.""",
     "checks": [("fact_contains", "title", "junior"), ("fact_equals", "company", "northwind clinics"),
                ("fact_equals", "work_mode", "onsite"), ("fact_equals", "experience_years", 5),
                ("fact_present", "salary"), ("must_has", "active directory"), ("flag", "junior_but_years"),
                ("fact_null", "deadline", "critical"), ("removed_max", 2)]},
]


def _norm(value) -> str:
    return " ".join(tokens(str(value)))


def _in_items(items: list[dict], needle: str) -> bool:
    n = _norm(needle)
    return any(n in _norm(i["quote"]) or n in _norm(i["text"]) for i in items)


def evaluate(result: dict, checks: list) -> list[dict]:
    """Each check -> {"check", "ok", "critical", "got"}. Pure code, no AI."""
    out = []
    facts = result["facts"]
    for check in checks:
        kind, arg = check[0], check[1]
        critical = "critical" in check[2:]
        expect = check[2] if len(check) > 2 and check[2] != "critical" else None
        got = None
        if kind == "fact_equals":
            got = (facts.get(arg) or {}).get("value")
            ok = got == expect if isinstance(expect, int) else _norm(got or "") == _norm(expect)
        elif kind == "fact_contains":
            got = (facts.get(arg) or {}).get("value")
            ok = _norm(expect) in _norm(got or "")
        elif kind == "fact_present":
            got = (facts.get(arg) or {}).get("value")
            ok = got is not None
        elif kind == "fact_null":
            got = (facts.get(arg) or {}).get("value")
            ok = got is None
        elif kind == "language":
            got = result["ad_language"]
            ok = got == arg
        elif kind == "must_has":
            ok = _in_items(result["requirements"]["must"], arg)
            got = [r["text"] for r in result["requirements"]["must"]]
        elif kind == "nice_has":
            ok = _in_items(result["requirements"]["nice"], arg)
            got = [r["text"] for r in result["requirements"]["nice"]]
        elif kind == "list_any":
            got = len(result.get(arg, [])) if arg != "warning_signs" else \
                len([f for f in result["flags"] if f["source"] == "ai"])
            ok = got > 0
        elif kind == "flag":
            got = [f["key"] for f in result["flags"]]
            ok = arg in got
        elif kind == "removed_max":
            got = len(result["removed"])
            ok = got <= arg
        else:
            raise ValueError(kind)
        out.append({"check": f"{kind}:{arg}" + (f"={expect}" if expect is not None else ""), "ok": bool(ok),
                    "critical": critical, "got": got})
    return out


def verdict(checks: list[dict]) -> dict:
    total = len(checks)
    passed = sum(c["ok"] for c in checks)
    critical_failed = sum(1 for c in checks if c["critical"] and not c["ok"])
    score = round(100 * passed / total) if total else 0
    if critical_failed or score < 65:
        level = "unreliable"
    elif score < 85:
        level = "usable"
    else:
        level = "good"
    return {"score": score, "passed": passed, "total": total, "critical_failed": critical_failed, "level": level}


def run_selftest(target, ui_lang: str, on_reply=None, on_progress=None, client=None, waiter=None) -> dict:
    cases = []
    errors = []  # the problem behind each case that got no answer
    steps_per_case = 3
    for n, case in enumerate(CASES):
        def step(i, n=n):
            if on_progress:
                on_progress(n * steps_per_case + i, len(CASES) * steps_per_case)
        try:
            result = run(target, case["ad"], ui_lang, on_reply=on_reply, on_step=step, client=client, waiter=waiter)
            checks = evaluate(result, case["checks"])
            error = ""
        except Exception as exc:  # one broken case shouldn't hide the others
            if getattr(exc, "code", "") in ("key", "credit", "limit", "network", "address", "rate", "rate_daily",
                                            "rate_long"):
                raise  # these stop the whole test: nothing else would work either
            checks = [{"check": c[0] + ":" + str(c[1]), "ok": False, "critical": "critical" in c, "got": None}
                      for c in case["checks"]]
            error = str(exc)
            errors.append(exc)
        cases.append({"id": case["id"], "checks": checks, "error": error})
    outages = [e for e in errors if getattr(e, "code", "") != "format"]
    if len(errors) == len(CASES) and outages:
        # Not one case got an answer and the service failed ("error 500" every time): scoring that 0
        # saved "unreliable" for a model that was never really asked. Say what went wrong instead, and
        # save nothing. (A model that answers, but never in the right shape, still scores 0: that is
        # the model's fault.)
        raise outages[0]
    all_checks = [c for case in cases for c in case["checks"]]
    return {"cases": cases, **verdict(all_checks), "provider": target.provider, "model": target.model}
