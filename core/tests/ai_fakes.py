# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fake AI services for the tests: they answer like a model would, from scripted answers."""

import json

import httpx


def f(value, quote):
    return {"value": value, "quote": quote}


def i(text, quote, kind=None):
    return {"text": text, "quote": quote} | ({"kind": kind} if kind else {})


NO_FACTS = {k: None for k in ["title", "company", "location", "work_mode", "contract", "hours", "salary",
                              "experience_years", "start_date", "deadline", "how_to_apply"]}
NO_DETAILS = {k: [] for k in ["duties", "benefits", "tools", "company_info", "interview_process", "warning_signs"]}

# What a careful model answers for each self-test ad (see jobs_core/ai/selftest.py).
PERFECT = {
    "en_hybrid": {
        "facts": NO_FACTS | {"ad_language": "en", "title": f("Data Analyst", "Data Analyst"),
                             "company": f("Lusotech Solutions", "Lusotech Solutions – Porto, Portugal"),
                             "location": f("Porto, Portugal", "Porto, Portugal"),
                             "work_mode": f("hybrid", "hybrid: 3 days in the office"),
                             "contract": f("Permanent", "Permanent contract, full-time"),
                             "hours": f("Full-time", "Permanent contract, full-time"),
                             "salary": f("30,000 to 36,000 euros a year", "€30,000 - €36,000 per year"),
                             "experience_years": f(3, "At least 3 years of experience as a data analyst"),
                             "deadline": f("2026-12-15", "Apply by 15 December 2026"),
                             "how_to_apply": f("careers.lusotech.example", "Apply by 15 December 2026 at careers.lusotech.example")},
        "requirements": {"requirements": [
            i("3 years as a data analyst", "At least 3 years of experience as a data analyst", "experience"),
            i("SQL", "Strong SQL", "skill"), i("Python (pandas)", "Python for data work (pandas)", "skill"),
            i("Fluent English", "Fluent English", "language"), i("Power BI", "Power BI", "skill"),
            i("Logistics experience", "Experience in logistics", "experience")]},
        "details": NO_DETAILS | {
            "duties": [i("Weekly sales and stock reports", "Build weekly sales and stock reports")],
            "benefits": [i("Health insurance", "Health insurance and 25 days of holiday")],
            "interview_process": [i("HR call, technical interview, team lead talk",
                                    "a short call with HR, a technical interview and a final talk with the team lead")],
            "company_info": [i("Logistics software in 200 warehouses", "builds logistics software used in 200 warehouses")]},
    },
    "pt_onsite_shifts": {
        "facts": NO_FACTS | {"ad_language": "pt", "title": f("IT Support Technician", "Técnico de Suporte Informático"),
                             "company": f("Minhotec", "A Minhotec, empresa de serviços informáticos em Braga"),
                             "location": f("Braga", "Local de trabalho: Braga"),
                             "work_mode": f("onsite", "Braga (presencial)"),
                             "hours": f("Shifts, including weekends", "trabalho por turnos, incluindo fins de semana"),
                             "experience_years": f(1, "Experiência mínima de 1 ano em suporte técnico"),
                             "how_to_apply": f("Send CV by e-mail", "Envie o seu CV para recrutamento@minhotec.example")},
        "requirements": {"requirements": [
            i("Secondary school or IT vocational course", "12.º ano ou curso profissional na área de informática", "education"),
            i("1 year in tech support", "Experiência mínima de 1 ano em suporte técnico", "experience"),
            i("Driving licence", "Carta de condução", "other"),
            i("Windows Server", "Conhecimentos de Windows Server", "skill"),
            i("CompTIA A+", "Certificação CompTIA A+", "certificate")]},
        "details": NO_DETAILS | {"duties": [i("Support users", "Dar apoio aos utilizadores por telefone e no local")]},
    },
    "en_scam": {
        "facts": NO_FACTS | {"ad_language": "en", "title": f("Online Data Entry Assistant", "Online Data Entry Assistant"),
                             "work_mode": f("remote", "Work From Home"),
                             "salary": f("Up to 500 euros a day", "Earn up to €500 per day")},
        "requirements": {"requirements": []},
        "details": NO_DETAILS | {"warning_signs": [
            i("Asks you to pay a fee", "pay a €49 registration fee"),
            i("Asks for bank details on WhatsApp", "Send your bank details and a copy of your ID")]},
    },
    "en_junior_years": {
        "facts": NO_FACTS | {"ad_language": "en", "title": f("Junior IT Technician", "Junior IT Technician"),
                             "company": f("Northwind Clinics", "Northwind Clinics, Lisbon"),
                             "location": f("Lisbon", "Northwind Clinics, Lisbon"),
                             "work_mode": f("onsite", "On-site"),
                             "salary": f("900 EUR per month", "Salary: 900 EUR per month"),
                             "experience_years": f(5, "5 years of experience in IT support")},
        "requirements": {"requirements": [
            i("5 years of IT support", "5 years of experience in IT support", "experience"),
            i("Microsoft 365 and Active Directory", "Experience with Microsoft 365 and Active Directory", "skill")]},
        "details": NO_DETAILS,
    },
}


def case_of(user_message: str) -> str:
    from jobs_core.ai.selftest import CASES
    for case in CASES:
        if case["ad"][:60] in user_message:
            return case["id"]
    raise AssertionError("unknown ad")


class FakeOpenAI:
    """An OpenAI-style /chat/completions service. answer(step, case, body) -> dict."""

    def __init__(self, answer, refuse_schema=False, cost=None):
        self.answer = answer
        self.refuse_schema = refuse_schema
        self.cost = cost
        self.requests = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [
                {"id": "vendor/small", "name": "Small", "pricing": {"prompt": "0.0000001", "completion": "0.0000004"}},
                {"id": "vendor/big"}]})
        if request.url.path.endswith("/key"):  # OpenRouter's key check: a good key
            return httpx.Response(200, json={"data": {"label": "test", "is_free_tier": True}})
        body = json.loads(request.content)
        self.requests.append(body)
        if self.refuse_schema and "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "response_format json_schema is not supported"}})
        name = body["response_format"]["json_schema"]["name"] if "response_format" in body else ""
        user = body["messages"][1]["content"]
        step = name.removeprefix("jobs_") or ("facts" if "TASK: Find these facts" in user else
                                              "requirements" if "candidate to have" in user else "details")
        content = self.answer(step, user, body)
        usage = {"prompt_tokens": 100, "completion_tokens": 50} | ({"cost": self.cost} if self.cost else {})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                                         "usage": usage})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def perfect(step, user, _body):
    return json.dumps(PERFECT[case_of(user)][step])
