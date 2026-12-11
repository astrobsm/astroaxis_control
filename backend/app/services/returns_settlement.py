"""What a return is worth, where that value goes, and the trail behind it.

MONEY FOLLOWS THE GOODS
=======================
A return is not a refund. It is a reversal of a sale, and what happens to the
money depends entirely on whether any money ever changed hands.

    not paid for      ->  reduce what the customer owes
    partly paid for   ->  reduce the balance, then credit the rest
    paid in full      ->  credit on account; cash only if somebody approves it

Applied in that order, a customer who returns goods they never paid for ends up
owing less, which is the whole of it. The previous behaviour -- marking every
return 'pending refund' the moment it was typed in -- described an obligation to
pay money out that nobody had agreed to and that usually did not exist.

THE WATERFALL
=============
`settle` applies a return's value to:

    1. the order the goods were sold on, up to its outstanding balance
    2. that customer's other open orders, oldest first
    3. a credit on account for the remainder

Oldest first because that is what a statement of account does, and because the
oldest debt is the one most likely to be written off if it is left sitting.

A CASH REFUND IS NEVER AUTOMATIC
================================
Nothing in this module pays money out. `settle` can conclude that a return's
value had nowhere to go and leave it as a credit; turning that into cash is a
separate decision with a name and a reason against it, which is what
`ck_return_refund_is_approved` insists on.

VALUE IS SNAPSHOTTED
====================
`unit_price` is copied from the sales order line when the return is linked, not
looked up when somebody opens the screen. A return valued from the current
price list would silently restate itself every time a price changed, and the
settlement already posted against it would no longer add up.

CREDITS ARE APPEND-ONLY
=======================
Every allocation is a row in `return_credits` and the table's trigger refuses
updates and deletes. Taking a credit back is a reversal with a reason, which
leaves both the original decision and the correction visible. A credit that
could be edited in place would make the customer's balance unauditable.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CENT = Decimal("0.01")


def _as_moment(value):
    """Put every step on one scale so they can be ordered.

    The trail is built from columns of three different types: a TIMESTAMPTZ on
    the order, a naive TIMESTAMP on the return and a plain DATE on the
    delivery. Sorting those together raises outright, and the quieter failure
    would be worse -- a naive value compared against an aware one puts the
    steps in the wrong order and the trail then tells a story that did not
    happen.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day,
                        tzinfo=timezone.utc)
    return None


def _money(value) -> Decimal:
    if value is None:
        return Decimal("0.00")
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


