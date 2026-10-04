"""Payment links, the staff-verified route, and the reconciliation report."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_admin, require_distribution_access
from app.models import User
from app.services import paystack
from app.services import payments as svc

router = APIRouter(prefix='/api/payments', tags=['Payments'])


class LinkIn(BaseModel):
    invoice_id: UUID
    email: Optional[str] = None


class ManualIn(BaseModel):
    invoice_id: UUID
    amount: Decimal = Field(..., gt=0)
    bank_account: str = Field(..., min_length=3, max_length=120)
    bank_reference: str = Field(..., min_length=3, max_length=160)
    value_date: date
    method: str = 'BANK_TRANSFER'
    evidence_url: Optional[str] = None
    note: Optional[str] = None


@router.get('/gateway-health')
async def gateway_health(
    _user: User = Depends(require_distribution_access),
):
    """Whether the configured Paystack key works, and which mode it is.

    Says nothing about what the key is.
    """
    return await paystack.health()


@router.post('/links', status_code=201)
async def create_link(
    body: LinkIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """A Paystack checkout link for what is still owed on an invoice."""
    result = await svc.create_payment_link(
        session, invoice_id=body.invoice_id, email=body.email, actor=user)
    await session.commit()
    return result


@router.post('/manual-approvals', status_code=201)
async def approve_manual(
    body: ManualIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """Record that a person checked the bank and the money is there.

    Refused if you took the order: the simplest version of the problem the
    invoice cash notice exists for is the person who sold it also confirming
    it was paid.
    """
    result = await svc.approve_manual_payment(
        session, invoice_id=body.invoice_id, amount=body.amount,
        bank_account=body.bank_account, bank_reference=body.bank_reference,
        value_date=body.value_date, method=body.method,
        evidence_url=body.evidence_url, note=body.note, actor=user)
    await session.commit()
    return result


@router.get('/unreconciled')
async def unreconciled(
    days: int = Query(90, ge=1, le=365),
    session: AsyncSession = Depends(get_session),
    _user: User = Depends(require_distribution_access),
):
    """Manual approvals nobody has matched to a bank credit."""
    return await svc.unreconciled(session, days=days)


@router.post('/unreconciled/{approval_id}/reconcile')
async def reconcile(
    approval_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Confirm an approval matches a credit on the bank statement."""
    result = await svc.mark_reconciled(session, approval_id=approval_id,
                                       actor=user)
    await session.commit()
    return result
