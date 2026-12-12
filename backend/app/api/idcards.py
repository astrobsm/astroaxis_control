"""Staff ID cards: headshots, numbers, printing, settings.

Everything here needs a session. The only part of this feature that answers
an anonymous caller is `verify_staff.py`, which is a separate router mounted
in the public block of main.py so that the division is visible there rather
than buried in a decorator.

WHO MAY DO WHAT, ENFORCED HERE AND NOT IN THE MENU
==================================================
`may_manage` is the module grant. Issuing, re-issuing, revoking and the
card settings all require it. Three things do not, and each is scoped to the
caller's own record by the server rather than by a parameter they send:

    GET  /me              -- do I need to supply a photo
    POST /me/photo        -- my own photo
    GET  /me/card.pdf     -- my own card

A manager may also upload somebody else's photo, because the realistic path
for a driver with a feature phone is that the storekeeper takes it for them.
That is a different route, and it is behind the grant.
"""
from __future__ import annotations

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import io

from app.api.auth import require_authenticated_user, require_module_access
from app.db import get_session
from app.models import User
from app.services import idcard_pdf as render
from app.services import idcards as svc

router = APIRouter(prefix="/api/idcards", tags=["Staff ID cards"])
may_manage = require_module_access("idCards")


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------

class PhotoIn(BaseModel):
    image: str = Field(..., description="data:image/jpeg;base64,...")
    thumb: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    source: str = "camera"


class IssueIn(BaseModel):
    staff_id: UUID
    group: Optional[str] = None
    role_label: Optional[str] = None


class ReissueIn(BaseModel):
    staff_id: UUID
    reason: str


class RevokeIn(BaseModel):
    reason: str


class SheetIn(BaseModel):
    card_ids: List[UUID]


class SettingsIn(BaseModel):
    company_name: Optional[str] = None
    company_sub: Optional[str] = None
    prefix: Optional[str] = None
    tagline: Optional[str] = None
    footer_line: Optional[str] = None
    signatory_name: Optional[str] = None
    signatory_title: Optional[str] = None
    validity_months: Optional[int] = None
    logo_jpeg: Optional[str] = None
    signature_jpeg: Optional[str] = None


