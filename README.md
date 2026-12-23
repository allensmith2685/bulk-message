# Bulk Message

Text every parent in a class their child's current grade, from your own phone number. Upload a gradebook CSV, add notes if you like, and press Send.

The app runs on your own computer. Classes, grades and phone numbers stay there, and texts go out through your own Android phone.

## What you need

- A Windows computer or a Mac
- [Python 3](https://www.python.org/downloads/)
- An Android phone, only for sending real texts

If the computer or phone belongs to a school or employer, ask before installing anything.

## Install

1. Install Python. If the installer offers **Add python.exe to PATH**, check it.
2. On this page, click **Code > Download ZIP**.
3. Extract the ZIP into a permanent folder, such as Documents. Don't run the app from inside the ZIP.
4. Double-click `start.bat` on Windows or `start.command` on a Mac.
5. Keep the black window open while you use the app. It opens in your browser.

The app starts in **practice mode**. It pretends to send, and no real texts go out.

## Use it

1. Type a class name on the left and click **+ Add class**.
2. Click **Upload CSV**. If the file has several sections, choose the ones in this class. You're only asked the first time.
3. Add parent names and phone numbers. They stay when you upload a new CSV.
4. Click a student to see their text. Type notes in the Notes column.
5. Click the blue or tan bubble to choose the grade text or a custom message, then press **Send**. You have 5 seconds to cancel.

**Missing work needs a 0 in the gradebook.** Blank assignments are treated as not graded yet, so they don't affect the grade and aren't listed in the text.

## Set up the phone for real texts

Real texts go through [SMS Gateway for Android](https://github.com/capcom6/android-sms-gateway), a separate open-source app. It isn't part of this project. It needs permission to send texts, and that permission can also let it read texts, so read about it and decide if you're comfortable with that first.

1. On the phone, open its [releases page](https://github.com/capcom6/android-sms-gateway/releases). Skip anything marked **Pre-release**. Under **Assets**, download `app-release.apk`, not `app-insecure.apk`. If a version has no `app-release.apk`, use the next one down.
2. Check the file before opening it: upload it to [virustotal.com](https://www.virustotal.com/) and make sure its SHA-256 matches the one on the releases page.
3. Install it. The phone may ask you to allow installs from your browser. On a Samsung phone you may need to turn off **Settings > Security and privacy > Auto Blocker**. Turn these protections back on right afterward.
4. Open the app and allow it to send SMS. Turn on **Local Server** and leave **Cloud Server** off. Tap **Start Service**.
5. Turn on the phone's **Mobile Hotspot** and connect the computer to it.
6. In Bulk Message, click the gear, then **Find my phone**. Set Mode to **Real texts**, enter the username and password shown in the phone app, and click **Save**.

### Test it first

Send one text to your own number before texting any parents. Open a terminal in this folder and run:

```
py gateway-test.py
```

On a Mac, use `python3 gateway-test.py`. After that, try a small class made up only of your own numbers. Android may pause an app that sends many texts quickly, so build up slowly.

When you're finished, tap **Stop Service** in the phone app and turn off the hotspot.

## Update without losing anything

Everything you've entered is in the `data` folder. It isn't on GitHub.

1. Close the app.
2. Download and extract the new ZIP into a **new** folder.
3. Copy the `data` folder from the old folder into the new one.
4. Start the new copy and check that your classes are there. Then delete the old folder.

## Back up and restore

Click the gear, then **Save a backup**. To restore, close the app, rename the backup file to `bulk-message.db`, and put it in the `data` folder.

## Keep it private

- The `data` folder and backups contain names, grades and phone numbers, and they aren't encrypted. Use a computer with a password, and don't email or share them.
- Use the phone's own hotspot with a strong password. The connection between the computer and phone isn't encrypted, so avoid school or public Wi-Fi.
- Never put real student information on GitHub.
