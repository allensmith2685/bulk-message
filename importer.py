"""Turn any gradebook CSV into a list of students, using a changeable column mapping."""
import csv
import io
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

FIELDS = ("name", "first", "last", "grade", "letter", "section", "id", "parent", "phone")
TERM = re.compile(r"\s*\((?:quarter|semester|trimester|term|q)\s*(\d+)\)$", re.I)  # "(Quarter 2)" changes during the year
SUMMARY_ROWS = re.compile(r"^(class |course |overall )?(average|mean|median|total|totals|points possible)\b", re.I)
SUFFIX = re.compile(r"^(jr|sr|ii|iii|iv|v)\.?$", re.I)


class UserError(Exception):
    """A problem to show to the teacher in plain words."""


def read_rows(raw):
    if raw[:2] == b"PK" or raw[:4] == b"\xd0\xcf\x11\xe0":
        raise UserError("That is an Excel file. In Excel, choose File > Save As > CSV, then upload the CSV.")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", "replace")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", "replace")
    lines = text.splitlines()[:20]
    delimiter = max(",;\t", key=lambda d: sum(line.count(d) for line in lines))
    try:
        rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]
    except csv.Error as e:
        raise UserError(f"This file couldn't be read as a CSV ({e}).")
    if not any(any(r) for r in rows):
        raise UserError("That file is empty.")
    width = max(len(r) for r in rows)
    return [r + [""] * (width - len(r)) for r in rows]


def without_term(header):
    return TERM.sub("", header).lower()


def guess_field(header):
    if re.search(r"\(\d{4,}\)$", header):  # one assignment, like "Quiz 7A (461466)"
        return None
    h = re.sub(r"[^a-z0-9%]+", " ", header.lower()).strip()
    if not h:
        return None
    words = h.split()
    if any(w in words for w in ("phone", "mobile", "cell", "telephone")):
        return "phone"
    if re.search(r"\b(parent|guardian|mother|father)", h):
        return "parent" if not re.search(r"\b(email|id|address)\b", h) else None
    if h in ("id", "student id", "student number", "sis id", "sis user id", "student no", "orgdefinedid"):
        return "id"
    if "first" in words and "name" in words or h == "first":
        return "first"
    if "last" in words and "name" in words or h in ("last", "surname"):
        return "last"
    if h in ("name", "student", "student name", "full name", "learner"):
        return "name"
    if h in ("section", "class section"):
        return "section"
    if "level" in words:
        return None
    if "letter" in words:
        return "letter"
    if re.search(r"%|\b(percent|percentage|grade|overall|average|score)\b", h):
        return "grade"
    return None


def guess_mapping(headers):
    def rank(h):  # prefer the column most likely to be the overall percentage
        term, h = TERM.search(h), without_term(h)
        whole_class = {"current score": 10, "final score": 5}.get(h, 0)  # not "Quizzes Current Score". Current leaves out ungraded work; final counts it as 0
        return (whole_class - 4 * ("unposted" in h) + (int(term[1]) / 100 if term else 0) + 3 * bool(re.search(r"final|current|overall", h)) + 2 * bool(re.search(r"%|percent|score", h)))
    found = {}
    for i, h in enumerate(headers):
        field = guess_field(h)
        if field and (field not in found or field == "grade" and rank(h) > rank(headers[found[field]])):
            found[field] = i
    if "name" in found:
        found.pop("first", None)
        found.pop("last", None)
    if "grade" in found and "letter" not in found:  # "Current Score (Quarter 2)" goes with "Current Grade (Quarter 2)"
        score = headers[found["grade"]].lower()
        partner = [i for i, h in enumerate(headers) if h.lower() == score.replace("score", "grade") != score]
        if partner:
            found["letter"] = partner[0]
    return found


def guess_header_row(rows):
    scores = [len(guess_mapping(r)) for r in rows[:20]]
    return scores.index(max(scores))


def reuse_mapping(rows, saved):
    """Find the saved column names in this file. None if any is missing or repeated."""
    saved = {f: without_term(header) for f, header in saved.items()}
    for i, row in enumerate(rows[:20]):
        row = [without_term(c) for c in row]
        if all(row.count(header) == 1 for header in saved.values()):
            return i, {f: row.index(header) for f, header in saved.items()}
    return None


def parse_percent(text):
    """Return the percentage as written ('85.4'), or None if there isn't a clear one."""
    text = text.strip()
    number = r"(\d+(?:\.\d+)?|\.\d+)"
    marked = re.findall(number + r"\s*%", text)
    if len(marked) == 1 and "-" + marked[0] not in re.sub(r"[A-Fa-f]-", "", text):
        return marked[0]
    plain = re.fullmatch(r"(?:[A-Fa-f][+-]?\s*)?\(?\s*" + number + r"\s*\)?(?:\s*[A-Fa-f][+-]?)?", text)
    return plain.group(1) if plain and not marked else None


def clean_name(name):
    name = " ".join(name.split())
    if name.count(",") == 1:
        last, first = (p.strip() for p in name.split(","))
        if first and last and not SUFFIX.match(first):
            return f"{first} {last}"
    return name


