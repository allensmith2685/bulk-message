# bulk-message — Project Plan

> Status: **Notes, low assignments and custom messages added (2026-12-23), ready to show the teacher.** Practice mode works. Real sending has only been tested against a fake phone, never an actual one. Not yet tried on Windows.

## 1. Goal

A small app that runs on a teacher's own computer and lets her text every parent in a class their child's current grade with one click, sent from **her personal phone number**.

Example message:

> Your child **[Student Name]** has a **[Letter] ([Percent]%)** in **[Class Name]**.
>
> **[Assignment]** is currently at **[Percent]%**
>
> [Anything she typed in the student's notes]

Letter and percent come from Current Grade and Current Score. Decimals are kept as they appear in the CSV. A grade typed by hand has no letter. No sign-off.

## 2. Core principles

- **Local first.** The app, its data and the web page all run on her computer. Nothing goes over the internet except the text messages when she clicks Send. Phone-based sending also passes data between her computer and phone over her own Wi-Fi.
- **Any computer, iPhone or Android.** Must not depend on having a Mac.
- **Simple.** One user, no logins, no accounts, no cloud.
- **As many classes and students as she wants.**
- **Duplicates are fine.** If a student is in two classes, the parent gets two texts, one per class.

## 3. User flow

### First run
1. She double-clicks a launcher (e.g. `start.bat`). A local server starts and her browser opens to the app.
2. **Home screen**: a grid of class cards (empty at first) and a **"+ New Class"** button.

### Create a class
1. Click **+ New Class** and enter a class name (e.g. "Period 3 – Algebra").
2. Upload the grade CSV.
3. The app shows a table of students from the CSV. Students without parent info are easy to spot.
4. She adds or links **parents** on each student's row, each with any number of phone numbers (including none). Save.
   If the CSV has parent columns, those are filled in for her.

### Open a class (click its card)
- A spreadsheet-style table of the **latest uploaded CSV**: checkbox, student, final grade, parents, phone numbers.
- Actions:
  - **Check / uncheck everyone** with one button, or tick students individually.
  - **Send Grades**: text the parents of every checked student. Shows a preview before sending.
  - **Upload New CSV**: replace the grades with a newer export, keeping the parent contacts.
  - Add, edit or **delete** parents and phone numbers at any time. Deleting a number is also how opt-outs work: that number is never texted again unless she adds it back.
- Back to Home.

### Later uploads
- Students already known keep their parent contacts.
- **New students** in the CSV are highlighted and need a parent phone number before they can be texted.
- **Students missing** from the new CSV are flagged ("not in latest upload") and not texted.

## 4. Sending texts from her personal number

**Decided:** support any computer with an iPhone or an Android phone. No single method covers every combination, so sending is a swappable piece with the rest of the app unchanged.

| Method | Works with | One click? | Status |
|---|---|---|---|
| **A. Phone page (tap to text)** | Any computer + either phone | No, she taps Send for each text | Fallback only; works on iPhone later. Phone opens a page from the computer over Wi-Fi; each row opens a pre-filled text. |
| **B. Android gateway app** | Any computer + Android | Yes | **Chosen.** *SMS Gateway for Android*, which has a local mode that runs on home Wi-Fi. |
| **C. Mac Messages app** | Mac + iPhone | Yes | AppleScript. Needs Text Message Forwarding for SMS to non-iPhone parents. |
| **D. iPhone Shortcut** | Any computer + iPhone | Maybe | Unproven. iOS may ask for permission per recipient, and plain-HTTP local requests have reported problems. Test before relying on it. |

A paid SMS service (e.g. Twilio) is ruled out because it would not send from her own number.

**Decided:** she starts on **Windows + Android**, and one-click sending is the most important feature, so build **B**, unless her phone and computer cannot share Wi-Fi (section 8). Google Messages for web is the backup, then **A**. Add an iPhone method (C or D) if she gets an iPhone.

### Can we avoid installing an app on the phone?
Preference: the teacher uses only the local web app, with no install from outside the Play Store if possible. She is willing to install one if needed.

A web page cannot send texts by itself; something on the phone has to. Either way, the web app on her computer is where she does all her work.

| Option | Phone install | Effort per class | Verdict |
|---|---|---|---|
| Tap to text (method A) | None | About 2 taps per number | Best no-install option |
| Gateway app (method B) | Once | One click | Best one-click option |
| Automating Phone Link or Google Messages for web | None or built in | One click | Phone Link: avoid. Google Messages: backup only, since it can break when the page changes |
| USB cable + Android developer tools | None, but developer mode on | One click | Avoid: awkward setup, likely to break with updates |

**Decided:** B. One-click sending matters more than avoiding a one-time install.

### Third-party apps researched (2026-12-22, none tested)
All of these send from her own number.

- **Google Messages for web:** possible, and her phone and computer need not share Wi-Fi. No official API, so our app would have to drive the web page in a browser. Existing hobby projects do this and warn that page changes break it. Pairing uses her Google account and lapses after a few weeks unused. Backup option.
- **Pushbullet:** has an official API for texting through her phone. But grades and parent numbers would go through Pushbullet's servers, against the local-first rule. Current price, SMS limits and Play Store status not confirmed.
- **Play Store bulk SMS apps:** import a CSV on the phone and send from there. Would need a file moved to the phone each time, so not one click from the web app.
- **Phone Link:** no public API.

**Android sending limit:** Android can interrupt an app that sends many texts quickly. Sources disagree on the threshold (30 per minute in Android's source; 30 per 30 minutes in one app's README), and Samsung may differ. Pace sends at about one every 3-4 seconds and test a batch of more than 30.

### Android gateway: what the docs say (checked 2026-12-22, not tested)
Source: https://docs.sms-gate.app and https://github.com/capcom6/android-sms-gateway

- **Fits the plan:** local mode needs no account, runs over Wi-Fi, and sent texts appear in her normal messaging app. Open source (Apache-2.0).
- **Sending:** `POST http://<phone-ip>:8080/message` with a username and password shown in the app.
- **Install:** an APK from the official GitHub releases, not confirmed on the Play Store. Android 15+ may block it through Play Protect, and Samsung's Auto Blocker may need to be turned off during the install.
- **Spacing:** the app has its own delay and per-minute/hour/day limits. The docs warn that carriers may restrict batch sending and give no numbers.
- **Plain SMS only**, no RCS.
- **Phone may stop the app** to save battery (Xiaomi and Samsung especially). Turn off battery optimization for it.

Design consequences:
- Send one request per phone number, so delays and statuses apply to each text.
- Never auto-retry a text with an unclear status; it could be sent twice. Show it as "unknown" and let her decide.
- Check that the phone is reachable before sending. Its Wi-Fi address can change, so it must be easy to update in settings.
- Store the gateway password locally and never log it.

To check on her phone:
- **Does the standard version accept plain HTTP over Wi-Fi?** The docs conflict: examples use HTTP, but the README says release builds are TLS-only except to the phone itself. If not, find a secure setup before considering the "insecure" build.
- How to read message status in local mode (the docs only show the cloud address).
- Whether the "Working Hours" setting would hold back evening texts.

### Who gets a text
- Only **checked** students. Every phone number listed for a checked student gets the text.
- A student is **skipped** if unchecked, has no phone number, has no grade, or is not in the latest upload.
- After sending, show a brief list of students whose grade was not sent, with the reason. Example:
  > Sent 24. Not sent: Dev (no number), Ella (no number), Ben (unchecked).
- The preview shows the same skipped list **before** sending, so she can fix it first.

### Sending details
- One message at a time, about 3-4 seconds apart (see the Android sending limit above). A class of 27 takes roughly 1.5-2 minutes.
- Log each message with a timestamp. With method A the app can only know that a text was *opened*, not that it was sent.
- The phone page needs a private, hard-to-guess link (e.g. a QR code), since it exposes grades and phone numbers on the Wi-Fi network. Use it on private Wi-Fi only.

## 5. How it's built

- Python's built-in modules only, so Python is the only thing to install. SQLite file in `data/`. Plain HTML/CSS/JS page.
- `app.py` (web server), `db.py` (storage), `importer.py` (CSV reading), `sending.py` (who gets a text, practice phone, gateway phone), `static/` (the page).
- Start with `start.bat` (Windows) or `start.command` (Mac). Opens http://127.0.0.1:8765, reachable only from that computer.
- Tests: `python3 -m unittest discover tests`

## 6. Data model

See `SCHEMA` in `db.py`. Only the latest grade is kept per student; past texts are in the sending history. Students are stored **per class**, so the same child in two classes gets two texts.

Rules added while building:
- A deleted number is blocked from every future CSV, in every class, until she types it in again. If other parent entries have the same number, the app offers to delete it everywhere.
- What is sent must match the preview exactly; if anything changed, she previews again.
- Identical texts sent (or possibly sent) in the last 24 hours are skipped unless she unticks that option.
- Two students with the same name and no student ID: the file is refused, so grades can't be mixed up.

## 7. CSV import

**Decided:** formats will differ between classes, so the layout must be changeable.

**How hard is it?** Easy to moderate, and well worth it. Picking columns is the easy part; messy files are where the effort goes.

| Piece | Difficulty |
|---|---|
| Choose which column is which, remember it per class | Easy |
| Guess columns from header names ("Student", "Name", "Overall") | Easy |
| Different column order, extra columns, missing parent columns | Easy, covered by the mapping |
| First and last name in separate columns, or "Last, First" | Easy to moderate |
| Title or blank rows above the headers, summary rows below | Moderate: she picks the header row from a preview |
| Pull the percent out of "87", "87%", or "B+ (87%)" | Moderate |
| File has letter grades only, no percent | Not supported: tell her to pick a percent column |
| One file containing several sections | Done: she picks which sections belong in the class |
| Excel files instead of CSV | Small add-on: leave out of version 1 |

### Import flow
1. Upload the file. The app shows the first rows and its best guess at each column.
2. She corrects the dropdowns: student name (required), final grade percent (required), student ID, parent name, phone (all optional).
3. She sees the resulting table and confirms. The mapping is saved for that class.
4. Later uploads reuse it. If the columns changed, the app asks again instead of guessing. She can also edit the mapping any time.

### Rules
- Match students by ID if there is one, otherwise by name. Two students with the same name and no ID are flagged for her to sort out.
- Parent info in a CSV only fills in students who have no parent yet. It never overwrites what she typed.
- A number she deleted must not come back from a later CSV. Remember deleted numbers per student and skip them on import; only she can add one back by hand.

### Sample file
`sample-grades.csv` is made up: Student Name, Final Grade, Parent Name (optional), Parent Phone. It deliberately includes missing names, missing numbers, a missing grade, a "Last, First" name and mixed phone formats.

## 8. Questions

### Decided (2026-12-22)
- Any computer, iPhone or Android.
- Zero or more parents and phone numbers per student, editable at any time.
- Send to all or selected, with a check-everyone button and a brief "not sent" list.
- Changeable CSV format, using a dummy file for now.
- Start with Windows + Android; add iPhone later.
- Decimals kept, no sign-off. (Letter grade added 2026-12-23.)
- No "do not text" setting. For opt-outs, she deletes the number in the app.

- **One-click sending is the most important feature.** Use the Android gateway app.

- Network: the phone and laptop share Wi-Fi, or the laptop uses the phone's hotspot. The hotspot is more private. Some shared Wi-Fi blocks device-to-device connections.

- The first UI was rejected: too much is hidden behind pop-ups. Everything useful must be visible from the start.

- **Include in the UI rebuild (approved and built 2026-12-22):**
  - Add students by hand: name and grade, parents and numbers optional. Works for a whole class with no CSV.
  - Edit or fill in any grade by hand.
  - On a new CSV, a hand-added student who is in the file is matched by name, takes the CSV grade and keeps their contacts.
  - Any student **not in the new CSV** (hand-added or not) is automatically unchecked right after the upload, and the app asks what to do with each one, on the page rather than in a pop-up:
    - Keep, unchecked (the default if she does nothing)
    - Type a new grade, which checks them again
    - Text the old grade anyway (shows the grade and its date first)
    - Remove from the class
  - **Wrong-file warning:** if more than a quarter of the current class (and at least 3 students) is missing from the new CSV, ask "Is this the right file for this class?" before saving anything. Show how many match and who is missing, with "Yes, use this file" and "Choose another file". Students already marked missing from an earlier upload don't count.
  - "Check everyone" does not re-check these students until she has chosen. This replaces the current behavior, where they can't be checked at all.

- **Sending is one click**, followed by a 5-second countdown with Cancel. If anything changed since the page last updated, the send is refused. Everyone with a grade and a number is assumed to get a text; "Won't be sent" lists the rest.

### Decided (2026-12-23)
- The teacher chose layout 3 (control panel) and style A (blue). Dark stays as an option; green was removed.
- **Use Current Score and Current Grade**, not Final (changed later the same day). Current leaves out ungraded work, while Final counts it as 0. A 0 that was typed in counts in both. The quarter number is ignored.
- **Low assignments** go in the notes automatically. Below 80% by default, changeable per class (top row) and per student (right side). A student's own percent survives class changes and new CSVs.
- **Blank grades are not listed in texts**, because they may just not be graded yet. For missing work to count and be listed, it needs a 0 in the gradebook.
- **Two bubbles:** the grade text and a custom message. The blue one is what Send sends. The custom message goes once to each number in the class, checked or not.
- Edited grade texts apply to one student only.
- **A new CSV clears** typed notes, edited texts and the custom message, after a warning. Sending history, contacts and percents stay.
- **Later uploads** go straight in if nothing would be erased and the file looks right. Otherwise she sees exactly what will be erased, or the warning, and confirms.
- One section in the file: picked automatically. Several: she picks one, some or all on the first upload only. The app remembers, and asks again only if none of them are in the file.
- Parent names and phone numbers are separate lists. Every number gets the text.

- **Less clutter:** the upload screen shows only sections, Student, Current score and Current grade. Everything else is found automatically.
- Assignment lines have no empty lines between them. Students sort by last name but show as "First Last".
- Text length is shown only when a message counts as 4 or more texts.

- **Layout:** left is all classes, middle is the class, right is details and sending. History and Settings (style, text size, phone connection, backup) are pop-ups. Notes show about 3 lines until clicked.

### Still open
0. **Text length:** in the test files a class of 24 came to about 40 to 65 text parts when blanks were listed for one number per student, because long texts are split. Test this against the Android sending limit and her phone plan.
1. Test on the Android phone: `gateway-test.py` first, then one class made of test contacts, then more than 30 texts.
2. Confirm the hotspot connection works, and that "Find my phone" finds it on Windows.
3. Try `start.bat` on a Windows laptop.

## 9. Milestones

1. ~~App: classes, CSV import, contacts, preview, practice sending, history~~ (done 2026-12-22)
2. Real phone test (section 8).
3. Set up on her Windows laptop.
4. Backup for the `data/` folder.
5. iPhone sending, if she switches.

## 10. Out of scope (for now)

- Cloud hosting, logins, multiple teachers
- Two-way messaging or reading replies
- Custom message templates per class
