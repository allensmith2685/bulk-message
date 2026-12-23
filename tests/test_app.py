"""Run from the project folder: python3 -m unittest discover tests"""
import base64
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import app, db, importer, sending  # noqa: E402

A, B, C = "+15555550101", "+15555550102", "+15555550103"


class FakePhone(BaseHTTPRequestHandler):
    sent, state, behaviour = [], "Sent", "ok"

    def log_message(self, *a): pass

    def out(self, code, data):
        self.send_response(code); self.end_headers(); self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        self.out(200, {"status": "pass"} if self.path == "/health" else {"state": FakePhone.state})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers["Authorization"] != "Basic " + base64.b64encode(b"u:p").decode():
            return self.out(401, {})
        FakePhone.sent.append((body["phoneNumbers"], body["textMessage"]["text"]))
        if FakePhone.behaviour == "hang up":
            return self.connection.close()
        self.out(202, {"id": f"m{len(FakePhone.sent)}", "state": "Pending"})


class AppTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup)
        db.PATH = os.path.join(self.dir.name, "data", "t.db")
        db.init()
        sending.PRACTICE_DELAY, sending.POLL_SECONDS, sending.CONFIRM_SECONDS = 0, .02, .3
        FakePhone.sent, FakePhone.state, FakePhone.behaviour = [], "Sent", "ok"
        self.server = self.serve(app.Server, app.Handler)
        self.cls = self.api("POST", "/api/classes", {"name": "Period 3 – Algebra"})["id"]

    def serve(self, kind, handler):
        s = kind(("127.0.0.1", 0), handler)
        threading.Thread(target=s.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        return s

    def api(self, method, path, body=None, expect=200, headers=None):
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        con.request(method, path, json.dumps(body) if body is not None else None, {"X-Bulk-Message": "1"} if headers is None else headers)
        r = con.getresponse(); data = json.loads(r.read()); con.close()
        self.assertEqual(r.status, expect, data)
        return data

    def csv(self, text, cls=None, expect=200, **kw):
        raw = text if isinstance(text, bytes) else text.encode()
        return self.api("POST", f"/api/classes/{cls or self.cls}/csv", dict({"data": base64.b64encode(raw).decode(), "filename": "g.csv", "commit": True}, **kw), expect)

    def students(self, cls=None):
        return {s["name"]: s for s in self.api("GET", f"/api/classes/{cls or self.cls}")["students"]}

    def phones(self, name, cls=None):
        return [f["phone"] for p in self.students(cls)[name]["parents"] for f in p["phones"]]

    def plan(self, checked=None, **kw):
        checked = checked if checked is not None else [s["id"] for s in self.api("GET", f"/api/classes/{self.cls}")["students"]]
        return checked, self.api("POST", f"/api/classes/{self.cls}/plan", dict(checked=checked, **kw))

    def send(self, **kw):
        checked, p = self.plan(**kw)
        b = self.api("POST", f"/api/classes/{self.cls}/send", dict(checked=checked, digest=p["digest"], **kw))["batch"]
        for _ in range(300):
            r = self.api("GET", f"/api/batches/{b}")
            if r["state"] == "done":
                return r
            time.sleep(.02)
        self.fail("never finished")

    def gateway(self, password="p", port=None):
        port = port or self.serve(ThreadingHTTPServer, FakePhone).server_port
        self.api("POST", "/api/settings", {"mode": "gateway", "address": f"127.0.0.1:{port}", "username": "u", "password": password, "delay": 2})
        with db.connect() as con:
            con.execute("UPDATE settings SET value='0' WHERE key='delay'")

    # --- import ---
    def test_sample_file(self):
        with open(os.path.join(ROOT, "sample-grades.csv"), "rb") as f:
            self.csv(f.read())
        s = self.students()
        self.assertEqual({n: x["percent"] for n, x in s.items()}, {"Ava Testperson": "94.2", "Ben Sampleton": "87", "Carla Example": "78.5", "Dev Placeholder": "91", "Ella Mockford": "65.4", "Finn Dummyson": None})
        _, p = self.plan()
        self.assertEqual([m["phone"] for m in p["messages"]], [C, B, A])  # by last name
        self.assertEqual(p["messages"][2]["body"], "Your child Ava Testperson has a 94.2% in Period 3 - Algebra.")
        self.assertIn("has an 87%", p["messages"][1]["body"])
        self.assertEqual({x["name"]: x["reason"] for x in p["skipped"]}, {"Dev Placeholder": "no phone number", "Ella Mockford": "no parent", "Finn Dummyson": "no grade"})

    def test_different_layout_and_remembered_columns(self):
        text = "Gradebook export\n\nLast Name;First Name;Student ID;Grade Level;Current Grade\nTest;Ann;7;9;B+ (87.25%)\nClass Average;;;;80%\n"
        r = self.csv(text, commit=False)
        self.assertEqual((r["header_row"], r["error"], [s["name"] for s in r["students"]]), (2, None, ["Ann Test"]))
        self.assertEqual(r["students"][0]["percent"], "87.25")
        self.csv(text)
        r = self.csv("Current Grade,Student ID,First Name,Last Name\n90,7,Ann,Test\n", commit=False)
        self.assertTrue(r["reused"]); self.assertTrue(r["students"][0]["known"])
        self.assertTrue(self.csv("Student,Score\nAnn Test,90\n", commit=False)["changed"])

    def test_percent(self):
        for text, want in {"87": "87", "87%": "87", "B+ (87%)": "87", "A- 91.0": "91.0", "A-91%": "91", "102.5 %": "102.5", "0": "0", "18/20": None, "18/20 (90%)": "90", "B+": None, "": None, "-5": None, "-5%": None, "80% 90%": None, "Period 3": None}.items():
            self.assertEqual(importer.parse_percent(text), want, text)

    def test_unsafe_files_are_refused(self):
        self.assertIn("two students named", self.csv("Student,Grade\nAnn Test,90\nTest, Ann,50\n".replace("Test, Ann", '"Test, Ann"'), expect=400)["error"])
        self.assertIn("Excel", self.csv(b"PK\x03\x04", expect=400)["error"])
        self.assertIn("percentage", self.csv("Student,Letter\nAnn,A\n", expect=400)["error"])
        self.assertEqual(self.students(), {})

    def test_same_names_with_ids_keep_their_own_contacts(self):
        self.csv(f"Student,ID,Grade,Parent Phone\nAnn Test,1,90,{A}\nAnn Test,2,50,{B}\n")
        self.csv("Student,ID,Grade\nAnn Test,2,55\nAnn Test,1,95\n", header_row=0, mapping={"name": 0, "id": 1, "grade": 2})
        got = {m["phone"]: m["body"] for m in self.plan()[1]["messages"]}
        self.assertIn("95%", got[A]); self.assertIn("55%", got[B])
        self.assertIn("more than one", self.csv("Student,Grade\nAnn Test,1\n", expect=400)["error"])

    # --- contacts ---
    def test_new_upload_keeps_contacts_and_flags_changes(self):
        self.csv(f"Student,Grade,Parent,Parent Phone\nAnn,90,Pat,{A}\nBob,80,Sam,{B}\n")
        self.csv(f"Student,Grade,Parent,Parent Phone\nAnn,91,Other,{C}\nCy,70,,\n")
        s = self.students()
        self.assertEqual(self.phones("Ann"), [A]); self.assertEqual(s["Ann"]["parents"][0]["name"], "Pat")
        self.assertEqual((s["Bob"]["active"], s["Cy"]["is_new"], s["Ann"]["is_new"]), (0, 1, 0))
        self.assertIn(("Bob", "not in the latest CSV"), [(x["name"], x["reason"]) for x in self.plan()[1]["skipped"]])

    def test_deleted_number_stays_deleted_until_typed_again(self):
        text = f"Student,Grade,Parent,Parent Phone\nAnn,90,Pat,{A}\n"
        self.csv(text)
        parent = self.students()["Ann"]["parents"][0]
        self.api("DELETE", f"/api/phones/{parent['phones'][0]['id']}")
        self.assertEqual(self.csv(text)["blocked"], 1)
        self.assertEqual(self.phones("Ann"), [])
        other = self.api("POST", "/api/classes", {"name": "Other"})["id"]
        self.csv(text, other)
        self.assertEqual(self.students(other)["Ann"]["parents"], [])
        self.api("POST", f"/api/parents/{parent['id']}/phones", {"phone": "555-555-0101"})
        self.assertEqual(self.phones("Ann"), [A])

    def test_delete_everywhere_and_remove_parent(self):
        self.csv(f"Student,Grade,Parent,Parent Phone\nAnn,90,Pat,{A}\nBob,80,Sam,{A}\n")
        f = self.students()["Ann"]["parents"][0]["phones"][0]["id"]
        self.assertEqual(len(self.api("GET", f"/api/phones/{f}/elsewhere")), 1)
        self.api("DELETE", f"/api/phones/{f}?everywhere=1")
        self.assertEqual(self.phones("Bob"), [])
        text = f"Student,Grade,Parent,Parent Phone\nCy,90,Lee,{B}\n"
        self.csv(text); s = self.students()["Cy"]
        self.api("DELETE", f"/api/students/{s['id']}/parents/{s['parents'][0]['id']}")
        self.csv(text)
        self.assertEqual(self.phones("Cy"), [])

    def test_many_numbers_none_and_sharing(self):
        self.csv("Student,Grade\nAnn,90\nBob,80\n")
        s = self.students()
        self.api("POST", f"/api/students/{s['Ann']['id']}/parents", {"name": "Pat", "phones": []})
        p = self.students()["Ann"]["parents"][0]["id"]
        for n in (A, B):
            self.api("POST", f"/api/parents/{p}/phones", {"phone": n})
        self.api("POST", f"/api/parents/{p}/phones", {"phone": "123"}, 400)
        self.api("POST", f"/api/students/{s['Bob']['id']}/parents", {"parent_id": p})
        self.assertEqual([(m["student"], m["phone"]) for m in self.plan()[1]["messages"]], [("Ann", A), ("Ann", B), ("Bob", A), ("Bob", B)])
        self.assertEqual({x["name"]: x["reason"] for x in self.plan([s["Ann"]["id"]])[1]["skipped"]}, {"Bob": "unchecked"})

    # --- students by hand, and students missing from a CSV ---
    def by_hand(self, name, grade="", expect=200, **kw):
        return self.api("POST", f"/api/classes/{self.cls}/students", dict(name=name, grade=grade, **kw), expect)

    def test_class_built_by_hand_then_csv(self):
        self.by_hand("Ann Test", "88.5", parent="Pat", phone="555-555-0101")
        self.by_hand("ann  test", "1", 400)
        self.by_hand("Bob", "eighty", 400); self.by_hand("Bob", "945", 400); self.by_hand("", "5", 400)
        self.by_hand("Cy", "80", 400, phone="12")
        self.assertEqual(list(self.students()), ["Ann Test"])
        self.assertIn("an 88.5%", self.plan()[1]["messages"][0]["body"])
        self.csv('Student,Grade\n"Test, Ann",91\nNew Kid,70\n')
        a = self.students()["Ann Test"]
        self.assertEqual((a["percent"], a["by_hand"]), ("91", 0)); self.assertEqual(self.phones("Ann Test"), [A])

    def test_missing_students_wait_for_a_choice(self):
        self.load(); self.by_hand("Deb", "60", phone=A)
        self.csv("Student,Grade\nAnn,91\nBob,81\n")
        s = self.students()
        for n in ("Cy", "Deb"):
            self.assertEqual((s[n]["active"], s[n]["checked"], s[n]["undecided"]), (0, 0, 1))
        everyone = [x["id"] for x in s.values()]
        self.api("POST", f"/api/classes/{self.cls}/checked", {"checked": everyone})
        self.assertEqual(self.students()["Cy"]["checked"], 0)
        self.assertEqual({m["student"] for m in self.plan(everyone)[1]["messages"]}, {"Ann", "Bob"})
        self.api("POST", f"/api/students/{s['Cy']['id']}/missing", {"choice": "keep"})
        self.assertEqual((self.students()["Cy"]["undecided"], self.students()["Cy"]["active"]), (0, 0))
        self.api("POST", f"/api/students/{s['Cy']['id']}/grade", {"grade": "75.5"})
        self.api("POST", f"/api/students/{s['Deb']['id']}/missing", {"choice": "use old grade"})
        bodies = [m["body"] for m in self.plan()[1]["messages"]]
        self.assertTrue(any("75.5%" in b for b in bodies) and any("60%" in b for b in bodies))
        self.api("DELETE", f"/api/students/{s['Deb']['id']}")
        self.assertNotIn("Deb", self.students())

    def test_wrong_file_warning(self):
        self.csv("Student,Grade\n" + "".join(f"Kid {c},80\n" for c in "ABCDEFGH"))
        other = "Student,Grade\n" + "".join(f"Kid {c},90\n" for c in "ABCDE")
        p = self.csv(other, commit=False)
        self.assertEqual((p["wrong_file"], p["matched"], len(p["missing"])), (True, 5, 3))
        self.csv(other, expect=400)
        self.assertEqual(self.students()["Kid A"]["percent"], "80")
        self.csv(other, right_file=True)
        self.assertFalse(self.csv(other, commit=False)["wrong_file"])

    def test_opens_a_database_from_the_first_version(self):
        with db.connect() as con:
            for c in ("checked", "by_hand", "graded", "undecided"):
                try: con.execute(f"ALTER TABLE students DROP COLUMN {c}")
                except Exception: self.skipTest("this SQLite can't drop columns")
        db.init(); self.load()
        self.assertEqual(self.students()["Ann"]["checked"], 1)

    # --- sending ---
    def load(self):
        self.csv(f"Student,Grade,Parent Phone\nAnn,90,{A}\nBob,80,{B}\nCy,70,{C}\n")

    def test_practice_never_contacts_a_phone_and_repeats_are_skipped(self):
        self.gateway(); self.api("POST", "/api/settings", {"mode": "practice", "delay": 3})
        self.load()
        self.assertEqual([m["status"] for m in self.send()["messages"]], ["sent"] * 3)
        self.assertEqual(FakePhone.sent, [])
        self.assertEqual((len(self.plan()[1]["messages"]), self.plan()[1]["repeats"]), (0, 3))
        self.assertEqual(len(self.plan(skip_repeats=False)[1]["messages"]), 3)
        self.gateway()
        self.assertEqual(len(self.plan()[1]["messages"]), 3)

    def test_gateway_sends_each_text_once(self):
        self.gateway(); self.load()
        self.assertEqual([m["status"] for m in self.send()["messages"]], ["sent"] * 3)
        self.assertEqual([p for p, _ in FakePhone.sent], [[A], [B], [C]])

    def test_failed_and_unconfirmed(self):
        self.gateway(); self.load()
        FakePhone.state = "Failed"
        self.assertEqual({m["status"] for m in self.send()["messages"]}, {"failed"})
        FakePhone.state = "Pending"
        self.assertEqual({m["status"] for m in self.send()["messages"]}, {"unknown"})
        self.assertEqual(self.plan()[1]["messages"], [])

    def test_stops_when_phone_hangs_up(self):
        self.gateway(); self.load(); FakePhone.behaviour = "hang up"
        self.assertEqual([m["status"] for m in self.send()["messages"]], ["unknown", "stopped", "stopped"])
        self.assertEqual(len(FakePhone.sent), 1)

    def test_wrong_password_and_missing_phone(self):
        self.gateway("bad"); self.load()
        self.assertEqual([m["status"] for m in self.send()["messages"]], ["failed", "stopped", "stopped"])
        self.gateway(port=1)
        r = self.send()
        self.assertEqual({m["status"] for m in r["messages"]}, {"stopped"}); self.assertIn("No texts were sent", r["note"])

    def test_change_after_preview_blocks_sending(self):
        self.load(); checked, p = self.plan()
        self.csv(f"Student,Grade,Parent Phone\nAnn,10,{A}\n")
        self.api("POST", f"/api/classes/{self.cls}/send", {"checked": checked, "digest": p["digest"]}, 400)

    # --- gradebook exports: letters, assignments, notes, sections ---
    def export(self, quarter=2, rows=None, extra="", **kw):
        head = f"Student,ID,Section,Quiz 1 (1001),Test: Big (1002),Essay (1003){extra},Quizzes Current Score (Quarter {quarter}),Final Score (Quarter {quarter}),Current Score (Quarter {quarter}),Unposted Current Score (Quarter {quarter}),Final Grade (Quarter {quarter}),Current Grade (Quarter {quarter})"
        ro = ",(read only)" * 6
        rows = rows or ['"Test, Ann",1,S1,4.00,30.00,,1,99,78.40,2,A,C+', '"Test, Bob",2,S1,10.00,40.00,EX,1,99,85.00,2,A,B', '"Test, Cy",3,S2,8.00,0,20.00,1,99,50.00,2,A,F']
        return self.csv("\n".join([head, "    Points Possible,,,10.00,40.00,20.00" + ro] + rows) + "\n", **kw)

    def one(self, name="Ann Test"):
        return self.students()[name]

    def test_export_columns_sections_and_message(self):
        r = self.export(commit=False)
        self.assertIn("more than one section", r["error"]); self.assertEqual([(s["name"], s["count"]) for s in r["sections"]], [("S1", 2), ("S2", 1)])
        self.export(expect=400)
        self.export(sections=["S1"])
        self.assertEqual(sorted(self.students()), ["Ann Test", "Bob Test"])
        self.assertEqual(self.one()["body"], "Your child Ann Test has a C+ (78.4%) in Period 3 - Algebra.\n\nQuiz 1 is currently at 40%\nTest: Big is currently at 75%".replace("78.4%", "78.40%"))
        self.assertEqual(self.one("Bob Test")["note_text"], "")  # excused work isn't a zero
        r = self.export(quarter=3, commit=False)  # next quarter: same columns, same section, no questions
        self.assertEqual((r["reused"], r["error"], len(r["students"])), (True, None, 2))
        self.export(sections=["S1", "S2"])
        self.assertIn("has an F (50.00%)", self.one("Cy Test")["body"])

    def test_sorted_by_last_name_but_shown_first_last(self):
        self.csv('Student,Grade\n"Zed, Amy",1\n"Van Dyke, Mo",2\n"adams, Zoe",3\n"Adams, Bo",4\n')
        self.by_hand("Al Moss Jr", "5"); self.by_hand("Cher", "6")
        self.assertEqual(list(self.students()), ["Bo Adams", "Zoe adams", "Cher", "Al Moss Jr", "Mo Van Dyke", "Amy Zed"])

    def test_sections_are_asked_only_on_the_first_upload(self):
        self.assertTrue(self.export(commit=False)["ask_sections"])
        self.assertTrue(self.export(commit=False, sections=["S1"])["ask_sections"])  # still choosing
        self.export(sections=["S1"])
        r = self.export(quarter=3, commit=False)
        self.assertEqual((r["ask_sections"], r["error"], len(r["students"])), (False, None, 2))
        self.export(); self.assertEqual(sorted(self.students()), ["Ann Test", "Bob Test"])
        other = ['"Test, Ann",1,S8,4.00,30.00,,1,99,78.40,2,A,C+', '"Test, Bob",2,S9,10.00,40.00,EX,1,99,85.00,2,A,B']
        self.assertTrue(self.export(rows=other, commit=False)["ask_sections"])  # none of hers are in this file

    def test_one_section_is_picked_automatically(self):
        self.export(rows=['"Test, Ann",1,S1,4.00,30.00,,1,99,78.40,2,A,C+'])
        self.assertEqual(list(self.students()), ["Ann Test"])

    def test_cutoffs(self):
        self.export(sections=["S1", "S2"]); a = self.one()["id"]
        self.assertEqual(self.one("Cy Test")["low"], ["Test: Big is currently at 0%"])  # a typed 0 counts; exactly 80% is not below 80%
        self.assertEqual(self.one()["low"], ["Quiz 1 is currently at 40%", "Test: Big is currently at 75%"])  # the blank essay isn't graded yet
        self.api("POST", f"/api/classes/{self.cls}/cutoff", {"cutoff": "50"})
        self.assertEqual(len(self.one()["low"]), 1)
        self.api("POST", f"/api/students/{a}/cutoff", {"cutoff": "90%"})
        self.api("POST", f"/api/classes/{self.cls}/cutoff", {"cutoff": "0"})
        self.assertEqual((len(self.one()["low"]), len(self.one("Cy Test")["low"])), (2, 0))
        self.export()  # her own percent survives a new CSV
        self.assertEqual((self.one()["low_cut"], len(self.one()["low"])), ("90", 2))
        self.api("POST", f"/api/students/{a}/cutoff", {"cutoff": ""})
        self.assertEqual(self.one()["low"], [])
        for bad in ("", "abc", "101", "-1", "nan"):
            self.api("POST", f"/api/classes/{self.cls}/cutoff", {"cutoff": bad}, 400)

    def test_older_classes_switch_to_current_score(self):
        self.export(sections=["S1"])
        with db.connect() as con:
            con.execute("""UPDATE classes SET csv_format='{"name": "Student", "id": "ID", "grade": "Final Score (Quarter 2)"}'""")
            con.execute("PRAGMA user_version=0")
        db.init()
        r = self.export(commit=False)
        self.assertEqual((r["headers"][r["mapping"]["grade"]], r["headers"][r["mapping"]["letter"]]), ("Current Score (Quarter 2)", "Current Grade (Quarter 2)"))

    def test_notes_box(self):
        self.export(sections=["S1"]); a = self.one()["id"]
        save = lambda text: self.api("POST", f"/api/students/{a}/notes", {"text": text})
        save(self.one()["note_text"] + "\n\nForgot binder.\n\nQuiz 1 is currently at 99%")
        self.assertEqual((len(self.one()["low"]), self.one()["notes"]), (2, "Forgot binder.\n\nQuiz 1 is currently at 99%"))
        self.assertTrue(self.one()["body"].endswith("at 75%\n\nForgot binder.\n\nQuiz 1 is currently at 99%"))
        save("Quiz 1 is currently at 40%\n\nBig test is late")  # one line kept, one deleted, one reworded
        self.assertEqual(self.one()["note_text"], "Quiz 1 is currently at 40%\n\nBig test is late")
        self.api("POST", f"/api/classes/{self.cls}/cutoff", {"cutoff": "95"})
        self.assertEqual(len(self.one()["low"]), 1)
        save("Quiz 1 is currently at 40%\nTest: Big is currently at 75%")
        self.assertEqual((len(self.one()["low"]), self.one()["notes"]), (2, ""))

    def test_edited_text_is_for_one_student_until_the_next_csv(self):
        self.export(sections=["S1"]); a = self.one()["id"]
        self.api("POST", f"/api/students/{a}/phones", {"phone": A})
        self.api("POST", f"/api/students/{a}/text", {"text": "Hi – call me"})
        self.api("POST", f"/api/students/{a}/notes", {"text": "new note"})
        s = self.one()
        self.assertEqual(s["body"], "Hi - call me"); self.assertNotEqual(s["edited_from"], s["auto"])
        self.assertEqual([m["body"] for m in self.plan()[1]["messages"]], ["Hi - call me"])
        self.assertIsNone(self.one("Bob Test")["edited"])
        self.api("POST", f"/api/classes/{self.cls}/custom", {"text": "Fair soon"})
        self.api("POST", f"/api/students/{self.one('Bob Test')['id']}/grade", {"grade": "90"})
        self.assertEqual(self.export(commit=False)["clears"], {"custom": "Fair soon", "notes": ["Ann Test"], "edited": ["Ann Test"], "grades": ["Bob Test"]})
        self.export()
        s = self.one()
        self.assertEqual((s["edited"], s["notes"], len(s["low"]), self.phones("Ann Test")), (None, "", 2, [A]))
        self.assertEqual(self.api("GET", f"/api/classes/{self.cls}")["custom"], "")
        self.api("POST", f"/api/students/{a}/text", {"text": "x"}); self.api("POST", f"/api/students/{a}/text", {"text": ""})
        self.assertIsNone(self.one()["edited"])

    def test_custom_message_goes_once_to_every_parent(self):
        self.gateway(); self.export(sections=["S1", "S2"]); s = self.students()
        for n, p in (("Ann Test", A), ("Bob Test", A), ("Cy Test", B)):
            self.api("POST", f"/api/students/{s[n]['id']}/phones", {"phone": p})
        self.assertEqual(self.plan([], kind="custom")[1]["messages"], [])
        self.api("POST", f"/api/classes/{self.cls}/custom", {"text": "Science fair in a week."})
        self.assertEqual([m["phone"] for m in self.plan([], kind="custom")[1]["messages"]], [A, B])
        self.send(kind="custom")
        self.assertEqual(FakePhone.sent, [([A], "Science fair in a week."), ([B], "Science fair in a week.")])
        c = self.api("GET", f"/api/classes/{self.cls}")
        self.assertEqual((c["custom_sent"]["count"], c["students"][0]["last_sent"]), (2, None))
        self.assertEqual(len(self.plan()[1]["messages"]), 3)  # grade texts are still waiting
        self.send(); self.assertTrue(self.one()["last_sent"]["same"]); self.assertEqual(self.one()["last_sent"]["grade"], "C+ 78.40%")
        self.api("POST", f"/api/classes/{self.cls}/plan", {"checked": [], "kind": "other"}, 400)

    def test_names_and_numbers_are_separate(self):
        self.export(sections=["S1"]); a, b = self.one()["id"], self.one("Bob Test")["id"]
        self.api("POST", f"/api/students/{a}/phones", {"phone": A})
        for n in ("Pat", "Sam"):
            self.api("POST", f"/api/students/{a}/parents", {"name": n, "phones": []})
        self.api("POST", f"/api/students/{a}/phones", {"phone": B})
        pat, sam = self.one()["parents"]
        self.assertEqual((pat["name"], sam["name"], self.phones("Ann Test")), ("Pat", "Sam", [A, B]))
        self.api("DELETE", f"/api/students/{a}/parents/{pat['id']}?keep_phones=1")
        self.assertEqual(([p["name"] for p in self.one()["parents"]], self.phones("Ann Test")), (["Sam"], [A, B]))
        self.api("POST", f"/api/students/{b}/parents", {"parent_id": sam["id"]})
        self.api("POST", f"/api/students/{b}/phones", {"phone": C})  # must not reach the other family
        self.assertEqual((self.phones("Ann Test"), self.phones("Bob Test")), ([A, B], [A, B, C]))

    # --- safety ---
    def test_other_websites_cannot_use_the_app(self):
        self.api("POST", "/api/classes", {"name": "x"}, 403, {})
        self.api("GET", "/api/home", None, 403, {"Host": "evil.example"})

    def test_password_is_never_returned_and_address_must_be_local(self):
        self.gateway()
        self.assertNotIn("password", self.api("GET", "/api/home")["settings"])
        self.api("POST", "/api/settings", {"mode": "gateway", "address": "8.8.8.8:80", "username": "u"}, 400)

    def test_backup_opens_and_leaves_out_the_password(self):
        self.gateway(password="hunter2-secret"); self.load()
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        con.request("GET", "/api/backup"); r = con.getresponse(); raw = r.read(); con.close()
        self.assertIn("attachment", r.getheader("Content-Disposition")); self.assertNotIn(b"hunter2-secret", raw)
        db.PATH = os.path.join(self.dir.name, "data", "restored.db")
        with open(db.PATH, "wb") as f:
            f.write(raw)
        db.init(); self.assertEqual((sorted(self.students()), self.phones("Ann")), (["Ann", "Bob", "Cy"], [A]))

    def test_delete_class(self):
        self.load(); self.send()
        self.api("DELETE", f"/api/classes/{self.cls}")
        self.assertEqual(self.api("GET", "/api/home")["classes"], []); self.assertEqual(self.api("GET", "/api/parents"), [])


if __name__ == "__main__":
    unittest.main()
