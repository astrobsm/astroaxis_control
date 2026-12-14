"""What a customer actually owes, and the statement that goes on their invoice.

WHY THIS EXISTS
---------------
"Outstanding debt" was being computed in the sales UI as:

    SUM(sales_orders.total_amount) WHERE payment_status IN ('unpaid','partial')

That is wrong in two directions at once, and it is the same error
`app.services.receivables` was written to eliminate:

  * a customer who has paid ₦99,000 of a ₦100,000 order is shown as owing the
    FULL ₦100,000, not the ₦1,000 that is actually outstanding;
  * `payment_status` is a denormalised flag. Payments are the record of an
    event; a flag is a summary somebody has to remember to update.

It also missed legacy debts entirely -- money carried over from before the ERP,
tracked in its own table -- so a customer could be handed an invoice saying
they owed nothing while `legacy_debts` said otherwise.

This module computes the balance from the PAYMENTS, per document, and unions
the two sources of debt the business actually has. It is the only place that
answers the question, so the sales screen, the API and the printed invoice
cannot disagree.

GOODS THAT CAME BACK ARE NOT A DEBT
-----------------------------------
A return reduces what the customer owes. That was true in the general ledger
all along -- `posting.post_customer_return` credits the receivable -- but this
module computed the balance from payments alone, so the books said the debt had
been reduced while the sales screen went on chasing the customer for goods
sitting back in the warehouse.

Credits are read from `order_credit_totals`, which is also what
`returns_settlement` allocates against. One view, so the two cannot drift.

THE INVOICE TOTAL IS NOT TOUCHED
--------------------------------
Prior debt is presented as a STATEMENT section alongside the invoice, with a
combined "total amount payable". It is deliberately NOT added into
`invoices.total_amount` / `sales_orders.total_amount`, because those figures
drive revenue recognition, the general ledger and MAPD's allocation of the
payment across product accounts. Folding last month's debt into this month's
invoice total would:

  * recognise the same revenue twice, once per invoice it appears on;
  * unbalance the ledger against the goods actually shipped;
  * make the settlement engine allocate money to product accounts for goods
    that are not on the invoice.

The customer sees one number to pay. The books see two separate obligations.
That is the same thing every statement-of-account does.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.ledger import money

CENT = Decimal("0.01")
ZERO = Decimal("0.00")

# Aging buckets, in days. Standard receivables presentation: anything a
# customer disputes is usually about age, so the statement has to show it.
AGING_BUCKETS = (
    ("current", 0, 0),
    ("days_1_30", 1, 30),
    ("days_31_60", 31, 60),
    ("days_61_90", 61, 90),
    ("days_over_90", 91, None),
)


async def _legacy_table_exists(session: AsyncSession) -> bool:
    """Is the legacy-debt table present?

    `legacy_debts` is created lazily by its own API module rather than by a
    migration, so on a database where that screen has never been opened the
    table does not exist. Probing beats catching UndefinedTable: a swallowed
    exception here would silently under-report what a customer owes.
    """
    return bool((await session.execute(
        text("SELECT to_regclass('public.legacy_debts') IS NOT NULL"))).scalar())


def _as_date(value):
    """DATE or TIMESTAMPTZ, reduced to a date so the two can be compared."""
    return value.date() if hasattr(value, "date") else value


def _age_days(on, as_of: date) -> Optional[int]:
    if on is None:
        return None
    d = on.date() if isinstance(on, datetime) else on
    return max(0, (as_of - d).days)


def _bucket_for(age: Optional[int]) -> str:
    if age is None:
        return "current"
    for name, lo, hi in AGING_BUCKETS:
        if age >= lo and (hi is None or age <= hi):
            return name
    return "days_over_90"


async def outstanding_for_customer(
    session: AsyncSession,
    *,
    customer_id: UUID,
    exclude_order_id: Optional[UUID] = None,
    as_of: Optional[date] = None,
) -> dict:
    """Every unsettled document for one customer, with its real balance.

    `exclude_order_id` leaves one order out. That is what makes this safe to
    embed in an invoice: the order being invoiced must not appear in its own
    "previous balance" section, or the customer is asked for it twice.

    Returns Decimals for money so the caller can add them without float drift.
    """
    as_of = as_of or datetime.now(timezone.utc).date()

    customer = (await session.execute(
        text("""SELECT id, name, customer_code, phone, email, address,
                       credit_limit
                  FROM customers WHERE id = :cid"""),
        {"cid": str(customer_id)},
    )).first()
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")

    # ---- sales orders --------------------------------------------------
    #
    # Balance comes from the PAYMENTS, not from payment_status. An order is
    # joined to its invoice only to find the payments; an order with no invoice
    # yet is still a debt -- invoices are created lazily in this system
    # (see receivables.ensure_invoice_for_order), so most unpaid orders have no
    # invoice row at all and a purely invoice-based query would miss them.
    orders = (await session.execute(
        text("""
            SELECT so.id, so.order_number, so.order_date, so.required_date,
                   so.total_amount, so.payment_status, so.notes,
                   COALESCE(paid.amount, 0) AS paid,
                   -- Goods that came back are not a debt. Read from
                   -- `order_credit_totals`, the same view the settlement
                   -- waterfall uses, so what a customer is chased for and
                   -- what a return was credited against cannot disagree.
                   COALESCE(cr.credited, 0) AS credited,
                   -- Scalar subquery, NOT a join. `invoices.sales_order_id`
                   -- carries no unique constraint, so an order that somehow
                   -- has two live invoices would be returned twice by a join
                   -- and its balance counted twice in the total. A subquery
                   -- returns one row per order whatever the data looks like.
                   (SELECT i.invoice_number FROM invoices i
                     WHERE i.sales_order_id = so.id
                       AND i.status <> 'cancelled'
                     ORDER BY i.invoice_number
                     LIMIT 1) AS invoice_number
              FROM sales_orders so
              LEFT JOIN (
                    SELECT i2.sales_order_id, SUM(p.amount) AS amount
                      FROM invoices i2
                      JOIN payments p ON p.invoice_id = i2.id
                     WHERE i2.status <> 'cancelled'
                     GROUP BY i2.sales_order_id
              ) paid ON paid.sales_order_id = so.id
              LEFT JOIN order_credit_totals cr ON cr.sales_order_id = so.id
             WHERE so.customer_id = :cid
               AND so.status <> 'cancelled'
               AND (CAST(:exclude AS uuid) IS NULL OR so.id <> CAST(:exclude AS uuid))
               AND so.total_amount - COALESCE(paid.amount, 0)
                                   - COALESCE(cr.credited, 0) > :cent
             ORDER BY so.order_date
        """),
        {"cid": str(customer_id),
         "exclude": str(exclude_order_id) if exclude_order_id else None,
         "cent": str(CENT)},
    )).fetchall()

    order_ids = [str(r.id) for r in orders]
    lines_by_order: dict[str, list] = {}
    if order_ids:
        # An expanding bindparam rather than ANY(CAST(:ids AS uuid[])): asyncpg
        # requires a real sequence for an array parameter and rejects a
        # Postgres array literal string, so the cast form fails at runtime.
        # Expanding renders one placeholder per id and works on every driver.
        line_rows = (await session.execute(
            text("""
                SELECT sol.sales_order_id, sol.quantity, sol.unit_price,
                       sol.line_total, sol.unit,
                       COALESCE(p.name, 'Unknown product') AS product_name
                  FROM sales_order_lines sol
                  LEFT JOIN products p ON p.id = sol.product_id
                 WHERE sol.sales_order_id IN :ids
                 ORDER BY sol.sales_order_id, p.name
            """).bindparams(bindparam("ids", expanding=True)),
            {"ids": order_ids},
        )).fetchall()
        for r in line_rows:
            lines_by_order.setdefault(str(r.sales_order_id), []).append({
                "product_name": r.product_name,
                "quantity": float(r.quantity or 0),
                "unit": r.unit,
                "unit_price": float(money(r.unit_price)),
                "line_total": float(money(r.line_total)),
            })

    items: list[dict] = []
    orders_outstanding = ZERO

    for r in orders:
        total = money(r.total_amount)
        paid = money(r.paid)
        credited = money(r.credited)
        balance = money(total - paid - credited)
        age = _age_days(r.order_date, as_of)
        orders_outstanding += balance
        items.append({
            "kind": "ORDER",
            "id": str(r.id),
            "reference": r.order_number,
            "invoice_number": r.invoice_number,
            "date": r.order_date.isoformat() if r.order_date else None,
            "due_date": r.required_date.isoformat() if r.required_date else None,
            "description": (r.notes or "").strip() or None,
            "original_amount": float(total),
            "paid_amount": float(paid),
            # Shown separately rather than folded into the paid figure. A
            # customer querying their statement needs to see that goods were
            # sent back, not a payment they do not remember making.
            "credited_amount": float(credited),
            "balance": float(balance),
            # Derived from the payments, not read from payment_status: the flag
            # is a cache and this is the figure the customer will dispute.
            "status": "partial" if (paid > ZERO or credited > ZERO) else "unpaid",
            "age_days": age,
            "aging_bucket": _bucket_for(age),
            "lines": lines_by_order.get(str(r.id), []),
            "_balance": balance,
        })

    # ---- invoices belonging to no order --------------------------------
    #
    # Rolled into `orders_outstanding` rather than reported separately: to
    # whoever is chasing the money these are the same thing as an order, and
    # a third total on the statement would invite the question of which one
    # to collect.
    unlinked = (await session.execute(
        text(UNLINKED_INVOICE_SQL
             + " AND i.customer_id = :cid"
             + (" AND (CAST(:exclude AS uuid) IS NULL"
                " OR i.sales_order_id IS DISTINCT FROM CAST(:exclude AS uuid))")
             + " ORDER BY i.invoice_date"),
        {"cid": str(customer_id),
         "exclude": str(exclude_order_id) if exclude_order_id else None},
    )).fetchall()

    for r in unlinked:
        total = money(r.total_amount)
        paid = money(r.paid)
        balance = money(total - paid)
        age = _age_days(r.invoice_date, as_of)
        orders_outstanding += balance
        items.append({
            "kind": "INVOICE",
            "id": str(r.id),
            "reference": r.invoice_number,
            "invoice_number": r.invoice_number,
            "date": r.invoice_date.isoformat() if r.invoice_date else None,
            "due_date": r.due_date.isoformat() if r.due_date else None,
            "description": None,
            "original_amount": float(total),
            "paid_amount": float(paid),
            "credited_amount": 0.0,
            "balance": float(balance),
            "status": "partial" if paid > ZERO else "unpaid",
            "age_days": age,
            "aging_bucket": _bucket_for(age),
            "lines": [],
            "_balance": balance,
        })

    # ---- legacy debts --------------------------------------------------
    legacy_outstanding = ZERO
    if await _legacy_table_exists(session):
        legacy = (await session.execute(
            text("""
                SELECT id, debt_number, description, original_amount,
                       paid_amount, debt_date, due_date, status, notes
                  FROM legacy_debts
                 WHERE customer_id = :cid
                   AND status <> 'cancelled'
                   AND original_amount - paid_amount > :cent
                 ORDER BY debt_date
            """),
            {"cid": str(customer_id), "cent": str(CENT)},
        )).fetchall()
        for r in legacy:
            total = money(r.original_amount)
            paid = money(r.paid_amount)
            balance = money(total - paid)
            age = _age_days(r.debt_date, as_of)
            legacy_outstanding += balance
            items.append({
                "kind": "LEGACY",
                "id": str(r.id),
                "reference": r.debt_number,
                "invoice_number": None,
                "date": r.debt_date.isoformat() if r.debt_date else None,
                "due_date": r.due_date.isoformat() if r.due_date else None,
                "description": r.description,
                "original_amount": float(total),
                "paid_amount": float(paid),
                "balance": float(balance),
                "status": "partial" if paid > ZERO else "unpaid",
                "age_days": age,
                "aging_bucket": _bucket_for(age),
                "lines": [],
                "_balance": balance,
            })

    # Oldest first: a statement is read to find out what has been outstanding
    # longest, and that is also the order money should be applied in.
    items.sort(key=lambda it: (it["date"] or "", it["reference"]))

    aging = {name: ZERO for name, _, _ in AGING_BUCKETS}
    for it in items:
        aging[it["aging_bucket"]] += it["_balance"]

    total_outstanding = money(orders_outstanding + legacy_outstanding)
    ages = [it["age_days"] for it in items if it["age_days"] is not None]

    for it in items:
        del it["_balance"]

    credit_limit = money(customer.credit_limit)

    return {
        "customer_id": str(customer_id),
        "customer_name": customer.name,
        "customer_code": customer.customer_code,
        "customer_phone": customer.phone,
        "customer_email": customer.email,
        "customer_address": customer.address,
        "items": items,
        "order_count": len([i for i in items
                            if i["kind"] in ("ORDER", "INVOICE")]),
        "legacy_count": len([i for i in items if i["kind"] == "LEGACY"]),
        "count": len(items),
        "orders_outstanding": orders_outstanding,
        "legacy_outstanding": legacy_outstanding,
        "total_outstanding": total_outstanding,
        "aging": {k: money(v) for k, v in aging.items()},
        "oldest_days": max(ages) if ages else None,
        "credit_limit": credit_limit,
        # Only meaningful when a limit is actually set; 0 is this schema's
        # default and means "no limit recorded", not "no credit allowed".
        "credit_limit_exceeded": bool(
            credit_limit > ZERO and total_outstanding > credit_limit),
        "as_of": as_of.isoformat(),
    }


async def invoice_statement(
    session: AsyncSession, *, order_id: UUID, as_of: Optional[date] = None
) -> dict:
    """The debt statement to print on one order's invoice.

    Combines this invoice with everything the customer already owed, EXCLUDING
    this order, and gives the single figure they should pay.

    `this_invoice` is what the order itself still needs -- the order total less
    anything already received against it. On an unpaid order that is the full
    total; on a part-paid one it is the remainder, which is what a customer
    handed a re-printed invoice needs to see.
    """
    as_of = as_of or datetime.now(timezone.utc).date()

    order = (await session.execute(
        text("""
            SELECT so.id, so.order_number, so.customer_id, so.total_amount,
                   so.order_date, so.required_date,
                   COALESCE((SELECT SUM(p.amount)
                               FROM invoices i
                               JOIN payments p ON p.invoice_id = i.id
                              WHERE i.sales_order_id = so.id
                                AND i.status <> 'cancelled'), 0) AS paid
              FROM sales_orders so
             WHERE so.id = :oid
        """),
        {"oid": str(order_id)},
    )).first()
    if order is None:
        raise HTTPException(status_code=404, detail="Sales order not found")

    prior = await outstanding_for_customer(
        session, customer_id=order.customer_id,
        exclude_order_id=order_id, as_of=as_of)

    invoice_total = money(order.total_amount)
    invoice_paid = money(order.paid)
    invoice_due = money(max(ZERO, invoice_total - invoice_paid))
    previous = prior["total_outstanding"]

    return {
        "order_id": str(order_id),
        "order_number": order.order_number,
        "customer_name": prior["customer_name"],
        "invoice_total": invoice_total,
        "invoice_paid": invoice_paid,
        "invoice_due": invoice_due,
        "previous_outstanding": previous,
        # The one number the customer settles. Kept out of invoice_total on
        # purpose -- see the module docstring.
        "total_payable": money(invoice_due + previous),
        "previous_items": prior["items"],
        "previous_count": prior["count"],
        "aging": prior["aging"],
        "oldest_days": prior["oldest_days"],
        "credit_limit": prior["credit_limit"],
        "credit_limit_exceeded": bool(
            prior["credit_limit"] > ZERO
            and money(invoice_due + previous) > prior["credit_limit"]),
        "as_of": as_of.isoformat(),
    }


def to_floats(statement: dict) -> dict:
    """JSON-safe copy of a statement: Decimals become floats.

    Kept separate so the internal callers (the PDF builders) keep working in
    Decimal, and only the API boundary loses precision.
    """
    out = dict(statement)
    for key in ("invoice_total", "invoice_paid", "invoice_due",
                "previous_outstanding", "total_payable", "credit_limit",
                "orders_outstanding", "legacy_outstanding",
                "total_outstanding"):
        if key in out and isinstance(out[key], Decimal):
            out[key] = float(out[key])
    if isinstance(out.get("aging"), dict):
        out["aging"] = {k: float(v) for k, v in out["aging"].items()}
    return out


# ---------------------------------------------------------------------------
# The same definition, asked of every customer at once
# ---------------------------------------------------------------------------
#
# The per-customer query above is the definition of a debt in this system:
#   an ORDER, minus what was PAID against it, minus what was CREDITED back,
#   plus any LEGACY debt carried over from before the ERP.
#
# These two constants express that once so the debtors list, the dashboard
# total and the printed statement cannot answer the same question differently.
# An invoice-based version of this query is always wrong here, because
# invoices are created lazily (receivables.ensure_invoice_for_order) and most
# unpaid orders have no invoice row at all.

ORDER_BALANCE_SQL = """
    SELECT so.customer_id,
           so.id,
           so.order_number,
           so.order_date,
           so.required_date,
           so.total_amount,
           COALESCE(paid.amount, 0)  AS paid,
           COALESCE(cr.credited, 0)  AS credited,
           so.total_amount - COALESCE(paid.amount, 0)
                           - COALESCE(cr.credited, 0) AS balance
      FROM sales_orders so
      LEFT JOIN (
            SELECT i2.sales_order_id, SUM(p.amount) AS amount
              FROM invoices i2
              JOIN payments p ON p.invoice_id = i2.id
             WHERE i2.status <> 'cancelled'
             GROUP BY i2.sales_order_id
      ) paid ON paid.sales_order_id = so.id
      LEFT JOIN order_credit_totals cr ON cr.sales_order_id = so.id
     WHERE so.status <> 'cancelled'
       AND so.total_amount - COALESCE(paid.amount, 0)
                           - COALESCE(cr.credited, 0) > 0.01
