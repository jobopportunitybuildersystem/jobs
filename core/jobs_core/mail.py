# SPDX-License-Identifier: AGPL-3.0-or-later
"""Email: reads the user's mailbox (IMAP) to notice replies from companies, and saves or sends follow-ups.

Choices (spec + Tiago, 27 Nov 2026):
* IMAP + SMTP with an app password (Gmail and any IMAP mailbox). Outlook/Hotmail needs Microsoft sign-in:
  later. Mail is read with BODY.PEEK, so nothing is marked as read; nothing is ever deleted or moved.
* Mailbox access (preset line "mailbox"): one_folder = only the folder the user names; job_mail = inbox and
  spam, but a message's text is read only when its sender or subject points at a saved job; whole_inbox
  (default) = inbox and spam, every message's text checked against the saved jobs. Spam is included: replies
  often land there (Tiago). Only job-related messages are kept (encrypted); the rest is never stored.
* Recognising replies: code rules first (sender/company match, fixed words in EN and PT); unclear ones can go
  to the AI when the user asks (ai/mail_check.py).
* On a reply (preset line "replies"): auto_update = the job's stage changes, with Undo; log_only = a
  suggestion the user applies with one click.
* Sending (preset line "sending"): clipboard / draft (saved in the mailbox's Drafts) / send_after_approval.
* No reply: a follow-up is suggested after silence_days (7 by default), closing as "no reply" after
  close_days (21); the user confirms both (store.needs_you).
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import html
import imaplib
import json
import re
import smtplib
import ssl
import threading
import time
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

from . import fit, store

PRESETS = ["max_privacy", "balanced", "hands_off"]
PRESET_LINES = {"mailbox": ["one_folder", "whole_inbox", "whole_inbox"],
                "replies": ["log_only", "auto_update", "auto_update"],
                "sending": ["clipboard", "draft", "send_after_approval"]}
PROVIDERS = {"gmail": {"imap_host": "imap.gmail.com", "imap_port": 993, "smtp_host": "smtp.gmail.com", "smtp_port": 465,
                       "smtp_security": "ssl"}}
FIRST_SYNC_DAYS = 60
MAX_PER_SYNC = 400
MAX_BODY = 20_000
TIMEOUT = 30
# Job sites send notifications that name companies; they aren't replies from the company.
JOB_BOARDS = {"linkedin.com", "indeed.com", "indeedemail.com", "glassdoor.com", "net-empregos.com", "itjobs.pt",
              "sapo.pt", "jobs.pt", "expressoemprego.pt", "infojobs.net", "landing.jobs", "welcometothejungle.com"}

# Fixed words, by kind, in order of priority (an offer mail often also says "interview").
RULES = [
    ("offer", ["proposta de trabalho", "proposta de emprego", "oferta de emprego", "proposta contratual", "job offer",
               "offer letter", "pleased to offer", "we would like to offer", "gostaríamos de lhe propor", "temos o prazer de lhe propor",
               "fazer uma proposta", "fazer-lhe uma proposta", "proposta para a função", "proposta para o cargo",
               "proposta para a posição", "make you an offer", "extend an offer", "offer you the position"]),
    ("rejection", ["infelizmente", "não foi selecionad", "nao foi selecionad", "não vamos avançar", "nao vamos avancar",
                   "outros candidatos", "decidimos avançar com", "não reúne", "unfortunately", "not to move forward",
                   "not be moving forward", "other candidates", "not been successful", "regret to inform", "decided to pursue",
                   "position has been filled", "vaga já foi preenchida", "processo foi encerrado"]),
    ("interview", ["entrevista", "interview", "agendar uma conversa", "agendar uma chamada", "marcar uma conversa",
                   "schedule a call", "schedule a meeting", "videochamada", "next step in the process", "próxima fase",
                   "proxima fase", "speak with you", "falar consigo", "first call", "a call with you", "quick call",
                   "phone screen", "screening call", "intro call", "introductory call", "primeira conversa",
                   "uma chamada consigo", "conversa telefónica", "conversa telefonica"]),
    ("info", ["teste técnico", "teste tecnico", "technical test", "assessment", "questionário", "questionario",
              "please send", "could you send", "envie-nos", "enviar o seu", "documentos", "preencher o formulário",
              "fill in the form", "additional information", "mais informações", "references"]),
    ("received", ["recebemos a sua candidatura", "recebemos a tua candidatura", "candidatura foi recebida",
                  "thank you for applying", "thanks for applying", "we have received your application",
                  "received your application", "obrigado pela sua candidatura", "agradecemos a sua candidatura"]),
]
JOBBY = ["candidatura", "application", "applied", "vaga", "position", "recrutamento", "recruitment", "processo de seleção",
         "hiring", "currículo", "curriculum", " cv "]
FORWARD = {"saved": 0, "lead": 0, "applied": 1, "replied": 2, "interview": 3, "offer": 4}
KIND_STAGE = {"info": "replied", "interview": "interview", "offer": "offer"}


class MailError(Exception):
    """A problem the user should see, in plain words."""


# -- account ------------------------------------------------------------------------------------------

def account(db) -> dict | None:
    return json.loads(db.get("mail.account") or "null")


def public(acc: dict | None) -> dict | None:
    """The account without its password, for the UI."""
    if not acc:
        return None
    return {k: v for k, v in acc.items() if k != "password"} | {"has_password": bool(acc.get("password"))}


def clean_account(data: dict, old: dict | None, mailbox: str = "") -> dict:
    """mailbox: the "Mailbox access" choice; "one_folder" needs the folder's name (saving without
    one made every check fail with "The folder “” wasn't found")."""
    if not isinstance(data, dict):
        raise MailError("Fill in the mailbox details.")
    provider = data.get("provider") if data.get("provider") in ("gmail", "custom") else "custom"
    addr = str(data.get("address", "")).strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", addr):
        raise MailError("Write the full email address.")
    acc = {"provider": provider, "address": addr, "username": str(data.get("username") or addr).strip()[:200],
           "password": str(data.get("password") or (old or {}).get("password", "")).replace(" ", "") if provider == "gmail"
           else str(data.get("password") or (old or {}).get("password", "")),
           "folder": str(data.get("folder", "")).strip()[:200]}
    if not acc["password"]:
        raise MailError("Write the app password.")
    if mailbox == "one_folder" and not acc["folder"]:
        raise MailError("Write the folder to read: with \"One folder only\", the app reads that folder and nothing else.")
    if provider == "gmail":
        acc.update(PROVIDERS["gmail"])
    else:
        for k in ("imap_host", "smtp_host"):
            v = str(data.get(k, "")).strip()
            if not re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}", v):
                raise MailError("Write the mail server names (for example imap.example.com).")
            acc[k] = v
        try:
            acc["imap_port"], acc["smtp_port"] = int(data.get("imap_port") or 993), int(data.get("smtp_port") or 465)
        except (TypeError, ValueError):
            raise MailError("The ports must be numbers.") from None
        if not (0 < acc["imap_port"] < 65536 and 0 < acc["smtp_port"] < 65536):
            raise MailError("The ports must be between 1 and 65535 (usually 993 and 465).")
        acc["smtp_security"] = data.get("smtp_security") if data.get("smtp_security") in ("ssl", "starttls") else "ssl"
    return acc


def choices(db) -> dict:
    """The user's mail choices: their preset, with any per-line change from "Customise"."""
    s = store.get_settings(db)
    i = PRESETS.index(s.get("preset") or "balanced")
    out = {k: v[i] for k, v in PRESET_LINES.items()}
    out.update({k: v for k, v in (s.get("preset_choices") or {}).items() if k in PRESET_LINES})
    return out


