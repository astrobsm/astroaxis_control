from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func, and_, or_, case, text
from typing import Optional, List
from uuid import UUID
from datetime import datetime, date, timedelta, timezone
import uuid
from decimal import Decimal
from pydantic import BaseModel

from app.db import get_session
from app.api.auth import require_authenticated_user, require_admin
from app.services.inventory import (
    apply_stock_movement, transfer_stock, get_available_stock)
from app.models import (
    StockLevel, StockMovement, DamagedStock, ReturnedStock,
    Product, RawMaterial, Warehouse, ProductPricing, User
)

router = APIRouter(prefix='/api/stock-management')

# Pydantic schemas
class ProductIntakeRequest(BaseModel):
    warehouse_id: UUID
    product_id: UUID
    quantity: float
    unit_cost: float
    unit: Optional[str] = None
    supplier: Optional[str] = None
    batch_number: Optional[str] = None
    notes: Optional[str] = None

class RawMaterialIntakeRequest(BaseModel):
    warehouse_id: UUID
    raw_material_id: UUID
    quantity: float
    unit_cost: float
    supplier: Optional[str] = None
    batch_number: Optional[str] = None
    notes: Optional[str] = None


# Transfer Request Schema
class TransferRequest(BaseModel):
    product_id: UUID
    from_warehouse_id: UUID
    to_warehouse_id: UUID
    quantity: float
    unit: Optional[str] = None
    reference: Optional[str] = None
    notes: Optional[str] = None

# Product Stock Intake
@router.post('/product-intake')
async def product_stock_intake(
    request: ProductIntakeRequest,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_authenticated_user),
):
    """Record product stock intake"""
    try:
        unit_label = request.unit or 'units'
        movement_id = await apply_stock_movement(
            session,
            warehouse_id=request.warehouse_id,
            product_id=request.product_id,
            movement_type='IN',
            quantity=Decimal(str(request.quantity)),
            unit_cost=Decimal(str(request.unit_cost)),
            reference=f"Supplier: {request.supplier or 'N/A'}" + (f", Batch: {request.batch_number}" if request.batch_number else ""),
            notes=f"Unit: {unit_label}, Qty: {request.quantity} {unit_label}" + (f". {request.notes}" if request.notes else ""),
            created_by=current_user.id,
        )
        new_level = await get_available_stock(
            session, warehouse_id=request.warehouse_id, product_id=request.product_id)

        await session.commit()

        return {
            "success": True,
            "message": f"Stock intake recorded: {request.quantity} {unit_label} added",
            "movement_id": str(movement_id),
            "new_stock_level": float(new_level)
        }
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error recording stock intake: {str(e)}")


# Raw Material Stock Intake
@router.post('/raw-material-intake')
async def raw_material_stock_intake(
    request: RawMaterialIntakeRequest,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_authenticated_user),
):
    """Record raw material stock intake"""
    try:
        movement_id = await apply_stock_movement(
            session,
            warehouse_id=request.warehouse_id,
            raw_material_id=request.raw_material_id,
            movement_type='IN',
            quantity=Decimal(str(request.quantity)),
            unit_cost=Decimal(str(request.unit_cost)),
            reference=f"Supplier: {request.supplier or 'N/A'}" + (f", Batch: {request.batch_number}" if request.batch_number else ""),
            notes=request.notes,
            created_by=current_user.id,
        )
        new_level = await get_available_stock(
            session, warehouse_id=request.warehouse_id, raw_material_id=request.raw_material_id)

        await session.commit()

        return {
            "success": True,
            "message": f"Raw material intake recorded: {request.quantity} units added",
            "movement_id": str(movement_id),
            "new_stock_level": float(new_level)
        }
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error recording raw material intake: {str(e)}")


