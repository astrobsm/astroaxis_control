"""VAT treatment, product classification, and capturing input VAT.

Reading is open to anyone signed in -- knowing whether a product carries VAT
is ordinary commercial information. Deciding a treatment, setting the rate and
confirming it are admin, because each of those is an assertion about tax law
that the company answers for.
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_admin, require_authenticated_user
from app.models import User
from app.services import vat as svc

router = APIRouter(prefix="/api/vat", tags=["VAT"])


class ClassifyIn(BaseModel):
    treatment: str = Field(..., description="ZERO_RATED | STANDARD | EXEMPT "
                                            "| OUT_OF_SCOPE")
    basis: str = Field(..., min_length=5,
                       description="What it rests on, e.g. the section of the Act")


class ConfirmIn(BaseModel):
    confirmed_by: str = Field(..., min_length=3)
    source_reference: Optional[str] = None


class RateIn(BaseModel):
    standard_rate: float = Field(..., ge=0, le=100)


class PurchaseVatIn(BaseModel):
    invoice_number: str = Field(..., min_length=1)
    vendor_name: str = Field(..., min_length=1)
    invoice_date: date_type
    total_amount: float = Field(..., gt=0)
    tax_amount: float = Field(..., ge=0)
    vat_recoverable: bool = True


@router.get("/config")
async def get_config(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """The VAT rate in force, and whether anybody has signed for it."""
    return await svc.config(session)


@router.put("/config/{config_id}/rate")
async def set_rate(
    config_id: UUID,
    body: RateIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Change the standard rate. Doing so withdraws any confirmation.

    Whoever signed off the old rate did not review this one.
    """
    result = (await session.execute(
        text("""UPDATE vat_configs
                   SET standard_rate = :r, is_confirmed = FALSE,
                       confirmed_by = NULL, confirmed_at = NULL,
                       updated_at = NOW()
                 WHERE id = :i
             RETURNING name"""),
        {"r": body.standard_rate, "i": str(config_id)})).first()
    if result is None:
        raise HTTPException(status_code=404, detail="Configuration not found.")
    await session.commit()
    return {"success": True,
            "message": (f"Standard rate set to {body.standard_rate}%. "
                        f"It needs confirming again before VAT is charged.")}


@router.post("/config/{config_id}/confirm")
async def confirm(
    config_id: UUID,
    body: ConfirmIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Confirm the rate reflects current law. Recorded against a name."""
    result = (await session.execute(
        text("""UPDATE vat_configs
                   SET is_confirmed = TRUE, confirmed_by = :by,
                       confirmed_at = NOW(),
                       source_reference = COALESCE(:src, source_reference),
                       updated_at = NOW()
                 WHERE id = :i
             RETURNING name, standard_rate"""),
        {"by": body.confirmed_by, "src": body.source_reference,
         "i": str(config_id)})).first()
    if result is None:
        raise HTTPException(status_code=404, detail="Configuration not found.")
    await session.commit()
    return {"success": True,
            "message": (f"{result.name} confirmed by {body.confirmed_by} at "
                        f"{result.standard_rate}%. VAT can now be charged "
                        f"from it.")}


@router.get("/products")
async def products(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Every product and how it is treated, with the unclassified named."""
    return await svc.classifications(session)


@router.put("/products/{product_id}")
async def classify(
    product_id: UUID,
    body: ClassifyIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Record a product's VAT treatment and what it rests on."""
    result = await svc.classify(
        session, product_id=product_id, treatment=body.treatment,
        basis=body.basis, actor=user)
    await session.commit()
    return result


@router.get("/claim-position")
async def claim_position(
    start: date_type = Query(...),
    end: date_type = Query(...),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Whether a credit for the period is reclaimable or only carried forward.

    A credit on zero-rated supplies can be claimed back; one on exempt
    supplies cannot and has to be absorbed. Stated from the actual product
    classifications rather than assumed.
    """
    return await svc.claim_position(session, start=start, end=end)


@router.post("/purchases")
async def record_purchase_vat(
    body: PurchaseVatIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
):
    """Record a supplier invoice and the input VAT on it.

    This is where a reclaim comes from. Input VAT with no invoice number and
    date behind it is the first thing an audit removes, so both are required
    -- the database insists as well.
    """
    if body.tax_amount > body.total_amount:
        raise HTTPException(
            status_code=400,
            detail="The VAT cannot be more than the invoice total.")

    clash = (await session.execute(
        text("""SELECT id FROM purchase_invoices
                 WHERE invoice_number = :n AND vendor_name = :v"""),
        {"n": body.invoice_number.strip(),
         "v": body.vendor_name.strip()})).first()
    if clash:
        raise HTTPException(
            status_code=409,
            detail=(f"Invoice {body.invoice_number} from "
                    f"{body.vendor_name} is already recorded. Claiming the "
                    f"same VAT twice is what an audit looks for first."))

    row = (await session.execute(
        text("""INSERT INTO purchase_invoices
                    (invoice_number, vendor_name, invoice_date, total_amount,
                     tax_amount, vat_recoverable, recorded_by, status)
                VALUES (:n, :v, :d, :t, :x, :r, :by, 'pending')
             RETURNING id"""),
        {"n": body.invoice_number.strip(), "v": body.vendor_name.strip(),
         "d": body.invoice_date, "t": body.total_amount,
         "x": body.tax_amount, "r": body.vat_recoverable,
         "by": user.full_name or user.email})).first()
    await session.commit()
    return {"success": True, "purchase_invoice_id": str(row.id),
            "input_vat_recorded": body.tax_amount,
            "note": ("This VAT now appears on the VAT return for "
                     f"{body.invoice_date:%B %Y}.")}


@router.get("/purchases")
async def list_purchases(
    start: Optional[date_type] = Query(None),
    end: Optional[date_type] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Supplier invoices carrying input VAT, most recent first."""
    where, params = ["COALESCE(tax_amount, 0) > 0"], {}
    if start:
        where.append("invoice_date >= :s")
        params["s"] = start
    if end:
        where.append("invoice_date <= :e")
        params["e"] = end

    rows = (await session.execute(
        text(f"""SELECT id, invoice_number, vendor_name, invoice_date,
                        total_amount, tax_amount, vat_recoverable, recorded_by
                   FROM purchase_invoices
                  WHERE {' AND '.join(where)}
               ORDER BY invoice_date DESC LIMIT 200"""),
        params)).mappings().all()

    return {
        "items": [{
            "id": str(r["id"]),
            "invoice_number": r["invoice_number"],
            "vendor_name": r["vendor_name"],
            "invoice_date": str(r["invoice_date"]) if r["invoice_date"] else None,
            "total_amount": float(r["total_amount"] or 0),
            "tax_amount": float(r["tax_amount"] or 0),
            "vat_recoverable": r["vat_recoverable"],
            "recorded_by": r["recorded_by"],
        } for r in rows],
        "input_vat_total": float(sum((r["tax_amount"] or 0) for r in rows)),
    }
