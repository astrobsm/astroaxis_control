from fastapi import APIRouter, Depends, HTTPException, Response
from decimal import Decimal, getcontext
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, func, text, delete
from typing import List, Optional
from uuid import UUID
import uuid
from datetime import datetime, timezone
from pydantic import BaseModel

from app.db import get_session
from app.api.auth import require_authenticated_user
from app.services.inventory import apply_stock_movement, get_available_stock
from app.services import bom_requirements
from app.services import production_runs
from app.models import (
    BOM, BOMLine, RawMaterial, ProductCost, Product, 
    StockLevel, StockMovement, Warehouse
)

# set decimal precision high to avoid rounding issues
getcontext().prec = 28

router = APIRouter(prefix='/api/bom')

class ApproveProductionRequest(BaseModel):
    product_id: str
    quantity: float
    warehouse_id: str
    notes: Optional[str] = None
    # Required only when stock is short. The service refuses a short approval
    # without it, and the database refuses the row without it.
    reason: Optional[str] = None


class RecordActualsRequest(BaseModel):
    # raw_material_id -> quantity actually added
    actuals: dict
    quantity_produced: Optional[float] = None
    note: Optional[str] = None

class CreateOrderRequest(BaseModel):
    product_id: str
    quantity: float
    warehouse_id: str
    notes: Optional[str] = None
    expiry_date: Optional[str] = None


class ApproveOrderRequest(BaseModel):
    # Required only when stock is short.
    reason: Optional[str] = None


class RecordOutputRequest(BaseModel):
    quantity_good: float
    quantity_damaged: float = 0
    damage_reason: Optional[str] = None
    warehouse_id: Optional[str] = None
    expiry_date: Optional[str] = None
    notes: Optional[str] = None
    # Only used when the order has no batch yet, which is the case for every
    # order the older production module created. Left blank, one is generated.
    batch_number: Optional[str] = None
    # The day the goods were actually made, which is not necessarily the day
    # somebody wrote the run up. Required through this endpoint.
    manufactured_on: Optional[str] = None


# Pydantic schemas
class BOMLineCreate(BaseModel):
    raw_material_id: str
    qty_per_unit: float
    unit: Optional[str] = None

class BOMCreateRequest(BaseModel):
    product_id: str
    lines: List[BOMLineCreate]

# ==================== BOM MANAGEMENT ====================

@router.post('/create')
async def create_bom(
    request: BOMCreateRequest,
    session: AsyncSession = Depends(get_session)
):
    """
    Create a Bill of Materials for a product (raw SQL for production compatibility).
    If BOM already exists for this product, delete old lines and replace.
    """
    try:
        # Verify product exists
        prod = await session.execute(
            text("SELECT id, name FROM products WHERE id = :pid"),
            {"pid": request.product_id}
        )
        product = prod.fetchone()
        if not product:
            raise HTTPException(status_code=404, detail="Product not found")

        # Check if BOM already exists for this product
        existing = await session.execute(
            text("SELECT id FROM boms WHERE product_id = :pid"),
            {"pid": request.product_id}
        )
        bom_row = existing.fetchone()

        if bom_row:
            bom_id = str(bom_row.id)
            # Delete ALL existing BOM lines first
            await session.execute(
                text("DELETE FROM bom_lines WHERE bom_id = :bom_id"),
                {"bom_id": bom_id}
            )
        else:
            # Create new BOM
            bom_id = str(uuid.uuid4())
            await session.execute(
                text("INSERT INTO boms (id, product_id, created_at) VALUES (:id, :pid, NOW())"),
                {"id": bom_id, "pid": request.product_id}
            )

        # Insert new BOM lines
        for line_data in request.lines:
            # Verify raw material exists
            rm = await session.execute(
                text("SELECT id FROM raw_materials WHERE id = :rmid"),
                {"rmid": line_data.raw_material_id}
            )
            if not rm.fetchone():
                raise HTTPException(status_code=404, detail=f"Raw material {line_data.raw_material_id} not found")

            await session.execute(
                text("""
                    INSERT INTO bom_lines (id, bom_id, raw_material_id, qty_per_unit)
                    VALUES (gen_random_uuid(), :bom_id, :rmid, :qty)
                """),
                {
                    "bom_id": bom_id,
                    "rmid": line_data.raw_material_id,
                    "qty": float(line_data.qty_per_unit),
                }
            )

        await session.commit()

        return {
            "success": True,
            "message": f"BOM created for {product.name}",
            "bom_id": bom_id,
            "product_id": str(product.id),
            "lines_count": len(request.lines)
        }
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        import traceback
        error_detail = f"Error creating BOM: {str(e)}\n{traceback.format_exc()}"
        print(f"BOM CREATE ERROR: {error_detail}")
        raise HTTPException(status_code=400, detail=f"Error creating BOM: {str(e)}")


