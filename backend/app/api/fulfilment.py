"""Dispatch and proof of delivery.

Every mutating route records who, when and where through the service. The
location comes from the headers the app already sends on every request
(X-Geo-Position / X-Geo-Status), so nothing here has to be remembered by the
caller.

WHO MAY DO WHAT
===============
Reading the board is open to anybody granted the module. The three acts that
move goods are not:

  assemble            the module grant (a store supervisor)
  handover            the module grant -- but it needs TWO staff codes, so
                      the grant alone cannot produce one
  confirm delivery    the module grant, and the CUSTOMER's code
  override            admin only, with a reason, kept forever
"""
from __future__ import annotations

import os
import re
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import (require_admin, require_authenticated_user,
                          require_module_access)
from app.models import User
from app.services import fulfilment as svc
from app.services.audit import client_ip, device_position

router = APIRouter(prefix="/api/fulfilment", tags=["Dispatch and delivery"])

may_dispatch = require_module_access("deliveryDesk")

SITE = os.getenv("PUBLIC_SITE_URL", "https://erp.bonnesantemedicals.com")


def _where(request: Request) -> dict:
    """Where and from what this request came. Same source as the audit trail."""
    pos = device_position(request)
    return {"lat": pos.get("gps_lat"), "lng": pos.get("gps_lng"),
            "accuracy_m": pos.get("gps_accuracy_m"),
            "gps_status": pos.get("gps_status"), "ip": client_ip(request)}


# ---------------------------------------------------------------------------

class AssembleIn(BaseModel):
    parcel_count: int = Field(..., ge=1, le=999)
    notes: Optional[str] = Field(None, max_length=500)


class HandoverIn(BaseModel):
    # Who: the staff code, which is not a secret.
    releaser_code: str = Field(..., min_length=3, max_length=12)
    receiver_code: str = Field(..., min_length=3, max_length=12)
    # Consent: the six digits only that person knows.
    releaser_pin: str = Field(..., min_length=4, max_length=12)
    receiver_pin: str = Field(..., min_length=4, max_length=12)


class DeliverIn(BaseModel):
    pin: Optional[str] = Field(None, max_length=12)
    token: Optional[str] = Field(None, max_length=128)
    recipient_name: Optional[str] = Field(None, max_length=255)


class ReasonIn(BaseModel):
    reason: str = Field(..., min_length=5, max_length=500)
    recipient_name: Optional[str] = Field(None, max_length=255)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

@router.get("/awaiting-assembly")
async def awaiting(session: AsyncSession = Depends(get_session),
                   _u: User = Depends(require_authenticated_user)):
    """Confirmed orders nobody has packed yet."""
    return await svc.awaiting_assembly(session)


@router.get("/board")
async def board(stage: Optional[str] = None, mine: Optional[str] = None,
                session: AsyncSession = Depends(get_session),
                user: User = Depends(require_authenticated_user)):
    """Everything in flight. `mine=me` shows only what is signed out to you."""
    who = str(user.id) if mine == "me" else mine
    return await svc.board(session, stage=stage, mine=who)


@router.get("/order/{sales_order_id}")
async def one(sales_order_id: UUID,
              session: AsyncSession = Depends(get_session),
              _u: User = Depends(require_authenticated_user)):
    lines = await svc.order_lines(session, sales_order_id=sales_order_id)
    chain = await svc.trail(session, sales_order_id=sales_order_id)
    return {"lines": lines, "trail": chain["items"]}


@router.get("/overrides")
async def override_report(days: int = 90,
                          session: AsyncSession = Depends(get_session),
                          _a: User = Depends(require_admin)):
    """Deliveries recorded without the customer's code."""
    return await svc.overrides(session, days=days)


# ---------------------------------------------------------------------------
# Acting
# ---------------------------------------------------------------------------

@router.post("/order/{sales_order_id}/assemble")
async def assemble(sales_order_id: UUID, body: AssembleIn, request: Request,
                   session: AsyncSession = Depends(get_session),
                   user: User = Depends(may_dispatch)):
    result = await svc.assemble(
        session, sales_order_id=sales_order_id, actor=user,
        parcel_count=body.parcel_count, notes=body.notes,
        where=_where(request))
    await session.commit()
    return result


@router.post("/order/{sales_order_id}/handover")
async def handover(sales_order_id: UUID, body: HandoverIn, request: Request,
                   session: AsyncSession = Depends(get_session),
                   user: User = Depends(may_dispatch)):
    result = await svc.handover(
        session, sales_order_id=sales_order_id,
        releaser_code=body.releaser_code, receiver_code=body.receiver_code,
        releaser_pin=body.releaser_pin, receiver_pin=body.receiver_pin,
        actor=user, where=_where(request))
    await session.commit()
    return result


@router.post("/order/{sales_order_id}/deliver")
async def deliver(sales_order_id: UUID, body: DeliverIn, request: Request,
                  session: AsyncSession = Depends(get_session),
                  user: User = Depends(may_dispatch)):
    if not body.pin and not body.token:
        raise HTTPException(
            status_code=400,
            detail="Scan the customer's QR code or enter their four-digit "
                   "delivery code.")
    result = await svc.confirm_delivery(
        session, sales_order_id=sales_order_id, actor=user,
        pin=body.pin, token=body.token,
        recipient_name=body.recipient_name, where=_where(request))
    await session.commit()
    return result


@router.post("/order/{sales_order_id}/override")
async def override(sales_order_id: UUID, body: ReasonIn, request: Request,
                   session: AsyncSession = Depends(get_session),
                   user: User = Depends(require_admin)):
    """Admin only. The customer could not produce their code."""
    result = await svc.override_delivery(
        session, sales_order_id=sales_order_id, actor=user,
        reason=body.reason, recipient_name=body.recipient_name,
        where=_where(request))
    await session.commit()
    return result


