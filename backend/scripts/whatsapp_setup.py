"""Finish the WhatsApp Cloud API setup, end to end, without the console.

Everything the Meta dashboard does for this integration is an API call, and
the API says WHY it refused where the console says "error". So this runs the
whole sequence and reports each step in plain words:

  1. read the number and say what state it is actually in
  2. register it with a two-step PIN, if it is not registered
  3. point Meta's webhook at this server and subscribe to `messages`
  4. subscribe the app to the WhatsApp Business account
  5. prove the webhook is reachable and say what is still outstanding

SAFE TO RUN REPEATEDLY
======================
Every step checks before it acts. A number already registered is left alone,
a webhook already pointing here is not re-pointed, an app already subscribed
is not re-subscribed. The common case of running this twice because the
first run half-worked must not make things worse.

IT NEVER PRINTS A SECRET
========================
Token, app secret, PIN and webhook path all come from the environment and
none is echoed. The PIN is the one exception worth noting: Meta asks for it
again if the number is ever re-registered, so it is kept in .env on the
server rather than shown and forgotten.

WHY REGISTRATION FAILS, IN WORDS
================================
Meta returns a numbered code. 133005 (an old two-step PIN is still set) and
133008 (locked out from too many attempts) need completely different things
from the person reading this, and the console shows neither.
"""
import asyncio
import os
import sys

import httpx

GRAPH = "https://graph.facebook.com/v21.0"

MEANING = {
    133005: ("That number already has a two-step verification PIN, and it is "
             "not this one. On the phone: WhatsApp > Settings > Account > "
             "Two-step verification > Disable, then delete the WhatsApp "
             "account on that number. If it was deregistered within the last "
             "7 days, Meta makes you wait out the rest of the week."),
    133006: ("Ownership verification has not finished. Complete the SMS or "
             "voice code step in the console first."),
    133008: ("Too many wrong PIN attempts: the number is temporarily locked. "
             "STOP -- each further attempt extends the lock. Wait it out, "
             "then run this once."),
    133010: "Not registered on this WhatsApp Business account yet.",
    133016: ("Recently deleted and needs re-verification. Remove it in "
             "WhatsApp Manager and add it again."),
    100: ("Bad parameter -- usually a wrong phone number id, or a PIN that is "
          "not exactly 6 digits."),
    190: "The access token is invalid or expired. Generate a new one.",
    200: ("The token lacks permission. It needs whatsapp_business_messaging "
          "AND whatsapp_business_management."),
}


def need(name):
    value = os.getenv(name)
    if not value:
        print(f"  MISSING {name}")
    return value


def head(n, title):
    print(f"\n[{n}] {title}")