# -- connections ----------------------------------------------------------------------------------------

def imap_connect(acc: dict) -> imaplib.IMAP4_SSL:
    try:
        m = imaplib.IMAP4_SSL(acc["imap_host"], acc["imap_port"], ssl_context=ssl.create_default_context(), timeout=TIMEOUT)
        m.login(acc["username"], acc["password"])
        return m
    except imaplib.IMAP4.error as exc:
        raise MailError("The mailbox refused the login: check the address and the app password. " + _short(exc)) from None
    except (OSError, ssl.SSLError) as exc:
        raise MailError("Couldn't reach the mail server: check the server name and your internet. " + _short(exc)) from None


def smtp_connect(acc: dict) -> smtplib.SMTP:
    ctx = ssl.create_default_context()
    try:
        if acc["smtp_security"] == "ssl":
            s = smtplib.SMTP_SSL(acc["smtp_host"], acc["smtp_port"], context=ctx, timeout=TIMEOUT)
        else:
            s = smtplib.SMTP(acc["smtp_host"], acc["smtp_port"], timeout=TIMEOUT)
            s.starttls(context=ctx)
        s.login(acc["username"], acc["password"])
        return s
    except smtplib.SMTPAuthenticationError as exc:
        raise MailError("The mail server refused the login for sending. " + _short(exc)) from None
    except (OSError, smtplib.SMTPException, ssl.SSLError) as exc:
        raise MailError("Couldn't reach the server for sending. " + _short(exc)) from None