@router.post("/order/{sales_order_id}/failed")
async def failed(sales_order_id: UUID, body: ReasonIn, request: Request,
                 session: AsyncSession = Depends(get_session),
                 user: User = Depends(may_dispatch)):
    result = await svc.mark_failed(
        session, sales_order_id=sales_order_id, actor=user,
        reason=body.reason, where=_where(request))
    await session.commit()
    return result


# ---------------------------------------------------------------------------
# The customer's code
# ---------------------------------------------------------------------------

def _wa_number(phone: Optional[str]) -> Optional[str]:
    """A Nigerian number in the form wa.me wants: 234XXXXXXXXXX."""
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return None
    if digits.startswith("234"):
        return digits
    return "234" + digits[-10:] if len(digits) >= 10 else None


@router.get("/order/{sales_order_id}/code")
async def reveal_code(sales_order_id: UUID, request: Request,
                      session: AsyncSession = Depends(get_session),
                      user: User = Depends(require_authenticated_user)):
    """Show the customer's code again, to the two people entitled to it.

    Not behind the dispatch module on purpose: the people who may see this
    are the ADMIN and the SALES PERSON WHO CREATED THE ORDER, which is a
    different question from who may work the dispatch desk. Anyone running
    the dispatch desk is precisely who must not see it.
    """
    out = await svc.reveal_code(session, sales_order_id=sales_order_id,
                                viewer=user, where=_where(request))
    await session.commit()

    from urllib.parse import quote
    body = svc.customer_message(
        order_number=out["order_number"], customer=out["customer"],
        pin=out["pin"], token=out["token"], base_url=SITE)
    phone = (await session.execute(text(
        "SELECT c.phone FROM sales_orders so "
        "  JOIN customers c ON c.id = so.customer_id WHERE so.id = :o"),
        {"o": str(sales_order_id)})).scalar()
    wa = _wa_number(phone)
    return {**out, "message": body, "link": f"{SITE}/d/{out['token']}",
            "whatsapp_url": (f"https://wa.me/{wa}?text={quote(body)}"
                             if wa else None)}


@router.post("/order/{sales_order_id}/issue-code")
async def issue_code(sales_order_id: UUID, request: Request,
                     reissue: bool = False,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(may_dispatch)):
    """Mint the customer's delivery code and hand back how to send it.

    THE CODE IS RETURNED ONCE. It is stored only as a hash, so this response
    is the only time anybody sees it. Send it before you close the dialog.

    Two ways out, because the WhatsApp Cloud API is not configured on this
    installation (WHATSAPP_ACCESS_TOKEN and the phone number id are empty),
    so nothing can be sent automatically today:

      * `whatsapp_url` -- a wa.me link that opens the message, already
        written, in the sender's OWN WhatsApp. Works now, no credentials.
      * `message` -- the same text, to read out or send by SMS.

    When the Cloud API is configured this route will send directly and say so
    in `sent`; until then it reports honestly that it did not.
    """
    row = (await session.execute(text("""
        SELECT so.order_number, c.name AS customer, c.phone
          FROM sales_orders so JOIN customers c ON c.id = so.customer_id
         WHERE so.id = :o
    """), {"o": str(sales_order_id)})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Order not found")

    issued = await svc.issue_code(session, sales_order_id=sales_order_id,
                                  actor=user, reissue=reissue)

    body = svc.customer_message(
        order_number=row["order_number"], customer=row["customer"],
        pin=issued["pin"], token=issued["token"], base_url=SITE)

    sent = False
    channel = "wa_link"
    note = ("WhatsApp sending is not configured on this server, so nothing "
            "was sent automatically. Use the button to send it from your own "
            "WhatsApp, or read the code to the customer.")

    # Try the Cloud API only if it is actually configured. Calling it with an
    # empty token produces a confusing provider error and a half-written
    # record; checking first is the difference between "not set up" and
    # "broken".
    if os.getenv("WHATSAPP_ACCESS_TOKEN") and os.getenv("WHATSAPP_PHONE_NUMBER_ID"):
        try:
            from app.services import whatsapp
            await whatsapp.send_text(to=row["phone"] or "", body=body)
            sent, channel = True, "cloud_api"
            note = "Sent to the customer on WhatsApp."
        except Exception as exc:  # noqa: BLE001 -- the code must still reach a human
            note = (f"WhatsApp send failed ({str(exc)[:120]}). Send it from "
                    f"your own WhatsApp with the button, or read it out.")
            channel = "failed"

    await session.execute(text("""
        UPDATE delivery_codes
           SET sent_to = :to, sent_at = NOW(), send_channel = :ch,
               send_note = :note
         WHERE sales_order_id = :o
    """), {"to": row["phone"], "ch": channel, "note": note[:500],
           "o": str(sales_order_id)})
    await session.commit()

    wa = _wa_number(row["phone"])
    from urllib.parse import quote
    return {
        "order_number": row["order_number"],
        "customer": row["customer"],
        "phone": row["phone"],
        # Shown once. Not retrievable afterwards, by anyone.
        "pin": issued["pin"],
        "qr_url": f"{SITE}/d/{issued['token']}",
        "expires_at": issued["expires_at"],
        "reissued": issued["reissued"],
        "message": body,
        "whatsapp_url": (f"https://wa.me/{wa}?text={quote(body)}" if wa else None),
        "sent": sent,
        "channel": channel,
        "note": note,
        "warning": ("This code is shown once and cannot be read back. Send it "
                    "now, before closing this window."),
    }