async def main():
    token = need("WHATSAPP_ACCESS_TOKEN")
    pnid = need("WHATSAPP_PHONE_NUMBER_ID")
    waba = os.getenv("WHATSAPP_WABA_ID")
    app_id = os.getenv("WHATSAPP_APP_ID")
    app_secret = os.getenv("WHATSAPP_APP_SECRET")
    verify_tok = os.getenv("WHATSAPP_VERIFY_TOKEN")
    hook_path = os.getenv("WHATSAPP_WEBHOOK_PATH")
    base = os.getenv("PUBLIC_BASE_URL") or "https://erp.bonnesantemedicals.com"
    pin = (os.getenv("WHATSAPP_TWO_STEP_PIN") or "").strip()

    if not token or not pnid:
        print("\nStore those first:")
        print("  bash ~/wa-setup.sh set WHATSAPP_ACCESS_TOKEN <token>")
        print("  bash ~/wa-setup.sh set WHATSAPP_PHONE_NUMBER_ID <id>")
        return 1

    auth = {"Authorization": f"Bearer {token}"}
    outstanding = []

    async with httpx.AsyncClient(timeout=40) as c:

        # -- 1. what state is the number actually in --------------------
        head(1, "Reading the number")
        r = await c.get(f"{GRAPH}/{pnid}", headers=auth, params={
            "fields": "display_phone_number,verified_name,"
                      "code_verification_status,quality_rating,status,"
                      "platform_type"})
        info = r.json()
        if r.status_code >= 400:
            err = info.get("error", {})
            print("  could not read it:", err.get("message"))
            print("  ->", MEANING.get(err.get("code"), "See above."))
            return 1

        registered = (info.get("status") or "").upper() == "CONNECTED"
        print("  number             :", info.get("display_phone_number"))
        print("  name               :", info.get("verified_name"))
        print("  ownership verified :", info.get("code_verification_status"))
        print("  registration       :",
              info.get("status") or "(not registered)")

        # -- 2. register ------------------------------------------------
        head(2, "Registering the number")
        if registered:
            print("  already registered -- left alone")
        elif not pin:
            print("  no PIN available; nothing attempted")
            outstanding.append("a two-step PIN to register with")
        else:
            r = await c.post(f"{GRAPH}/{pnid}/register", headers=auth,
                             json={"messaging_product": "whatsapp",
                                   "pin": pin})
            body = r.json()
            if r.status_code < 400 and body.get("success"):
                print("  REGISTERED")
                print("  The PIN is saved in .env on the server as "
                      "WHATSAPP_TWO_STEP_PIN. Meta asks for it again if this "
                      "number is ever re-registered.")
                registered = True
            else:
                err = body.get("error", {})
                code = err.get("code")
                print(f"  REFUSED (code {code})")
                print("  Meta says:", err.get("message"))
                print("  ->", MEANING.get(code, "Meta's wording is above."))
                outstanding.append("registering the number (see above)")

        # -- 3. point the webhook at this server ------------------------
        head(3, "Pointing Meta's webhook here")
        if not (app_id and app_secret and verify_tok and hook_path):
            print("  skipped: needs WHATSAPP_APP_ID and WHATSAPP_APP_SECRET")
            outstanding.append("the app secret, so inbound messages are "
                               "accepted at all")
        else:
            callback = f"{base}/api/whatsapp/webhook/{hook_path}"
            # An app access token, which is the app id and secret joined by a
            # bar. Subscriptions are app-level config and a user token cannot
            # change them.
            app_token = f"{app_id}|{app_secret}"
            existing = (await c.get(
                f"{GRAPH}/{app_id}/subscriptions",
                params={"access_token": app_token})).json()
            already = False
            for sub in (existing.get("data") or []):
                if sub.get("object") != "whatsapp_business_account":
                    continue
                fields = {f.get("name") for f in (sub.get("fields") or [])}
                if sub.get("callback_url") == callback and "messages" in fields:
                    already = True
            if already:
                print("  already pointing here and subscribed to `messages`")
            else:
                r = await c.post(f"{GRAPH}/{app_id}/subscriptions", params={
                    "access_token": app_token,
                    "object": "whatsapp_business_account",
                    "callback_url": callback,
                    "verify_token": verify_tok,
                    "fields": "messages"})
                body = r.json()
                if r.status_code < 400 and body.get("success"):
                    print("  webhook set and subscribed to `messages`")
                    print("  (Meta called back to verify it, and it passed)")
                else:
                    err = body.get("error", {})
                    print("  REFUSED:", err.get("message"))
                    print("  ->", MEANING.get(err.get("code"),
                                              "Meta's wording is above."))
                    outstanding.append("the webhook subscription")

        # -- 4. subscribe the app to the business account ---------------
        head(4, "Subscribing the app to the WhatsApp Business account")
        if not waba:
            print("  skipped: WHATSAPP_WABA_ID not set")
            outstanding.append("the WhatsApp Business account id")
        else:
            current = (await c.get(f"{GRAPH}/{waba}/subscribed_apps",
                                   headers=auth)).json()
            names = [(a.get("whatsapp_business_api_data") or {}).get("id")
                     for a in (current.get("data") or [])]
            if app_id and app_id in [str(n) for n in names if n]:
                print("  already subscribed")
            else:
                r = await c.post(f"{GRAPH}/{waba}/subscribed_apps",
                                 headers=auth)
                body = r.json()
                if r.status_code < 400 and body.get("success"):
                    print("  subscribed -- this is the toggle in the console")
                else:
                    err = body.get("error", {})
                    print("  REFUSED:", err.get("message"))
                    print("  ->", MEANING.get(err.get("code"),
                                              "Meta's wording is above."))
                    outstanding.append("subscribing the app to the WABA")

        # -- 5. is our own endpoint actually answering ------------------
        head(5, "Checking this server's webhook answers")
        if not hook_path:
            print("  skipped: WHATSAPP_WEBHOOK_PATH not set")
        else:
            try:
                r = await c.get(
                    f"http://localhost:8004/api/whatsapp/webhook/{hook_path}",
                    params={"hub.mode": "subscribe",
                            "hub.verify_token": verify_tok or "",
                            "hub.challenge": "PROBE"})
                ok = r.status_code == 200 and r.text == "PROBE"
                print("  handshake:", "OK" if ok else
                      f"FAILED ({r.status_code})")
                if not ok:
                    outstanding.append("the local webhook handshake")
            except Exception as exc:
                print("  could not reach it:", type(exc).__name__)
                outstanding.append("the local webhook handshake")

        if not app_secret:
            print("\n  NOTE: without WHATSAPP_APP_SECRET every inbound "
                  "message is refused, because an unverifiable request is "
                  "not a verified one. Nothing arrives until it is set.")

    print("\n" + "=" * 60)
    if outstanding:
        print("STILL OUTSTANDING:")
        for item in outstanding:
            print("  -", item)
    else:
        print("DONE. Send a WhatsApp message to the business number and it "
              "will appear in Customer Conversations.")
    print("=" * 60)
    return 0


sys.exit(asyncio.run(main()))
