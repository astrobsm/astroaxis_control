"""QMS readiness: what must exist, what does, and what is still missing.

Reading is open to anyone signed in -- the people who run the rooms are the
ones who close the gaps, and a readiness board nobody can see is a board
nobody acts on. Linking, excusing and assigning are admin, because each one
changes what the company claims to have in place.
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_admin, require_authenticated_user
from app.models import User
from app.services import qms as svc
from app.services.qms_catalogue import SECTIONS, by_section

router = APIRouter(prefix="/api/qms", tags=["QMS readiness"])


class LinkIn(BaseModel):
    document_id: Optional[str] = None
    sop_code: Optional[str] = None


class NotApplicableIn(BaseModel):
    reason: str = Field(..., min_length=10)


class AssignIn(BaseModel):
    owner: Optional[str] = None
    target_date: Optional[date_type] = None
    notes: Optional[str] = None


@router.get("")
async def overview(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Readiness by section, with every open requirement named.

    A document still in draft counts separately from one in force. Both are
    progress; only the second answers an inspector.
    """
    return await svc.overview(session)


@router.get("/catalogue")
async def catalogue(
    user: User = Depends(require_authenticated_user),
):
    """The required set itself, grouped the way an inspection works through it."""
    return {"sections": SECTIONS, "by_section": by_section()}


@router.post("/seed")
async def seed(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Put the required set in place. Safe to run again; nothing is reset."""
    result = await svc.seed(session)
    await session.commit()
    return result


@router.post("/drafts/{area}")
async def load_drafts(
    area: str,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Load drafted procedures for an area into the register.

    They arrive as DRAFT and stay there until somebody has read each one
    against what the plant actually does and taken it through review and
    approval. A procedure that has not been checked against the floor is the
    kind an inspector reads back to you.
    """
    result = await svc.load_drafts(session, area=area, actor=user)
    await session.commit()
    return result


@router.get("/validate")
async def validate(
    user: User = Depends(require_authenticated_user),
):
    """Check the drafted set against itself.

    No tool can confirm a procedure describes what the plant does -- only
    somebody standing in the room can. What this proves is that the set does
    not contradict itself: no dangling references, no undeclared forms, no
    undefined roles, no names where posts belong, nothing left unfinished.
    Those are the errors a person reading one document at a time never sees.
    """
    from app.services.qms_validate import validate_all
    return validate_all()


@router.get("/suggested-links")
async def suggested_links(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Where an SOP already written appears to answer a requirement.

    Proposed only. Accepting is a person's decision, because a gap closed by
    a document that nearly fits is still a gap.
    """
    return await svc.suggest_links(session)


@router.post("/{code}/link")
async def link(
    code: str,
    body: LinkIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Record that a document or an existing SOP satisfies a requirement."""
    result = await svc.link(session, code=code, document_id=body.document_id,
                            sop_code=body.sop_code, actor=user)
    await session.commit()
    return result


@router.post("/{code}/not-applicable")
async def not_applicable(
    code: str,
    body: NotApplicableIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Mark a requirement as not applying here, with a reason."""
    result = await svc.set_not_applicable(session, code=code,
                                          reason=body.reason, actor=user)
    await session.commit()
    return result


@router.post("/{code}/assign")
async def assign(
    code: str,
    body: AssignIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Give an open requirement an owner and a date."""
    result = await svc.assign(session, code=code, owner=body.owner,
                              target_date=body.target_date, notes=body.notes,
                              actor=user)
    await session.commit()
    return result