async def _get_return(session: AsyncSession, return_id: UUID):
    row = (await session.execute(
        text("""SELECT r.*, p.name AS product_name, p.sku AS product_sku,
                       w.name AS warehouse_name
                  FROM returned_stock r
             LEFT JOIN products p ON p.id = r.product_id
             LEFT JOIN warehouses w ON w.id = r.warehouse_id
                 WHERE r.id = :i"""), {"i": str(return_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Return not found.")
    return row


# ---------------------------------------------------------------------------
# Linking a return to the sale it came from
# ---------------------------------------------------------------------------

async def link_to_order_line(
    session: AsyncSession, *, return_id: UUID, sales_order_line_id: UUID,
    actor,
) -> dict:
    """Attach a return to the order line it came from, and value it.

    This is what makes a return settleable. Until it is linked there is no
    customer to credit and no price to credit them at, which is the state
    every return on the live system is in.
    """
    ret = await _get_return(session, return_id)
    if ret["settlement_status"] not in ("needs_review",):
        raise HTTPException(
            status_code=409,
            detail=("This return has already been settled. Reverse its credits "
                    "before linking it somewhere else."))

    line = (await session.execute(
        text("""SELECT sol.id, sol.sales_order_id, sol.product_id,
                       sol.quantity, sol.unit_price, sol.unit,
                       so.customer_id, so.order_number, so.status
                  FROM sales_order_lines sol
                  JOIN sales_orders so ON so.id = sol.sales_order_id
                 WHERE sol.id = :i"""),
        {"i": str(sales_order_line_id)})).mappings().first()
    if line is None:
        raise HTTPException(status_code=404, detail="Order line not found.")

    # The goods coming back have to be the goods that went out. Without this
    # a return can be hung off any line on any order and the credit lands on
    # a sale that never involved the product.
    if str(line["product_id"]) != str(ret["product_id"]):
        raise HTTPException(
            status_code=400,
            detail=(f"That order line is for a different product. This return "
                    f"is {ret['product_name']}."))

    returned_before = _money((await session.execute(
        text("""SELECT COALESCE(SUM(quantity), 0) FROM returned_stock
                 WHERE sales_order_line_id = :l AND id <> :r
                   AND settlement_status <> 'void'"""),
        {"l": str(sales_order_line_id), "r": str(return_id)})).scalar())
    total_returned = returned_before + _money(ret["quantity"])
    if total_returned > _money(line["quantity"]):
        raise HTTPException(
            status_code=400,
            detail=(f"That would return {total_returned} of a line that only "
                    f"sold {_money(line['quantity'])}. "
                    f"{returned_before} has already come back against it."))

    unit_price = Decimal(str(line["unit_price"]))
    value = _money(Decimal(str(ret["quantity"])) * unit_price)

    await session.execute(
        text("""UPDATE returned_stock
                   SET sales_order_line_id = :l, sales_order_id = :o,
                       customer_id = :c, unit_price = :up, return_value = :v
                 WHERE id = :i"""),
        {"l": str(sales_order_line_id), "o": str(line["sales_order_id"]),
         "c": str(line["customer_id"]), "up": str(unit_price),
         "v": str(value), "i": str(return_id)})

    return {"return_id": str(return_id),
            "sales_order_id": str(line["sales_order_id"]),
            "order_number": line["order_number"],
            "customer_id": str(line["customer_id"]),
            "unit_price": float(unit_price),
            "return_value": float(value)}


# ---------------------------------------------------------------------------
# What is still owed, per order
# ---------------------------------------------------------------------------

async def open_orders_for(
    session: AsyncSession, *, customer_id: UUID,
    first_order_id: Optional[UUID] = None,
) -> list[dict]:
    """A customer's unsettled orders, oldest first.

    `first_order_id` is put at the head of the list so a return's value lands
    on the order the goods actually came from before it goes anywhere else.

    The balance is total less payments less credits already applied. The
    credits come from `order_credit_totals`, the same view the debt module
    reads, so what the waterfall thinks is outstanding and what the customer
    is chased for are the same number by construction.
    """
    rows = (await session.execute(
        text("""
            SELECT so.id, so.order_number, so.order_date, so.total_amount,
                   COALESCE(paid.amount, 0) AS paid,
                   COALESCE(cr.credited, 0) AS credited,
                   so.total_amount - COALESCE(paid.amount, 0)
                                   - COALESCE(cr.credited, 0) AS outstanding
              FROM sales_orders so
              LEFT JOIN (
                    SELECT i.sales_order_id, SUM(p.amount) AS amount
                      FROM invoices i
                      JOIN payments p ON p.invoice_id = i.id
                     WHERE i.status <> 'cancelled'
                     GROUP BY i.sales_order_id
              ) paid ON paid.sales_order_id = so.id
              LEFT JOIN order_credit_totals cr ON cr.sales_order_id = so.id
             WHERE so.customer_id = :c
               AND so.status <> 'cancelled'
             ORDER BY so.order_date, so.order_number
        """), {"c": str(customer_id)})).mappings().all()

    out = []
    for r in rows:
        outstanding = _money(r["outstanding"])
        if outstanding <= 0:
            continue
        out.append({
            "sales_order_id": str(r["id"]),
            "order_number": r["order_number"],
            "order_date": r["order_date"],
            "total": _money(r["total_amount"]),
            "paid": _money(r["paid"]),
            "credited": _money(r["credited"]),
            "outstanding": outstanding,
        })

    if first_order_id:
        wanted = str(first_order_id)
        out.sort(key=lambda o: 0 if o["sales_order_id"] == wanted else 1)
    return out


# ---------------------------------------------------------------------------
# The waterfall
# ---------------------------------------------------------------------------

async def preview(session: AsyncSession, *, return_id: UUID) -> dict:
    """What settling this return would do, without doing it."""
    return await _plan(session, return_id=return_id)


async def _plan(session: AsyncSession, *, return_id: UUID) -> dict:
    ret = await _get_return(session, return_id)
    if ret["return_value"] is None or ret["customer_id"] is None:
        raise HTTPException(
            status_code=400,
            detail=("This return is not linked to an order yet, so there is no "
                    "customer to credit and no price to credit them at."))

    value = _money(ret["return_value"])
    already = _money((await session.execute(
        text("""SELECT COALESCE(SUM(amount), 0) FROM return_credits
                 WHERE return_id = :r AND reversed_at IS NULL"""),
        {"r": str(return_id)})).scalar())
    remaining = value - already
    if remaining <= 0:
        return {"return_value": float(value), "already_applied": float(already),
                "allocations": [], "credit_on_account": 0.0,
                "nothing_left": True}

    orders = await open_orders_for(
        session, customer_id=ret["customer_id"],
        first_order_id=ret["sales_order_id"])

    allocations, left = [], remaining
    for order in orders:
        if left <= 0:
            break
        take = min(left, order["outstanding"])
        if take <= 0:
            continue
        allocations.append({
            "sales_order_id": order["sales_order_id"],
            "order_number": order["order_number"],
            "outstanding_before": float(order["outstanding"]),
            "amount": float(take),
            "outstanding_after": float(order["outstanding"] - take),
            "is_originating_order": (
                order["sales_order_id"] == str(ret["sales_order_id"])),
        })
        left -= take

    return {
        "return_id": str(return_id),
        "customer_id": str(ret["customer_id"]),
        "return_value": float(value),
        "already_applied": float(already),
        "to_apply": float(remaining),
        "allocations": allocations,
        "credit_on_account": float(left),
        "nothing_left": False,
    }


async def settle(session: AsyncSession, *, return_id: UUID, actor) -> dict:
    """Apply a return's value: debts first, then a credit on account.

    Writes one `return_credits` row per allocation. No money leaves the
    business here and no refund is created -- see the module notes.
    """
    plan = await _plan(session, return_id=return_id)
    if plan.get("nothing_left"):
        raise HTTPException(
            status_code=409,
            detail="This return's value has already been applied in full.")

    actor_name = getattr(actor, "full_name", None) or getattr(actor, "email", None)

    for alloc in plan["allocations"]:
        await session.execute(
            text("""INSERT INTO return_credits
                        (return_id, customer_id, sales_order_id, amount,
                         note, created_by, created_by_name)
                    VALUES (:r, :c, :o, :a, :n, :u, :un)"""),
            {"r": str(return_id), "c": plan["customer_id"],
             "o": alloc["sales_order_id"], "a": str(alloc["amount"]),
             "n": f"Return credited against {alloc['order_number']}",
             "u": str(actor.id), "un": actor_name})

    on_account = _money(plan["credit_on_account"])
    if on_account > 0:
        await session.execute(
            text("""INSERT INTO return_credits
                        (return_id, customer_id, sales_order_id, amount,
                         note, created_by, created_by_name)
                    VALUES (:r, :c, NULL, :a, :n, :u, :un)"""),
            {"r": str(return_id), "c": plan["customer_id"],
             "a": str(on_account),
             "n": "Nothing left owing -- held as credit on account",
             "u": str(actor.id), "un": actor_name})

    await session.execute(
        text("""UPDATE returned_stock
                   SET settlement_status = 'settled', settled_at = NOW()
                 WHERE id = :i"""), {"i": str(return_id)})

    plan["settled"] = True
    plan["credit_on_account"] = float(on_account)
    return plan


async def credit_on_account(session: AsyncSession, *, customer_id: UUID) -> Decimal:
    """Credit this customer holds that is not against any particular order."""
    return _money((await session.execute(
        text("""SELECT COALESCE(SUM(amount), 0) FROM return_credits
                 WHERE customer_id = :c AND sales_order_id IS NULL
                   AND reversed_at IS NULL"""),
        {"c": str(customer_id)})).scalar())


# ---------------------------------------------------------------------------
# The trail
# ---------------------------------------------------------------------------

async def trail(session: AsyncSession, *, return_id: UUID) -> dict:
    """Everything that happened to these goods, in the order it happened.

    Order raised -> invoiced -> paid -> dispatched -> received -> returned.
    Each step says who, and a step nobody recorded says so rather than showing
    a blank that reads as "nothing happened".
    """
    ret = await _get_return(session, return_id)

    steps: list[dict] = []
    order = None
    if ret["sales_order_id"]:
        order = (await session.execute(
            text("""SELECT so.id, so.order_number, so.order_date, so.status,
                           so.total_amount, so.notes, so.customer_id,
                           c.name AS customer_name, c.customer_code, c.phone,
                           u.full_name AS created_by_name, u.email AS created_by_email
                      FROM sales_orders so
                 LEFT JOIN customers c ON c.id = so.customer_id
                 LEFT JOIN users u ON u.id = so.created_by
                     WHERE so.id = :i"""),
            {"i": str(ret["sales_order_id"])})).mappings().first()

    if order:
        steps.append({
            "step": "Order raised",
            "at": order["order_date"],
            "who": order["created_by_name"] or "Not recorded",
            "detail": (f"{order['order_number']} for {order['customer_name']} "
                       f"-- total {_money(order['total_amount'])}"),
            "status": order["status"],
        })

        invoices = (await session.execute(
            text("""SELECT invoice_number, invoice_date, total_amount, status
                      FROM invoices
                     WHERE sales_order_id = :o AND status <> 'cancelled'
                     ORDER BY invoice_date"""),
            {"o": str(order["id"])})).mappings().all()
        for inv in invoices:
            steps.append({
                "step": "Invoiced",
                "at": inv["invoice_date"],
                "who": None,
                "detail": (f"{inv['invoice_number']} -- "
                           f"{_money(inv['total_amount'])}"),
                "status": inv["status"],
            })

        payments = (await session.execute(
            text("""SELECT p.amount, p.payment_date, p.payment_method,
                           p.reference
                      FROM payments p
                      JOIN invoices i ON i.id = p.invoice_id
                     WHERE i.sales_order_id = :o AND i.status <> 'cancelled'
                     ORDER BY p.payment_date"""),
            {"o": str(order["id"])})).mappings().all()
        for pay in payments:
            steps.append({
                "step": "Payment received",
                "at": pay["payment_date"],
                "who": None,
                "detail": (f"{_money(pay['amount'])} by "
                           f"{pay['payment_method']}"
                           + (f" ({pay['reference']})" if pay["reference"] else "")),
                "status": "paid",
            })

        # Did the goods actually reach the customer? This is the step the
        # business was missing: a return against goods that were never
        # delivered is a different conversation from one against goods the
        # customer had in their hands.
        #
        # `logistics_deliveries` is the only table that carries a real link to
        # a sales order, so that is what decides whether this order was
        # delivered.
        deliveries = (await session.execute(
            text("""SELECT delivery_number, delivery_date, status
                      FROM logistics_deliveries
                     WHERE sales_order_id = :o
                     ORDER BY delivery_date NULLS LAST"""),
            {"o": str(order["id"])})).mappings().all()
        for d in deliveries:
            delivered = (d["status"] or "").lower() == "delivered"
            steps.append({
                "step": ("Received by customer" if delivered
                         else f"Delivery {d['status']}"),
                "at": d["delivery_date"],
                "who": None,
                "detail": (f"{d['delivery_number']}"
                           + ("" if delivered
                              else " -- not confirmed received")),
                "status": d["status"],
            })

        # The signed drop, if one can be matched. `manifest_customers` has no
        # sales_order_id -- it is matched on the customer and the invoice
        # number written on the physical copy. That is a match, not a link, so
        # it is only shown when the invoice number agrees exactly, and it is
        # labelled as matched so nobody reads it as proof of this order.
        if invoices:
            drops = (await session.execute(
                text("""SELECT mc.status, mc.delivered_at, mc.receiver_name,
                               mc.signature_collected,
                               mc.physical_invoice_number,
                               dm.manifest_number, dm.dispatched_at
                          FROM manifest_customers mc
                          JOIN delivery_manifests dm ON dm.id = mc.manifest_id
                         WHERE mc.customer_id = :c
                           AND mc.physical_invoice_number = ANY(:nums)
                         ORDER BY dm.dispatched_at NULLS LAST"""),
                {"c": str(order["customer_id"]) if order["customer_id"] else None,
                 "nums": [i["invoice_number"] for i in invoices]},
            )).mappings().all() if order["customer_id"] else []
            for drop in drops:
                if drop["dispatched_at"]:
                    steps.append({
                        "step": "Dispatched",
                        "at": drop["dispatched_at"],
                        "who": None,
                        "detail": (f"On manifest {drop['manifest_number']} "
                                   f"(matched on invoice "
                                   f"{drop['physical_invoice_number']})"),
                        "status": "dispatched",
                    })
                if drop["status"] == "delivered":
                    signed = ("signed for by " + drop["receiver_name"]
                              if drop["receiver_name"]
                              else ("signature collected"
                                    if drop["signature_collected"]
                                    else "no signature recorded"))
                    steps.append({
                        "step": "Signed for",
                        "at": drop["delivered_at"],
                        "who": drop["receiver_name"] or None,
                        "detail": (f"Drop on manifest "
                                   f"{drop['manifest_number']}, {signed}"),
                        "status": "delivered",
                    })

    steps.append({
        "step": "Returned",
        "at": ret["created_at"],
        "who": ret["recorded_by_name"] or "Not recorded",
        "detail": (f"{_money(ret['quantity'])} x {ret['product_name']} "
                   f"({ret['return_condition']}) -- {ret['return_reason']}"),
        "status": ret["settlement_status"],
    })

    credits = (await session.execute(
        text("""SELECT rc.amount, rc.created_at, rc.created_by_name, rc.note,
                       so.order_number, rc.reversed_at, rc.reversal_reason
                  FROM return_credits rc
             LEFT JOIN sales_orders so ON so.id = rc.sales_order_id
                 WHERE rc.return_id = :r
                 ORDER BY rc.created_at"""),
        {"r": str(return_id)})).mappings().all()
    for cr in credits:
        where = (f"against {cr['order_number']}" if cr["order_number"]
                 else "held as credit on account")
        steps.append({
            "step": "Credit reversed" if cr["reversed_at"] else "Credited",
            "at": cr["reversed_at"] or cr["created_at"],
            "who": cr["created_by_name"] or "Not recorded",
            "detail": (f"{_money(cr['amount'])} {where}"
                       + (f" -- {cr['reversal_reason']}"
                          if cr["reversed_at"] else "")),
            "status": "reversed" if cr["reversed_at"] else "applied",
        })

    # Undated steps last: a step with no timestamp is one nobody
    # recorded, not one that happened at the beginning of time.
    steps.sort(key=lambda s: (_as_moment(s["at"]) is None,
                              _as_moment(s["at"])
                              or datetime.max.replace(tzinfo=timezone.utc)))

    return {
        "return_id": str(return_id),
        "product": ret["product_name"],
        "quantity": float(_money(ret["quantity"])),
        "return_value": (float(_money(ret["return_value"]))
                         if ret["return_value"] is not None else None),
        "settlement_status": ret["settlement_status"],
        "recorded_by": ret["recorded_by_name"] or "Not recorded",
        "customer_name": order["customer_name"] if order else None,
        "order_number": order["order_number"] if order else None,
        "order_created_by": (order["created_by_name"] or "Not recorded"
                             if order else None),
        "steps": [
            {**s, "at": s["at"].isoformat() if s["at"] is not None else None}
            for s in steps
        ],
        "note": (
            "This return is not linked to an order, so nothing above the "
            "return itself can be shown. Link it to the order line the goods "
            "were sold on to see the full trail."
            if not order else None),
    }