# Get Product Stock Levels
@router.get('/product-levels')
async def get_product_stock_levels(
    warehouse_id: Optional[str] = None,
    low_stock_only: bool = False,
    session: AsyncSession = Depends(get_session)
):
    """Get current product stock levels (raw SQL for production schema compatibility)"""
    try:
        sql = """
            SELECT sl.id, sl.warehouse_id, sl.product_id, sl.current_stock,
                   COALESCE(sl.reserved_stock, 0) AS reserved_stock,
                   COALESCE(sl.min_stock, 0) as min_stock,
                   p.name as product_name, p.sku as product_sku,
                   p.unit as product_unit,
                   COALESCE(NULLIF(sl.min_stock, 0), 10) as reorder_level,
                   sl.updated_at,
                   w.name as warehouse_name,
                   (SELECT string_agg(pp.unit, ', ' ORDER BY pp.unit)
                    FROM product_pricing pp WHERE pp.product_id = sl.product_id) as available_units
            FROM stock_levels sl
            LEFT JOIN products p ON sl.product_id::text = p.id::text
            LEFT JOIN warehouses w ON sl.warehouse_id::text = w.id::text
            WHERE sl.product_id IS NOT NULL
        """
        params = {}
        if warehouse_id:
            sql += " AND sl.warehouse_id::text = :wh_id"
            params['wh_id'] = str(warehouse_id)
        
        result = await session.execute(text(sql), params)
        rows = result.fetchall()
        
        stock_levels = []
        for row in rows:
            current_stock = float(row.current_stock or 0)
            reserved_stock = float(row.reserved_stock or 0)
            # Reserved is real now: inventory_reservations writes it. Showing
            # a hardcoded zero here promised stock that was already held for
            # somebody else's order.
            reserved_stock = float(row.reserved_stock or 0)
            reorder_level = float(row.reorder_level or 10)
            is_low_stock = current_stock <= reorder_level
            
            if low_stock_only and not is_low_stock:
                continue
            
            available_units = row.available_units or row.product_unit or 'each'
            stock_levels.append({
                'stock_level_id': str(row.id),
                'warehouse_id': str(row.warehouse_id or ''),
                'warehouse_name': row.warehouse_name or 'Default',
                'product_id': str(row.product_id),
                'product_name': row.product_name or 'Unknown',
                'product_sku': row.product_sku or '',
                'current_stock': current_stock,
                'reserved_stock': reserved_stock,
                'available_stock': current_stock - reserved_stock,
                'reorder_level': reorder_level,
                'product_unit': row.product_unit or '',
                'available_units': available_units,
                'is_low_stock': is_low_stock,
                'updated_at': row.updated_at.isoformat() if row.updated_at else None
            })
        
        return stock_levels
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching product stock levels: {str(e)}")


# Admin Stock Level Adjustment
class StockAdjustmentRequest(BaseModel):
    stock_level_id: UUID
    new_stock: float
    reason: Optional[str] = None


@router.put('/adjust-stock-level')
async def adjust_stock_level(
    req: StockAdjustmentRequest,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_admin),
):
    """Adjust the current stock level for a product. Admin only.

    The docstring has said "Admin-only" since it was written, while the
    dependency required nothing but a login. Any authenticated account could
    set any stock figure to any number -- which is the one operation that can
    make every other control in this system meaningless, because a count that
    can be overwritten is not a count.

    It now requires what it always claimed.
    """
    try:
        # Fetch existing stock level
        row = (await session.execute(
            text("SELECT sl.id, sl.current_stock, sl.product_id, sl.raw_material_id, sl.warehouse_id, "
                 "COALESCE(p.name, rm.name, 'Unknown') as item_name, "
                 "COALESCE(p.sku, rm.sku, '') as item_sku "
                 "FROM stock_levels sl "
                 "LEFT JOIN products p ON sl.product_id::text = p.id::text "
                 "LEFT JOIN raw_materials rm ON sl.raw_material_id::text = rm.id::text "
                 "WHERE sl.id = :slid"),
            {"slid": str(req.stock_level_id)}
        )).fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="Stock level record not found")

        if req.new_stock < 0:
            raise HTTPException(
                status_code=400,
                detail="Adjusted stock cannot be negative.",
            )

        # Re-read the balance under a row lock before computing the delta.
        #
        # This endpoint used to compute `adjustment = new_stock - old_stock`
        # from an UNLOCKED read taken when the admin opened the screen, then
        # force `current_stock = new_stock` absolutely. If a sale committed in
        # between, submitting the on-screen figure as a no-op silently erased
        # that sale from the balance while its OUT movement stayed in the
        # ledger -- and the audit note read "100.0 -> 100.0", so the review
        # trail showed nothing had happened.
        #
        # Locking first, then expressing the change as a relative movement,
        # means a concurrent sale is reflected rather than overwritten.
        locked = (await session.execute(
            text("SELECT current_stock FROM stock_levels WHERE id = :slid FOR UPDATE"),
            {"slid": str(req.stock_level_id)}
        )).fetchone()

        old_stock = float(locked.current_stock or 0)
        adjustment = req.new_stock - old_stock

        if adjustment == 0:
            await session.rollback()
            return {
                "message": f"No change: {row.item_name} is already at {old_stock}",
                "item_name": row.item_name,
                "old_stock": old_stock,
                "new_stock": old_stock,
                "adjustment": 0,
            }

        await apply_stock_movement(
            session,
            warehouse_id=row.warehouse_id,
            product_id=row.product_id,
            raw_material_id=None if row.product_id else row.raw_material_id,
            movement_type='ADJUST_IN' if adjustment > 0 else 'ADJUST_OUT',
            quantity=abs(adjustment),
            reference="ADMIN-ADJUSTMENT",
            notes=(f"Admin stock adjustment for {row.item_name} ({row.item_sku}): "
                   f"{old_stock} -> {req.new_stock}. "
                   f"Reason: {req.reason or 'N/A'}"),
            created_by=current_user.id,
        )

        await session.commit()
        return {
            "message": f"Stock adjusted for {row.item_name}: {old_stock} -> {req.new_stock} (change: {'+' if adjustment >= 0 else ''}{adjustment})",
            "item_name": row.item_name,
            "old_stock": old_stock,
            "new_stock": req.new_stock,
            "adjustment": adjustment
        }
    except HTTPException:
        raise
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=f"Error adjusting stock level: {str(e)}")


