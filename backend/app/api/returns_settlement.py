"""Settling a return against what the customer owes.

WHO MAY DO WHAT
===============
Linking a return to its order and settling it are ordinary sales work, so
sales staff and customer care can do both. Approving a cash refund is money
leaving the business and is admin only, and it needs a reason written against
a name -- the database will not accept one without.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_roles, require_authenticated_user
from app.models import User
from app.services import returns_settlement as svc

router = APIRouter(prefix="/api/returns", tags=["Return settlement"])

# Sales staff and customer care handle returns; marketers do not.
require_returns_desk = require_roles("admin", "sales_staff", "customer_care")


class LinkIn(BaseModel):
    sales_order_line_id: UUID


class RefundIn(BaseModel):
    reason: str


@router.get("/{return_id}/trail")
async def trail(
    return_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Everything that happened to these goods, in order.

    Open to anyone signed in: the warehouse and the factory have as much
    reason to know what came back and why as the sales desk.
    """
    return await svc.trail(session, return_id=return_id)


@router.get("/{return_id}/settlement-preview")
async def settlement_preview(
    return_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_returns_desk),
):
    """What settling this return would do to the customer's balances."""
    return await svc.preview(session, return_id=return_id)


@router.get("/order-lines")
async def candidate_lines(
    product_id: UUID = Query(...),
    customer_id: Optional[UUID] = Query(None),
    search: Optional[str] = Query(None, description="Order or invoice number"),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_returns_desk),
):
    """Order lines these goods could have come from.

    Narrowed to the product being returned, because a return hung off the
    wrong line credits a sale the goods were never part of.
    """
    where = ["sol.product_id = :p", "so.status <> 'cancelled'"]
    params = {"p": str(product_id)}
    if customer_id:
        where.append("so.customer_id = :c")
        params["c"] = str(customer_id)
    if search:
        where.append("(so.order_number ILIKE :q OR i.invoice_number ILIKE :q)")
        params["q"] = f"%{search.strip()}%"

    rows = (await session.execute(
        text(f"""
            SELECT sol.id AS line_id, sol.quantity, sol.unit_price, sol.unit,
                   so.id AS sales_order_id, so.order_number, so.order_date,
                   so.status, c.name AS customer_name, c.id AS customer_id,
                   (SELECT i2.invoice_number FROM invoices i2
                     WHERE i2.sales_order_id = so.id
                       AND i2.status <> 'cancelled'
                     ORDER BY i2.invoice_number LIMIT 1) AS invoice_number,
                   COALESCE((SELECT SUM(r.quantity) FROM returned_stock r
                              WHERE r.sales_order_line_id = sol.id
                                AND r.settlement_status <> 'void'), 0)
                       AS already_returned
              FROM sales_order_lines sol
              JOIN sales_orders so ON so.id = sol.sales_order_id
         LEFT JOIN customers c ON c.id = so.customer_id
         LEFT JOIN invoices i ON i.sales_order_id = so.id
                             AND i.status <> 'cancelled'
             WHERE {' AND '.join(where)}
          GROUP BY sol.id, sol.quantity, sol.unit_price, sol.unit, so.id,
                   so.order_number, so.order_date, so.status, c.name, c.id
          ORDER BY so.order_date DESC
             LIMIT 50"""), params)).mappings().all()

    return [{
        "sales_order_line_id": str(r["line_id"]),
        "sales_order_id": str(r["sales_order_id"]),
        "order_number": r["order_number"],
        "invoice_number": r["invoice_number"],
        "order_date": r["order_date"].isoformat() if r["order_date"] else None,
        "order_status": r["status"],
        "customer_id": str(r["customer_id"]) if r["customer_id"] else None,
        "customer_name": r["customer_name"],
        "quantity_sold": float(r["quantity"]),
        "already_returned": float(r["already_returned"]),
        "quantity_available_to_return": float(
            r["quantity"] - r["already_returned"]),
        "unit": r["unit"],
        "unit_price": float(r["unit_price"]),
    } for r in rows]


@router.post("/{return_id}/link")
async def link(
    return_id: UUID,
    data: LinkIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_returns_desk),
):
    """Attach a return to the order line the goods were sold on.

    This is what gives it a customer and a price. Nothing is credited here --
    settling is a separate call so somebody can see the effect first.
    """
    result = await svc.link_to_order_line(
        session, return_id=return_id,
        sales_order_line_id=data.sales_order_line_id, actor=user)
    await session.commit()
    return result


@router.post("/{return_id}/settle")
async def settle(
    return_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_returns_desk),
):
    """Apply the return's value: outstanding orders first, oldest first.

    Nothing is paid out here. Anything with nowhere to go becomes a credit on
    the customer's account.
    """
    result = await svc.settle(session, return_id=return_id, actor=user)
    await session.commit()
    return result


@router.post("/{return_id}/approve-refund")
async def approve_refund(
    return_id: UUID,
    data: RefundIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles("admin")),
):
    """Turn a credit on account into cash owed to the customer.

    Admin only, and it needs a reason. Paying money out because goods came
    back is a decision somebody makes, not a consequence of typing a return
    into a screen.
    """
    reason = (data.reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(
            status_code=400,
            detail=("Say why cash is going out rather than being held against "
                    "the account -- at least a sentence."))

    on_account = (await session.execute(
        text("""SELECT COALESCE(SUM(amount), 0) FROM return_credits
                 WHERE return_id = :r AND sales_order_id IS NULL
                   AND reversed_at IS NULL"""),
        {"r": str(return_id)})).scalar()
    if not on_account or float(on_account) <= 0:
        raise HTTPException(
            status_code=409,
            detail=("There is no credit on account for this return. Its value "
                    "went against orders the customer still owed, so there is "
                    "nothing to refund."))

    await session.execute(
        text("""UPDATE returned_stock
                   SET settlement_status = 'refund_approved',
                       refund_approved_by = :u, refund_approved_reason = :why
                 WHERE id = :i"""),
        {"u": str(user.id), "why": reason, "i": str(return_id)})
    await session.commit()
    return {"return_id": str(return_id), "refund_amount": float(on_account),
            "approved_by": user.full_name or user.email, "reason": reason}


@router.get("/customer/{customer_id}/credit")
async def customer_credit(
    customer_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_returns_desk),
):
    """Credit this customer holds that is not against a particular order."""
    amount = await svc.credit_on_account(session, customer_id=customer_id)
    return {"customer_id": str(customer_id), "credit_on_account": float(amount)}
