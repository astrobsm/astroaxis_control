"""End-of-day consumables records: open, fill in, check, post.

WHO MAY DO WHICH STEP
=====================
Recording and checking are deliberately different permissions. If the same
role could do both, the separation the service enforces between two PEOPLE
would still hold, but nothing would stop a factory where only one person has
the role -- and then the check never happens because it cannot.

Posting is narrower still: it is the step that changes stock.
"""
from __future__ import annotations

from datetime import date as date_type
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_authenticated_user, require_roles
from app.models import User
from app.services import consumption as svc

router = APIRouter(prefix='/api/consumption', tags=['Consumption'])

RECORD_ROLES = ("admin", "factory_supervisor", "production_staff")
CHECK_ROLES = ("admin", "factory_supervisor")
POST_ROLES = ("admin", "factory_supervisor")


class OpenIn(BaseModel):
    warehouse_id: UUID
    record_date: Optional[date_type] = None
    shift: Optional[str] = Field(None, max_length=32)


class LineIn(BaseModel):
    line_id: UUID
    quantity_consumed: float = 0
    quantity_damaged: float = 0
    damage_reason: Optional[str] = None
    physical_closing: Optional[float] = None
    discrepancy_reason: Optional[str] = None
    remarks: Optional[str] = None


class SaveIn(BaseModel):
    lines: List[LineIn]
    remarks: Optional[str] = None


class ReasonIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)


@router.get('')
async def listing(
    status: Optional[str] = Query(None),
    limit: int = Query(60, ge=1, le=300),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Records, newest day first."""
    return await svc.listing(session, status=status, limit=limit)


@router.post('/open')
async def open_record(
    payload: OpenIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles(*RECORD_ROLES)),
):
    """Start a day's record, loaded with every tracked consumable.

    Returns the existing record if one is already open for that day, rather
    than creating a second: two records for one day means the same
    consumption can be posted twice by two people who each think they are
    the one doing it.
    """
    result = await svc.open_record(
        session, warehouse_id=payload.warehouse_id,
        record_date=payload.record_date, shift=payload.shift, actor=user)
    await session.commit()
    return result


@router.get('/{record_id}')
async def detail(
    record_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """One record, with the day's arithmetic worked out."""
    return await svc.detail(session, record_id=record_id)


@router.put('/{record_id}/lines')
async def save_lines(
    record_id: UUID, payload: SaveIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles(*RECORD_ROLES)),
):
    """Save the day's figures. Moves no stock."""
    result = await svc.save_lines(
        session, record_id=record_id,
        lines=[line.model_dump() for line in payload.lines],
        remarks=payload.remarks, actor=user)
    await session.commit()
    return result


@router.post('/{record_id}/submit')
async def submit(
    record_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles(*RECORD_ROLES)),
):
    """Hand the record on for checking. Still moves no stock."""
    result = await svc.submit(session, record_id=record_id, actor=user)
    await session.commit()
    return result


@router.post('/{record_id}/approve')
async def approve(
    record_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles(*CHECK_ROLES)),
):
    """Check somebody else's figures. Refused if they are your own."""
    result = await svc.approve(session, record_id=record_id, actor=user)
    await session.commit()
    return result


@router.post('/{record_id}/return')
async def send_back(
    record_id: UUID, payload: ReasonIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles(*CHECK_ROLES)),
):
    """Send a record back for correction, with a reason."""
    result = await svc.send_back(session, record_id=record_id,
                                 reason=payload.reason, actor=user)
    await session.commit()
    return result


@router.post('/{record_id}/post')
async def post(
    record_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles(*POST_ROLES)),
):
    """Write the day's movements. Safe to call twice; it deducts once."""
    result = await svc.post(session, record_id=record_id, actor=user)
    await session.commit()
    return result


@router.post('/{record_id}/reverse')
async def reverse(
    record_id: UUID, payload: ReasonIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles("admin")),
):
    """Undo a posted record by posting its mirror. Nothing is deleted."""
    result = await svc.reverse(session, record_id=record_id,
                               reason=payload.reason, actor=user)
    await session.commit()
    return result