@router.get('/product/{product_id}')
async def get_product_bom(
    product_id: str,
    session: AsyncSession = Depends(get_session)
):
    """Get BOM for a specific product (raw SQL)"""
    try:
        # Get BOM
        bom_result = await session.execute(
            text("SELECT id FROM boms WHERE product_id = :pid"),
            {"pid": product_id}
        )
        bom = bom_result.fetchone()

        if not bom:
            return {
                "has_bom": False,
                "message": "No BOM defined for this product"
            }

        bom_id = str(bom.id)

        # Get BOM lines with raw material details
        lines_result = await session.execute(
            text("""
                SELECT bl.id, bl.raw_material_id, bl.qty_per_unit,
                       rm.name AS rm_name, rm.sku AS rm_sku, rm.unit AS rm_unit, rm.unit_cost AS rm_unit_cost
                FROM bom_lines bl
                JOIN raw_materials rm ON rm.id = bl.raw_material_id
                WHERE bl.bom_id = :bom_id
            """),
            {"bom_id": bom_id}
        )

        bom_lines = []
        total_material_cost = 0.0
        for row in lines_result.fetchall():
            line_cost = float(row.qty_per_unit) * float(row.rm_unit_cost)
            total_material_cost += line_cost
            bom_lines.append({
                "id": str(row.id),
                "raw_material_id": str(row.raw_material_id),
                "raw_material_name": row.rm_name,
                "raw_material_sku": row.rm_sku,
                "qty_per_unit": float(row.qty_per_unit),
                "unit": row.rm_unit,
                "unit_cost": float(row.rm_unit_cost),
                "line_cost": line_cost
            })

        # Get product details
        prod = await session.execute(
            text("SELECT id, name, sku FROM products WHERE id = :pid"),
            {"pid": product_id}
        )
        product = prod.fetchone()

        return {
            "has_bom": True,
            "bom_id": bom_id,
            "product_id": str(product.id),
            "product_name": product.name,
            "product_sku": product.sku,
            "lines": bom_lines,
            "total_material_cost": total_material_cost,
            "lines_count": len(bom_lines)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching BOM: {str(e)}")


@router.get('/calculate-requirements')
async def calculate_production_requirements(
    product_id: str,
    quantity: float,
    warehouse_id: Optional[str] = None,
    session: AsyncSession = Depends(get_session)
):
    """Raw material requirements for producing a given quantity of product.

    The sums live in `services/bom_requirements.py` so that this, the CSV and
    the printed sheet cannot disagree. A download endpoint that redoes the
    arithmetic drifts the moment either copy is touched, and the failure is
    silent: a store issues against a sheet that no longer matches the system.
    """
    try:
        return await bom_requirements.calculate(
            session, product_id=product_id, quantity=quantity,
            warehouse_id=warehouse_id)
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        print("CALCULATE REQUIREMENTS ERROR:", e, traceback.format_exc())
        raise HTTPException(status_code=500,
                            detail=f"Error calculating requirements: {str(e)}")


@router.get('/calculate-requirements/download')
async def download_production_requirements(
    product_id: str,
    quantity: float,
    warehouse_id: Optional[str] = None,
    format: str = 'pdf',
    session: AsyncSession = Depends(get_session)
):
    """The same figures as a file: `pdf` to carry into the store, `csv` to open.

    Same calculation as the screen, by construction -- both call
    `bom_requirements.calculate`.
    """
    fmt = (format or 'pdf').lower().strip()
    if fmt not in ('pdf', 'csv'):
        raise HTTPException(status_code=400,
                            detail="format must be pdf or csv.")

    data = await bom_requirements.calculate(
        session, product_id=product_id, quantity=quantity,
        warehouse_id=warehouse_id)

    name = bom_requirements.filename(data, fmt)
    if fmt == 'csv':
        # Excel is where this file is going, and it reads a UTF-8 CSV as the
        # local codepage unless it finds a byte order mark first. Written as
        # codecs.BOM_UTF8 rather than a literal U+FEFF so the source does not
        # carry an invisible character that looks like nothing at all.
        import codecs
        body = codecs.BOM_UTF8 + bom_requirements.to_csv(data).encode('utf-8')
        media = 'text/csv; charset=utf-8'
    else:
        body = bom_requirements.to_pdf(data)
        media = 'application/pdf'

    return Response(
        content=body, media_type=media,
        headers={'Content-Disposition': f'attachment; filename="{name}"'})


@router.post('/approve-production')
async def approve_production_and_deduct_stock(
    request: ApproveProductionRequest,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """Approve a run and issue what the store can supply.

    A shortage no longer refuses the approval. Refusing stopped the
    paperwork, not the factory: production happened anyway and the system
    found out afterwards, or never. Now the run is approved WITH A REASON,
    whatever is in the store is issued, and the rest stays visibly owed until
    it arrives.

    The reason is not politeness. An override nobody has to justify is an
    override nobody can question, and this one commits the company to buying
    materials.
    """
    result = await production_runs.approve(
        session,
        product_id=UUID(request.product_id),
        quantity=request.quantity,
        warehouse_id=UUID(request.warehouse_id),
        actor=user, reason=request.reason, notes=request.notes)
    await session.commit()
    return result


@router.post('/production-orders')
async def create_production_order(
    request: CreateOrderRequest,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """Open a production order. Issues a batch number; moves no stock.

    Separate from approval on purpose: the requirement sheet can be printed,
    carried to the store and argued about before a drum is opened.
    """
    from datetime import date as _date
    expiry = _date.fromisoformat(request.expiry_date) if request.expiry_date else None
    result = await production_runs.create_order(
        session, product_id=UUID(request.product_id),
        quantity=request.quantity, warehouse_id=UUID(request.warehouse_id),
        actor=user, notes=request.notes, expiry_date=expiry)
    await session.commit()
    return result


@router.get('/production-orders')
async def list_production_orders(
    status: Optional[str] = None,
    limit: int = 100,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """Every order, newest first, with efficiency and loss worked out on read."""
    return await production_runs.list_orders(
        session, status=status, limit=limit)


@router.post('/production-orders/{order_id}/approve')
async def approve_production_order(
    order_id: str,
    request: ApproveOrderRequest,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """Issue the materials. A shortage needs a reason, not a refusal."""
    result = await production_runs.approve_order(
        session, order_id=UUID(order_id), actor=user, reason=request.reason)
    await session.commit()
    return result


@router.post('/production-orders/{order_id}/output')
async def record_production_output(
    order_id: str,
    request: RecordOutputRequest,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """Record what came out. Good units enter stock against the batch;
    damaged output is written off and never becomes sellable inventory."""
    from datetime import date as _date
    expiry = _date.fromisoformat(request.expiry_date) if request.expiry_date else None
    made_on = (_date.fromisoformat(request.manufactured_on)
               if request.manufactured_on else None)
    result = await production_runs.record_output(
        session, order_id=UUID(order_id),
        quantity_good=request.quantity_good,
        quantity_damaged=request.quantity_damaged,
        damage_reason=request.damage_reason,
        warehouse_id=UUID(request.warehouse_id) if request.warehouse_id else None,
        expiry_date=expiry, actor=user, notes=request.notes,
        batch_number=request.batch_number, manufactured_on=made_on,
        # Compulsory through the screen. The service keeps them optional so
        # the older production module, which records output without ever
        # touching this endpoint, is not broken by the new rule.
        require_batch_details=True)
    await session.commit()
    return result


@router.get('/production-orders/{order_id}/requirements')
async def production_order_requirements(
    order_id: str,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """The saved order's requirements, from the snapshot taken at creation."""
    return await production_runs.requirements_sheet(
        session, order_id=UUID(order_id))


@router.get('/production-orders/{order_id}/requirements/download')
async def download_production_order_requirements(
    order_id: str,
    format: str = 'pdf',
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """The saved order's sheet as a file.

    Built from the order's own snapshot, so a sheet printed last week still
    says what it said even though the recipe has been corrected since --
    which the Hera BOM just was.
    """
    fmt = (format or 'pdf').lower().strip()
    if fmt not in ('pdf', 'csv'):
        raise HTTPException(status_code=400,
                            detail="format must be pdf or csv.")

    data = await production_runs.requirements_sheet(
        session, order_id=UUID(order_id))
    name = bom_requirements.filename(data, fmt)
    if data.get('order_number'):
        name = f"{data['order_number']}-requirements.{fmt}"

    if fmt == 'csv':
        import codecs
        body = codecs.BOM_UTF8 + bom_requirements.to_csv(data).encode('utf-8')
        media = 'text/csv; charset=utf-8'
    else:
        body = bom_requirements.to_pdf(data)
        media = 'application/pdf'

    return Response(
        content=body, media_type=media,
        headers={'Content-Disposition': f'attachment; filename="{name}"'})


@router.get('/production-runs/outstanding')
async def outstanding_production_runs(
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """Runs approved short, and whether the missing material has arrived yet."""
    return await production_runs.outstanding(session)


@router.get('/production-runs/{order_id}')
async def production_run_detail(
    order_id: str,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """One run: planned, issued, actually used, and who decided what."""
    return await production_runs.detail(session, order_id=UUID(order_id))


@router.post('/production-runs/{order_id}/top-up')
async def top_up_production_run(
    order_id: str,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """Issue outstanding materials now that stock has arrived.

    Deducts what is still owed, never the full requirement again.
    """
    result = await production_runs.top_up(
        session, order_id=UUID(order_id), actor=user)
    await session.commit()
    return result


@router.post('/production-runs/{order_id}/actuals')
async def record_production_actuals(
    order_id: str,
    request: RecordActualsRequest,
    session: AsyncSession = Depends(get_session),
    user=Depends(require_authenticated_user),
):
    """Record what was really added, once the batch is made.

    Stock moves by the DIFFERENCE between what was actually used and what has
    already been issued. More was used -> the extra comes out; less -> the
    remainder goes back. Deducting the actual in full would charge the store
    twice for everything already handed over.
    """
    result = await production_runs.record_actuals(
        session, order_id=UUID(order_id), actuals=request.actuals,
        quantity_produced=request.quantity_produced, actor=user,
        note=request.note)
    await session.commit()
    return result


@router.get('/products-with-bom')
async def list_products_with_bom(session: AsyncSession = Depends(get_session)):
    """List all products that have a BOM defined"""
    try:
        result = await session.execute(
            select(Product, BOM)
            .join(BOM, Product.id == BOM.product_id)
        )
        
        products = []
        for product, bom in result:
            # Count BOM lines and get total cost
            lines_result = await session.execute(
                select(BOMLine, RawMaterial)
                .join(RawMaterial, BOMLine.raw_material_id == RawMaterial.id)
                .where(BOMLine.bom_id == bom.id)
            )
            lines_count = 0
            total_cost = Decimal('0')
            for line, rm in lines_result:
                lines_count += 1
                total_cost += line.qty_per_unit * rm.unit_cost
            
            products.append({
                "product_id": str(product.id),
                "product_name": product.name,
                "product_sku": product.sku,
                "bom_id": str(bom.id),
                "bom_created_at": str(bom.created_at) if bom.created_at else None,
                "raw_materials_count": lines_count,
                "total_material_cost": float(total_cost)
            })
        
        return products
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching products: {str(e)}")


@router.delete('/product/{product_id}')
async def delete_product_bom(
    product_id: str,
    session: AsyncSession = Depends(get_session)
):
    """Delete BOM for a specific product"""
    try:
        bom_result = await session.execute(
            select(BOM).where(BOM.product_id == UUID(product_id))
        )
        bom = bom_result.scalars().first()
        
        if not bom:
            raise HTTPException(status_code=404, detail="No BOM found for this product")
        
        # Delete BOM lines first
        await session.execute(
            delete(BOMLine).where(BOMLine.bom_id == bom.id)
        )
        # Delete BOM
        await session.execute(
            delete(BOM).where(BOM.id == bom.id)
        )
        
        await session.commit()
        
        return {"success": True, "message": "BOM deleted successfully"}
    except HTTPException:
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=f"Error deleting BOM: {str(e)}")


@router.get('/{bom_id}/cost')
async def compute_bom_cost(bom_id: str, session: AsyncSession = Depends(get_session)):
    # Pure computation: fetch BOM lines and raw material costs, compute cost per unit deterministically
    q = await session.execute(select(BOM).where(BOM.id==UUID(bom_id)))
    bom = q.scalars().first()
    if not bom:
        raise HTTPException(status_code=404, detail='BOM not found')
    q2 = await session.execute(select(BOMLine).where(BOMLine.bom_id==bom.id))
    lines = q2.scalars().all()
    total_material_cost = Decimal('0')
    for line in lines:
        qrm = await session.execute(select(RawMaterial).where(RawMaterial.id==line.raw_material_id))
        rm = qrm.scalars().first()
        if not rm:
            raise HTTPException(status_code=400, detail=f'Raw material {line.raw_material_id} missing')
        qty = Decimal(line.qty_per_unit)
        unit_cost = Decimal(rm.unit_cost)
        total_material_cost += qty * unit_cost
    # For demo purposes, we add placeholders for labor, machine, overheads
    labor = Decimal('0')
    machine = Decimal('0')
    overheads = Decimal('0')
    unit_cost = total_material_cost + labor + machine + overheads
    # store computed cost (side-effect but intentional)
    pc = ProductCost(product_id=bom.product_id, unit_cost=unit_cost)
    session.add(pc)
    await session.commit()
    return {'product_id': str(bom.product_id), 'unit_cost': str(unit_cost)}

