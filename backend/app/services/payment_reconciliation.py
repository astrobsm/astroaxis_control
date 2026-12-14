"""Orders flagged paid with no money recorded, and taking a payment properly.

TWO JOBS
========
`mismatches` finds orders the system cannot explain: the flag says paid, and
no Payment row exists. Those customers hold a receipt saying PAID while their
statement shows the full amount outstanding.

`take_payment` is the replacement for the path that created them. A payment is
recorded first and the receipt is produced from it, so no receipt can exist
without the money behind it.

NOTHING IS REPAIRED AUTOMATICALLY
=================================
Only the business knows whether the cash arrived. Confirming a payment that
never came writes revenue into the accounts that does not exist; clearing one
that did come chases a customer who has already paid. Both are worse than the
present confusion, which at least is visible. So each order is decided by a
person, with a reason, against their name.

PART PAYMENT IS THE NORMAL CASE, NOT AN EXCEPTION
=================================================
`take_payment` accepts any amount up to what is outstanding. A part payment
produces a receipt for what was received and leaves the remainder owing
against the customer, where the statement and the debtors list will carry it.
The balance at the moment of the receipt is stored on the payment, so a
receipt reprinted next year still says what it said on the day.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.receivables import (
    ensure_invoice_for_order, record_payment, recompute_invoice_paid)

CENT = Decimal("0.01")


def _money(v) -> Decimal:
    if v is None:
        return Decimal("0.00")
    return Decimal(str(v)).quantize(CENT, rounding=ROUND_HALF_UP)


async def _actor_name(actor) -> str:
    return (getattr(actor, "full_name", None)
            or getattr(actor, "email", None) or "unknown")


def _actor_id(actor):
    """The recorder's identity, beside the name they had at the time.

    A name is not an identity: two people can share one, and renaming
    somebody would otherwise rewrite who took the money. The name is kept as
    well, because it is what the record SAID -- the same reason the audit
    trail copies a name rather than joining to one.
    """
    raw = getattr(actor, "id", None)
    return str(raw) if raw else None


# ---------------------------------------------------------------------------
# What the system cannot explain
# ---------------------------------------------------------------------------

async def mismatches(session: AsyncSession) -> dict:
    """Orders flagged paid or partial with no Payment row behind them.

    Ordered by value: the decision worth making first is the one carrying the
    most money, not the oldest.
    """
    rows = (await session.execute(text("""
        SELECT so.id, so.order_number, so.order_date::date AS order_date,
               so.payment_status, so.payment_date, so.total_amount,
               c.id AS customer_id, c.name AS customer,
               (SELECT i.id FROM invoices i
                 WHERE i.sales_order_id = so.id AND i.status <> 'cancelled'
                 LIMIT 1) AS invoice_id,
               (CURRENT_DATE - so.order_date::date) AS age_days,
               (SELECT COUNT(*) FROM payment_reconciliations r
                 WHERE r.sales_order_id = so.id) AS decisions
          FROM sales_orders so
          LEFT JOIN customers c ON c.id = so.customer_id
         WHERE so.status <> 'cancelled'
           AND so.payment_status IN ('paid', 'partial')
           AND NOT EXISTS (
               SELECT 1 FROM payments p
                 JOIN invoices i2 ON i2.id = p.invoice_id
                WHERE i2.sales_order_id = so.id)
      ORDER BY so.total_amount DESC
    """))).mappings().all()

    items = [{
        "sales_order_id": str(r["id"]),
        "order_number": r["order_number"],
        "order_date": str(r["order_date"]) if r["order_date"] else None,
        "age_days": r["age_days"],
        "customer": r["customer"] or "Unknown",
        "customer_id": str(r["customer_id"]) if r["customer_id"] else None,
        "flagged": r["payment_status"],
        "flagged_on": (r["payment_date"].isoformat()
                       if r["payment_date"] else None),
        "amount": float(_money(r["total_amount"])),
        "has_invoice": r["invoice_id"] is not None,
        "previously_decided": r["decisions"] > 0,
    } for r in rows]

    total = sum(i["amount"] for i in items)
    return {
        "items": items,
        "count": len(items),
        "total_value": total,
        "note": (
            f"{len(items)} order(s) worth {total:,.2f} are flagged as paid "
            f"with no payment recorded. Each customer holds a receipt saying "
            f"PAID while their statement shows the full amount outstanding. "
            f"Only you can say which actually arrived."
            if items else
            "Every order flagged as paid has a payment record behind it."),
    }


async def confirm(session: AsyncSession, *, sales_order_id: UUID,
                  amount, payment_method: str, paid_on: date,
                  reference: Optional[str], reason: str, actor) -> dict:
    """The money did arrive: record it properly.

    Creates the invoice if there is none and records the payment, so the
    customer stops being chased and the sale finally appears in the profit
    and ledger reports that read payment rows.
    """
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(
            status_code=400,
            detail=("Say how you know this was paid -- the bank reference, "
                    "the teller, who confirmed it. A correction nobody can "
                    "account for is how this started."))

    order = (await session.execute(
        text("""SELECT id, order_number, total_amount, payment_status
                  FROM sales_orders WHERE id = :i"""),
        {"i": str(sales_order_id)})).mappings().first()
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found.")

    amount = _money(amount)
    if amount <= 0:
        raise HTTPException(status_code=400,
                            detail="The amount received has to be above zero.")
    if amount > _money(order["total_amount"]):
        raise HTTPException(
            status_code=400,
            detail=(f"{amount:,.2f} is more than the order total of "
                    f"{_money(order['total_amount']):,.2f}. Record the amount "
                    f"actually received."))
    if paid_on > date.today():
        raise HTTPException(status_code=400,
                            detail="A payment cannot have arrived in the future.")

    invoice_id = await ensure_invoice_for_order(
        session, order_id=sales_order_id)
    payment = await record_payment(
        session, invoice_id=invoice_id, amount=amount,
        payment_method=payment_method or "unspecified",
        reference=reference,
        notes=f"Reconciliation: {reason}",
        payment_date=paid_on)

    who = await _actor_name(actor)
    await session.execute(
        text("""INSERT INTO payment_reconciliations
                    (sales_order_id, decision, reason, amount,
                     payment_method, reference, paid_on, invoice_id,
                     decided_by, decided_by_id)
                VALUES (:o, 'CONFIRMED', :r, :a, :m, :ref, :d, :inv, :by,
                        :by_id)"""),
        {"o": str(sales_order_id), "r": reason, "a": str(amount),
         "m": payment_method or "unspecified", "ref": reference,
         "d": paid_on, "inv": str(invoice_id), "by": who,
         "by_id": _actor_id(actor)})

    paid, balance, status = await recompute_invoice_paid(session, invoice_id)
    return {
        "order_number": order["order_number"],
        "recorded": float(amount),
        "paid_total": float(paid),
        "balance": float(balance),
        "invoice_status": status,
        "decided_by": who,
        "note": ("Recorded. The customer is no longer shown as owing this, "
                 "and the sale now appears in the profit and ledger reports."
                 if balance <= 0 else
                 f"Recorded as a part payment. {balance:,.2f} remains "
                 f"outstanding and will be chased on the statement."),
    }


async def clear(session: AsyncSession, *, sales_order_id: UUID,
                reason: str, actor) -> dict:
    """The money never arrived: the flag was wrong, the debt is real."""
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(
            status_code=400,
            detail=("Say why this was flagged paid when it was not. A "
                    "receipt went to the customer on the strength of it."))

    order = (await session.execute(
        text("""SELECT id, order_number, total_amount
                  FROM sales_orders WHERE id = :i"""),
        {"i": str(sales_order_id)})).mappings().first()
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found.")

    paid = (await session.execute(
        text("""SELECT COUNT(*) FROM payments p
                  JOIN invoices i ON i.id = p.invoice_id
                 WHERE i.sales_order_id = :o"""),
        {"o": str(sales_order_id)})).scalar() or 0
    if paid:
        raise HTTPException(
            status_code=409,
            detail=("This order has payment records, so it is not one of the "
                    "unexplained ones. Reverse the payment instead."))

    who = await _actor_name(actor)
    await session.execute(
        text("""UPDATE sales_orders
                   SET payment_status = 'unpaid', payment_date = NULL
                 WHERE id = :i"""), {"i": str(sales_order_id)})
    await session.execute(
        text("""INSERT INTO payment_reconciliations
                    (sales_order_id, decision, reason, decided_by,
                     decided_by_id)
                VALUES (:o, 'CLEARED', :r, :by, :by_id)"""),
        {"o": str(sales_order_id), "r": reason, "by": who,
         "by_id": _actor_id(actor)})

    return {
        "order_number": order["order_number"],
        "now_owing": float(_money(order["total_amount"])),
        "decided_by": who,
        "note": ("Flag cleared. This order is owed in full and will be "
                 "chased. The receipt already issued to the customer says "
                 "PAID -- somebody should tell them."),
    }


# ---------------------------------------------------------------------------
# Taking a payment, so a receipt always has money behind it
# ---------------------------------------------------------------------------

async def outstanding_on(session: AsyncSession, *,
                         sales_order_id: UUID) -> dict:
    """What this order is, what has been paid, and what is left."""
    row = (await session.execute(text("""
        SELECT so.order_number, so.total_amount, so.payment_status,
               c.name AS customer,
               COALESCE((SELECT SUM(p.amount) FROM payments p
                           JOIN invoices i ON i.id = p.invoice_id
                          WHERE i.sales_order_id = so.id
                            AND i.status <> 'cancelled'), 0) AS paid
          FROM sales_orders so
          LEFT JOIN customers c ON c.id = so.customer_id
         WHERE so.id = :i
    """), {"i": str(sales_order_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Order not found.")

    total, paid = _money(row["total_amount"]), _money(row["paid"])
    outstanding = total - paid
    return {
        "order_number": row["order_number"],
        "customer": row["customer"] or "Unknown",
        "total": float(total),
        "paid": float(paid),
        "outstanding": float(outstanding if outstanding > 0 else 0),
        "flagged": row["payment_status"],
        # The flag and the payments disagreeing is exactly the fault this
        # module exists to stop, so it is reported rather than hidden.
        "flag_disagrees": (row["payment_status"] == "paid" and paid <= 0),
    }


async def take_payment(session: AsyncSession, *, sales_order_id: UUID,
                       amount=None, payment_method: str = "cash",
                       reference: Optional[str] = None,
                       paid_on: Optional[date] = None,
                       actor=None) -> dict:
    """Record money received and return what a receipt should say.

    `amount` omitted means the whole outstanding balance. Anything less is a
    part payment: the receipt shows what was received and the remainder stays
    owing against the customer.
    """
    state = await outstanding_on(session, sales_order_id=sales_order_id)
    outstanding = _money(state["outstanding"])
    if outstanding <= 0:
        raise HTTPException(
            status_code=409,
            detail=(f"{state['order_number']} is already settled in full. "
                    f"Reprint the existing receipt rather than taking "
                    f"payment again."))

    amount = outstanding if amount is None else _money(amount)
    if amount <= 0:
        raise HTTPException(status_code=400,
                            detail="The amount received has to be above zero.")
    if amount > outstanding:
        raise HTTPException(
            status_code=400,
            detail=(f"{amount:,.2f} is more than the {outstanding:,.2f} "
                    f"outstanding. Record what was actually received."))

    paid_on = paid_on or date.today()
    if paid_on > date.today():
        raise HTTPException(status_code=400,
                            detail="A payment cannot have arrived in the future.")

    invoice_id = await ensure_invoice_for_order(
        session, order_id=sales_order_id)

    receipt_no = (await session.execute(
        text("""SELECT 'RCT-' || TO_CHAR(NOW(), 'YYYYMMDD') || '-' ||
                       LPAD((COUNT(*) + 1)::text, 4, '0')
                  FROM payments
                 WHERE receipt_number LIKE 'RCT-' ||
                       TO_CHAR(NOW(), 'YYYYMMDD') || '%'"""))).scalar()

    payment = await record_payment(
        session, invoice_id=invoice_id, amount=amount,
        payment_method=payment_method, reference=reference,
        notes=f"Receipt {receipt_no}", payment_date=paid_on)

    balance = outstanding - amount
    await session.execute(
        text("""UPDATE payments
                   SET receipt_number = :rno, balance_after = :bal,
                       recorded_by = :by, recorded_by_id = :by_id
                 WHERE id = :pid"""),
        {"rno": receipt_no, "bal": str(balance),
         "by": await _actor_name(actor),
         "by_id": _actor_id(actor),
         "pid": str(payment["payment_id"])})

    paid_total, invoice_balance, status = await recompute_invoice_paid(
        session, invoice_id)

    # Tag the ORDER too, so the sales list says what happened. Recording
    # the money without this left the Payment column reading "unpaid" on
    # an order that had been part paid -- the kind of disagreement that
    # gets a customer chased for money they handed over.
    #
    # DERIVED here, from the payments that exist. Never assigned on its
    # own: a payment_status set independently of the money is what left
    # thirty orders flagged paid with nothing behind them.
    order_status = ('paid' if invoice_balance <= 0
                    else 'partial' if paid_total > 0 else 'unpaid')
    # The settled date is decided here rather than in a CASE. asyncpg
    # deduces ONE type per parameter, and :st used both as a column value
    # and inside `WHEN :st = 'paid'` is the AmbiguousParameterError this
    # codebase has hit several times.
    settled_at = datetime.now(timezone.utc) if order_status == 'paid' else None
    await session.execute(
        text("""UPDATE sales_orders
                   SET payment_status = :st,
                       -- The date it was SETTLED, not the date of the
                       -- last instalment. COALESCE keeps the original
                       -- settlement date if the order already had one.
                       payment_date = COALESCE(payment_date, :at)
                 WHERE id = :oid"""),
        {"st": order_status, "at": settled_at, "oid": str(sales_order_id)})
    if order_status != 'paid':
        await session.execute(
            text("UPDATE sales_orders SET payment_date = NULL "
                 "WHERE id = :oid"), {"oid": str(sales_order_id)})

    return {
        "order_payment_status": order_status,
        "receipt_number": receipt_no,
        "order_number": state["order_number"],
        "customer": state["customer"],
        "order_total": state["total"],
        "amount_received": float(amount),
        "paid_to_date": float(paid_total),
        "balance_outstanding": float(invoice_balance),
        "is_part_payment": invoice_balance > 0,
        "paid_on": str(paid_on),
        "payment_method": payment_method,
        "reference": reference,
        "note": ("Paid in full." if invoice_balance <= 0 else
                 f"Part payment. {invoice_balance:,.2f} remains outstanding "
                 f"against {state['customer']} and will be chased on their "
                 f"statement."),
    }


async def receipts_for(session: AsyncSession, *,
                       sales_order_id: UUID) -> list[dict]:
    """Every receipt issued against an order, newest first."""
    rows = (await session.execute(text("""
        SELECT p.receipt_number, p.amount, p.payment_date, p.payment_method,
               p.reference, p.balance_after, p.recorded_by
          FROM payments p
          JOIN invoices i ON i.id = p.invoice_id
         WHERE i.sales_order_id = :o AND p.receipt_number IS NOT NULL
      ORDER BY p.payment_date DESC, p.created_at DESC
    """), {"o": str(sales_order_id)})).mappings().all()
    return [{
        "receipt_number": r["receipt_number"],
        "amount": float(_money(r["amount"])),
        "paid_on": (r["payment_date"].isoformat()
                    if r["payment_date"] else None),
        "method": r["payment_method"],
        "reference": r["reference"],
        # The balance as it stood when the receipt was issued, not as it
        # stands now: a reprinted receipt has to say what it said on the day.
        "balance_after": (float(_money(r["balance_after"]))
                          if r["balance_after"] is not None else None),
        "recorded_by": r["recorded_by"],
    } for r in rows]
