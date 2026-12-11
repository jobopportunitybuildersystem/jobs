# SPDX-License-Identifier: AGPL-3.0-or-later
"""Email: recognising replies, matching jobs, reading a (fake) mailbox, stage changes with Undo, follow-ups."""

import json
import os
from datetime import date, timedelta
from email.message import EmailMessage

import pytest
from test_ai import app_client  # noqa: F401  (fixture)

from jobs_core import mail, store
from jobs_core.db import Database


def msg(frm, subject, text, day="Mon, 23 Nov 2026 10:00:00 +0000", mid=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"] = frm, "ana@example.com", subject, day
    m["Message-ID"] = mid or f"<{abs(hash(subject + frm))}@x>"
    m.set_content(text)
    return m.as_bytes()


class FakeImap:
    """Just enough IMAP: two folders, UIDs, BODY.PEEK fetches, APPEND."""

    def __init__(self, boxes):
        self.boxes, self.selected, self.appended, self.fetched = boxes, None, [], []

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"',
                      b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"']

    def select(self, folder, readonly=False):
        assert readonly, "mail must be opened read-only"
        self.selected = folder.strip('"')
        return "OK", [b"1"]

    def response(self, name):
        return name, [b"77"]

    def uid(self, cmd, *args):
        msgs = self.boxes.get(self.selected, {})
        if cmd == "SEARCH":
            crit = args[-1]
            low = int(crit.split()[1].split(":")[0]) if crit.startswith("UID") else 0
            return "OK", [" ".join(str(u) for u in sorted(msgs) if u >= low).encode()]
        uid, spec = int(args[0]), args[1]
        assert "PEEK" in spec, "never mark mail as read"
        self.fetched.append((self.selected, uid, spec))
        raw = msgs[uid]
        if "HEADER.FIELDS" in spec:
            raw = raw.split(b"\n\n", 1)[0] + b"\n\n"
        return "OK", [(b"1 (BODY[] {n})", raw), b")"]

    def append(self, folder, flags, when, data):
        self.appended.append((folder, flags, data))
        return "OK", [b"done"]

    def logout(self):
        pass


def _db(tmp_path):
    db = Database(tmp_path / "t.db", os.urandom(32))
    store.put_profile(db, {"name": "Ana Teste"})
    db.set("mail.account", json.dumps({"provider": "gmail", "address": "ana@example.com", "username": "ana@example.com",
                                       "password": "x", **mail.PROVIDERS["gmail"], "folder": ""}))
    apps = {}
    for company, stage in (("Minhotec", "applied"), ("Lusotech", "applied"), ("Acme Lda", "applied"), ("Acme Lda ", "saved")):
        a = store.create_application(db, {"company": company.strip(), "role": "SOC Analyst"}, stage="saved")
        if stage == "applied":
            store.set_stage(db, a["id"], "applied", "2026-11-10")
        apps.setdefault(company.strip(), a["id"])
    return db, apps


def test_recognise_and_match():
    rej = {"subject": "Candidatura", "body": "Olá Ana,\nInfelizmente decidimos avançar com outros candidatos.\nObrigado"}
    assert mail.recognise(rej) == ("rejection", "Infelizmente decidimos avançar com outros candidatos.")
    assert mail.recognise({"subject": "Next steps", "body": "We'd like to invite you to an interview next week."})[0] == "interview"
    assert mail.recognise({"subject": "Recebemos a sua candidatura", "body": ""})[0] == "received"
    assert mail.recognise({"subject": "Job offer", "body": "We'd like to invite you to sign. Interview feedback was great."})[0] == "offer"
    apps = [{"id": 1, "company": "Minhotec", "role": "SOC Analyst", "contact": ""},
            {"id": 2, "company": "Lusotech", "role": "", "contact": "Rita <rita@gmail.com>"},
            {"id": 3, "company": "Acme", "role": "", "contact": ""}, {"id": 4, "company": "Acme", "role": "", "contact": ""}]
    assert mail.match({"from_addr": "rh@recrutamento.minhotec.pt", "subject": "x", "body": ""}, apps) == (1, "sender")
    assert mail.match({"from_addr": "rita@gmail.com", "subject": "x", "body": ""}, apps) == (2, "contact")
    assert mail.match({"from_addr": "jobs-noreply@linkedin.com", "subject": "Your application to Minhotec was viewed",
                       "body": ""}, apps) == (1, "subject")       # a job site: by the subject, not by its domain
    assert mail.match({"from_addr": "hr@acme.com", "subject": "x", "body": ""}, apps) == (None, "tie")
    assert mail.match({"from_addr": "news@shop.pt", "subject": "Sale", "body": "50% off"}, apps) == (None, "")


def test_sync_reads_peek_keeps_job_mail_and_undoes(tmp_path):
    db, apps = _db(tmp_path)
    fake = FakeImap({"INBOX": {5: msg("RH Minhotec <rh@minhotec.pt>", "A sua candidatura", "Infelizmente não foi selecionada."),
                               6: msg("Shop <news@shop.pt>", "Black Friday", "Tudo a 50%")},
                     "[Gmail]/Spam": {9: msg("Talent <talent@lusotech.com>", "Interview", "We'd like to schedule an interview.")}})
    counts = mail.sync(db, connect=lambda acc: fake, today=date(2026, 11, 27))
    assert counts == {"read": 3, "kept": 2, "replies": 2, "leads": 0}
    assert store.get_application(db, apps["Minhotec"])["stage"] == "closed"
    assert store.get_application(db, apps["Lusotech"])["stage"] == "interview"
    kept = mail.listing(db)
    assert {e["subject"] for e in kept} == {"A sua candidatura", "Interview"} and any(e["spam"] for e in kept)
    assert db.row("SELECT count(*) AS n FROM emails WHERE subject = 'Black Friday'")["n"] == 0   # never stored
    rej = next(e for e in kept if e["kind"] == "rejection")
    # The automatic change stays on Home with Undo / OK (it was marked done, so the card never showed).
    assert {e["id"] for e in mail.listing(db, only_new=True)} >= {rej["id"]} and rej["action"]["stage"] == "closed"
    mail.undo(db, rej["id"])
    a = store.get_application(db, apps["Minhotec"])
    kinds = [r["kind"] for r in db.rows("SELECT kind FROM events WHERE application_id = ?", (apps["Minhotec"],))]
    assert a["stage"] == "applied" and kinds == ["applied"]                     # the rejection event is gone too
    # Nothing new: nothing read again
    assert mail.sync(db, connect=lambda acc: fake) == {"read": 0, "kept": 0, "replies": 0, "leads": 0}


def test_log_only_and_job_mail_mode(tmp_path):
    db, apps = _db(tmp_path)
    store.put_settings(db, {"preset_choices": {"replies": "log_only", "mailbox": "job_mail"}})
    fake = FakeImap({"INBOX": {1: msg("Talent <talent@lusotech.com>", "Interview", "Let's schedule an interview."),
                               2: msg("Mum <mum@example.com>", "Jantar", "Vens jantar domingo?")}, "[Gmail]/Spam": {}})
    mail.sync(db, connect=lambda acc: fake)
    assert store.get_application(db, apps["Lusotech"])["stage"] == "applied"          # only suggested
    e = mail.listing(db)[0]
    assert mail.proposal(db, db.row("SELECT * FROM emails WHERE id = ?", (e["id"],))) == {"stage": "interview", "close_reason": ""}
    assert not any(uid == 2 and "BODY.PEEK[]" in spec for _, uid, spec in fake.fetched)  # private mail: headers only
    mail.apply(db, e["id"])
    assert store.get_application(db, apps["Lusotech"])["stage"] == "interview"


def test_follow_up_draft_and_send(tmp_path):
    db, apps = _db(tmp_path)
    store.update_application(db, apps["Minhotec"], {"contact": "Rita Lopes <rita@minhotec.pt>"})
    f = mail.follow_up(db, apps["Minhotec"], "pt")
    assert f["to"] == "rita@minhotec.pt" and f["subject"] == "Seguimento da minha candidatura para SOC Analyst"
    assert f["body"].startswith("Caro(a) Rita Lopes,") and "a 10/11/2026" in f["body"] and f["body"].endswith("Ana Teste")
    fake = FakeImap({})
    assert mail.save_draft(db, f["to"], f["subject"], f["body"], connect=lambda acc: fake) == "[Gmail]/Drafts"
    assert b"Seguimento" in fake.appended[0][2] and fake.appended[0][1] == "(\\Draft)"
    sent = []

    class FakeSmtp:
        def send_message(self, m): sent.append(m)
        def quit(self): pass
    mail.send(db, f["to"], f["subject"], f["body"], connect=lambda acc: FakeSmtp())
    assert sent[0]["To"] == "rita@minhotec.pt"
    with pytest.raises(mail.MailError):
        mail.send(db, "not an address", "s", "b", connect=lambda acc: FakeSmtp())


def test_routes_and_silence(app_client):
    c = app_client
    r = c.put("/api/mail/account", json={"provider": "custom", "address": "ana@example.com", "password": "pw", "imap_host": "nope"})
    assert r.status_code == 400 and "server names" in r.json()["detail"]
    assert c.get("/api/mail").json()["account"] is None
    a = c.post("/api/applications", json={"company": "Minhotec", "role": "SOC Analyst"}).json()
    old = (date.today() - timedelta(days=25)).isoformat()
    c.post(f"/api/applications/{a['id']}/stage", json={"stage": "applied", "day": old})
    need = next(n for n in c.get("/api/dashboard").json()["needs_you"] if n["id"] == a["id"])
    assert need["kind"] == "silent" and need["suggest_close"] is True
    fu = c.get(f"/api/applications/{a['id']}/follow-up?lang=en").json()
    assert fu["subject"] == "Following up on my application for SOC Analyst" and fu["set_up"] is False



def test_common_offer_and_call_wording():
    """A Portuguese offer and an English "first call" weren't recognised."""
    assert mail.recognise({"subject": "Proposta – Analista SOC",
                           "body": "Temos o prazer de lhe fazer uma proposta para a função de Analista SOC."})[0] == "offer"
    assert mail.recognise({"subject": "Your application – SOC Analyst", "body": "We would like to have a first call with you "
                           "next week. Could you send two or three times that work for you?"})[0] == "interview"


def test_one_folder_needs_its_folder_and_ports_are_checked():
    base = {"provider": "custom", "address": "ana@example.com", "password": "pw", "imap_host": "imap.example.com",
            "smtp_host": "smtp.example.com"}
    with pytest.raises(mail.MailError, match="folder"):
        mail.clean_account(base, None, "one_folder")
    assert mail.clean_account({**base, "folder": "Jobs"}, None, "one_folder")["folder"] == "Jobs"
    with pytest.raises(mail.MailError, match="65535"):
        mail.clean_account({**base, "imap_port": 99999}, None)
