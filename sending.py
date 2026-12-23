"""Decide who gets a text, then send them one at a time in the background."""
import base64
import hashlib
import http.client
import ipaddress
import json
import platform
import re
import subprocess
import threading
import time

import db
from importer import UserError

PRACTICE_DELAY = 0.25
CONFIRM_SECONDS = 60
POLL_SECONDS = 3
_lock = threading.Lock()
_stop = threading.Event()


class NotSent(Exception):
    """The text definitely did not go out."""


class Unclear(Exception):
    """The text may or may not have gone out. Never resend these automatically."""


class PracticePhone:
    """Pretends to be the phone. Nothing leaves the computer."""

    def send(self, phone, body):
        return "practice"

    def status(self, remote_id):
        return "sent", None


class GatewayPhone:
    """SMS Gateway for Android, running in local mode on the teacher's phone."""

    def __init__(self, settings):
        self.host, self.port = parse_address(settings["address"])
        login = f"{settings['username']}:{settings['password']}".encode()
        self.headers = {"Authorization": "Basic " + base64.b64encode(login).decode(), "Content-Type": "application/json"}

    def _request(self, method, path, body=None, headers=None):
        con = http.client.HTTPConnection(self.host, self.port, timeout=10)
        try:
            try:
                con.connect()
            except OSError:
                raise NotSent("Couldn't reach the phone.")
            try:
                con.request(method, path, json.dumps(body) if body is not None else None, headers or {})
                response = con.getresponse()
                return response.status, response.read()
            except (OSError, http.client.HTTPException):
                raise Unclear("The phone stopped responding, so this text may or may not have been sent.")
        finally:
            con.close()

    def check(self):
        try:
            code, raw = self._request("GET", "/health")
            if code == 200 and isinstance(json.loads(raw), dict):
                return
        except (Unclear, ValueError):
            pass
        raise NotSent("Something answered at that address, but it doesn't look like the gateway app.")

    def send(self, phone, body):
        code, raw = self._request("POST", "/message", {"textMessage": {"text": body}, "phoneNumbers": [phone]}, self.headers)
        if code == 401:
            raise NotSent("The phone rejected the username or password.")
        if 400 <= code < 500:
            raise NotSent(f"The phone refused this text (error {code}).")
        if code >= 300:
            raise Unclear(f"The phone reported a problem (error {code}), so this text may or may not have been sent.")
        try:
            return str(json.loads(raw).get("id") or "")
        except (ValueError, AttributeError):
            return ""

    def status(self, remote_id):
        if not re.fullmatch(r"[\w-]+", remote_id or ""):
            return None, None
        try:
            code, raw = self._request("GET", "/message/" + remote_id, headers=self.headers)
            state = json.loads(raw).get("state") if code == 200 else None
        except (NotSent, Unclear, ValueError, AttributeError):
            return None, None
        if state in ("Sent", "Delivered"):
            return "sent", None
        if state == "Failed":
            return "failed", "The phone couldn't send this text."
        return None, None


def parse_address(text):
    match = re.fullmatch(r"(?:http://)?(\d+\.\d+\.\d+\.\d+)(?::(\d{1,5}))?/?", str(text).strip())
    try:
        if match and ipaddress.ip_address(match[1]).is_private and 0 < int(match[2] or 8080) < 65536:
            return match[1], int(match[2] or 8080)
    except ValueError:
        pass
    raise UserError("Enter the local address shown in the gateway app, like 192.168.1.20:8080.")


