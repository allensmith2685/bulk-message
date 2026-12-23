"""Bulk Message: run this file, and the app opens in your browser."""
import base64
import binascii
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import db
import importer
import sending
from importer import UserError

PORT = 8765
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}


def public_settings(con):
    s = db.settings(con)
    return {"mode": s["mode"], "address": s["address"], "username": s["username"],
            "delay": float(s["delay"]), "has_password": bool(s["password"])}


def home(con, body, query):
    classes = [dict(r) for r in con.execute(
        "SELECT c.id, c.name, c.last_upload, COUNT(s.id) students, "
        "(SELECT COUNT(*) FROM students u WHERE u.class_id=c.id AND u.undecided=1) undecided, "
        "COALESCE(SUM(NOT EXISTS (SELECT 1 FROM student_parents sp JOIN phones f USING (parent_id) WHERE sp.student_id=s.id)), 0) no_phone "
        "FROM classes c LEFT JOIN students s ON s.class_id=c.id AND s.active=1 AND s.id IS NOT NULL "
        "GROUP BY c.id ORDER BY c.name COLLATE NOCASE")]
    for c in classes:
        c["no_phone"] = c["no_phone"] if c["students"] else 0
    return {"classes": classes, "settings": public_settings(con)}


def create_class(con, body, query):
    return {"id": con.execute("INSERT INTO classes (name) VALUES (?)", (db.class_name(body.get("name", "")),)).lastrowid}


def rename_class(con, body, query, cid):
    con.execute("UPDATE classes SET name=? WHERE id=?", (db.class_name(body.get("name", "")), cid))


def remove_class(con, body, query, cid):
    if con.execute("SELECT 1 FROM batches WHERE class_id=? AND state='running'", (cid,)).fetchone():
        raise UserError("Texts are being sent for this class. Wait for that to finish.")
    db.delete_class(con, cid)


def show_class(con, body, query, cid):
    cls, mode = sending.load_class(con, cid), db.settings(con)["mode"]
    last = {r["student_id"]: dict(r) for r in con.execute(
        "SELECT m.student_id, m.body, m.grade, m.updated FROM messages m JOIN batches b ON b.id=m.batch_id "
        "WHERE b.class_id=? AND b.mode=? AND b.kind='grade' AND m.status='sent' ORDER BY m.id", (cid, mode))}
    for s in cls["students"]:
        sent = last.get(s["id"])
        old = re.search(r" has an? ([\d.]+%) in ", sent["body"]) if sent and not sent["grade"] else None
        s["last_sent"] = {"when": sent["updated"], "grade": sent["grade"] or (old[1] if old else ""), "same": sent["body"] == s["body"]} if sent else None
    done = con.execute("SELECT MAX(m.updated) at, COUNT(*) n FROM messages m JOIN batches b ON b.id=m.batch_id "
                       "WHERE b.class_id=? AND b.mode=? AND b.kind='custom' AND m.status='sent' AND m.body=?", (cid, mode, cls["custom"])).fetchone()
    return dict(cls, custom_sent={"when": done["at"], "count": done["n"]} if done["n"] else None, settings=public_settings(con), history=history(con, body, query, cid))


def save_checked(con, body, query, cid):
    con.execute("UPDATE students SET checked=0 WHERE class_id=?", (cid,))
    con.executemany("UPDATE students SET checked=1 WHERE class_id=? AND id=? AND active=1", [(cid, i) for i in ids(body)])


def add_student(con, body, query, cid):
    db.add_student(con, cid, *(body.get(k, "") for k in ("name", "grade", "parent", "phone")))


def not_while_sending(con):
    if con.execute("SELECT 1 FROM batches WHERE state='running'").fetchone():
        raise UserError("Texts are being sent. Wait for that to finish.")


def remove_student(con, body, query, sid):
    not_while_sending(con)
    db.remove_student(con, sid)


