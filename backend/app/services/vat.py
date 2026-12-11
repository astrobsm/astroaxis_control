"""VAT treatment: what rate a product carries, and what that means for claims.

ZERO-RATED IS NOT EXEMPT, AND THE DIFFERENCE IS MONEY
=====================================================
Both put nothing on the customer's invoice. They differ entirely in what the
company may reclaim:

    EXEMPT        0% charged. Input VAT on related costs is NOT recoverable.
    ZERO_RATED    0% charged. Input VAT on related costs IS recoverable.

Under the Nigeria Tax Act 2025, medical and pharmaceutical products are
zero-rated. For a manufacturer buying raw materials and packaging with 7.5%
VAT on them, that is a reclaim every month rather than a cost absorbed. The
system previously had no way to record which treatment applied, so the
question never got asked and the input VAT was never captured.

NOTHING IS CLASSIFIED BY GUESSING
=================================
A product with no `vat_treatment` is UNCLASSIFIED, and that is reported as
its own state rather than quietly behaving like one of the four. The
difference between "we decided this is zero-rated" and "nobody has looked"
is exactly what an audit asks about, so the two never share a value.

THE RATE IS REFUSED UNTIL SOMEBODY SIGNS FOR IT
===============================================
`rate_for` will not return a chargeable rate from an unconfirmed
configuration, for the same reason payroll refuses to run on unconfirmed
bands: a figure nobody checked produces invoices that look right and are
wrong, and those go out to customers.

A CREDIT IS NOT ALWAYS A REFUND
===============================
When input VAT exceeds output VAT the return is in credit. Whether that
credit can be CLAIMED BACK rather than merely carried forward depends on
whether the supplies were zero-rated. `claim_position` answers that from the
actual product classifications rather than assuming, because assuming it is
refundable is how a company books an asset it cannot collect.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CENT = Decimal("0.01")

TREATMENTS = ("ZERO_RATED", "STANDARD", "EXEMPT", "OUT_OF_SCOPE")

# Treatments whose input VAT may be reclaimed rather than absorbed.
RECOVERABLE = ("ZERO_RATED", "STANDARD")

EXPLAIN = {
    # The capitals are deliberate. These two lines sit next to each other in
    # a dropdown, put the same figure on an invoice, and mean opposite things
    # for what the company can reclaim.
    "ZERO_RATED": ("0% to the customer, and input VAT on related costs IS "
                   "recoverable."),
    "STANDARD": "Charged at the standard rate.",
    "EXEMPT": ("0% to the customer, and input VAT on related costs is NOT "
               "recoverable."),
    "OUT_OF_SCOPE": "Outside the scope of VAT entirely.",
}


def _money(v) -> Decimal:
    if v is None:
        return Decimal("0.00")
    return Decimal(str(v)).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# The configuration
# ---------------------------------------------------------------------------

async def config(session: AsyncSession, *, on: Optional[date] = None) -> dict:
    """The VAT configuration in force, confirmed or not.

    Returns it either way, because a screen has to be able to show an
    unconfirmed rate in order for somebody to confirm it. Refusing to use it
    is `rate_for`'s job, not this one's.
    """
    on = on or date.today()
    row = (await session.execute(
        text("""SELECT id, name, effective_from, standard_rate, is_confirmed,
                       confirmed_by, confirmed_at, source_reference, notes
                  FROM vat_configs
                 WHERE effective_from <= :d
                   AND (effective_to IS NULL OR effective_to >= :d)
              ORDER BY effective_from DESC LIMIT 1"""),
        {"d": on})).mappings().first()
    if row is None:
        raise HTTPException(
            status_code=400,
            detail=f"No VAT configuration is effective on {on}.")

    return {
        "id": str(row["id"]),
        "name": row["name"],
        "effective_from": str(row["effective_from"]),
        "standard_rate": float(row["standard_rate"]),
        "is_confirmed": row["is_confirmed"],
        "confirmed_by": row["confirmed_by"],
        "confirmed_at": (row["confirmed_at"].isoformat()
                         if row["confirmed_at"] else None),
        "source_reference": row["source_reference"],
        "notes": row["notes"],
        "warning": (None if row["is_confirmed"] else
                    "UNCONFIRMED -- this rate has not been verified against "
                    "the Nigeria Tax Act. No VAT is charged from it until an "
                    "accountant reviews and confirms it."),
    }


async def rate_for(session: AsyncSession, *, treatment: Optional[str],
                   on: Optional[date] = None) -> Decimal:
    """The rate to charge for a treatment. Refuses an unconfirmed config.

    An unclassified product returns zero and is reported as unclassified
    elsewhere -- charging a guessed rate on an unclassified product would put
    a wrong figure on a customer's invoice, which is worse than charging
    nothing and flagging it.
    """
    if treatment is None or treatment in ("ZERO_RATED", "EXEMPT",
                                          "OUT_OF_SCOPE"):
        return Decimal("0.00")

    cfg = await config(session, on=on)
    if not cfg["is_confirmed"]:
        raise HTTPException(
            status_code=400,
            detail=("VAT cannot be charged from an unconfirmed rate "
                    "configuration. " + (cfg["warning"] or "")))
    return Decimal(str(cfg["standard_rate"]))


async def vat_on(session: AsyncSession, *, amount, treatment: Optional[str],
                 on: Optional[date] = None) -> Decimal:
    """VAT on an amount, given the treatment."""
    rate = await rate_for(session, treatment=treatment, on=on)
    if rate <= 0:
        return Decimal("0.00")
    return _money(_money(amount) * rate / Decimal("100"))


# ---------------------------------------------------------------------------
# Classifying products
# ---------------------------------------------------------------------------

async def classifications(session: AsyncSession) -> dict:
    """Every product and how it is treated, with the unclassified called out."""
    rows = (await session.execute(
        text("""SELECT id, name, sku, vat_treatment, vat_treatment_basis,
                       vat_classified_by, vat_classified_at
                  FROM products ORDER BY name"""))).mappings().all()

    items = [{
        "product_id": str(r["id"]),
        "name": r["name"],
        "sku": r["sku"],
        "treatment": r["vat_treatment"],
        "means": EXPLAIN.get(r["vat_treatment"]),
        "basis": r["vat_treatment_basis"],
        "classified_by": r["vat_classified_by"],
        "classified_at": (r["vat_classified_at"].isoformat()
                          if r["vat_classified_at"] else None),
    } for r in rows]

    unclassified = [i for i in items if i["treatment"] is None]
    return {
        "items": items,
        "total": len(items),
        "unclassified": len(unclassified),
        "note": (
            f"{len(unclassified)} product(s) have no VAT treatment recorded. "
            f"They are not being treated as zero-rated -- nobody has decided "
            f"what they are, and no VAT is charged on them meanwhile."
            if unclassified else
            "Every product has a recorded VAT treatment."),
    }


async def classify(session: AsyncSession, *, product_id: UUID,
                   treatment: str, basis: str, actor) -> dict:
    """Record how a product is treated for VAT, and on what authority."""
    treatment = (treatment or "").strip().upper()
    if treatment not in TREATMENTS:
        raise HTTPException(
            status_code=400,
            detail=f"Treatment must be one of: {', '.join(TREATMENTS)}.")
    basis = (basis or "").strip()
    if len(basis) < 5:
        raise HTTPException(
            status_code=400,
            detail=("Say what this rests on -- the section or schedule of the "
                    "Act. A zero rating that cannot name its basis is the "
                    "first thing an audit disallows."))

    who = (getattr(actor, "full_name", None)
           or getattr(actor, "email", None) or "unknown")
    result = (await session.execute(
        text("""UPDATE products
                   SET vat_treatment = :t, vat_treatment_basis = :b,
                       vat_classified_by = :w, vat_classified_at = NOW()
                 WHERE id = :i
             RETURNING name"""),
        {"t": treatment, "b": basis, "w": who, "i": str(product_id)})).first()
    if result is None:
        raise HTTPException(status_code=404, detail="Product not found.")

    return {"product_id": str(product_id), "name": result.name,
            "treatment": treatment, "means": EXPLAIN[treatment],
            "basis": basis, "classified_by": who}


# ---------------------------------------------------------------------------
# What a credit position actually is
# ---------------------------------------------------------------------------

async def claim_position(session: AsyncSession, *, start: date,
                         end: date) -> dict:
    """Whether a VAT credit for the period can be reclaimed or only carried.

    A credit arising on zero-rated supplies is reclaimable; one arising on
    exempt supplies is not, and must be absorbed as a cost. Working this out
    from the actual classifications rather than assuming it keeps the company
    from booking a receivable it cannot collect.
    """
    rows = (await session.execute(
        text("""
            SELECT COALESCE(p.vat_treatment, 'UNCLASSIFIED') AS treatment,
                   COALESCE(SUM(sol.line_total), 0) AS turnover
              FROM sales_order_lines sol
              JOIN sales_orders so ON so.id = sol.sales_order_id
              LEFT JOIN products p ON p.id = sol.product_id
             WHERE so.status <> 'cancelled'
               AND so.order_date::date BETWEEN :s AND :e
          GROUP BY COALESCE(p.vat_treatment, 'UNCLASSIFIED')
        """), {"s": start, "e": end})).mappings().all()

    by_treatment = {r["treatment"]: float(_money(r["turnover"])) for r in rows}
    total = sum(by_treatment.values())
    recoverable = sum(v for k, v in by_treatment.items() if k in RECOVERABLE)
    unclassified = by_treatment.get("UNCLASSIFIED", 0.0)

    if total <= 0:
        verdict = "NO_SALES"
        detail = "No sales in this period, so there is nothing to attribute."
    elif unclassified > 0:
        verdict = "UNCERTAIN"
        detail = (
            f"{unclassified:,.2f} of {total:,.2f} turnover is on products with "
            f"no recorded VAT treatment. Whether a credit is reclaimable "
            f"cannot be stated until those are classified.")
    elif recoverable >= total:
        verdict = "RECLAIMABLE"
        detail = ("All supplies in this period are zero-rated or standard, so "
                  "input VAT on related costs is recoverable and a credit can "
                  "be claimed back rather than only carried forward.")
    elif recoverable <= 0:
        verdict = "NOT_RECLAIMABLE"
        detail = ("Supplies in this period are exempt or out of scope. Input "
                  "VAT on related costs is a cost, not a claim.")
    else:
        verdict = "PARTIAL"
        detail = (
            f"{recoverable:,.2f} of {total:,.2f} turnover carries recoverable "
            f"treatment. Input VAT has to be apportioned; only the part "
            f"relating to zero-rated or standard supplies can be claimed.")

    return {
        "period": {"start": str(start), "end": str(end)},
        "turnover_by_treatment": by_treatment,
        "turnover_total": total,
        "turnover_recoverable": recoverable,
        "verdict": verdict,
        "detail": detail,
    }
