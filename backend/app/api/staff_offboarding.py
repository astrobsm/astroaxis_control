"""Taking somebody off the staff, and the archive of people who have left.

Admin only. Ending somebody's employment and closing their access is not a
thing any signed-in user should be able to do, and the record carries the name
of whoever did it.
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_admin, require_authenticated_user
from app.models import User
from app.services import staff_offboarding as svc

router = APIRouter(prefix="/api/staff-archive", tags=["Staff archive"])


class TerminateIn(BaseModel):
    category: str = Field(..., description="RESIGNED | DISMISSED | REDUNDANT "
                                           "| CONTRACT_ENDED | RETIRED | "
                                           "DECEASED | OTHER")
    reason: str = Field(..., min_length=10)
    terminated_on: Optional[date_type] = None
    rehire_eligible: Optional[bool] = None


@router.get("")
async def list_archive(
    category: Optional[str] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Former staff, most recent first.

    Readable by anyone signed in: knowing that somebody no longer works here
    is exactly what stops goods being released to them.
    """
    return await svc.archive(session, category=category)


@router.post("/{staff_id}/terminate")
async def terminate(
    staff_id: UUID,
    body: TerminateIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Record that somebody has left and lock their login.

    Their history is kept. For a dismissal over theft those records are the
    evidence of what happened and the ledger is built from them -- see the
    service module for why deleting them would be the wrong instinct.
    """
    result = await svc.terminate(
        session, staff_id=staff_id, category=body.category,
        reason=body.reason, actor=user, on=body.terminated_on,
        rehire_eligible=body.rehire_eligible)
    await session.commit()
    return result
