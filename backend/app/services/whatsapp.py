"""WhatsApp Cloud API over httpx, using the company's existing number.

NO SDK, FOR THE SAME REASON AS PAYSTACK
=======================================
`deploy.ps1` uploads the backend into a bind-mounted container and never
rebuilds the image, so a line added to `requirements.txt` installs nothing.
`httpx` is already present. This is the third module written this way, after
`objectstore.py` and `paystack.py`.

THE NUMBER IS THE ONE CUSTOMERS ALREADY KNOW
============================================
Meta's Cloud API takes over the company's existing WhatsApp number during
onboarding. Customers keep writing to the number on the packaging and the
invoices; what changes is that the messages arrive here as well. That is the
whole reason this is worth doing, and it is also why the takeover rule in
`conversations.py` matters so much: real customers are already using this
number to talk to real people.

TWO SIGNATURES, TWO DIFFERENT THINGS
====================================
Meta uses a `hub.verify_token` once, when the webhook is first registered,
and `X-Hub-Signature-256` (HMAC-SHA256 of the raw body under the APP SECRET)
on every delivery afterwards. They are different secrets and they are not
interchangeable. The verify token proves the URL belongs to whoever set up
the app; the signature proves an individual request came from Meta.

WHY THE SIGNATURE IS CHECKED EVEN THOUGH THE PATH IS SECRET
===========================================================
The webhook path carries a secret segment, so an attacker who does not know
it cannot reach the handler at all. That is not sufficient on its own: a URL
leaks through proxy logs, browser history and screenshots in a way an HMAC
key does not. Both are required, and either one failing refuses the request.

THE 24-HOUR WINDOW
==================
Outside 24 hours from the customer's own last message, Meta rejects
free-form text and accepts only pre-approved templates. `send_text` does not
try to be clever about this -- it reports Meta's refusal plainly, and
`conversations.window_state` shows the window before anybody types.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from typing import Optional

import httpx
from fastapi import HTTPException

GRAPH_VERSION = "v21.0"
API_ROOT = f"https://graph.facebook.com/{GRAPH_VERSION}"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)


def access_token() -> str:
    token = os.getenv("WHATSAPP_ACCESS_TOKEN")
    if not token:
        raise HTTPException(
            status_code=503,
            detail=("WhatsApp is not configured on this server. Set "
                    "WHATSAPP_ACCESS_TOKEN."))
    return token


def phone_number_id() -> str:
    value = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
    if not value:
        raise HTTPException(
            status_code=503,
            detail="WHATSAPP_PHONE_NUMBER_ID is not set on this server.")
    return value


def verify_token() -> Optional[str]:
    return os.getenv("WHATSAPP_VERIFY_TOKEN") or None


def app_secret() -> Optional[str]:
    return os.getenv("WHATSAPP_APP_SECRET") or None


def webhook_path() -> str:
    path = os.getenv("WHATSAPP_WEBHOOK_PATH")
    if not path:
        raise HTTPException(
            status_code=503,
            detail="WHATSAPP_WEBHOOK_PATH is not set on this server.")
    return path


def configured() -> bool:
    return bool(os.getenv("WHATSAPP_ACCESS_TOKEN")
                and os.getenv("WHATSAPP_PHONE_NUMBER_ID"))


def verify_signature(raw_body: bytes, header: Optional[str]) -> bool:
    """Whether Meta signed this body.

    The header arrives as `sha256=<hex>`. Compared in constant time so the
    endpoint cannot be probed a character at a time.

    Returns False when no app secret is configured: an unverifiable request
    is not a verified one, and defaulting to True here would silently accept
    anything the moment the secret went missing.
    """
    secret = app_secret()
    if not secret or not header:
        return False
    if not header.startswith("sha256="):
        return False
    expected = hmac.new(
        secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


async def _call(method: str, path: str, **kwargs) -> dict:
    headers = {"Authorization": f"Bearer {access_token()}",
               "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.request(
                method, f"{API_ROOT}{path}", headers=headers, **kwargs)
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail=(f"Could not reach WhatsApp ({type(exc).__name__}). "
                    f"The message was not sent. Try again shortly."))

    try:
        body = response.json()
    except ValueError:
        raise HTTPException(
            status_code=502,
            detail=f"WhatsApp returned a non-JSON response ({response.status_code}).")

    if response.status_code >= 400:
        err = (body.get("error") or {})
        # Meta's own wording is kept: it is specific about WHY a message was
        # refused, and paraphrasing it loses the detail staff need.
        raise HTTPException(
            status_code=400,
            detail=(f"WhatsApp refused the message: "
                    f"{err.get('message') or response.status_code}"
                    + (f" ({err.get('error_user_msg')})"
                       if err.get("error_user_msg") else "")))
    return body


async def send_text(*, to: str, body: str) -> dict:
    """Send a free-form message. Only works inside the 24-hour window."""
    data = await _call(
        "POST", f"/{phone_number_id()}/messages",
        json={"messaging_product": "whatsapp",
              "recipient_type": "individual",
              "to": to,
              "type": "text",
              "text": {"preview_url": False, "body": body}})
    messages = data.get("messages") or [{}]
    return {"provider_message_id": messages[0].get("id"),
            "to": (data.get("contacts") or [{}])[0].get("wa_id") or to}


async def send_template(*, to: str, template: str, language: str = "en",
                        components: Optional[list] = None) -> dict:
    """Send a pre-approved template. The only thing allowed outside 24 hours."""
    payload = {"messaging_product": "whatsapp", "to": to, "type": "template",
               "template": {"name": template,
                            "language": {"code": language}}}
    if components:
        payload["template"]["components"] = components
    data = await _call("POST", f"/{phone_number_id()}/messages", json=payload)
    messages = data.get("messages") or [{}]
    return {"provider_message_id": messages[0].get("id"), "to": to}


async def mark_read(*, provider_message_id: str) -> None:
    """Show the customer their message was seen.

    Failure here is swallowed deliberately: a read receipt that did not send
    is not worth failing a request over, and the message itself has already
    been recorded.
    """
    try:
        await _call("POST", f"/{phone_number_id()}/messages",
                    json={"messaging_product": "whatsapp",
                          "status": "read",
                          "message_id": provider_message_id})
    except HTTPException:
        pass


def parse_inbound(payload: dict) -> list:
    """Pull the messages out of Meta's envelope.

    The shape is entry[] -> changes[] -> value.messages[], and a single
    delivery can carry several messages, or none at all (status updates come
    through the same webhook). Returning a list rather than one message is
    what stops the second message in a batch being dropped.
    """
    out = []
    for entry in (payload.get("entry") or []):
        for change in (entry.get("changes") or []):
            value = change.get("value") or {}
            contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name")
                        for c in (value.get("contacts") or [])}
            for m in (value.get("messages") or []):
                kind = m.get("type")
                if kind == "text":
                    body = (m.get("text") or {}).get("body") or ""
                elif kind in ("image", "document", "audio", "video"):
                    body = ((m.get(kind) or {}).get("caption")
                            or f"[{kind} attachment]")
                elif kind == "button":
                    body = (m.get("button") or {}).get("text") or ""
                elif kind == "interactive":
                    inter = m.get("interactive") or {}
                    body = ((inter.get("button_reply") or {}).get("title")
                            or (inter.get("list_reply") or {}).get("title")
                            or "")
                else:
                    # An unsupported type still gets filed. Staff seeing
                    # "[location]" and replying beats the customer's message
                    # vanishing because nobody wrote a handler for it.
                    body = f"[{kind or 'unsupported'} message]"

                out.append({
                    "provider_message_id": m.get("id"),
                    "from": m.get("from"),
                    "display_name": contacts.get(m.get("from")),
                    "body": body or f"[{kind} message]",
                    "timestamp": m.get("timestamp"),
                    "type": kind,
                })
    return out


def parse_statuses(payload: dict) -> list:
    """Delivery receipts, which arrive on the same webhook as messages."""
    out = []
    for entry in (payload.get("entry") or []):
        for change in (entry.get("changes") or []):
            for s in ((change.get("value") or {}).get("statuses") or []):
                out.append({
                    "provider_message_id": s.get("id"),
                    "status": (s.get("status") or "").upper(),
                    "error": ((s.get("errors") or [{}])[0].get("title")
                              if s.get("errors") else None),
                })
    return out


async def health() -> dict:
    """Whether the configured number works, without saying what the token is."""
    if not configured():
        return {"configured": False,
                "detail": ("WhatsApp is not configured. Set "
                           "WHATSAPP_ACCESS_TOKEN and "
                           "WHATSAPP_PHONE_NUMBER_ID.")}
    try:
        data = await _call("GET", f"/{phone_number_id()}")
    except HTTPException as exc:
        return {"configured": True, "reachable": False, "detail": exc.detail}
    return {
        "configured": True,
        "reachable": True,
        "number": data.get("display_phone_number"),
        "verified_name": data.get("verified_name"),
        "quality": data.get("quality_rating"),
        "signature_checked": bool(app_secret()),
        "detail": ("Signature checking is OFF because WHATSAPP_APP_SECRET is "
                   "not set. Inbound messages cannot be proven to come from "
                   "Meta." if not app_secret() else
                   "Inbound messages are signature-checked."),
    }