def _bad(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _jpeg(data: Optional[bytes]) -> Response:
    if not data:
        raise HTTPException(status_code=404, detail="No photograph on file.")
    return Response(content=data, media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"})


# ---------------------------------------------------------------------------
# Reference data
# ---------------------------------------------------------------------------

@router.get("/groups")
async def groups(_u: User = Depends(require_authenticated_user)):
    return [{"code": k, "label": v} for k, v in sorted(svc.GROUPS.items())]


@router.get("/settings")
async def read_settings(session: AsyncSession = Depends(get_session),
                        _u: User = Depends(require_authenticated_user)):
    # Readable by anyone signed in: it is the tagline and the website line
    # that are already printed on every card in the building.
    return await svc.get_settings(session)


@router.put("/settings")
async def write_settings(body: SettingsIn,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(may_manage)):
    try:
        return await svc.update_settings(
            session, data=body.model_dump(exclude_none=True), user=user)
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# My own record
# ---------------------------------------------------------------------------

async def _my_staff_id(session: AsyncSession, user: User):
    row = (await session.execute(text(
        "SELECT staff_id FROM users WHERE id = :i"),
        {"i": str(user.id)})).first()
    return row[0] if row and row[0] else None


@router.get("/me")
async def me(session: AsyncSession = Depends(get_session),
             user: User = Depends(require_authenticated_user)):
    """What the app asks on open: does this person still owe us a photo.

    `linked` false means this login is not tied to a staff record, so there
    is nothing to attach a photo to and nothing to card. The prompt stays
    silent in that case rather than asking for a photograph it would have
    to throw away.
    """
    staff_id = await _my_staff_id(session, user)
    if not staff_id:
        return {"linked": False, "needs_photo": False, "card": None}
    has_photo = bool(await svc.get_photo(session, staff_id=staff_id,
                                         thumb=True))
    cards = await svc.list_cards(session, staff_id=staff_id)
    live = next((c for c in cards if c["status"] == "valid"), None)
    return {
        "linked": True,
        "staff_id": str(staff_id),
        "needs_photo": not has_photo,
        "card": {"id": str(live["id"]), "staff_no": live["staff_no"],
                 "expires_on": live["expires_on"],
                 "band_label": live["band_label"]} if live else None,
    }


@router.post("/me/photo")
async def my_photo(body: PhotoIn,
                   session: AsyncSession = Depends(get_session),
                   user: User = Depends(require_authenticated_user)):
    staff_id = await _my_staff_id(session, user)
    if not staff_id:
        raise HTTPException(
            status_code=400,
            detail="This login is not linked to a staff record yet, so "
                   "there is nowhere to keep your photograph. An "
                   "administrator can link it under Staff.")
    try:
        return await svc.save_photo(
            session, staff_id=staff_id, data_url=body.image,
            thumb_url=body.thumb, user=user, source=body.source,
            width=body.width, height=body.height)
    except Exception as exc:
        raise _bad(exc)


@router.get("/me/photo")
async def my_photo_image(session: AsyncSession = Depends(get_session),
                         user: User = Depends(require_authenticated_user)):
    staff_id = await _my_staff_id(session, user)
    if not staff_id:
        raise HTTPException(status_code=404, detail="No photograph on file.")
    return _jpeg(await svc.get_photo(session, staff_id=staff_id))


@router.get("/me/card.pdf")
async def my_card(session: AsyncSession = Depends(get_session),
                  user: User = Depends(require_authenticated_user)):
    staff_id = await _my_staff_id(session, user)
    if not staff_id:
        raise HTTPException(status_code=404, detail="No card has been "
                                                    "issued to you.")
    cards = await svc.list_cards(session, staff_id=staff_id)
    live = next((c for c in cards if c["status"] == "valid"), None)
    if not live:
        raise HTTPException(
            status_code=404,
            detail="You do not have a current ID card. Ask an "
                   "administrator to issue one.")
    return await _card_pdf_response(session, card_id=live["id"], user=user,
                                    count_print=False)


# ---------------------------------------------------------------------------
# Photographs (managers, on behalf of somebody else)
# ---------------------------------------------------------------------------

@router.post("/staff/{staff_id}/photo")
async def set_photo(staff_id: UUID, body: PhotoIn,
                    session: AsyncSession = Depends(get_session),
                    user: User = Depends(may_manage)):
    try:
        return await svc.save_photo(
            session, staff_id=staff_id, data_url=body.image,
            thumb_url=body.thumb, user=user, source=body.source or "admin",
            width=body.width, height=body.height)
    except Exception as exc:
        raise _bad(exc)


@router.get("/staff/{staff_id}/photo")
async def staff_photo(staff_id: UUID, thumb: bool = False,
                      session: AsyncSession = Depends(get_session),
                      _u: User = Depends(require_authenticated_user)):
    # Any signed-in colleague may see a colleague's face: that is what the
    # staff list has always shown, as initials, and a photograph is the
    # same fact drawn better.
    return _jpeg(await svc.get_photo(session, staff_id=staff_id,
                                     thumb=thumb))


@router.delete("/staff/{staff_id}/photo")
async def drop_photo(staff_id: UUID,
                     session: AsyncSession = Depends(get_session),
                     _u: User = Depends(may_manage)):
    await session.execute(text(
        "DELETE FROM staff_photos WHERE staff_id = :s"),
        {"s": str(staff_id)})
    await session.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Cards
# ---------------------------------------------------------------------------

@router.get("/roster")
async def roster(session: AsyncSession = Depends(get_session),
                 _u: User = Depends(may_manage)):
    return await svc.roster(session)


@router.get("/cards")
async def cards(status: Optional[str] = None, staff_id: Optional[UUID] = None,
                session: AsyncSession = Depends(get_session),
                _u: User = Depends(may_manage)):
    return await svc.list_cards(session, staff_id=staff_id, status=status)


@router.get("/cards/{card_id}")
async def card_detail(card_id: UUID,
                      session: AsyncSession = Depends(get_session),
                      _u: User = Depends(may_manage)):
    rows = await svc.list_cards(session)
    card = next((c for c in rows if str(c["id"]) == str(card_id)), None)
    if not card:
        raise HTTPException(status_code=404, detail="That card does not "
                                                    "exist.")
    try:
        card["verify_url"] = svc.verify_url(
            await svc.card_token(session, card_id=card_id))
    except RuntimeError as exc:
        card["verify_url"] = None
        card["verify_error"] = str(exc)
    card["checks"] = await svc.verify_history(session, card_id=card_id)
    return card


@router.post("/cards/issue")
async def issue(body: IssueIn, session: AsyncSession = Depends(get_session),
                user: User = Depends(may_manage)):
    try:
        return await svc.issue_card(session, staff_id=body.staff_id,
                                    user=user, grp=body.group,
                                    role_label=body.role_label)
    except Exception as exc:
        raise _bad(exc)


@router.post("/cards/reissue")
async def reissue(body: ReissueIn,
                  session: AsyncSession = Depends(get_session),
                  user: User = Depends(may_manage)):
    try:
        return await svc.reissue_card(session, staff_id=body.staff_id,
                                      user=user, reason=body.reason)
    except Exception as exc:
        raise _bad(exc)


@router.post("/cards/{card_id}/revoke")
async def revoke(card_id: UUID, body: RevokeIn,
                 session: AsyncSession = Depends(get_session),
                 user: User = Depends(may_manage)):
    try:
        return await svc.revoke_card(session, card_id=card_id, user=user,
                                     reason=body.reason)
    except Exception as exc:
        raise _bad(exc)


class StaffPhoneIn(BaseModel):
    phone: str = Field(..., max_length=40)


@router.post("/staff/{staff_id}/phone")
async def set_staff_phone(staff_id: UUID, body: StaffPhoneIn,
                          session: AsyncSession = Depends(get_session),
                          user: User = Depends(may_manage)):
    """Record a staff member's phone so their card can print a contact.

    Here, rather than only in the staff module, because this is the screen
    that reports the number missing. Sending somebody elsewhere to fix a
    field this screen complains about is how a complaint gets ignored.

    Sets one column. The card is not reissued and its QR is untouched.
    """
    try:
        return await svc.set_staff_phone(session, staff_id=staff_id,
                                         phone=body.phone, user=user)
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# Printing
# ---------------------------------------------------------------------------

async def _card_for_render(session: AsyncSession, card_id) -> dict:
    """The card as it should print TODAY.

    The contact number comes from the staff record as it stands now, not
    from the copy taken when the card was issued. Nine of fourteen staff
    had no phone recorded when their card was made; adding the number
    afterwards has to be enough to fix the card, because the alternative
    is reissuing -- and reissuing derives a new QR token, so every printed
    card already in a wallet would start answering "not valid" at the gate
    over a phone number.

    The stored value is the fallback, so a card for somebody since removed
    from the staff list still prints what it always printed.
    """
    row = (await session.execute(text("""
        SELECT c.id, c.staff_no, c.full_name, c.role_label, c.band,
               c.band_label, c.photo, c.expires_on, c.revoked_at,
               COALESCE(NULLIF(TRIM(s.phone), ''),
                        NULLIF(TRIM(c.contact), '')) AS contact
        FROM staff_id_cards c
        LEFT JOIN staff s ON s.id = c.staff_id
        WHERE c.id = :i
    """), {"i": str(card_id)})).mappings().first()
    if not row:
        raise LookupError("That card does not exist.")
    card = dict(row)
    card["photo"] = bytes(card["photo"]) if card["photo"] else None
    return card


async def _card_pdf_response(session: AsyncSession, *, card_id, user,
                             count_print: bool = True) -> StreamingResponse:
    try:
        card = await _card_for_render(session, card_id)
        token = await svc.card_token(session, card_id=card_id)
    except Exception as exc:
        raise _bad(exc)
    settings = await svc.get_settings(session, with_images=True)
    pdf = render.card_pdf(card, settings, svc.verify_url(token))
    if count_print:
        await session.execute(text("""
            UPDATE staff_id_cards
               SET print_count = print_count + 1, last_printed_at = now()
             WHERE id = :i
        """), {"i": str(card_id)})
        await session.commit()
    name = f"id-card-{card['staff_no']}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf), media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{name}"',
                 "Cache-Control": "no-store"})