# Get Raw Material Stock Levels
@router.get('/raw-material-levels')
async def get_raw_material_stock_levels(
    warehouse_id: Optional[str] = None,
    low_stock_only: bool = False,
    session: AsyncSession = Depends(get_session)
):
    """Get current raw material stock levels (raw SQL for production schema compatibility)"""
    try:
        # Query raw materials with their stock levels (LEFT JOIN so materials without stock_levels show as 0)
        sql = """
            SELECT rm.id as raw_material_id,
                   rm.name as rm_name,
                   COALESCE(rm.sku, rm.name) as rm_sku,
                   COALESCE(rm.reorder_level::integer, 10) as reorder_level,
                   COALESCE(rm.unit, 'kg') as unit,
                   COALESCE(sl.id, gen_random_uuid()) as stock_level_id,
                   COALESCE(sl.current_stock, 0) as current_stock,
                   COALESCE(sl.reserved_stock, 0) as reserved_stock,
                   COALESCE(sl.min_stock, 0) as min_stock,
                   sl.warehouse_id,
                   COALESCE(w.name, 'Default') as warehouse_name,
                   sl.updated_at
            FROM raw_materials rm
            LEFT JOIN stock_levels sl ON sl.raw_material_id = rm.id
            LEFT JOIN warehouses w ON sl.warehouse_id::text = w.id::text
        """
        params = {}
        if warehouse_id:
            sql += " WHERE sl.warehouse_id::text = :wh_id"
            params['wh_id'] = str(warehouse_id)
        
        sql += " ORDER BY rm.name"
        
        result = await session.execute(text(sql), params)
        rows = result.fetchall()
        
        stock_levels = []
        for row in rows:
            current_stock = float(row.current_stock or 0)
            reorder_level = float(row.reorder_level or 10)
            is_low_stock = current_stock <= reorder_level
            
            if low_stock_only and not is_low_stock:
                continue
            
            stock_levels.append({
                'stock_level_id': str(row.stock_level_id),
                'warehouse_id': str(row.warehouse_id or ''),
                'warehouse_name': row.warehouse_name or 'Default',
                'raw_material_id': str(row.raw_material_id),
                'raw_material_name': row.rm_name or 'Unknown',
                'raw_material_sku': row.rm_sku or '',
                'current_stock': current_stock,
                'reserved_stock': reserved_stock,
                'available_stock': current_stock - reserved_stock,
                'reorder_level': reorder_level,
                'is_low_stock': is_low_stock,
                'unit': row.unit or 'kg',
                'updated_at': row.updated_at.isoformat() if row.updated_at else None
            })
        
        return stock_levels
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching raw material stock levels: {str(e)}")


