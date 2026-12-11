# SPDX-License-Identifier: AGPL-3.0-or-later
"""Honesty checks tightened after the first real-AI test (27 Nov 2026, Qwen3.5 2B on CPU)."""

from datetime import date

from jobs_core.ai import ask, rewrite_cv
from jobs_core.ai.cv_prompt import free_text_problem


def test_rewrites_keep_every_fact_of_the_line():
    # Real answers from the 2B model: the duty and the real number were replaced.
    assert rewrite_cv.check("Maintained PLC systems on 4 production lines", "Reduced downtime on 4 production lines by [percentage]%") == "lost_fact"
    assert rewrite_cv.check("Answered helpdesk tickets for 300 users", "Resolved [number] helpdesk tickets for [number] users") == "lost_fact"
    assert rewrite_cv.check("Answered helpdesk tickets for 300 users", "Resolved [number] helpdesk tickets a week for 300 users") is None


def test_free_text_plurals_and_overstating():
    src = "Python, Linux, PLC systems. SOC Analyst"
    assert free_text_problem("Show how your PLCs work relates to the SOC Analyst role.", src, 40) is None  # was thrown away
    assert free_text_problem("Expert in Linux and Python.", src, 40) == "overstated"
    assert free_text_problem("Expert in Linux.", src + " Linux expert", 40) is None


def test_ask_warns_when_the_answer_says_you_lack_what_you_have():
    recs = [("P2", "Skills: Python, Linux, networking; Certificates: CompTIA Security+; Languages: English C1")]
    wrong = {"answer": "Update your CV to include your Python and Linux skills, as well as your CompTIA Security+ certificate, "
                       "which are not currently mentioned in your records. Then apply.", "sources": ["P2"], "in_data": True}
    w = {x["key"]: x for x in ask.check(wrong, recs, "q", {}, date(2026, 11, 27))["warnings"]}
    assert w["contradicts"]["words"] == "Python, Linux, CompTIA Security+" and "Then" not in w.get("unchecked", {}).get("words", "")
    right = {"answer": "Your CV has Python and Linux. Splunk is not in it.", "sources": ["P2"], "in_data": True}
    assert "contradicts" not in {x["key"] for x in ask.check(right, recs, "q", {}, date(2026, 11, 27))["warnings"]}


def test_free_text_line_starts_and_hyphenated_words():
    # A correct Portuguese email (written by a strong AI) was thrown away: "Candidato-me" after the greeting line.
    draft = "Caros responsáveis pelo recrutamento,\n\nCandidato-me à função de SOC Analyst na Vianatech Security."
    email = ("Caros responsáveis pelo recrutamento,\n\nCandidato-me à função de SOC Analyst na Vianatech Security. "
             "Um resultado: reduzi as paragens em 20%.\n\nCom os melhores cumprimentos,\nAna Testerson")
    assert free_text_problem(email, draft + " 20 Ana Testerson", 100) is None
    assert free_text_problem("Trabalhei na Siemens-Energy.", draft, 40) == "new_name"


def test_letter_part_that_loses_a_number_is_thrown_away(monkeypatch):
    # The 2B model's Portuguese translation dropped "by 20%".
    from jobs_core import letters
    from jobs_core.ai import letter
    from jobs_core.ai.providers import Target
    draft = {"opening": "Candidato-me à função de SOC Analyst na Vianatech Security.",
             "proof": "Dois resultados: cut unplanned downtime by 20% in 2023.", "gap": "", "closing": "", "email": ""}
    f = {"name": "Ana", "role": "SOC Analyst", "company": "Vianatech Security", "recent": "Automation Technician", "duty": "",
         "results": ["Cut unplanned downtime by 20% in 2023"], "musts": [], "gap": None, "notice": "", "lang": "pt"}
    monkeypatch.setattr(letter, "complete_json", lambda *a, **k: ({"opening": draft["opening"], "proof": "Reduzi as paragens em 2023.",
                                                                   "gap": "", "closing": "", "email": ""}, None))
    out = letter.run(Target("custom", "openai", "http://x/v1", "m", "", False), f, draft)
    assert out["dropped"] == [{"part": "proof", "text": "Reduzi as paragens em 2023.", "reason": "lost_fact"}]
    assert out["parts"]["proof"] == draft["proof"]
    assert letters.warnings({"opening": "Quanto a Experience with Splunk or another SIEM, o mais parecido é CompTIA Security+."}, "pt") == [{"id": "other_language"}]
