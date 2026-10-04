"""Paystack, over httpx, with nothing trusted that has not been re-queried.

NO SDK, AND THAT IS NOT A PREFERENCE
====================================
`deploy.ps1` uploads the backend folder into a bind-mounted container and
never rebuilds the image, so a line added to `requirements.txt` installs
nothing. The same constraint produced the hand-written AWS signing in
`objectstore.py`, and the same answer applies: Paystack is a plain HTTPS API
and `httpx` is already in the image.

THE RULE THIS MODULE EXISTS TO ENFORCE
======================================
**A webhook never settles anything on its own.**

Paystack signs its callbacks with HMAC-SHA512 of the raw body under the secret
key, and that signature is checked in constant time. It is still not enough.
If the secret key ever leaks, a forged callback passes the signature check --
but it cannot invent a transaction that Paystack's own API will confirm. So
every webhook that claims a payment is re-queried against
`/transaction/verify` before a single row changes, and the verified amount and
reference are what get used, not the ones in the callback body.

That is the difference between "the message was signed" and "the money
arrived", and only the second is worth acting on.

MONEY IS IN KOBO HERE
=====================
Paystack works in the minor unit. So does `payment_intents.amount_kobo`, so
nothing is rounded between what is asked for and what is charged. Conversion
to naira happens once, at the ledger boundary, where the rest of this system
works in naira.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

import httpx
from fastapi import HTTPException

API_ROOT = "https://api.paystack.co"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)


def secret_key() -> str:
    """The key, or a refusal.

    Deliberately not defaulted to empty and allowed to fail at the API: a
    missing key should say that payment is not configured on this server,
    not produce an authentication error from Paystack that reads like their
    outage.
    """
    key = os.getenv("PAYSTACK_SECRET_KEY")
    if not key:
        raise HTTPException(
            status_code=503,
            detail=("Payment is not configured on this server. Set "
                    "PAYSTACK_SECRET_KEY."))
    return key


def public_key() -> Optional[str]:
    return os.getenv("PAYSTACK_PUBLIC_KEY") or None


def webhook_path() -> str:
    path = os.getenv("PAYSTACK_WEBHOOK_PATH")
    if not path:
        raise HTTPException(
            status_code=503,
            detail="PAYSTACK_WEBHOOK_PATH is not set on this server.")
    return path


def is_test_key() -> bool:
    return (os.getenv("PAYSTACK_SECRET_KEY") or "").startswith("sk_test_")


def to_kobo(naira) -> int:
    """Naira to kobo, rounded once and only here."""
    d = Decimal(str(naira or 0)).quantize(Decimal("0.01"),
                                          rounding=ROUND_HALF_UP)
    return int(d * 100)


def to_naira(kobo) -> Decimal:
    return (Decimal(int(kobo or 0)) / 100).quantize(Decimal("0.01"))


def verify_signature(raw_body: bytes, signature: Optional[str]) -> bool:
    """Whether Paystack signed this body.

    HMAC-SHA512 under the secret key, compared in constant time so the
    endpoint cannot be probed a character at a time by measuring how long a
    wrong guess takes.
    """
    if not signature:
        return False
    expected = hmac.new(
        secret_key().encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)


async def _call(method: str, path: str, **kwargs) -> dict:
    headers = {"Authorization": f"Bearer {secret_key()}",
               "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.request(
                method, f"{API_ROOT}{path}", headers=headers, **kwargs)
    except httpx.RequestError as exc:
        # Said plainly rather than as a 500: the caller's own system is fine
        # and the useful action is to retry, not to investigate this one.
        raise HTTPException(
            status_code=502,
            detail=(f"Could not reach Paystack ({type(exc).__name__}). "
                    f"Nothing was charged. Try again shortly."))

    try:
        body = response.json()
    except ValueError:
        raise HTTPException(
            status_code=502,
            detail=f"Paystack returned a non-JSON response ({response.status_code}).")

    if not body.get("status"):
        raise HTTPException(
            status_code=400,
            detail=f"Paystack refused the request: {body.get('message')}")
    return body.get("data") or {}


async def initialise(
    *, reference: str, amount_kobo: int, email: str,
    callback_url: Optional[str] = None, metadata: Optional[dict] = None,
) -> dict:
    """Ask Paystack for a checkout link.

    `reference` is OURS, not Paystack's. Generating it here means a webhook
    can be tied back to an intent this system created, and a reference nobody
    here issued is refused rather than acted on.
    """
    payload = {
        "reference": reference,
        "amount": int(amount_kobo),
        "email": email,
        "currency": "NGN",
    }
    if callback_url:
        payload["callback_url"] = callback_url
    if metadata:
        payload["metadata"] = metadata

    data = await _call("POST", "/transaction/initialize", json=payload)
    return {
        "authorization_url": data.get("authorization_url"),
        "access_code": data.get("access_code"),
        "reference": data.get("reference") or reference,
    }


async def verify(reference: str) -> dict:
    """What Paystack says about a transaction, which is the only thing we act on.

    Returns the amount and status AS PAYSTACK HOLDS THEM. A caller comparing
    these to a webhook body is doing exactly the right thing.
    """
    data = await _call("GET", f"/transaction/verify/{reference}")
    return {
        "status": data.get("status"),
        "amount_kobo": int(data.get("amount") or 0),
        "currency": data.get("currency"),
        "reference": data.get("reference"),
        "paid_at": data.get("paid_at") or data.get("paidAt"),
        "channel": data.get("channel"),
        "gateway_response": data.get("gateway_response"),
        "fees_kobo": int(data.get("fees") or 0),
        "customer_email": (data.get("customer") or {}).get("email"),
    }


async def health() -> dict:
    """Whether the configured key works, without saying what it is."""
    try:
        await _call("GET", "/transaction/totals")
    except HTTPException as exc:
        return {"reachable": False, "detail": exc.detail,
                "mode": "test" if is_test_key() else "live"}
    return {
        "reachable": True,
        "mode": "test" if is_test_key() else "live",
        "note": ("Test mode: the full flow runs, with Paystack's test cards, "
                 "and no real money moves."
                 if is_test_key() else
                 "LIVE mode. Payments made here are real."),
    }
