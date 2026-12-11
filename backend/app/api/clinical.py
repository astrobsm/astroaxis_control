"""Clinical product information for the field.

Readable by anyone signed in: a sales officer answering a customer and a
marketer detailing a clinic need the same facts, and so does customer care
taking a phone call.

Nobody edits it here. What a representative says about a medical device is a
product claim, so changing the content is an approval route rather than a
text box, and approving is admin.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_admin, require_authenticated_user
from app.models import User
from app.services import clinical as svc

router = APIRouter(prefix="/api/clinical", tags=["Clinical information"])


class ApproveIn(BaseModel):
    approved_by: str = Field(..., min_length=3)
    kind: str = "dossier"


@router.get("/dossiers")
async def dossiers(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Every product dossier, with its contraindications on the list itself.

    The warnings are returned on the summary as well as the detail, so
    somebody scanning the list sees them without opening anything.
    """
    return await svc.dossiers(session)


@router.get("/dossiers/{code}")
async def dossier(
    code: str,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """One product in full: composition, mechanism, indications, use,
    contraindications, precautions, storage, evidence and FAQs."""
    return await svc.dossier(session, code=code)


@router.get("/search")
async def search(
    q: str = Query(..., min_length=2),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Find an answer fast.

    A representative is asked something in a clinic and has seconds. If
    nothing matches, the answer says so rather than returning the nearest
    thing -- improvising about a medical device is how a claim gets made that
    nobody can stand behind.
    """
    result = await svc.search(session, q=q)
    await session.commit()
    return result


@router.get("/for-product/{product_id}")
async def for_product(
    product_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """The clinical dossier covering a product in the catalogue."""
    return await svc.for_product(session, product_id=product_id)


@router.get("/resources")
async def resources(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Teaching material: the wound care seminar, section by section."""
    return await svc.resources(session)


@router.post("/seed")
async def seed(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Load the dossiers and seminar from the source documents.

    Safe to run again; approved content is never pushed back to draft.
    """
    result = await svc.seed(session, actor=user)
    await session.commit()
    return result


@router.post("/{code}/approve")
async def approve(
    code: str,
    body: ApproveIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Confirm this content matches what is registered for the product."""
    result = await svc.approve(session, code=code,
                               approved_by=body.approved_by, kind=body.kind)
    await session.commit()
    return result