def _short(exc) -> str:
    return str(exc)[:200]


def folders(m: imaplib.IMAP4_SSL) -> list[tuple[str, str]]:
    """(name as the server writes it, special use like \\Junk or \\Drafts or "")."""
    typ, data = m.list()
    out = []
    for raw in data or []:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        mt = re.match(r'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$', line)
        if mt:
            name = mt.group("name").strip()
            special = next((f for f in ("\\Junk", "\\Drafts", "\\All", "\\Sent", "\\Trash") if f.lower() in mt.group("flags").lower()), "")
            out.append((name, special))
    return out


def to_read(m: imaplib.IMAP4_SSL, acc: dict, mailbox: str) -> list[str]:
    names = folders(m)
    if mailbox == "one_folder":
        want = acc.get("folder") or ""
        if not want.strip('" '):   # the preset was switched to "One folder only" after the mailbox was saved
            raise MailError("Write the folder to read in Settings → Email: \"One folder only\" reads that folder and nothing else.")
        found = [n for n, _ in names if n.strip('"') == want.strip('"')]
        if not found:
            raise MailError(f"The folder “{want}” wasn't found in the mailbox.")
        return found
    junk = [n for n, sp in names if sp == "\\Junk"] or [n for n, _ in names if n.strip('"').lower() in ("spam", "junk", "lixo eletrónico")]
    return ["INBOX", *junk[:1]]


def test(acc: dict, mailbox: str = "") -> dict:
    """Logs in to both servers; says which folders will be read. With "One folder only", checks that
    the folder exists, and lists the folders' names so the user can pick the right one."""
    m = imap_connect(acc)
    try:
        names = folders(m)
        if mailbox == "one_folder":
            to_read(m, acc, mailbox)
    finally:
        m.logout()
    s = smtp_connect(acc)
    s.quit()
    return {"ok": True, "folders": len(names), "spam": next((n for n, sp in names if sp == "\\Junk"), ""),
            "drafts": next((n for n, sp in names if sp == "\\Drafts"), ""), "names": [n.strip('"') for n, _ in names][:40]}


# -- reading messages -----------------------------------------------------------------------------------

def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", raw)
    return html.unescape(re.sub(r"<[^>]+>", " ", raw))


def message_text(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, UnicodeDecodeError):
        text = part.get_payload(decode=True).decode("utf-8", "replace")
    if part.get_content_subtype() == "html":
        text = html_to_text(text)
    # Drop the quoted earlier messages ("> ..." lines and "On ... wrote:" / "Em ... escreveu:" onwards).
    text = re.split(r"\n(?:On .{0,200}wrote:|Em .{0,200}escreveu:|-----Original Message-----|De: .{0,200}\nEnviada?:)", text)[0]
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith(">")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(ln.rstrip() for ln in lines)).strip()[:MAX_BODY]


def parse(raw: bytes) -> dict:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, addr = email.utils.parseaddr(str(msg.get("From", "")))
    try:
        when = email.utils.parsedate_to_datetime(str(msg.get("Date"))).astimezone(timezone.utc)
    except (TypeError, ValueError):
        when = datetime.now(timezone.utc)
    return {"from_addr": addr.lower(), "from_name": name, "subject": str(msg.get("Subject", ""))[:300],
            "message_id": str(msg.get("Message-ID", ""))[:300], "received": when.isoformat(timespec="seconds"),
            "body": message_text(msg) if msg.is_multipart() or msg.get_content_maintype() == "text" else "",
            "links": links(msg) if _domain(addr) in JOB_BOARDS else []}