def upload(con, body, query, cid):
    """Preview a CSV with the best-guess (or chosen) columns. Saves only when commit is true."""
    cls = db.one(con, "SELECT csv_format, sections FROM classes WHERE id=?", cid)
    saved = cls["csv_format"]
    try:
        rows = importer.read_rows(base64.b64decode(body.get("data", ""), validate=True))
    except binascii.Error:
        raise UserError("That file didn't upload correctly. Try again.")
    header_row, mapping, changed, reused = body.get("header_row"), body.get("mapping"), False, False
    if header_row is None:
        found = importer.reuse_mapping(rows, json.loads(saved)) if saved else None
        reused, changed = bool(found), bool(saved and not found)
        header_row = found[0] if found else importer.guess_header_row(rows)
        mapping = found[1] if found else None
    if not isinstance(header_row, int) or not 0 <= header_row < len(rows):
        raise UserError("Pick which row has the column headings.")
    if mapping is None:
        mapping = importer.guess_mapping(rows[header_row])
    importer.check_mapping(rows, header_row, mapping)
    counts = importer.count_sections(rows, header_row, mapping)
    remembered = json.loads(cls["sections"] or "[]")
    # Asked once, on the first upload. Asked again only if none of the remembered sections are in the file.
    ask = len(counts) > 1 and not any(c in remembered for c in counts)
    wanted = body.get("sections") if isinstance(body.get("sections"), list) else remembered
    chosen = list(counts) if len(counts) == 1 else [c for c in counts if c in wanted]
    assignments = importer.find_assignments(rows, header_row, mapping)
    before = {r["key"] for r in con.execute("SELECT key FROM assignments WHERE class_id=?", (cid,))}
    active = con.execute("SELECT COUNT(*) FROM students WHERE class_id=? AND active=1", (cid,)).fetchone()[0]
    result = {"wrong_file": False, "matched": 0, "class_size": active, "rows": rows[:12], "headers": rows[header_row], "header_row": header_row, "mapping": mapping,
              "changed": changed, "reused": reused, "students": [], "warnings": [], "missing": [], "error": None,
              "sections": [{"name": n, "count": c, "chosen": n in chosen} for n, c in counts.items()],
              "ask_sections": ask, "clears": db.will_clear(con, cid)}
    try:
        if len(counts) > 1 and not chosen:
            raise UserError("This file has more than one section. Choose the ones that belong in this class.")
        students, warnings = importer.parse_students(rows, header_row, mapping, chosen)
        here = {a["key"] for a in assignments}
        if before and here and not here & before:
            warnings.insert(0, "None of the assignments from the last file are in this one. That's normal for a new quarter. Otherwise, check that this file is for this class.")
        pairs, missing, more = db.match_students(con, cid, students)
        wrong_file = len(missing) >= 3 and len(missing) > active / 4
        if wrong_file and body.get("commit") and not body.get("right_file"):
            raise UserError("Many students in this class aren't in this file. Confirm that it's the right file.")
    except UserError as e:
        if body.get("commit"):
            raise
        return dict(result, error=str(e))
    if body.get("commit"):
        if con.execute("SELECT 1 FROM batches WHERE class_id=? AND state='running'", (cid,)).fetchone():
            raise UserError("Texts are being sent for this class. Wait for that to finish.")
        headers = {f: rows[header_row][c] for f, c in mapping.items()}
        blocked = db.import_students(con, cid, students, str(body.get("filename", "")), headers, assignments, chosen)
        return {"blocked": blocked, "count": len(students)}
    for s, (_, match) in zip(students, pairs):
        s["known"] = bool(match)
    return dict(result, wrong_file=wrong_file, matched=active - len(missing), students=students, warnings=warnings + more, missing=missing)


def list_parents(con, body, query):
    return [dict(r) for r in con.execute(
        "SELECT p.id, p.name, (SELECT group_concat(phone, ', ') FROM phones WHERE parent_id=p.id) phones, "
        "(SELECT group_concat(name, ', ') FROM (SELECT DISTINCT s.name FROM students s JOIN student_parents sp ON sp.student_id=s.id WHERE sp.parent_id=p.id)) students "
        "FROM parents p ORDER BY p.name COLLATE NOCASE")]


