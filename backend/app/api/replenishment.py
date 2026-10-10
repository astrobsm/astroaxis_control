"""Raising purchase requests for consumables that have run low.

APPROVAL IS NOT HERE
====================
These requests go through `/api/procurement/requests/{id}/approve`, which
already requires admin and already refuses self-approval against a real user
id. A second approval route for the same object would be a second place to
get the rule wrong.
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
from app.services import replenishment as svc

router = APIRouter(prefix='/api/replenishment', tags=['Replenishment'])

RAISE_ROLES = ("admin", "factory_supervisor", "production_staff")


class LineIn(BaseModel):
    raw_material_id: UUID
    quantity: float
    notes: Optional[str] = None


class RequestIn(BaseModel):
    warehouse_id: UUID
    lines: List[LineIn] = Field(..., min_length=1)
    priority: str = 'normal'
    needed_by: Optional[date_type] = None
    justification: Optional[str] = None
    # Set deliberately when the first order really has been forgotten.
    allow_duplicate: bool = False


@router.get('/suggestions')
async def suggestions(
    warehouse_id: Optional[UUID] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """What to order, with anything already on order deducted."""
    return await svc.suggestions(session, warehouse_id=warehouse_id)


@router.get('/on-order')
async def on_order(
    warehouse_id: Optional[UUID] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Quantity requested and not yet received, per material.

    Reported so nobody orders twice. NOT to be added to available stock: a
    request is a promise to buy, not goods on a shelf.
    """
    return await svc.on_order(session, warehouse_id=warehouse_id)


@router.get('')
async def listing(
    status: Optional[str] = Query(None, description="open | submitted | "
                                                    "approved | rejected | all"),
    limit: int = Query(60, ge=1, le=300),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Consumable replenishment requests, newest first."""
    return await svc.listing(session, status=status, limit=limit)


@router.post('')
async def create_request(
    payload: RequestIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles(*RAISE_ROLES)),
):
    """Raise a request. Nothing is ordered and no stock changes."""
    result = await svc.create_request(
        session, warehouse_id=payload.warehouse_id,
        lines=[line.model_dump() for line in payload.lines],
        actor=user, priority=payload.priority, needed_by=payload.needed_by,
        justification=payload.justification,
        allow_duplicate=payload.allow_duplicate)
    await session.commit()
    return result


@router.get('/{request_id}')
async def detail(
    request_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """One request and its lines."""
    return await svc.detail(session, request_id=request_id)
