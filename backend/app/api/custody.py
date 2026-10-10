"""Chain of custody: releasing goods, accepting them, and what is in between.

EVERY ROUTE NAMES ITS ACTOR
===========================
Not one route here accepts an identity from the request body. The audit of
this system found `procurement.py` taking `approved_by` as free text,
defaulting to the literal string 'Admin' -- which makes "approved by someone
else" unverifiable by construction. A custody chain cannot be built on that.

The user comes from the token, the service decides what that user's role may
do, and both ends of every hand-off are written to an append-only log.

ROLE CHECKS LIVE IN THE SERVICE, NOT HERE
=========================================
Who may release and who may accept depends on the KIND of hand-off, which is
in the request body. A `require_roles(...)` dependency would have to be the
union of every role across every kind -- which is nearly everyone, and
therefore no control at all. `custody._may()` decides per kind and says which
roles would have been allowed.
"""
from __future__ import annotations

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_authenticated_user
from app.models import User
from app.services import custody as svc

router = APIRouter(prefix='/api/custody', tags=['Custody'])


class LineIn(BaseModel):
    product_id: Optional[UUID] = None
    raw_material_id: Optional[UUID] = None
    batch_id: Optional[UUID] = None
    quantity: float
    unit: Optional[str] = None
    unit_cost: Optional[float] = None


class DispatchIn(BaseModel):
    kind: str = Field(..., min_length=3, max_length=32)
    from_warehouse_id: UUID
    to_warehouse_id: UUID
    reason: str = Field(..., min_length=3, max_length=500)
    lines: List[LineIn] = Field(..., min_length=1)
    carrier_name: Optional[str] = None
    carrier_phone: Optional[str] = None
    vehicle_details: Optional[str] = None
    waybill_number: Optional[str] = None
    notes: Optional[str] = None
    # Required for SALES_TO_VEHICLE: a van load belongs to a delivery run.
    manifest_id: Optional[UUID] = None


class ReceiveIn(BaseModel):
    # line id -> quantity that actually arrived. A line left out is taken as
    # having arrived in full, which is the common case and saves the receiver
    # retyping a correct figure.
    lines: dict
    receipt_condition: Optional[str] = None
    receipt_notes: Optional[str] = None


class ResolveIn(BaseModel):
    resolution: str = Field(..., min_length=10, max_length=2000)


@router.get('/kinds')
async def kinds(user: User = Depends(require_authenticated_user)):
    """The hand-offs, and which of them this user may release or accept.

    Returned so the UI can offer only what the person can actually do, rather
    than presenting a button that answers 403.
    """
    role = (getattr(user, 'role', '') or '').lower()
    return [
        {
            'kind': kind,
            'label': spec['label'],
            'release_roles': list(spec['release']),
            'accept_roles': list(spec['accept']),
            'can_release': role in spec['release'],
            'can_accept': role in spec['accept'],
        }
        for kind, spec in svc.KINDS.items()
    ]


@router.post('/dispatch')
async def dispatch(
    payload: DispatchIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Release goods. They leave the sending store now.

    They arrive nowhere until somebody else accepts them, so between these
    two moments they are in transit and belong to neither side.
    """
    result = await svc.dispatch(
        session, kind=payload.kind,
        from_warehouse_id=payload.from_warehouse_id,
        to_warehouse_id=payload.to_warehouse_id,
        lines=[line.model_dump() for line in payload.lines],
        reason=payload.reason, actor=user,
        carrier_name=payload.carrier_name,
        carrier_phone=payload.carrier_phone,
        vehicle_details=payload.vehicle_details,
        waybill_number=payload.waybill_number,
        notes=payload.notes, manifest_id=payload.manifest_id)
    await session.commit()
    return result


@router.post('/{transfer_id}/receive')
async def receive(
    transfer_id: UUID, payload: ReceiveIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Accept goods, recording what actually arrived.

    Refused if you are the person who released them. That is the only rule
    that makes the rest of this worth recording.
    """
    result = await svc.receive(
        session, transfer_id=transfer_id,
        lines={str(k): v for k, v in payload.lines.items()},
        actor=user, receipt_condition=payload.receipt_condition,
        receipt_notes=payload.receipt_notes)
    await session.commit()
    return result


@router.get('/in-transit')
async def in_transit(
    warehouse_id: Optional[UUID] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Goods that have left somewhere and not yet arrived anywhere."""
    return await svc.in_transit(session, warehouse_id=warehouse_id)


@router.get('/awaiting-me')
async def awaiting_me(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """What is in transit that THIS user is allowed to accept.

    The queue somebody opens in the morning. Filtered by role so a sales
    officer is not shown raw materials arriving at the factory, and excluding
    anything they released themselves -- they could not accept it anyway.
    """
    role = (getattr(user, 'role', '') or '').lower()
    acceptable = {k for k, spec in svc.KINDS.items() if role in spec['accept']}
    runs = await svc.in_transit(session)
    return [
        run for run in runs
        if run['kind'] in acceptable
        and (run.get('dispatched_by') or '') != (
            getattr(user, 'full_name', None) or getattr(user, 'username', ''))
    ]


@router.get('/discrepancies')
async def discrepancies(
    unresolved_only: bool = Query(True),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Differences between what was sent and what arrived."""
    return await svc.discrepancies(session, unresolved_only=unresolved_only)


@router.post('/{transfer_id}/resolve-discrepancy')
async def resolve_discrepancy(
    transfer_id: UUID, payload: ResolveIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Explain a difference. The quantities are not changed by this."""
    result = await svc.resolve_discrepancy(
        session, transfer_id=transfer_id, resolution=payload.resolution,
        actor=user)
    await session.commit()
    return result


@router.get('/{transfer_id}')
async def detail(
    transfer_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """One transfer: what moved, who released it, who accepted it, when."""
    return await svc.detail(session, transfer_id=transfer_id)