# Record Damaged Product
@router.post('/damaged-product')
async def record_damaged_product(
    warehouse_id: UUID,
    product_id: UUID,
    quantity: float,
    damage_type: str,
    damage_reason: Optional[str] = None,
    notes: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_authenticated_user),
):
    """Record damaged product"""
    try:
        # Create damaged stock record
        damaged = DamagedStock(
            warehouse_id=warehouse_id,
            product_id=product_id,
            quantity=Decimal(str(quantity)),
            damage_type=damage_type,
            damage_reason=damage_reason,
            notes=notes
        )
        session.add(damaged)
        
        # The movement used to be written unconditionally while the balance
        # was only updated "if stock_level:", and the subtraction had no
        # sufficiency check -- damaging 100 units of a 10-unit holding
        # returned HTTP 200 with "remaining_stock": -90. The service rejects
        # that and keeps balance and ledger in step.
        await apply_stock_movement(
            session,
            warehouse_id=warehouse_id,
            product_id=product_id,
            movement_type='DAMAGE',
            quantity=Decimal(str(quantity)),
            reference=f"Damage: {damage_type}",
            notes=damage_reason,
            created_by=current_user.id,
        )
        remaining = await get_available_stock(
            session, warehouse_id=warehouse_id, product_id=product_id)

        await session.commit()

        return {
            "success": True,
            "message": f"Damaged product recorded: {quantity} units",
            "damaged_id": str(damaged.id),
            "remaining_stock": float(remaining)
        }
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error recording damaged product: {str(e)}")


# Record Damaged Raw Material
@router.post('/damaged-raw-material')
async def record_damaged_raw_material(
    warehouse_id: UUID,
    raw_material_id: UUID,
    quantity: float,
    damage_type: str,
    damage_reason: Optional[str] = None,
    notes: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_authenticated_user),
):
    """Record damaged raw material"""
    try:
        # Create damaged stock record
        damaged = DamagedStock(
            warehouse_id=warehouse_id,
            raw_material_id=raw_material_id,
            quantity=Decimal(str(quantity)),
            damage_type=damage_type,
            damage_reason=damage_reason,
            notes=notes
        )
        session.add(damaged)
        
        # The movement used to be written unconditionally while the balance
        # was only updated "if stock_level:", and the subtraction had no
        # sufficiency check -- damaging 100 units of a 10-unit holding
        # returned HTTP 200 with "remaining_stock": -90. The service rejects
        # that and keeps balance and ledger in step.
        await apply_stock_movement(
            session,
            warehouse_id=warehouse_id,
            raw_material_id=raw_material_id,
            movement_type='DAMAGE',
            quantity=Decimal(str(quantity)),
            reference=f"Damage: {damage_type}",
            notes=damage_reason,
            created_by=current_user.id,
        )
        remaining = await get_available_stock(
            session, warehouse_id=warehouse_id, raw_material_id=raw_material_id)

        await session.commit()

        return {
            "success": True,
            "message": f"Damaged raw material recorded: {quantity} units",
            "damaged_id": str(damaged.id),
            "remaining_stock": float(remaining)
        }
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error recording damaged raw material: {str(e)}")


# Record Returned Product
@router.post('/returned-product')
async def record_returned_product(
    warehouse_id: UUID,
    product_id: UUID,
    quantity: float,
    return_reason: str,
    return_condition: str,  # good, damaged, expired
    customer_name: Optional[str] = None,
    refund_amount: Optional[float] = 0,
    notes: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_authenticated_user),
):
    """Record product return from customer"""
    try:
        # Create returned stock record
        returned = ReturnedStock(
            warehouse_id=warehouse_id,
            product_id=product_id,
            quantity=Decimal(str(quantity)),
            return_reason=return_reason,
            return_condition=return_condition,
            refund_amount=Decimal(str(refund_amount)),
            notes=f"Customer: {customer_name or 'N/A'}\n{notes or ''}"
        )
        session.add(returned)
        
        # The RETURN movement used to be written unconditionally while the
        # balance was only incremented for 'good' condition. Since RETURN is
        # an inbound type, replaying the ledger then over-stated stock by the
        # full quantity of every damaged return, forever. Movement and balance
        # now move together, or not at all.
        if return_condition == 'good':
            await apply_stock_movement(
                session,
                warehouse_id=warehouse_id,
                product_id=product_id,
                movement_type='RETURN',
                quantity=Decimal(str(quantity)),
                reference=f"Return: {return_reason}",
                notes=f"Condition: {return_condition}",
                created_by=current_user.id,
            )

        await session.commit()
        await session.refresh(returned)

        return {
            "success": True,
            "message": f"Product return recorded: {quantity} units ({return_condition})",
            "returned_id": str(returned.id),
            "restocked": return_condition == 'good'
        }
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error recording product return: {str(e)}")


