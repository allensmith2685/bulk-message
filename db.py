"""All stored data: one SQLite file on this computer."""
import contextlib
import json
import os
import sqlite3
import tempfile
import time
from decimal import Decimal

from importer import SUFFIX, UserError, clean_name, name_key, normalize_phone, number, parse_percent

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "bulk-message.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS classes (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, csv_format TEXT, last_file TEXT, last_upload REAL);
CREATE TABLE IF NOT EXISTS students (
  id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES classes ON DELETE CASCADE,
  ext_id TEXT, name TEXT NOT NULL, percent TEXT, active INTEGER NOT NULL DEFAULT 1,
  is_new INTEGER NOT NULL DEFAULT 0, checked INTEGER NOT NULL DEFAULT 1,
  by_hand INTEGER NOT NULL DEFAULT 0, graded REAL, undecided INTEGER NOT NULL DEFAULT 0);
-- active=0: not in the latest CSV. undecided=1: she hasn't said what to do about it yet.
-- by_hand=1: the current grade was typed in, not read from a CSV.
CREATE TABLE IF NOT EXISTS parents (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS student_parents (
  student_id INTEGER NOT NULL REFERENCES students ON DELETE CASCADE,
  parent_id INTEGER NOT NULL REFERENCES parents ON DELETE CASCADE, PRIMARY KEY (student_id, parent_id));
CREATE TABLE IF NOT EXISTS phones (
  id INTEGER PRIMARY KEY, parent_id INTEGER NOT NULL REFERENCES parents ON DELETE CASCADE,
  phone TEXT NOT NULL, UNIQUE (parent_id, phone));
-- Deleted numbers a CSV must not bring back. student_id 0 means every student.
CREATE TABLE IF NOT EXISTS removed_phones (
  student_id INTEGER NOT NULL, phone TEXT NOT NULL, PRIMARY KEY (student_id, phone));
CREATE TABLE IF NOT EXISTS batches (
  id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES classes ON DELETE CASCADE,
  mode TEXT NOT NULL, state TEXT NOT NULL, note TEXT, skipped TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL REFERENCES batches ON DELETE CASCADE,
  student_id INTEGER, student TEXT NOT NULL, parent TEXT NOT NULL, phone TEXT NOT NULL, body TEXT NOT NULL,
  status TEXT NOT NULL, error TEXT, remote_id TEXT, updated REAL NOT NULL);
-- From the latest CSV. key is the full column heading.
CREATE TABLE IF NOT EXISTS assignments (
  id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES classes ON DELETE CASCADE,
  key TEXT NOT NULL, name TEXT NOT NULL);
-- blank=1: not graded yet. dropped=1: she deleted this line from one student's notes.
CREATE TABLE IF NOT EXISTS scores (
  student_id INTEGER NOT NULL REFERENCES students ON DELETE CASCADE,
  assignment_id INTEGER NOT NULL REFERENCES assignments ON DELETE CASCADE,
  percent TEXT NOT NULL, blank INTEGER NOT NULL, dropped INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (student_id, assignment_id));
"""
# Columns added since the first version, so older databases can be brought up to date.
ADDED = {
    "students": ("checked INTEGER NOT NULL DEFAULT 1", "by_hand INTEGER NOT NULL DEFAULT 0", "graded REAL",
                 "undecided INTEGER NOT NULL DEFAULT 0", "letter TEXT",
                 "notes TEXT NOT NULL DEFAULT ''",  # only what she typed; assignment lines are worked out
                 "edited TEXT", "edited_from TEXT",  # her version of the text, and the automatic one it replaced
                 "listed TEXT",  # the name as the CSV has it, "Last, First", for sorting
                 "low_cut TEXT"),  # NULL: use the class percent
    "classes": ("low_cut TEXT NOT NULL DEFAULT '80'", "custom TEXT NOT NULL DEFAULT ''", "sections TEXT"),
    "batches": ("kind TEXT NOT NULL DEFAULT 'grade'",),
    "messages": ("grade TEXT",),
}
PLAIN = str.maketrans({"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "…": "...", "\u00a0": " "})


@contextlib.contextmanager
def connect():
    con = sqlite3.connect(PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with connect() as con:
        con.executescript(SCHEMA)
        for table, columns in ADDED.items():
            have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
            for column in columns:
                if column.split()[0] not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
                    if column.startswith("sections"):  # remembered columns from before letters and sections existed
                        con.execute("UPDATE classes SET csv_format=NULL")
        if con.execute("PRAGMA user_version").fetchone()[0] < 1:  # remembered columns still point at the final score
            con.execute("UPDATE classes SET csv_format=NULL")
            con.execute("PRAGMA user_version=1")
        # If the app was closed in the middle of sending, be honest about what happened.
        con.execute("UPDATE messages SET status='unknown', error='The app closed before this was confirmed.' "
                    "WHERE status IN ('sending','accepted')")
        con.execute("UPDATE messages SET status='stopped', error='The app closed before this was sent.' WHERE status='queued'")
        con.execute("UPDATE batches SET state='done', note='The app was closed while sending.' WHERE state='running'")


def backup():
    """A copy of everything except the phone app's password, which shouldn't travel in a file."""
    with tempfile.TemporaryDirectory() as folder:
        copy = sqlite3.connect(os.path.join(folder, "copy.db"))
        try:
            with connect() as con:
                con.backup(copy)
            with copy:
                copy.execute("DELETE FROM settings WHERE key='password'")
            copy.execute("VACUUM")  # otherwise the password would still be readable in the file
        finally:
            copy.close()
        with open(os.path.join(folder, "copy.db"), "rb") as f:
            return f.read()


def one(con, sql, *args):
    row = con.execute(sql, args).fetchone()
    if row is None:
        raise UserError("That item no longer exists. Refresh the page.")
    return row


def class_name(name):
    name = " ".join(str(name).split())
    if not name:
        raise UserError("Enter a class name.")
    return name[:80]


def last_first(student):
    """Sort key: last name, then first. Uses the CSV's own "Last, First" when there is one."""
    listed = student["listed"] or ""
    if "," in listed:
        last, first = listed.split(",", 1)
    else:
        words = student["name"].split()
        end = len(words) - 1 if len(words) > 2 and SUFFIX.match(words[-1]) else len(words)
        last, first = words[end - 1], " ".join(words[:end - 1])
    return name_key(last), name_key(first), student["id"]


def get_class(con, class_id):
    cls = one(con, "SELECT id, name, last_file, last_upload, low_cut, custom FROM classes WHERE id=?", class_id)
    students = [dict(r, parents=[]) for r in con.execute(
        "SELECT * FROM students WHERE class_id=?", (class_id,))]
    students.sort(key=last_first)
    by_id = {s["id"]: s for s in students}
    parents = {}
    for r in con.execute(
            "SELECT sp.student_id, p.id, p.name, "
            "(SELECT COUNT(*) FROM student_parents x WHERE x.parent_id=p.id) links "
            "FROM student_parents sp JOIN parents p ON p.id=sp.parent_id "
            "JOIN students s ON s.id=sp.student_id WHERE s.class_id=? ORDER BY p.id", (class_id,)):
        p = parents.setdefault(r["id"], {"id": r["id"], "name": r["name"], "links": r["links"], "phones": []})
        by_id[r["student_id"]]["parents"].append(p)
    for r in con.execute("SELECT * FROM phones ORDER BY id"):
        if r["parent_id"] in parents:
            parents[r["parent_id"]]["phones"].append({"id": r["id"], "phone": r["phone"]})
    for s in students:
        s["low"] = []
    for r in con.execute("SELECT s.*, a.name FROM scores s JOIN assignments a ON a.id=s.assignment_id "
                         "WHERE a.class_id=? AND s.blank=0 AND s.dropped=0 ORDER BY a.id", (class_id,)):
        s = by_id[r["student_id"]]
        if Decimal(r["percent"]) < Decimal(s["low_cut"] or cls["low_cut"]):
            s["low"].append(low_line(r))
    for s in students:
        s["note_text"] = "\n\n".join(filter(None, ["\n".join(s["low"]), s["notes"]]))
    return dict(cls, students=students)


def low_line(r):
    return f"{r['name']} is currently at {r['percent']}%".translate(PLAIN)


def clean_text(text):
    lines = [line.rstrip() for line in str(text).translate(PLAIN).replace("\r\n", "\n").split("\n")]
    text = "\n".join(lines).strip()
    if len(text) > 3000:
        raise UserError("That is too long to text. Keep it under 3000 characters.")
    return text


def set_notes(con, student_id, text):
    """The notes box holds assignment lines and her own words. Deleting or rewording a line drops the automatic one."""
    one(con, "SELECT id FROM students WHERE id=?", student_id)
    cls = get_class(con, one(con, "SELECT class_id FROM students WHERE id=?", student_id)["class_id"])
    student = next(s for s in cls["students"] if s["id"] == student_id)
    shown, waiting = student["low"], {}
    for r in con.execute("SELECT s.*, a.name FROM scores s JOIN assignments a ON a.id=s.assignment_id "
                         "WHERE s.student_id=? AND s.blank=0 ORDER BY s.dropped, a.id", (student_id,)):
        if Decimal(r["percent"]) < Decimal(student["low_cut"] or cls["low_cut"]):
            waiting.setdefault(low_line(r), []).append(r["assignment_id"])
    own, kept = [], []
    for line in clean_text(text).split("\n"):
        if waiting.get(line.strip()):
            kept.append(line.strip())
            con.execute("UPDATE scores SET dropped=0 WHERE student_id=? AND assignment_id=?", (student_id, waiting[line.strip()].pop(0)))
        elif line or own and own[-1]:
            own.append(line)
    for line in shown:
        if line in kept:
            kept.remove(line)
        elif waiting.get(line):
            con.execute("UPDATE scores SET dropped=1 WHERE student_id=? AND assignment_id=?", (student_id, waiting[line].pop(0)))
    con.execute("UPDATE students SET notes=? WHERE id=?", ("\n".join(own).strip(), student_id))


def cutoff(text):
    value = number(str(text).strip().rstrip("%").strip())
    if value is None or not 0 <= value <= 100:
        raise UserError("Type a percent from 0 to 100.")
    return f"{value:f}"


def set_class_cutoff(con, class_id, text):
    con.execute("UPDATE classes SET low_cut=? WHERE id=?", (cutoff(text), class_id))


def set_student_cutoff(con, student_id, text):
    con.execute("UPDATE students SET low_cut=? WHERE id=?", (cutoff(text) if str(text).strip() else None, student_id))


def will_clear(con, class_id):
    """What a new CSV would wipe, so the page can warn her first."""
    def names(which):
        rows = con.execute(f"SELECT * FROM students WHERE class_id=? AND {which}", (class_id,)).fetchall()
        return [s["name"] for s in sorted(rows, key=last_first)]
    return {"custom": one(con, "SELECT custom FROM classes WHERE id=?", class_id)["custom"], "notes": names("notes<>''"),
            "edited": names("edited IS NOT NULL"), "grades": names("by_hand=1 AND active=1 AND percent IS NOT NULL")}


def match_students(con, class_id, rows):
    """Pair each CSV row with the student already stored, so contacts stay with the right child."""
    existing = [dict(r) for r in con.execute("SELECT * FROM students WHERE class_id=?", (class_id,))]
    pairs, warnings, used = [], [], set()
    for row in rows:
        same_name = [e for e in existing if name_key(e["name"]) == name_key(row["name"])]
        if row["ext_id"]:
            hits = [e for e in existing if e["ext_id"] == row["ext_id"]]
            if hits and name_key(hits[0]["name"]) != name_key(row["name"]):
                warnings.append(f"{hits[0]['name']} is now called {row['name']} (same student ID). Check that this is the same child.")
            hits = hits or [e for e in same_name if not e["ext_id"]]
        else:
            hits = same_name
        if len(hits) > 1:
            raise UserError(f"There is more than one {row['name']} in this class. Make the names different in the file so their grades don't get mixed up.")
        match = hits[0] if hits else None
        if match and match["id"] in used:
            raise UserError(f"Two rows in the file match {match['name']}. Check the file for a repeated student.")
        if match:
            used.add(match["id"])
        pairs.append((row, match))
    # Students already missing from an earlier upload aren't news.
    missing = [e["name"] for e in existing if e["id"] not in used and e["active"]]
    return pairs, missing, warnings


def import_students(con, class_id, rows, filename, saved_format, assignments=(), sections=None):
    pairs, _, _ = match_students(con, class_id, rows)
    # Everything written about the old grades goes. Past texts stay in the sending history.
    con.execute("UPDATE students SET notes='', edited=NULL, edited_from=NULL WHERE class_id=?", (class_id,))
    con.execute("DELETE FROM assignments WHERE class_id=?", (class_id,))
    columns = {a["key"]: con.execute("INSERT INTO assignments (class_id, key, name) VALUES (?,?,?)",
                                     (class_id, a["key"], a["name"])).lastrowid for a in assignments}
    first_upload = not con.execute("SELECT 1 FROM students WHERE class_id=?", (class_id,)).fetchone()
    con.execute("UPDATE students SET undecided=1 WHERE class_id=? AND active=1", (class_id,))
    con.execute("UPDATE students SET active=0, is_new=0, checked=0 WHERE class_id=?", (class_id,))
    blocked = 0
    for row, match in pairs:
        if match:
            sid = match["id"]
            con.execute("UPDATE students SET name=?, listed=?, percent=?, letter=?, active=1, checked=1, undecided=0, by_hand=0, graded=?, "
                        "ext_id=COALESCE(?, ext_id) WHERE id=?", (row["name"], row["listed"], row["percent"], row["letter"], time.time(), row["ext_id"], sid))
        else:
            sid = con.execute("INSERT INTO students (class_id, ext_id, name, listed, percent, letter, is_new, graded) VALUES (?,?,?,?,?,?,?,?)",
                              (class_id, row["ext_id"], row["name"], row["listed"], row["percent"], row["letter"], int(not first_upload), time.time())).lastrowid
        con.executemany("INSERT INTO scores (student_id, assignment_id, percent, blank) VALUES (?,?,?,?)",
                        [(sid, columns[k], v["percent"], v["blank"]) for k, v in row["scores"].items()])
        blocked += fill_contacts(con, sid, row)
    con.execute("UPDATE classes SET custom='', sections=?, csv_format=?, last_file=?, last_upload=? WHERE id=?",
                (json.dumps(sections) if sections else None, json.dumps(saved_format), filename[:200], time.time(), class_id))
    return blocked


def fill_contacts(con, sid, row):
    """Use parent details from the CSV only where the teacher has none. Returns numbers skipped."""
    parents = con.execute("SELECT p.* FROM parents p JOIN student_parents sp ON sp.parent_id=p.id WHERE sp.student_id=?", (sid,)).fetchall()
    has_phone = con.execute("SELECT 1 FROM phones JOIN student_parents USING (parent_id) WHERE student_id=?", (sid,)).fetchone()
    if has_phone:
        return 0
    allowed = [p for p in row["phones"] if not con.execute(
        "SELECT 1 FROM removed_phones WHERE phone=? AND student_id IN (0,?)", (p, sid)).fetchone()]
    skipped = len(row["phones"]) - len(allowed)
    if parents:
        same = [p for p in parents if name_key(p["name"]) == name_key(row["parent"])]
        if not allowed or not same:
            return skipped
        pid = same[0]["id"]
    else:
        if not allowed and (not row["parent"] or skipped):
            return skipped
        shared = con.execute("SELECT p.id FROM parents p JOIN phones f ON f.parent_id=p.id WHERE f.phone=? AND p.name=? COLLATE NOCASE AND p.name<>''",
                             (allowed[0], row["parent"])).fetchone() if allowed else None
        pid = shared["id"] if shared else con.execute("INSERT INTO parents (name) VALUES (?)", (row["parent"],)).lastrowid
        con.execute("INSERT INTO student_parents VALUES (?,?)", (sid, pid))
        if shared:
            return skipped
    for phone in allowed:
        con.execute("INSERT OR IGNORE INTO phones (parent_id, phone) VALUES (?,?)", (pid, phone))
    return skipped


def typed_percent(text):
    text = str(text).strip()
    percent = parse_percent(text)
    if text and (percent is None or float(percent) > 200):
        raise UserError(f'"{text}" isn\'t a percentage. Type a number like 85.4.')
    return percent


def add_student(con, class_id, name, grade, parent, phone):
    one(con, "SELECT id FROM classes WHERE id=?", class_id)
    name = clean_name(str(name))[:80]
    if not name:
        raise UserError("Enter the student's name.")
    if any(name_key(r["name"]) == name_key(name) for r in con.execute("SELECT name FROM students WHERE class_id=?", (class_id,))):
        raise UserError(f"{name} is already in this class. If this is a different child, add a middle initial.")
    sid = con.execute("INSERT INTO students (class_id, name, percent, by_hand, graded) VALUES (?,?,?,1,?)",
                      (class_id, name, typed_percent(grade), time.time())).lastrowid
    if str(parent).strip() or str(phone).strip():
        add_parent(con, sid, None, parent, [phone])


def set_grade(con, student_id, text):
    one(con, "SELECT id FROM students WHERE id=?", student_id)
    percent = typed_percent(text)
    con.execute("UPDATE students SET percent=?, letter=NULL, by_hand=1, graded=? WHERE id=?", (percent, time.time(), student_id))
    if percent is not None:  # a fresh grade answers "what about this missing student?"
        con.execute("UPDATE students SET active=1, checked=1, undecided=0 WHERE id=? AND active=0", (student_id,))


def decide_missing(con, student_id, choice):
    student = one(con, "SELECT * FROM students WHERE id=?", student_id)
    if choice == "keep":
        con.execute("UPDATE students SET undecided=0, checked=0 WHERE id=?", (student_id,))
    elif choice == "use old grade" and student["percent"] is not None:
        con.execute("UPDATE students SET undecided=0, active=1, checked=1 WHERE id=?", (student_id,))
    else:
        raise UserError("There is no old grade to use. Type one in.")


def remove_student(con, student_id):
    con.execute("DELETE FROM removed_phones WHERE student_id=?", (student_id,))
    con.execute("DELETE FROM students WHERE id=?", (student_id,))
    drop_unlinked_parents(con)


def linked_students(con, parent_id):
    return [r[0] for r in con.execute("SELECT student_id FROM student_parents WHERE parent_id=?", (parent_id,))]


def add_phone(con, parent_id, text):
    phone = normalize_phone(str(text))
    if not phone:
        raise UserError(f'"{text}" isn\'t a valid phone number. Use 10 digits, like 555-555-0101.')
    one(con, "SELECT id FROM parents WHERE id=?", parent_id)
    # Typing a number by hand is the way to bring back one that was deleted.
    con.execute("DELETE FROM removed_phones WHERE phone=? AND student_id=0", (phone,))
    for sid in linked_students(con, parent_id):
        con.execute("DELETE FROM removed_phones WHERE phone=? AND student_id=?", (phone, sid))
    con.execute("INSERT OR IGNORE INTO phones (parent_id, phone) VALUES (?,?)", (parent_id, phone))


def change_phone(con, phone_id, text):
    old = one(con, "SELECT * FROM phones WHERE id=?", phone_id)
    if normalize_phone(str(text)) == old["phone"]:
        return
    add_phone(con, old["parent_id"], text)
    con.execute("DELETE FROM phones WHERE id=?", (phone_id,))
    for sid in linked_students(con, old["parent_id"]):
        con.execute("INSERT OR IGNORE INTO removed_phones VALUES (?,?)", (sid, old["phone"]))


def phone_elsewhere(con, phone_id):
    """Other students who would still be texted at this number after deleting it here."""
    row = one(con, "SELECT * FROM phones WHERE id=?", phone_id)
    return [f"{r['name']} ({r['cls']})" for r in con.execute(
        "SELECT DISTINCT s.name, c.name cls FROM phones f JOIN student_parents sp ON sp.parent_id=f.parent_id "
        "JOIN students s ON s.id=sp.student_id JOIN classes c ON c.id=s.class_id WHERE f.phone=? AND f.parent_id<>?",
        (row["phone"], row["parent_id"]))]


def delete_phone(con, phone_id, everywhere):
    row = one(con, "SELECT * FROM phones WHERE id=?", phone_id)
    con.execute("INSERT OR IGNORE INTO removed_phones VALUES (0,?)", (row["phone"],))
    if everywhere:
        con.execute("DELETE FROM phones WHERE phone=?", (row["phone"],))
    else:
        con.execute("DELETE FROM phones WHERE id=?", (phone_id,))


def add_parent(con, student_id, parent_id, name, phones):
    one(con, "SELECT id FROM students WHERE id=?", student_id)
    if parent_id:
        one(con, "SELECT id FROM parents WHERE id=?", parent_id)
        con.execute("INSERT OR IGNORE INTO student_parents VALUES (?,?)", (student_id, parent_id))
        return
    name = " ".join(str(name).split())[:80]
    phones = [p for p in phones if str(p).strip()]
    if not name and not phones:
        raise UserError("Enter a parent name, a phone number, or both.")
    unnamed = own_parent(con, student_id, "AND p.name=''")
    if name and not phones and unnamed:  # numbers were typed first; this is their name
        con.execute("UPDATE parents SET name=? WHERE id=?", (name, unnamed))
        return
    pid = con.execute("INSERT INTO parents (name) VALUES (?)", (name,)).lastrowid
    con.execute("INSERT INTO student_parents VALUES (?,?)", (student_id, pid))
    for phone in phones:
        add_phone(con, pid, phone)


def own_parent(con, student_id, extra=""):
    """A parent entry used by this student only, so changing it can't affect another family."""
    row = con.execute("SELECT p.id FROM parents p JOIN student_parents sp ON sp.parent_id=p.id WHERE sp.student_id=? AND "
                      f"(SELECT COUNT(*) FROM student_parents x WHERE x.parent_id=p.id)=1 {extra} ORDER BY p.id", (student_id,)).fetchone()
    return row["id"] if row else None


def add_student_phone(con, student_id, text):
    """Names and numbers are listed separately, so it doesn't matter which parent entry holds the number."""
    pid = own_parent(con, student_id)
    if pid:
        add_phone(con, pid, text)
    else:
        add_parent(con, student_id, None, "", [text])


def remove_parent_name(con, student_id, parent_id):
    """Take a name off a student but keep every phone number."""
    phones = [r["phone"] for r in con.execute("SELECT phone FROM phones WHERE parent_id=? ORDER BY id", (parent_id,))]
    con.execute("DELETE FROM student_parents WHERE student_id=? AND parent_id=?", (student_id, parent_id))
    for phone in phones:
        add_student_phone(con, student_id, phone)
    drop_unlinked_parents(con)


def unlink_parent(con, student_id, parent_id):
    for r in con.execute("SELECT phone FROM phones WHERE parent_id=?", (parent_id,)).fetchall():
        con.execute("INSERT OR IGNORE INTO removed_phones VALUES (?,?)", (student_id, r["phone"]))
    con.execute("DELETE FROM student_parents WHERE student_id=? AND parent_id=?", (student_id, parent_id))
    drop_unlinked_parents(con)


def delete_class(con, class_id):
    con.execute("DELETE FROM removed_phones WHERE student_id IN (SELECT id FROM students WHERE class_id=?)", (class_id,))
    con.execute("DELETE FROM classes WHERE id=?", (class_id,))
    drop_unlinked_parents(con)


def drop_unlinked_parents(con):
    con.execute("DELETE FROM parents WHERE id NOT IN (SELECT parent_id FROM student_parents)")


def settings(con):
    values = {"mode": "practice", "address": "", "username": "", "password": "", "delay": "3.5"}
    values.update((r["key"], r["value"]) for r in con.execute("SELECT * FROM settings"))
    return values