def hotspot_address():
    """On a phone hotspot, the phone is this computer's 'router'. Return its address, if any."""
    windows = platform.system() == "Windows"
    command = ["route", "print", "-4", "0.0.0.0"] if windows else ["route", "-n", "get", "default"]
    pattern = r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)" if windows else r"gateway:\s*(\d+\.\d+\.\d+\.\d+)"
    try:
        out = subprocess.run(command, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(pattern, out, re.M)
    return match[1] + ":8080" if match else None


def make_phone(settings):
    return GatewayPhone(settings) if settings["mode"] == "gateway" else PracticePhone()


def message_text(student, percent, class_name, letter=None, notes=""):
    whole = percent.split(".")[0]
    article = "an" if whole.startswith("8") or whole in ("11", "18") else "a"
    grade = f"{percent}%"
    if letter:
        article, grade = "an" if letter[0] in "AEF" else "a", f"{letter} ({percent}%)"
    text = f"Your child {student} has {article} {grade} in {class_name}." + (f"\n\n{notes}" if notes else "")
    # Fancy dashes and quotes would make each text cost more, so use plain ones.
    return text.translate(db.PLAIN)


def load_class(con, class_id):
    """The class, with each student's automatic text and the one that would really be sent."""
    cls = db.get_class(con, class_id)
    for s in cls["students"]:
        s["auto"] = message_text(s["name"], s["percent"], cls["name"], s["letter"], s["note_text"]) if s["percent"] is not None else ""
        s["body"] = (s["edited"] or s["auto"]) if s["auto"] else ""
    return cls


def edit_text(con, student_id, text):
    """Save her version of one student's text. Clearing it, or typing the automatic text, goes back to automatic."""
    student = db.one(con, "SELECT class_id FROM students WHERE id=?", student_id)
    auto = next(s for s in load_class(con, student["class_id"])["students"] if s["id"] == student_id)["auto"]
    text = db.clean_text(text)
    if text in ("", auto):
        text = None
    con.execute("UPDATE students SET edited=?, edited_from=? WHERE id=?", (text, auto if text else None, student_id))


def plan(con, class_id, checked, skip_repeats, kind="grade"):
    """Work out exactly what would be sent, and who would be left out and why.
    kind 'grade': each checked student's own text. kind 'custom': one message to every parent in the class, checked or not."""
    if kind not in ("grade", "custom"):
        raise UserError("Refresh the page and try again.")
    custom = kind == "custom"
    cls = load_class(con, class_id)
    mode = db.settings(con)["mode"]
    checked = set(checked)
    already = {(r["phone"], r["body"]) for r in con.execute(
        "SELECT phone, body FROM messages m JOIN batches b ON b.id=m.batch_id "
        "WHERE b.mode=? AND m.status IN ('sent','unknown') AND m.updated>?", (mode, time.time() - 86400))}
    messages, skipped, repeats, had_custom = [], [], 0, set()
    for s in cls["students"] if cls["custom"] or not custom else []:
        phones = list(dict.fromkeys(f["phone"] for p in s["parents"] for f in p["phones"]))
        parents = ", ".join(p["name"] for p in s["parents"] if p["name"])
        reason = ("not in the latest CSV" if not s["active"] else "unchecked" if s["id"] not in checked and not custom
                  else "no parent" if not s["parents"] else "no phone number" if not phones
                  else "no grade" if s["percent"] is None and not custom else None)
        if reason:
            skipped.append({"id": s["id"], "name": s["name"], "reason": reason})
            continue
        body = cls["custom"] if custom else s["body"]
        grade = None if custom else f"{s['letter'] or ''} {s['percent']}%".strip()
        fresh = 0
        for phone in phones:
            if phone in had_custom:  # brothers and sisters: one announcement is enough
                fresh += 1
                continue
            if custom:
                had_custom.add(phone)
            if (phone, body) in already:
                repeats += 1
                if skip_repeats:
                    continue
            fresh += 1
            messages.append({"student_id": s["id"], "student": s["name"], "parent": parents, "phone": phone, "body": body, "grade": grade})
        if not fresh:
            skipped.append({"id": s["id"], "name": s["name"], "reason": "already got this text today"})
    digest = hashlib.sha256(json.dumps([mode, kind, messages], sort_keys=True).encode()).hexdigest()
    return {"messages": messages, "skipped": skipped, "repeats": repeats, "mode": mode, "kind": kind, "digest": digest}


def start(class_id, checked, skip_repeats, digest, kind="grade"):
    with _lock, db.connect() as con:
        if con.execute("SELECT 1 FROM batches WHERE state='running'").fetchone():
            raise UserError("Texts are already being sent. Wait for that to finish.")
        todo = plan(con, class_id, checked, skip_repeats, kind)
        if todo["digest"] != digest:
            raise UserError("Something changed since the preview. Please check the preview again.")
        if not todo["messages"]:
            raise UserError("There is nobody to text.")
        settings = db.settings(con)
        phone = make_phone(settings)
        batch_id = con.execute("INSERT INTO batches (class_id, mode, kind, state, skipped, created) VALUES (?,?,?,'running',?,?)",
                               (class_id, todo["mode"], kind, json.dumps(todo["skipped"]), time.time())).lastrowid
        con.executemany(
            "INSERT INTO messages (batch_id, student_id, student, parent, phone, body, grade, status, updated) VALUES (?,?,?,?,?,?,?,'queued',?)",
            [(batch_id, m["student_id"], m["student"], m["parent"], m["phone"], m["body"], m["grade"], time.time()) for m in todo["messages"]])
        _stop.clear()
    delay = PRACTICE_DELAY if todo["mode"] == "practice" else float(settings["delay"])
    threading.Thread(target=_run, args=(batch_id, phone, delay), daemon=True).start()
    return batch_id


def stop():
    _stop.set()


def _set(message_id, status, error=None, remote_id=None):
    with db.connect() as con:
        con.execute("UPDATE messages SET status=?, error=?, remote_id=COALESCE(?, remote_id), updated=? WHERE id=?",
                    (status, error, remote_id, time.time(), message_id))


def _run(batch_id, phone, delay):
    note = None
    try:
        note = _send_all(batch_id, phone, delay)
        _confirm(batch_id, phone)
    except Exception as e:  # keep the record honest even if something unexpected happens
        note = f"Sending stopped because of an unexpected problem ({type(e).__name__})."
    with db.connect() as con:
        con.execute("UPDATE messages SET status='unknown', error='The phone took this text but never confirmed it was sent.' "
                    "WHERE batch_id=? AND status IN ('sending','accepted')", (batch_id,))
        con.execute("UPDATE messages SET status='stopped', error='Sending stopped before this text.' WHERE batch_id=? AND status='queued'", (batch_id,))
        con.execute("UPDATE batches SET state='done', note=? WHERE id=?", (note, batch_id))


def _send_all(batch_id, phone, delay):
    with db.connect() as con:
        queue = con.execute("SELECT * FROM messages WHERE batch_id=? ORDER BY id", (batch_id,)).fetchall()
    if isinstance(phone, GatewayPhone):
        try:
            phone.check()
        except NotSent as e:
            return f"{e} No texts were sent."
    refused = 0
    for i, m in enumerate(queue):
        if i and _stop.wait(delay) or _stop.is_set():
            return "You stopped sending."
        _set(m["id"], "sending")
        try:
            _set(m["id"], "accepted", remote_id=phone.send(m["phone"], m["body"]))
            refused = 0
        except NotSent as e:
            _set(m["id"], "failed", str(e))
            refused += 1
            if "reach the phone" in str(e) or "password" in str(e) or refused == 3:
                return f"Sending stopped early. {e}"
        except Unclear as e:
            _set(m["id"], "unknown", str(e))
            return "Sending stopped early because the phone stopped responding properly."
    return None


def _confirm(batch_id, phone):
    deadline = time.time() + CONFIRM_SECONDS
    while True:
        with db.connect() as con:
            waiting = con.execute("SELECT id, remote_id FROM messages WHERE batch_id=? AND status='accepted'", (batch_id,)).fetchall()
        for m in waiting:
            status, error = phone.status(m["remote_id"])
            if status:
                _set(m["id"], status, error)
                deadline = time.time() + CONFIRM_SECONDS
            elif time.time() > deadline:
                return
        if not waiting or time.time() > deadline:
            return
        time.sleep(POLL_SECONDS)


def batch(con, batch_id):
    b = db.one(con, "SELECT * FROM batches WHERE id=?", batch_id)
    messages = [dict(r) for r in con.execute("SELECT student_id, student, parent, phone, body, status, error, updated FROM messages WHERE batch_id=? ORDER BY id", (batch_id,))]
    return dict(b, skipped=json.loads(b["skipped"]), messages=messages)