def normalize_phone(text):
    """'(555) 555-0101' -> '+15555550101'. None if it isn't a usable number."""
    text = text.strip()
    if re.search(r"[A-Za-z]", text):
        return None
    digits = re.sub(r"\D", "", text)
    if text.startswith("+") and not digits.startswith("1"):
        return "+" + digits if 8 <= len(digits) <= 15 else None
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    return "+1" + digits if re.fullmatch(r"[2-9]\d\d[2-9]\d{6}", digits) else None


def name_key(name):
    return " ".join(name.lower().split())


def number(text):
    try:
        value = Decimal(text.replace(",", ""))
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def find_assignments(rows, header_row, mapping):
    """Every column with a number in the 'Points Possible' row is an assignment."""
    names = [mapping[f] for f in ("name", "first", "last") if f in mapping]
    points = next((r for r in rows[header_row + 1:] if any(re.match(r"points possible\b", r[c], re.I) for c in names)), None)
    found, seen = [], {}
    for col, header in enumerate(rows[header_row]):
        worth = number(points[col]) if points and header and col not in mapping.values() else None
        if worth is None or worth <= 0:
            continue
        seen[header] = seen.get(header, 0) + 1
        found.append({"col": col, "key": header if seen[header] == 1 else f"{header} #{seen[header]}",
                      "name": re.sub(r"\s*\(\d+\)$", "", header) or header, "points": worth})
    return found


def score(cell, points):
    """Return {'percent', 'blank'}. blank=1: not graded yet, so it stays out of texts. 'EX' and other words give None."""
    value = Decimal(0) if not cell else number(cell)
    if value is None:
        return None
    percent = (max(value, Decimal(0)) * 100 / points).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return {"percent": f"{percent:f}".rstrip("0").rstrip("."), "blank": int(not cell)}


def count_sections(rows, header_row, mapping):
    counts = {}
    if "section" in mapping and ("name" in mapping or "last" in mapping):
        who = mapping.get("name", mapping.get("last"))
        for row in rows[header_row + 1:]:
            if row[who] and row[mapping["section"]] and not SUMMARY_ROWS.match(row[who]):
                counts[row[mapping["section"]]] = counts.get(row[mapping["section"]], 0) + 1
    return counts


def check_mapping(rows, header_row, mapping):
    if not isinstance(mapping, dict) or any(f not in FIELDS or type(c) is not int or not 0 <= c < len(rows[0]) for f, c in mapping.items()):
        raise UserError("One of the chosen columns isn't in this file.")


def parse_students(rows, header_row, mapping, sections=None):
    """Return (students, warnings). Raises UserError if the file can't be used safely."""
    if not 0 <= header_row < len(rows):
        raise UserError("Pick which row has the column headings.")
    check_mapping(rows, header_row, mapping)
    if "name" not in mapping and not ("first" in mapping and "last" in mapping):
        raise UserError("Choose the Student column.")
    if "grade" not in mapping:
        raise UserError("Choose the Current score column. It needs a percentage.")

    students, warnings, seen = [], [], {}
    assignments = find_assignments(rows, header_row, mapping)
    for row in rows[header_row + 1:]:
        def cell(field):
            return row[mapping[field]] if field in mapping else ""
        name = clean_name(cell("name")) if "name" in mapping else f"{cell('first')} {cell('last')}".strip()
        if not name or SUMMARY_ROWS.match(name):
            continue
        if sections and cell("section") not in sections:
            continue
        ext_id = cell("id") or None
        key = ("id", ext_id) if ext_id else ("name", name_key(name))
        if key in seen:
            if ext_id:
                raise UserError(f"Two rows have the same student ID ({seen[key]} and {name}). Fix the file and try again.")
            raise UserError(f"There are two students named {name}, so their grades could get mixed up. "
                            "Make the names different in the file and try again.")
        seen[key] = name
        percent = parse_percent(cell("grade"))
        if percent is None:
            warnings.append(f"{name}: no percentage found" + (f' in "{cell("grade")}"' if cell("grade") else "") + ".")
        phones = []
        for part in re.split(r"[;,/|\n]+", cell("phone")):
            if part.strip():
                phone = normalize_phone(part)
                if phone is None:
                    warnings.append(f"{name}: a phone number in the file isn't valid, so it was left out.")
                elif phone not in phones:
                    phones.append(phone)
        letter = cell("letter").upper()
        scores = {a["key"]: score(row[a["col"]], a["points"]) for a in assignments}
        students.append({"name": name, "listed": cell("name") or name, "ext_id": ext_id, "percent": percent,
                         "letter": letter if percent is not None and re.fullmatch(r"[A-F][+-]?", letter) else None,
                         "scores": {k: v for k, v in scores.items() if v},
                         "parent": clean_name(cell("parent")), "phones": phones})
    if not students:
        raise UserError("No students were found below the heading row.")
    values = [float(s["percent"]) for s in students if s["percent"] is not None]
    if values and max(values) <= 1:
        warnings.insert(0, "Every grade is 1 or less. Check that this column is a percentage, not a decimal like 0.87.")
    if values and max(values) > 150:
        warnings.insert(0, "Some grades are over 150. Check that this column is a percentage, not points.")
    return students, warnings