def links(msg) -> list[tuple[str, str, str]]:
    """(address, link text, the text right after the link) of an email's links: a job site's alert
    lists its jobs this way, the company and place often just after the title ("SOC Analyst"
    then "Lusotech · Porto"). With no HTML part, the plain text's addresses, each with the line
    before it as its text ("SOC Analyst - Lusotech - Porto" then the address)."""
    part = msg.get_body(preferencelist=("html",))
    if part is None:
        part = msg.get_body(preferencelist=("plain",))
        try:
            lines = part.get_content().splitlines() if part is not None else []
        except (LookupError, UnicodeDecodeError):
            return []
        out = []
        for i, line in enumerate(lines):
            for url in re.findall(r"https?://\S+", line):
                before = next((x.strip() for x in reversed(lines[:i]) if x.strip()), "") if line.strip() == url else line.replace(url, "").strip()
                out.append((url, before, ""))
        return out[:500]
    try:
        raw = part.get_content()
    except (LookupError, UnicodeDecodeError):
        return []
    out = []
    for m in re.finditer(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', raw, re.S | re.I):
        after = raw[m.end():m.end() + 600]
        after = re.split(r"<a\b|</p>|</td>|</li>|<br", after, maxsplit=1, flags=re.I)[0]   # up to the next link or block
        out.append((html.unescape(m.group(1)), re.sub(r"<[^>]+>", " ", m.group(2)), html.unescape(re.sub(r"<[^>]+>", " ", after))))
    return out[:500]


# -- matching and recognising -----------------------------------------------------------------------------

def _domain(addr: str) -> str:
    d = addr.rsplit("@", 1)[-1].lower()
    parts = d.split(".")
    # "rh.minhotec.pt" → "minhotec.pt"; "minhotec.com.pt" → "minhotec.com.pt"
    if len(parts) >= 3 and parts[-2] in ("com", "co", "org", "net", "gov", "edu"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _company_words(company: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", fit.plain(company)) if len(w) >= 3} - {"lda", "sa", "unipessoal", "group",
                                                                                         "grupo", "the", "and", "portugal", "ltd", "inc"}


def match(mail: dict, apps: list[dict]) -> tuple[int | None, str]:
    """The saved job this message is about, and why; None when it isn't clear (never a guess between two)."""
    sender, dom = mail["from_addr"], _domain(mail["from_addr"])
    board = dom in JOB_BOARDS
    head = fit.plain(mail["subject"] + " " + mail.get("from_name", ""))
    text = fit.plain(mail.get("body", ""))[:6000]
    scores: dict[int, tuple[int, str]] = {}
    for a in apps:
        s, why = 0, ""
        contact = (a.get("contact") or "").lower()
        if sender and sender in contact:
            s, why = 10, "contact"
        words = _company_words(a.get("company") or "")
        label = dom.split(".")[0]
        if not board and words and (label in words or any(len(w) >= 4 and w in label for w in words)):
            s, why = max(s, 8), why or "sender"
        name = fit.plain(a.get("company") or "")
        if len(name) >= 3 and re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", head):
            s, why = max(s, 6), why or "subject"
        elif len(name) >= 4 and re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", text):
            s, why = max(s, 4), why or "text"
        role = fit.plain(a.get("role") or "")
        if s and len(role) >= 4 and role in head:
            s += 1
        if s:
            scores[a["id"]] = (s, why)
    if not scores:
        return None, ""
    best = sorted(scores.items(), key=lambda kv: -kv[1][0])
    if len(best) > 1 and best[0][1][0] == best[1][1][0]:
        return None, "tie"  # two jobs at the same company: the user picks
    return best[0][0], best[0][1][1]


def recognise(mail: dict) -> tuple[str, str]:
    """(kind, the sentence that says so) by fixed words; ("", "") when no rule matches."""
    text = mail["subject"] + "\n" + mail.get("body", "")
    low = fit.plain(text)
    for kind, words in RULES:
        for w in words:
            i = low.find(fit.plain(w))
            if i >= 0:
                start = max(low.rfind("\n", 0, i), low.rfind(". ", 0, i)) + 1
                end = min([x for x in (low.find("\n", i), low.find(". ", i)) if x >= 0] or [len(low)])
                return kind, text[start:end + 1].strip()[:300]
    return "", ""


def jobby(mail: dict) -> bool:
    low = " " + fit.plain(mail["subject"] + " " + mail.get("body", "")[:3000]) + " "
    return any(fit.plain(w) in low for w in JOBBY)


# -- sync -------------------------------------------------------------------------------------------------

_LOCK = threading.Lock()
STATUS = {"state": "idle"}


def status(db) -> dict:
    return {**STATUS, "last": db.get("mail.last_sync") or "", "account": public(account(db)), "choices": choices(db)}


def sync(db, connect=imap_connect, today: date | None = None) -> dict:
    """Reads new messages, keeps the job-related ones, and acts on replies. Returns counts."""
    acc = account(db)
    if not acc:
        raise MailError("Set up your mailbox first.")
    if not _LOCK.acquire(blocking=False):
        raise MailError("Mail is already being checked.")
    STATUS.update(state="running", started=time.time())
    try:
        ch = choices(db)
        apps = [a for a in store.list_applications(db)]
        state = json.loads(db.get("mail.state") or "{}")
        counts = {"read": 0, "kept": 0, "replies": 0, "leads": 0}
        m = connect(acc)
        try:
            for folder in to_read(m, acc, ch["mailbox"]):
                counts_f = _sync_folder(db, m, folder, state, apps, ch, today)
                for k in counts:
                    counts[k] += counts_f[k]
        finally:
            try:
                m.logout()
            except (OSError, imaplib.IMAP4.error):
                pass
        db.set("mail.state", json.dumps(state))
        db.set("mail.last_sync", datetime.now().isoformat(timespec="seconds"))
        STATUS.update(state="done", counts=counts)
        return counts
    except MailError as exc:
        STATUS.update(state="error", error=str(exc))
        raise
    finally:
        _LOCK.release()


def _sync_folder(db, m, folder: str, state: dict, apps: list[dict], ch: dict, today) -> dict:
    counts = {"read": 0, "kept": 0, "replies": 0, "leads": 0}
    typ, _ = m.select(folder, readonly=True)
    if typ != "OK":
        return counts
    typ, data = m.response("UIDVALIDITY")
    validity = (data[0].decode() if data and data[0] else "")
    st = state.get(folder) or {}
    if st.get("validity") != validity:
        st = {"validity": validity, "last": 0}
    if st["last"]:
        typ, data = m.uid("SEARCH", None, f"UID {st['last'] + 1}:*")
    else:
        since = ((today or date.today()) - timedelta(days=FIRST_SYNC_DAYS)).strftime("%d-%b-%Y")
        typ, data = m.uid("SEARCH", None, f"SINCE {since}")
    uids = [int(x) for x in (data[0].split() if data and data[0] else []) if int(x) > st["last"]][-MAX_PER_SYNC:]
    for uid in uids:
        counts["read"] += 1
        st["last"] = max(st["last"], uid)
        if ch["mailbox"] == "job_mail":
            typ, hd = m.uid("FETCH", str(uid), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])")
            head = parse(_payload(hd))
            if (match(head, apps)[0] is None and not jobby(head) and not recognise(head)[0]
                    and _domain(head["from_addr"]) not in JOB_BOARDS):
                continue
        typ, msg = m.uid("FETCH", str(uid), "(BODY.PEEK[])")
        mail = parse(_payload(msg))
        if keep(db, folder, uid, mail, apps, ch):
            counts["kept"] += 1
            if mail.get("_reply"):
                counts["replies"] += 1
        counts["leads"] += mail.get("_leads", 0)
    state[folder] = st
    return counts


def _payload(data) -> bytes:
    for part in data or []:
        if isinstance(part, tuple) and len(part) >= 2:
            return part[1]
    return b""


def keep(db, folder: str, uid: int, mail: dict, apps: list[dict], ch: dict) -> bool:
    """Stores a job-related message and acts on it; ignores everything else (not stored)."""
    if db.row("SELECT id FROM emails WHERE message_id = ? AND message_id != ''", (mail["message_id"],)):
        return False  # the same message in two folders
    kind, quote = recognise(mail)
    if mail.get("links") and kind not in ("offer", "rejection", "interview", "info", "received"):
        from . import sources  # a job site's alert: its jobs become leads; the email itself isn't kept
        if sources.alert_jobs(mail["links"]):
            mail["_leads"] = sources.from_alert(db, mail["links"], mail["from_addr"])
            return False
    app_id, why = match(mail, apps)
    if app_id is None and not kind and why != "tie":
        return False
    if app_id is not None and not kind:
        kind = "unclear"
    eid = db.write("INSERT INTO emails (folder, uid, message_id, received, from_addr, from_name, subject, body, "
                   "application_id, kind, kind_by, quote, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new')",
                   (folder, uid, mail["message_id"], mail["received"], mail["from_addr"], mail["from_name"],
                    mail["subject"], mail["body"], app_id, kind, "code", quote))
    if app_id is not None and kind in ("info", "interview", "offer", "rejection"):
        mail["_reply"] = True
        if ch["replies"] == "auto_update":
            apply(db, eid)
    return True


def proposal(db, e: dict) -> dict | None:
    """The stage change a reply suggests: only forward, never undoing what the user did."""
    if not e["application_id"] or e["kind"] not in ("info", "interview", "offer", "rejection"):
        return None
    a = store.get_application(db, e["application_id"])
    if a["stage"] == "closed":
        return None
    if e["kind"] == "rejection":
        return {"stage": "closed", "close_reason": "rejected"}
    new = KIND_STAGE[e["kind"]]
    return {"stage": new, "close_reason": ""} if FORWARD.get(new, 0) > FORWARD.get(a["stage"], 0) else None


def apply(db, email_id: int) -> dict | None:
    """Changes the job's stage as the reply says, remembering how to undo it."""
    e = db.row("SELECT * FROM emails WHERE id = ?", (email_id,))
    p = proposal(db, e) if e else None
    if not p:
        db.write("UPDATE emails SET status = 'done' WHERE id = ?", (email_id,))
        return None
    before = store.get_application(db, e["application_id"])
    day = e["received"][:10]
    store.set_stage(db, e["application_id"], p["stage"], day, p["close_reason"])
    ev = db.row("SELECT max(id) AS id FROM events WHERE application_id = ?", (e["application_id"],))["id"]
    action = {"from_stage": before["stage"], "from_reason": before["close_reason"], "event_id": ev, **p}
    # 'moved': the card stays on Home with Undo / OK until the user presses OK (it said "with undo",
    # but marking it done hid the card at once, so there was nothing to undo with).
    db.write("UPDATE emails SET action = ?, status = 'moved' WHERE id = ?", (json.dumps(action), email_id))
    return action


def undo(db, email_id: int) -> dict:
    e = db.row("SELECT * FROM emails WHERE id = ?", (email_id,))
    if not e or not e["action"]:
        raise MailError("There's nothing to undo for this email.")
    act = json.loads(e["action"])
    store.restore_stage(db, e["application_id"], act["from_stage"], act["from_reason"], act.get("event_id"))
    db.write("UPDATE emails SET action = '', status = 'new' WHERE id = ?", (email_id,))
    return store.get_application(db, e["application_id"])


def set_email(db, email_id: int, application_id: int | None = None, kind: str | None = None, status_: str | None = None) -> dict:
    """The user's corrections: which job, what kind, or dismissed."""
    e = db.row("SELECT * FROM emails WHERE id = ?", (email_id,))
    if not e:
        raise KeyError(email_id)
    if application_id is not None:
        store.get_application(db, application_id)
        db.write("UPDATE emails SET application_id = ? WHERE id = ?", (application_id, email_id))
    if kind is not None:
        if kind not in ("interview", "rejection", "offer", "info", "received", "other"):
            raise MailError("Unknown kind.")
        db.write("UPDATE emails SET kind = ?, kind_by = 'user' WHERE id = ?", (kind, email_id))
    if status_ in ("done", "dismissed", "new"):
        db.write("UPDATE emails SET status = ? WHERE id = ?", (status_, email_id))
    return db.row("SELECT * FROM emails WHERE id = ?", (email_id,))


def listing(db, application_id: int | None = None, only_new: bool = False) -> list[dict]:
    sql = "SELECT id, folder, received, from_addr, from_name, subject, application_id, kind, kind_by, quote, action, status FROM emails"
    where, params = [], []
    if application_id is not None:
        where.append("application_id = ?"); params.append(application_id)
    if only_new:
        where.append("status IN ('new', 'moved')")
    rows = db.rows(sql + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY received DESC LIMIT 200", params)
    for r in rows:
        r["action"] = json.loads(r["action"]) if r["action"] else None
        r["spam"] = "spam" in r["folder"].lower() or "junk" in r["folder"].lower()
    return rows


def body(db, email_id: int) -> str:
    e = db.row("SELECT body FROM emails WHERE id = ?", (email_id,))
    if not e:
        raise KeyError(email_id)
    return e["body"]


# -- follow-ups ---------------------------------------------------------------------------------------

FOLLOW = {
    "en": ("Following up on my application for {role}",
           "{greeting}\n\nI applied for the {role} role at {company} on {day} and wanted to check whether there is any news. "
           "I'm still interested and happy to send anything else you need.\n\nBest regards,\n{name}"),
    "pt": ("Seguimento da minha candidatura para {role}",
           "{greeting}\n\nCandidatei-me à função de {role} na {company} a {day} e gostaria de saber se há novidades. "
           "Continuo interessado(a) e disponível para enviar o que precisarem.\n\nCom os melhores cumprimentos,\n{name}"),
}


def follow_up(db, application_id: int, lang: str) -> dict:
    a = store.get_application(db, application_id)
    profile = store.get_profile(db)
    applied = db.row("SELECT max(day) AS d FROM events WHERE application_id = ? AND kind = 'applied'", (application_id,))["d"] or ""
    contact = a["contact"] or ""
    to = next(iter(re.findall(r"[^@\s<>,;]+@[^@\s<>,;]+\.[A-Za-z]{2,}", contact)), "")
    if not to:
        last = db.row("SELECT from_addr FROM emails WHERE application_id = ? AND from_addr NOT LIKE '%noreply%' "
                      "AND from_addr NOT LIKE '%no-reply%' ORDER BY received DESC LIMIT 1", (application_id,))
        to = last["from_addr"] if last else ""
    name = re.sub(r"\S+@\S+", "", contact).strip(" <>,;") if contact else ""
    greeting = (f"Dear {name}," if lang == "en" else f"Caro(a) {name},") if name else (
        "Dear hiring team," if lang == "en" else "Caros responsáveis pelo recrutamento,")
    subject, text = FOLLOW[lang]
    role = a["role"] or ("the role" if lang == "en" else "a função")
    day = f"{applied[8:10]}/{applied[5:7]}/{applied[:4]}" if applied else ""
    text = text.format(greeting=greeting, role=role, company=a["company"] or "", day=day, name=profile.get("name", ""))
    if not day:
        text = text.replace(" on  and", " and").replace(" a  e", " e")
    return {"to": to, "subject": subject.format(role=role), "body": text}


def _message(acc: dict, to: str, subject: str, text: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = acc["address"], to, subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=acc["address"].rsplit("@", 1)[-1])
    msg.set_content(text)
    return msg


def save_draft(db, to: str, subject: str, text: str, connect=imap_connect) -> str:
    acc = account(db)
    if not acc:
        raise MailError("Set up your mailbox first.")
    m = connect(acc)
    try:
        drafts = next((n for n, sp in folders(m) if sp == "\\Drafts"), None)
        if not drafts:
            raise MailError("The mailbox has no Drafts folder the app can find.")
        msg = _message(acc, to, subject, text)
        typ, _ = m.append(drafts, "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise MailError("The mailbox didn't accept the draft.")
        return drafts.strip('"')
    finally:
        m.logout()


def send(db, to: str, subject: str, text: str, connect=smtp_connect) -> None:
    acc = account(db)
    if not acc:
        raise MailError("Set up your mailbox first.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", to or ""):
        raise MailError("Write who it goes to (an email address).")
    s = connect(acc)
    try:
        s.send_message(_message(acc, to, subject, text))
    finally:
        s.quit()
