"""Resolving orders flagged paid with no money recorded, and taking payment.

Reading the list is open to anyone signed in -- a sales officer about to chase
a customer should be able to see that the order is disputed before they ring.
Deciding, and taking money, is admin: each one writes to the accounts.
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import (
    require_admin, require_authenticated_user, require_module_access)

# Confirming a payment, clearing a flag and taking money are governed by
# the module grant rather than by role alone. An admin may hand Payment
# Reconciliation to a named member of staff and have them able to USE it,
# instead of seeing a screen whose every button answers 403.
#
# Nothing is opened by default: a user with no grant stored is refused,
# and every action remains recorded against the name of whoever took it.
may_reconcile = require_module_access('paymentReconciliation')
from app.models import User
from app.services import payment_reconciliation as svc

router = APIRouter(prefix="/api/payment-reconciliation",
                   tags=["Payment reconciliation"])


class ConfirmIn(BaseModel):
    amount: float = Field(..., gt=0)
    payment_method: str = Field("unspecified")
    paid_on: date_type
    reference: Optional[str] = None
    reason: str = Field(..., min_length=10)


class ClearIn(BaseModel):
    reason: str = Field(..., min_length=10)


class TakePaymentIn(BaseModel):
    # Omitted means the whole outstanding balance. A part payment is the
    # normal case, not an exception.
    amount: Optional[float] = Field(None, gt=0)
    payment_method: str = Field("cash")
    reference: Optional[str] = None
    paid_on: Optional[date_type] = None


@router.get("")
async def mismatches(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Orders flagged paid or partial with no payment record behind them.

    Each of these customers holds a receipt saying PAID while their statement
    shows the amount outstanding. Highest value first.
    """
    return await svc.mismatches(session)


@router.post("/{sales_order_id}/confirm")
async def confirm(
    sales_order_id: UUID,
    body: ConfirmIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(may_reconcile),
):
    """The money did arrive: record it properly so the chasing stops."""
    result = await svc.confirm(
        session, sales_order_id=sales_order_id, amount=body.amount,
        payment_method=body.payment_method, paid_on=body.paid_on,
        reference=body.reference, reason=body.reason, actor=user)
    await session.commit()
    return result


@router.post("/{sales_order_id}/clear")
async def clear(
    sales_order_id: UUID,
    body: ClearIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(may_reconcile),
):
    """The money never arrived: the flag was wrong and the debt is real."""
    result = await svc.clear(session, sales_order_id=sales_order_id,
                             reason=body.reason, actor=user)
    await session.commit()
    return result


@router.get("/order/{sales_order_id}")
async def outstanding(
    sales_order_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """What is owed on an order, and whether the flag disagrees with it."""
    return await svc.outstanding_on(session, sales_order_id=sales_order_id)


@router.post("/order/{sales_order_id}/take-payment")
async def take_payment(
    sales_order_id: UUID,
    body: TakePaymentIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(may_reconcile),
):
    """Record money received, and return what the receipt should say.

    This is what a receipt is now issued from. Leaving the amount out settles
    the whole outstanding balance; anything less is a part payment, and the
    remainder stays owing against the customer where it can be chased.
    """
    result = await svc.take_payment(
        session, sales_order_id=sales_order_id, amount=body.amount,
        payment_method=body.payment_method, reference=body.reference,
        paid_on=body.paid_on, actor=user)
    await session.commit()
    return result


@router.get("/order/{sales_order_id}/receipts")
async def receipts(
    sales_order_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Every receipt issued against an order, each showing the balance as it
    stood on the day it was issued."""
    return await svc.receipts_for(session, sales_order_id=sales_order_id)