@router.get("/cards/{card_id}/pdf")
async def card_pdf(card_id: UUID,
                   session: AsyncSession = Depends(get_session),
                   user: User = Depends(may_manage)):
    return await _card_pdf_response(session, card_id=card_id, user=user)


@router.post("/sheet")
async def sheet(body: SheetIn, session: AsyncSession = Depends(get_session),
                user: User = Depends(may_manage)):
    """One A4 sheet, fronts beside backs, for the laminator."""
    if not body.card_ids:
        raise HTTPException(status_code=400,
                            detail="Choose at least one card.")
    settings = await svc.get_settings(session, with_images=True)
    items = []
    for cid in body.card_ids:
        try:
            card = await _card_for_render(session, cid)
            token = await svc.card_token(session, card_id=cid)
        except Exception as exc:
            raise _bad(exc)
        items.append((card, svc.verify_url(token)))
    pdf = render.sheet_pdf(items, settings)
    await session.execute(text("""
        UPDATE staff_id_cards
           SET print_count = print_count + 1, last_printed_at = now()
         WHERE id = ANY(CAST(:ids AS uuid[]))
    """), {"ids": [str(i) for i in body.card_ids]})
    await session.commit()
    return StreamingResponse(
        io.BytesIO(pdf), media_type="application/pdf",
        headers={"Content-Disposition":
                 'inline; filename="id-cards-print-sheet.pdf"',
                 "Cache-Control": "no-store"})