"""

# An invoice that belongs to no order. `ensure_invoice_for_order` always links
# one, so these are imported or hand-raised rows -- but the money on them is
# owed, and an order-based query alone would drop it. Included so the
# definition is a superset of both the order-based and the invoice-based
# queries this replaced, and nothing that was visible before can vanish.
# How much has been paid on an unlinked invoice: whichever of the two records
# says MORE. An order's payments always arrive as `payments` rows, because
# that is the only path that creates them -- but an invoice that never came
# through that path was imported with its paid figure already on it and has no
# rows to show. Taking the larger means a customer is never chased for money
# EITHER record says they paid. The cost is under-chasing if `paid_amount` is
# wrong, and `receivables.reconciliation_report` exists to surface exactly
# that disagreement.
UNLINKED_PAID = """GREATEST(
            COALESCE((SELECT SUM(p.amount) FROM payments p
                       WHERE p.invoice_id = i.id), 0),
            COALESCE(i.paid_amount, 0))"""

UNLINKED_INVOICE_SQL = f"""
    SELECT i.customer_id,
           i.id,
           i.invoice_number,
           i.invoice_date,
           i.due_date,
           i.total_amount,
           {UNLINKED_PAID} AS paid,
           i.total_amount - {UNLINKED_PAID} AS balance
      FROM invoices i
     WHERE i.status <> 'cancelled'
       -- Orphaned means the order does not EXIST, not that it was
       -- cancelled. A cancelled order's invoice follows the order: treating
       -- it as an orphan would resurrect a debt somebody deliberately
       -- cancelled.
       AND (i.sales_order_id IS NULL
            OR NOT EXISTS (SELECT 1 FROM sales_orders so
                            WHERE so.id = i.sales_order_id))
       AND i.total_amount - {UNLINKED_PAID} > 0.01