def add_parent(con, body, query, sid):
    db.add_parent(con, sid, body.get("parent_id"), body.get("name", ""), body.get("phones", []))


def rename_parent(con, body, query, pid):
    con.execute("UPDATE parents SET name=? WHERE id=?", (" ".join(str(body.get("name", "")).split())[:80], pid))


def remove_parent(con, body, query, sid, pid):
    (db.remove_parent_name if query.get("keep_phones") == ["1"] else db.unlink_parent)(con, sid, pid)


def save_custom(con, body, query, cid):
    con.execute("UPDATE classes SET custom=? WHERE id=?", (db.clean_text(body.get("text", "")), cid))


def ids(body):
    checked = body.get("checked", [])
    if not isinstance(checked, list) or not all(isinstance(i, int) for i in checked):
        raise UserError("Refresh the page and try again.")
    return checked


def save_settings(con, body, query):
    new = {k: str(body.get(k, "")).strip() for k in ("mode", "address", "username")}
    new["password"] = str(body.get("password") or "") or db.settings(con)["password"]
    if new["mode"] not in ("practice", "gateway"):
        raise UserError("Choose practice mode or real texts.")
    try:
        delay = float(body.get("delay", 3.5))
    except (TypeError, ValueError):
        raise UserError("Seconds between texts must be a number.")
    if not 2 <= delay <= 60:
        raise UserError("Seconds between texts must be from 2 to 60.")
    new["delay"] = str(delay)
    if new["mode"] == "gateway":
        sending.parse_address(new["address"])
        if not new["username"] or not new["password"]:
            raise UserError("Enter the username and password shown in the gateway app.")
    con.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)", new.items())
    return public_settings(con)


def check_phone(address):
    try:
        sending.GatewayPhone({"address": address, "username": "", "password": ""}).check()
    except sending.NotSent as e:
        raise UserError(f"{e} Check that the gateway app is running and that the computer is on the phone's hotspot or the same Wi-Fi.")
    return {"address": address}


def find_phone(con, body, query):
    address = sending.hotspot_address()
    if not address:
        raise UserError("This computer isn't connected to a network. Connect it to the phone's hotspot first.")
    return check_phone(address)


def history(con, body, query, cid):
    return [sending.batch(con, r["id"]) for r in con.execute(
        "SELECT id FROM batches WHERE class_id=? ORDER BY id DESC LIMIT 20", (cid,)).fetchall()]


