"""Register the business number with Cloud API, and show Meta's real reason if it fails.

The Meta console reports "error" and nothing else. The API returns a numbered
code and a sentence, and the difference between 133005 (the number already has
a two-step PIN) and 133008 (too many attempts, locked) is the difference
between a fix that takes a minute and one that takes a week.

Reads the token from the environment so it is never typed on a command line
or pasted into a chat.

    python /app/scripts/whatsapp_register.py 123456     register with this PIN
    python /app/scripts/whatsapp_register.py --status   just look, change nothing
"""
import asyncio
import os
import sys

import httpx

GRAPH = "https://graph.facebook.com/v21.0"

# Meta's codes, in the words that actually tell you what to do about them.
MEANING = {
    133005: ("That number already has a two-step verification PIN set, and it "
             "is not the one you entered. Open WhatsApp on the number, turn "
             "OFF two-step verification, delete the account there, then try "
             "again. If it was deregistered within the last 7 days, Meta "
             "makes you wait out the rest of that week."),
    133006: ("The number has not finished ownership verification. Complete the "
             "SMS or voice code step first."),
    133008: ("Too many wrong PIN attempts -- the number is temporarily locked. "
             "Stop trying: each further attempt extends the lock. Wait, then "
             "use the correct PIN once."),
    133010: "The number is not registered yet on this WhatsApp Business account.",
    133016: ("The number was recently deleted and needs re-verification. "
             "Delete it from WhatsApp Manager and add it again."),
    100: "Bad parameter -- usually a wrong phone number id, or a PIN that is not 6 digits.",
    190: "The access token is invalid or has expired. Generate a new one.",
}


async def main():
    token = os.getenv("WHATSAPP_ACCESS_TOKEN")
    pnid = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
    if not token or not pnid:
        print("Set WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID first:")
        print("  bash ~/wa-setup.sh set WHATSAPP_ACCESS_TOKEN <token>")
        print("  bash ~/wa-setup.sh set WHATSAPP_PHONE_NUMBER_ID <id>")
        return

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{GRAPH}/{pnid}", headers=headers, params={
            "fields": "display_phone_number,verified_name,code_verification_status,"
                      "quality_rating,platform_type,status"})
        info = r.json()
        if r.status_code >= 400:
            err = info.get("error", {})
            print(f"Could not read the number: {err.get('message')}")
            print(" ->", MEANING.get(err.get("code"), "See the message above."))
            return

        print("number              :", info.get("display_phone_number"))
        print("name                :", info.get("verified_name"))
        print("ownership verified  :", info.get("code_verification_status"))
        print("registration status :", info.get("status") or "(not registered)")
        print("platform            :", info.get("platform_type") or "-")

        if len(sys.argv) < 2 or sys.argv[1] == "--status":
            print("\nStatus only. Pass a 6-digit PIN to register.")
            return

        pin = sys.argv[1].strip()
        if not (pin.isdigit() and len(pin) == 6):
            print("\nThe PIN must be exactly 6 digits.")
            return

        print("\nregistering...")
        r = await c.post(f"{GRAPH}/{pnid}/register", headers=headers,
                         json={"messaging_product": "whatsapp", "pin": pin})
        body = r.json()
        if r.status_code < 400 and body.get("success"):
            print("REGISTERED. Keep this PIN -- Meta asks for it again if the "
                  "number is ever re-registered.")
            return

        err = body.get("error", {})
        code = err.get("code")
        print(f"REFUSED (code {code}, subcode {err.get('error_subcode')})")
        print("Meta says:", err.get("message"))
        if err.get("error_user_msg"):
            print("          ", err["error_user_msg"])
        print("\nWhat that means:")
        print(" ", MEANING.get(code, "Not a code this script has seen before. "
                                     "The message above is Meta's own wording."))

asyncio.run(main())