"""

# Legacy balances come from `original_amount - paid_amount`, matching the
# per-customer query above. NOT from the payment rows: a previous debt can be
# opened with money already paid against it and no payment row to show for it,
# so summing the rows would report a debt the customer has already settled.
# `status` is ignored in both -- it is a stored flag nothing recomputes.
LEGACY_BALANCE_SQL = """
    SELECT ld.customer_id,
           ld.id,
           ld.debt_number,
           ld.debt_date,
           ld.due_date,
           ld.original_amount,
           ld.paid_amount,
           ld.original_amount - ld.paid_amount AS balance
      FROM legacy_debts ld
     WHERE ld.status <> 'cancelled'
       AND ld.original_amount - ld.paid_amount > 0.01
"""


async def outstanding_all_customers(
    session: AsyncSession, *, as_of: Optional[date] = None,
) -> list[dict]:
    """Every customer who owes anything, by the definition above.

    One row per customer, ordered by what they owe. Used by the debtors list
    and the dashboard total, so both agree with the statement printed on the
    customer's own invoice.
    """
    as_of = as_of or datetime.now(timezone.utc).date()

    rows = (await session.execute(text(f"""
        WITH orders AS (
            SELECT customer_id, id, total_amount, paid, credited, balance,
                   order_date, required_date
              FROM ({ORDER_BALANCE_SQL}) AS ord
            UNION ALL
            -- Invoices no order accounts for. Counted here so the roll-up is
            -- a superset of the order-based and invoice-based queries alike.
            SELECT customer_id, id, total_amount, paid, 0::numeric AS credited,
                   balance, invoice_date AS order_date,
                   due_date AS required_date
              FROM ({UNLINKED_INVOICE_SQL}) AS unlinked
        )
        SELECT c.id AS customer_id, c.name, c.phone, c.email, c.address,
               COUNT(o.id)                 AS order_count,
               COALESCE(SUM(o.total_amount), 0) AS billed,
               COALESCE(SUM(o.paid), 0)    AS paid,
               COALESCE(SUM(o.credited), 0) AS credited,
               COALESCE(SUM(o.balance), 0) AS balance,
               MIN(o.order_date)           AS oldest_date,
               MIN(o.required_date)        AS earliest_due,
               MAX(o.order_date)           AS newest_date
          FROM orders o
          JOIN customers c ON c.id = o.customer_id
         GROUP BY c.id, c.name, c.phone, c.email, c.address
    """))).mappings().all()

    by_customer: dict[str, dict] = {}
    for r in rows:
        by_customer[str(r["customer_id"])] = {
            "customer_id": str(r["customer_id"]),
            "customer_name": r["name"],
            "phone": r["phone"],
            "email": r["email"],
            "address": r["address"],
            "order_count": int(r["order_count"] or 0),
            "orders_billed": money(r["billed"]),
            "orders_paid": money(r["paid"]),
            "orders_credited": money(r["credited"]),
            "orders_balance": money(r["balance"]),
            "legacy_count": 0,
            "legacy_billed": ZERO,
            "legacy_paid": ZERO,
            "legacy_balance": ZERO,
            "oldest_date": r["oldest_date"],
            "earliest_due": r["earliest_due"],
            "newest_date": r["newest_date"],
        }

    if await _legacy_table_exists(session):
        legacy = (await session.execute(text(f"""
            WITH ld AS ({LEGACY_BALANCE_SQL})
            SELECT c.id AS customer_id, c.name, c.phone, c.email, c.address,
                   COUNT(ld.id)                       AS debt_count,
                   COALESCE(SUM(ld.original_amount), 0) AS billed,
                   COALESCE(SUM(ld.paid_amount), 0)   AS paid,
                   COALESCE(SUM(ld.balance), 0)       AS balance,
                   MIN(ld.debt_date)                  AS oldest_date,
                   MIN(ld.due_date)                   AS earliest_due
              FROM ld
              JOIN customers c ON c.id = ld.customer_id
             GROUP BY c.id, c.name, c.phone, c.email, c.address
        """))).mappings().all()

        for r in legacy:
            cid = str(r["customer_id"])
            entry = by_customer.get(cid)
            if entry is None:
                # Owes nothing but previous debt. Before this they appeared on
                # no debtors list at all, so nobody ever chased them.
                entry = by_customer[cid] = {
                    "customer_id": cid,
                    "customer_name": r["name"],
                    "phone": r["phone"],
                    "email": r["email"],
                    "address": r["address"],
                    "order_count": 0,
                    "orders_billed": ZERO, "orders_paid": ZERO,
                    "orders_credited": ZERO, "orders_balance": ZERO,
                    "legacy_count": 0, "legacy_billed": ZERO,
                    "legacy_paid": ZERO, "legacy_balance": ZERO,
                    "oldest_date": None, "earliest_due": None,
                    "newest_date": None,
                }
            entry["legacy_count"] = int(r["debt_count"] or 0)
            entry["legacy_billed"] = money(r["billed"])
            entry["legacy_paid"] = money(r["paid"])
            entry["legacy_balance"] = money(r["balance"])
            for key, value in (("oldest_date", r["oldest_date"]),
                               ("earliest_due", r["earliest_due"])):
                if value is not None and (entry[key] is None
                                          or _as_date(value) < _as_date(entry[key])):
                    entry[key] = value

    out = []
    for e in by_customer.values():
        e["total_billed"] = money(e["orders_billed"] + e["legacy_billed"])
        e["total_paid"] = money(e["orders_paid"] + e["legacy_paid"])
        e["total_balance"] = money(e["orders_balance"] + e["legacy_balance"])
        age = _age_days(e["oldest_date"], as_of)
        e["oldest_days"] = age
        due = _as_date(e["earliest_due"]) if e["earliest_due"] else None
        e["is_overdue"] = bool(due and due < as_of)
        e["days_overdue"] = (as_of - due).days if e["is_overdue"] else 0
        for key in ("oldest_date", "earliest_due", "newest_date"):
            e[key] = e[key].isoformat() if e[key] is not None else None
        out.append(e)

    out.sort(key=lambda e: e["total_balance"], reverse=True)
    return out


async def total_outstanding_breakdown(session: AsyncSession) -> dict:
    """The company receivables figure, by book.

    Deliberately NOT a sum over `outstanding_all_customers`: that joins
    `customers` to name each debtor, and an order whose customer row is
    missing would then be dropped from the company total. A debt does not
    stop being owed because the customer record is incomplete, and a balance
    sheet that quietly omits it is worse than one that cannot name who owes.
    """
    orders = money((await session.execute(text(f"""
        SELECT COALESCE(SUM(balance), 0) FROM ({ORDER_BALANCE_SQL}) AS o
    """))).scalar())

    unlinked = money((await session.execute(text(f"""
        SELECT COALESCE(SUM(balance), 0) FROM ({UNLINKED_INVOICE_SQL}) AS i
    """))).scalar())

    previous = ZERO
    if await _legacy_table_exists(session):
        previous = money((await session.execute(text(f"""
            SELECT COALESCE(SUM(balance), 0) FROM ({LEGACY_BALANCE_SQL}) AS l
        """))).scalar())

    orders_total = money(orders + unlinked)
    return {
        "orders": orders_total,
        "invoiced": orders_total,
        "previous": previous,
        "total": money(orders_total + previous),
    }


async def total_outstanding(session: AsyncSession) -> Decimal:
    """What every customer owes, added up. The receivables figure."""
    return (await total_outstanding_breakdown(session))["total"]