ROUTES = [(m, re.compile(p + r"\Z"), f) for m, p, f in [
    ("GET", r"/api/home", home),
    ("POST", r"/api/classes", create_class),
    ("GET", r"/api/classes/(\d+)", show_class),
    ("POST", r"/api/classes/(\d+)", rename_class),
    ("DELETE", r"/api/classes/(\d+)", remove_class),
    ("POST", r"/api/classes/(\d+)/csv", upload),
    ("POST", r"/api/classes/(\d+)/checked", save_checked),
    ("POST", r"/api/classes/(\d+)/students", add_student),
    ("DELETE", r"/api/students/(\d+)", remove_student),
    ("POST", r"/api/students/(\d+)/grade", lambda con, b, q, sid: db.set_grade(con, sid, b.get("grade", ""))),
    ("POST", r"/api/students/(\d+)/missing", lambda con, b, q, sid: db.decide_missing(con, sid, b.get("choice"))),
    ("POST", r"/api/classes/(\d+)/plan", lambda con, b, q, cid: sending.plan(con, cid, ids(b), bool(b.get("skip_repeats", True)), b.get("kind", "grade"))),
    ("POST", r"/api/classes/(\d+)/cutoff", lambda con, b, q, cid: db.set_class_cutoff(con, cid, b.get("cutoff", ""))),
    ("POST", r"/api/classes/(\d+)/custom", save_custom),
    ("POST", r"/api/students/(\d+)/cutoff", lambda con, b, q, sid: db.set_student_cutoff(con, sid, b.get("cutoff", ""))),
    ("POST", r"/api/students/(\d+)/notes", lambda con, b, q, sid: db.set_notes(con, sid, b.get("text", ""))),
    ("POST", r"/api/students/(\d+)/text", lambda con, b, q, sid: sending.edit_text(con, sid, b.get("text", ""))),
    ("POST", r"/api/students/(\d+)/phones", lambda con, b, q, sid: db.add_student_phone(con, sid, b.get("phone", ""))),
    ("GET", r"/api/classes/(\d+)/history", history),
    ("GET", r"/api/parents", list_parents),
    ("POST", r"/api/students/(\d+)/parents", add_parent),
    ("DELETE", r"/api/students/(\d+)/parents/(\d+)", remove_parent),
    ("POST", r"/api/parents/(\d+)", rename_parent),
    ("POST", r"/api/parents/(\d+)/phones", lambda con, b, q, pid: db.add_phone(con, pid, b.get("phone", ""))),
    ("GET", r"/api/phones/(\d+)/elsewhere", lambda con, b, q, fid: db.phone_elsewhere(con, fid)),
    ("POST", r"/api/phones/(\d+)", lambda con, b, q, fid: db.change_phone(con, fid, b.get("phone", ""))),
    ("DELETE", r"/api/phones/(\d+)", lambda con, b, q, fid: db.delete_phone(con, fid, q.get("everywhere") == ["1"])),
    ("GET", r"/api/batches/(\d+)", lambda con, b, q, bid: sending.batch(con, bid)),
    ("POST", r"/api/stop", lambda con, b, q: sending.stop()),
    ("POST", r"/api/settings", save_settings),
    ("POST", r"/api/settings/test", lambda con, b, q: check_phone(b.get("address", ""))),
    ("POST", r"/api/settings/find", find_phone),
]]
SEND = re.compile(r"/api/classes/(\d+)/send\Z")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # keep student details out of the console

    def reply(self, code, data, kind="application/json", filename=None):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def handle_any(self):
        url = urlsplit(self.path)
        port = self.server.server_address[1]
        # Only this app's own page may talk to it, not other websites open in the browser.
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self.reply(403, {"error": "Not allowed."})
        if self.command == "GET" and url.path in FILES:
            name, kind = FILES[url.path]
            with open(os.path.join(STATIC, name), "rb") as f:
                return self.reply(200, f.read(), kind)
        if self.command == "GET" and url.path == "/api/backup":
            return self.reply(200, db.backup(), "application/octet-stream", time.strftime("bulk-message-backup-%Y-%m-%d.db"))
        if self.command != "GET" and self.headers.get("X-Bulk-Message") != "1":
            return self.reply(403, {"error": "Not allowed."})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > 15_000_000:
                self.close_connection = True
                return self.reply(400, {"error": "That file is too big."})
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
            send = SEND.match(url.path)
            if send and self.command == "POST":
                return self.reply(200, {"batch": sending.start(int(send[1]), ids(body), bool(body.get("skip_repeats", True)), body.get("digest"), body.get("kind", "grade"))})
            for method, pattern, action in ROUTES:
                match = pattern.match(url.path)
                if match and method == self.command:
                    with db.connect() as con:
                        result = action(con, body, parse_qs(url.query), *map(int, match.groups()))
                    return self.reply(200, result if result is not None else {})
            self.reply(404, {"error": "Not found."})
        except UserError as e:
            self.reply(400, {"error": str(e)})
        except (ValueError, sqlite3.IntegrityError):
            self.reply(400, {"error": "That didn't work. Refresh the page and try again."})

    do_GET = do_POST = do_DELETE = handle_any


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows this would allow two copies at once


def main():
    url = f"http://127.0.0.1:{PORT}"
    show = "--no-browser" not in sys.argv
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url + "/api/home", timeout=3).close()
        except OSError:
            sys.exit(f"Another program is using port {PORT}. Restart the computer and try again.")
        print("Bulk Message is already running. Opening it in your browser.")
        if show:
            webbrowser.open(url)
        return
    db.init()
    print(f"Bulk Message is running at {url}\nKeep this window open while you use it. Close it to quit.")
    if show:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