# Transfer product between warehouses
@router.post('/transfer')
async def transfer_product(
    request: TransferRequest,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_authenticated_user),
):
    """Transfer product quantity from one warehouse to another atomically.

    SINGLE PARTY, AND RECORDED AS SUCH
    One person moves the stock and it arrives instantly. There is no release
    and no acceptance, so this is not a chain of custody -- use
    /api/custody/dispatch for anything that needs two signatures.

    It used to write NO header row at all, which made every transfer done
    this way invisible to the transfer list, the receive queue and every
    report. Stock moved and nothing recorded that it had. A header row is now
    written with `dispatched_by` and `received_by` left NULL, because nobody
    released these goods and nobody accepted them -- claiming otherwise would
    be worse than the gap it replaces.
    """
    if request.from_warehouse_id == request.to_warehouse_id:
        raise HTTPException(status_code=400, detail="Source and destination warehouse must differ")

    if request.quantity <= 0:
        raise HTTPException(status_code=400, detail="Quantity must be greater than zero")

    try:
        # Both legs through the locking service. The sufficiency check used to
        # run against an unlocked read taken before the decrement, so
        # concurrent transfers could each pass it and oversell the source.
        out_movement_id, in_movement_id = await transfer_stock(
            session,
            from_warehouse_id=request.from_warehouse_id,
            to_warehouse_id=request.to_warehouse_id,
            product_id=request.product_id,
            quantity=Decimal(str(request.quantity)),
            reference=request.reference or f"Transfer {request.from_warehouse_id} -> {request.to_warehouse_id}",
            notes=request.notes,
            created_by=current_user.id,
        )

        # The header, so this movement is visible everywhere transfers are
        # listed. transfer_kind WAREHOUSE and no dispatcher/receiver: the
        # record says plainly that this was one person, not a hand-off.
        transfer_id = uuid.uuid4()
        number = f"TRF-{datetime.now(timezone.utc).strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        await session.execute(
            text("""INSERT INTO warehouse_transfers
                        (id, transfer_number, from_warehouse_id,
                         to_warehouse_id, product_id, quantity, reason,
                         status, transfer_kind, notes, created_by,
                         created_at, updated_at)
                    VALUES (:i, :n, :f, :t, :p, :q, :r, 'completed',
                            'WAREHOUSE', :notes, :by, NOW(), NOW())"""),
            {"i": str(transfer_id), "n": number,
             "f": str(request.from_warehouse_id),
             "t": str(request.to_warehouse_id),
             "p": str(request.product_id), "q": float(request.quantity),
             "r": (request.reference or "Direct warehouse transfer"),
             "notes": request.notes, "by": str(current_user.id)})
        await session.execute(
            text("""INSERT INTO stock_transfer_lines
                        (transfer_id, product_id, dispatched_quantity,
                         received_quantity)
                    VALUES (:t, :p, :q, :q)"""),
            {"t": str(transfer_id), "p": str(request.product_id),
             "q": float(request.quantity)})
        await session.execute(
            text("""INSERT INTO stock_transfer_events
                        (transfer_id, event, to_status, detail,
                         actor_id, actor_name, actor_role)
                    VALUES (:t, 'RECEIVED', 'completed',
                            'Direct transfer: moved and arrived in one step, by one person.',
                            :ai, :an, :ar)"""),
            {"t": str(transfer_id), "ai": str(current_user.id),
             "an": (getattr(current_user, "full_name", None)
                    or getattr(current_user, "username", None)),
             "ar": getattr(current_user, "role", None)})

        src_new = await get_available_stock(
            session, warehouse_id=request.from_warehouse_id, product_id=request.product_id)
        dst_new = await get_available_stock(
            session, warehouse_id=request.to_warehouse_id, product_id=request.product_id)

        await session.commit()

        return {
            "success": True,
            "message": f"Transferred {request.quantity} units",
            "transfer_number": number,
            "from_warehouse_new_level": float(src_new),
            "to_warehouse_new_level": float(dst_new),
            "out_movement_id": str(out_movement_id),
            "in_movement_id": str(in_movement_id)
        }
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error transferring product: {str(e)}")


