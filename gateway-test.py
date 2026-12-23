"""Send ONE made-up grade text through SMS Gateway for Android (local mode).

Run: python3 gateway-test.py     (Windows: py gateway-test.py)
Needs only Python. Nothing is saved, and nothing is sent until you type "yes".
"""
import base64
import getpass
import json
import re
import time
import urllib.error
import urllib.request

MESSAGE = "Your child Ava Testperson has a 94.2% in Period 3 - Algebra."
# Never use a system proxy: this must go straight to the phone.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(url, auth=None, body=None):
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = "Basic " + auth
    data = json.dumps(body).encode() if body is not None else None
    with OPENER.open(urllib.request.Request(url, data, headers), timeout=15) as r:
        return json.loads(r.read() or b"{}")


def us_number(text):
    digits = re.sub(r"\D", "", text)
    if len(digits) == 10:
        digits = "1" + digits
    if len(digits) != 11 or digits[0] != "1":
        raise SystemExit("That doesn't look like a 10-digit US number. Nothing was sent.")
    return "+" + digits


def main():
    address = input("Phone address shown in the app (e.g. 192.168.1.20:8080): ").strip()
    address = re.sub(r"^https?://", "", address).rstrip("/")
    if ":" not in address:
        address += ":8080"
    base = "http://" + address

    print("\nChecking that the phone answers...")
    try:
        call(base + "/health")
    except urllib.error.HTTPError as e:
        print(f"It answered, but the health check returned {e.code}. Continuing.")
    except (OSError, ValueError) as e:
        raise SystemExit(
            f"Couldn't get a valid answer from the phone: {e}\nNothing was sent. Check that both "
            "devices are on the same Wi-Fi and the app's Local Server is on and running.")
    else:
        print("The phone answered.")

    user = input("\nUsername shown in the app: ").strip()
    password = getpass.getpass("Password shown in the app (hidden as you type): ")
    auth = base64.b64encode(f"{user}:{password}".encode()).decode()
    number = us_number(input("YOUR OWN mobile number, to receive the test: "))

    print(f"\nTo:   {number}\nText: {MESSAGE}")
    if input('Type "yes" to send this one text: ').strip().lower() != "yes":
        raise SystemExit("Cancelled. Nothing was sent.")

    try:
        sent = call(base + "/message", auth,
                    {"textMessage": {"text": MESSAGE}, "phoneNumbers": [number]})
    except urllib.error.HTTPError as e:
        hint = " Check the username and password." if e.code == 401 else ""
        raise SystemExit(f"The phone refused the request (error {e.code}).{hint}")
    except (OSError, ValueError) as e:
        raise SystemExit(f"Unclear result: {e}\nIt may have been sent. Check the phone before retrying.")

    print("\nThe phone accepted the message. Checking its status...")
    message_id, state = sent.get("id"), sent.get("state")
    for _ in range(15):
        if not message_id or state in ("Sent", "Delivered", "Failed"):
            break
        time.sleep(2)
        try:
            state = call(f"{base}/message/{message_id}", auth).get("state")
        except (OSError, ValueError) as e:
            print(f"Couldn't read the status: {e}")
            break
    print(f"Last known status: {state or 'unknown'}")
    print("Now check that the text arrived, and that it came from the right number.")


if __name__ == "__main__":
    main()