# Stock Analysis & Dashboard
@router.get('/analysis')
async def get_stock_analysis(session: AsyncSession = Depends(get_session)):
    """Get comprehensive stock analysis and statistics (raw SQL for production schema compatibility)"""
    try:
        # Total products in stock
        r = await session.execute(text("SELECT COUNT(*) FROM stock_levels WHERE product_id IS NOT NULL"))
        total_product_items = r.scalar_one()
        
        # Total raw materials in stock
        r = await session.execute(text("SELECT COUNT(*) FROM stock_levels WHERE raw_material_id IS NOT NULL"))
        total_raw_material_items = r.scalar_one()
        
        # Low stock products (use stock_levels.min_stock as reorder level, default 10)
        r = await session.execute(text("""
            SELECT COUNT(*) FROM stock_levels sl
            WHERE sl.product_id IS NOT NULL
              AND sl.current_stock <= COALESCE(NULLIF(sl.min_stock, 0), 10)
        """))
        low_stock_products = r.scalar_one()
        
        # Low stock raw materials
        r = await session.execute(text("""
            SELECT COUNT(*) FROM stock_levels sl
            LEFT JOIN raw_materials rm ON sl.raw_material_id = rm.id
            WHERE sl.raw_material_id IS NOT NULL
              AND sl.current_stock <= COALESCE(rm.reorder_point, 10)
        """))
        low_stock_raw_materials = r.scalar_one()
        
        # Damaged items (last 30 days)
        r = await session.execute(text("""
            SELECT COUNT(*) FROM damaged_stock
            WHERE damage_date >= CURRENT_DATE - INTERVAL '30 days'
        """))
        damaged_items_count = r.scalar_one()
        
        # Returned items (last 30 days)
        r = await session.execute(text("""
            SELECT COUNT(*) FROM returned_stock
            WHERE return_date >= CURRENT_DATE - INTERVAL '30 days'
        """))
        returned_items_count = r.scalar_one()
        
        # Total stock value (products) - use product_pricing cost_price
        r = await session.execute(text("""
            SELECT COALESCE(SUM(sl.current_stock * pp.cost_price), 0)
            FROM stock_levels sl
            JOIN product_pricing pp ON sl.product_id = pp.product_id
            WHERE sl.product_id IS NOT NULL
        """))
        total_product_value = float(r.scalar_one() or 0)
        
        # Fallback: if no product_pricing data, use products.price
        if total_product_value == 0:
            r = await session.execute(text("""
                SELECT COALESCE(SUM(sl.current_stock * COALESCE(p.cost_price, 0)), 0)
                FROM stock_levels sl
                LEFT JOIN products p ON sl.product_id = p.id::text
                WHERE sl.product_id IS NOT NULL
            """))
            total_product_value = float(r.scalar_one() or 0)
        
        # Total stock value (raw materials)
        r = await session.execute(text("""
            SELECT COALESCE(SUM(sl.current_stock * COALESCE(rm.unit_cost, 0)), 0)
            FROM stock_levels sl
            LEFT JOIN raw_materials rm ON sl.raw_material_id = rm.id
            WHERE sl.raw_material_id IS NOT NULL
        """))
        total_raw_material_value = float(r.scalar_one() or 0)
        
        return {
            "summary": {
                "total_product_items": total_product_items,
                "total_raw_material_items": total_raw_material_items,
                "low_stock_products": low_stock_products,
                "low_stock_raw_materials": low_stock_raw_materials,
                "damaged_items_30_days": damaged_items_count,
                "returned_items_30_days": returned_items_count,
                "total_product_value": total_product_value,
                "total_raw_material_value": total_raw_material_value,
                "total_stock_value": total_product_value + total_raw_material_value
            }
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating stock analysis: {str(e)}")
