from fastapi import APIRouter, Depends, HTTPException, Query, Header
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy import bindparam, func, text
from typing import Optional
from uuid import UUID
import uuid
from types import SimpleNamespace
from datetime import date, datetime, time, timedelta, timezone
import io

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.platypus import KeepTogether
from reportlab.lib.utils import ImageReader
import os

from app.db import get_session
from app.services.customer_debt import (
    invoice_statement, outstanding_for_customer, to_floats)
from app.services.receivables import (
    ensure_invoice_for_order, record_payment, recompute_invoice_paid, money)
from app.services.inventory import apply_stock_movement
from app.services.costing import snapshot_line_cost
from app.services.posting import post_sale, reverse_sale
from app.models import (
    Customer,
    SalesOrder,
    SalesOrderLine,
    Product,
    user_warehouses,
    StockLevel,
    StockMovement,
    User,
)
from app.schemas import (
    CustomerSchema, CustomerCreate, CustomerUpdate,
    SalesOrderSchema, SalesOrderCreate, SalesOrderUpdate,
    PaginatedResponse, ApiResponse
)
from app.api.auth import get_current_user, require_authenticated_user
from app.api.notifications import (
    fire_notification,
    notify_sale_created,
    notify_payment_received,
)
from decimal import Decimal
from sqlalchemy import and_

router = APIRouter(prefix='/api/sales')


async def deduct_stock_for_order(session: AsyncSession, order: SalesOrder):
    """Deduct stock from warehouse for all lines in the order"""
    # Get order lines
    lines_result = await session.execute(
        select(SalesOrderLine).where(SalesOrderLine.sales_order_id == order.id)
    )
    lines = lines_result.scalars().all()
    
    for line in lines:
        # One locked, validated path. The old code read the balance, checked
        # it, then mutated it in Python -- with no row lock, so two concurrent
        # orders for the same product both passed the check and both wrote,
        # overselling stock that was never there.
        await apply_stock_movement(
            session,
            warehouse_id=order.warehouse_id,
            product_id=line.product_id,
            movement_type='OUT',
            quantity=Decimal(str(line.quantity)),
            reference=f"Sales Order: {order.order_number}",
            notes=f"Stock deducted for sales order {order.order_number}",
            created_by=order.created_by,
        )


async def restore_stock_for_order(session: AsyncSession, order: SalesOrder):
    """Restore stock to warehouse when order is cancelled"""
    # Get order lines
    lines_result = await session.execute(
        select(SalesOrderLine).where(SalesOrderLine.sales_order_id == order.id)
    )
    lines = lines_result.scalars().all()
    
    for line in lines:
        # Cancelling returns the committed stock. Previously this silently did
        # nothing when no StockLevel row existed, so cancelling an order whose
        # balance row had since been removed quietly lost the units.
        await apply_stock_movement(
            session,
            warehouse_id=order.warehouse_id,
            product_id=line.product_id,
            movement_type='RETURN',
            quantity=Decimal(str(line.quantity)),
            reference=f"Cancelled Order: {order.order_number}",
            notes=f"Stock restored from cancelled order {order.order_number}",
            created_by=order.created_by,
        )


async def cancel_order_effects(session: AsyncSession, order: SalesOrder,
                               reason: str = "Order cancelled"):
    """Fully unwind a sales order so it no longer counts anywhere.

    One atomic operation, in the caller's transaction:
      1. return the committed stock to the warehouse (through the inventory
         service, which relocks and writes a movement + balance together);
      2. reverse the sale's journal entries and any payments against it, so
         revenue, receivable, COGS and cash all back out of the ledger;
      3. cancel the order's invoices so they drop out of receivables;
      4. mark the order CANCELLED.

    Idempotent: a second call on an already-cancelled order does nothing, so a
    double-clicked Cancel button cannot restock or reverse twice.
    """
    if order.status == 'cancelled':
        return False

    # 1. Restore stock only if it was ever committed. A draft/pending order
    #    never deducted, so restoring would invent units that never left.
    if order.status in ('confirmed', 'completed'):
        await restore_stock_for_order(session, order)

    # 2. Reverse the ledger (no-op unless posting is enabled).
    await reverse_sale(session, order_id=order.id,
                       order_number=order.order_number, reason=reason,
                       created_by=order.created_by)

    # 2b. Unwind any MAPD distribution of this order's payments.
    #
    # reverse_sale reverses the 'sales' and 'payments' entries but knows
    # nothing about 'settlement' ones. Without this, cancelling an order whose
    # payment had already been distributed left each product account still
    # holding its share of money for a sale that no longer exists, while the
    # bank account was credited back by the payment reversal -- the ledger
    # would still balance, but the destination accounts would be permanently
    # overstated and nothing would say why.
    #
    # Imported lazily: settlement imports posting/ledger, and keeping it out of
    # this module's import graph avoids a cycle if that ever changes.
    from app.services.settlement import mapd_schema_ready, refund_settlement
    if await mapd_schema_ready(session):
        settlements = (await session.execute(
            text("""SELECT s.id FROM settlements s
                     JOIN payments p ON p.id = s.payment_id
                     JOIN invoices i ON i.id = p.invoice_id
                    WHERE i.sales_order_id = :oid AND s.status = 'COMPLETED'"""),
            {"oid": str(order.id)},
        )).fetchall()
        for row in settlements:
            await refund_settlement(
                session, settlement_id=row.id, reason=reason,
                created_by=order.created_by, actor_label="order cancelled")

    # 3. Drop this order's invoices out of receivables.
    await session.execute(
        text("UPDATE invoices SET status = 'cancelled' "
             "WHERE sales_order_id = :oid AND status <> 'cancelled'"),
        {"oid": str(order.id)},
    )

    # 4. The order no longer persists as a live sale.
    order.status = 'cancelled'
    order.payment_status = 'cancelled'
    return True


# Customer endpoints
@router.get('/customers/look-alikes')
async def customer_look_alikes(
    name: Optional[str] = Query(None),
    phone: Optional[str] = Query(None),
    email: Optional[str] = Query(None),
    exclude_id: Optional[UUID] = Query(None),
    session: AsyncSession = Depends(get_session),
    _user: User = Depends(require_authenticated_user),
):
    """Existing customers that look like the one being entered.

    Called before a new customer is saved. Read-only and deliberately
    advisory: two records on one phone number are often two real customers --
    a hospital and the nurse who orders for it, a shared office line -- and a
    hard block would teach people to mistype a digit to get past it, which
    produces the same duplicate with worse data.
    """
    from app.services.customer_merge import look_alikes
    matches = await look_alikes(session, name=name, phone=phone, email=email,
                                exclude_id=exclude_id)
    return {"matches": matches, "count": len(matches)}


@router.post('/customers', response_model=ApiResponse)
async def create_customer(
    customer_data: CustomerCreate,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_authenticated_user),
):
    """Create a new customer with auto-generated customer code"""
    try:
        data_dict = customer_data.model_dump()
        # Who registered this customer. The router has always required a
        # login; the name was simply never written down, so the book could
        # say when a record appeared and never who put it there.
        data_dict.pop('created_by', None)
        data_dict['created_by'] = current_user.id

        # Does this already exist? 108 records held 18 duplicates of each
        # other because nothing ever looked at the point of entry.
        from app.services.customer_merge import look_alikes
        ack_reason = (data_dict.pop('duplicate_ack_reason', None) or '').strip()
        matches = await look_alikes(
            session, name=data_dict.get('name'),
            phone=data_dict.get('phone'), email=data_dict.get('email'))

        if matches and not ack_reason:
            # 409, not 400: the request is well formed and the caller may
            # legitimately proceed. The screen shows these and asks.
            raise HTTPException(
                status_code=409,
                detail={
                    "message": ("This looks like a customer you already have. "
                                "Use the existing record, or say why this is a "
                                "different one."),
                    "matches": matches,
                },
            )

        if matches:
            data_dict['duplicate_ack_by'] = current_user.id
            data_dict['duplicate_ack_at'] = datetime.now(timezone.utc)
            data_dict['duplicate_ack_reason'] = ack_reason
            # What they were actually shown when they decided. Without it,
            # "they approved it" cannot be reconstructed a year later.
            data_dict['duplicate_ack_of'] = [
                {"customer_id": m["customer_id"], "name": m["name"],
                 "reasons": m["reasons"]} for m in matches]
        else:
            data_dict.pop('duplicate_ack_reason', None)
        
        # Auto-generate customer_code if not provided
        if not data_dict.get('customer_code'):
            # Get ALL existing customer codes and find the highest numeric suffix
            result = await session.execute(
                select(Customer.customer_code)
            )
            existing_codes = [r[0] for r in result.fetchall() if r[0]]
            max_num = 0
            import re
            for code in existing_codes:
                # Extract trailing digits from any code format
                nums = re.findall(r'\d+', code or '')
                if nums:
                    num = int(nums[-1])
                    if num > max_num:
                        max_num = num
            next_num = max_num + 1
            data_dict['customer_code'] = f'CUST-{next_num:04d}'
        
        customer = Customer(**data_dict)
        session.add(customer)
        await session.commit()
        await session.refresh(customer)
        
        return ApiResponse(
            message=f"Customer '{customer.name}' created successfully (Code: {customer.customer_code})",
            data=CustomerSchema.model_validate(customer)
        )
    except HTTPException:
        # A deliberate status -- 409 for "this looks like an existing
        # customer", 404, 403 -- must reach the caller as itself. The
        # catch-all below used to flatten every one of them into a 400 with
        # the real status buried in a string, so the screen could not tell a
        # duplicate warning from a validation error.
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error creating customer: {str(e)}")

@router.get('/customers', response_model=PaginatedResponse[CustomerSchema])
async def list_customers(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=1000),
    active_only: bool = Query(True),
    include_merged: bool = Query(False),
    search: Optional[str] = Query(None),
    session: AsyncSession = Depends(get_session)
):
    """List customers with pagination and search.

    MERGED RECORDS ARE EXCLUDED, and not via `active_only`. A merge sets
    is_active = false as well, so for a while the two looked like the same
    filter -- until this list was called with active_only=false, which is
    what the customer screen and the deduplication screen both do, and
    eighteen records that had been merged away came back.

    A merged record is not an inactive customer. It is not a customer at all:
    its orders, invoices and debts belong to the survivor now, and offering
    it on a new order would split that customer's history again the moment
    somebody picked the wrong one.

    `include_merged` exists for looking at what a merge did. Nothing in the
    app passes it.
    """
    # Build base query with filters
    query = select(Customer)

    if not include_merged:
        query = query.where(Customer.merged_into_id.is_(None))
    if active_only:
        query = query.where(Customer.is_active == True)
    
    if search:
        query = query.where(Customer.name.ilike(f'%{search}%'))
    
    # Get total count using the same filters (FIX: Remove cartesian product)
    count_query = select(func.count(Customer.id))
    if not include_merged:
        count_query = count_query.where(Customer.merged_into_id.is_(None))
    if active_only:
        count_query = count_query.where(Customer.is_active == True)
    if search:
        count_query = count_query.where(Customer.name.ilike(f'%{search}%'))
    
    count_result = await session.execute(count_query)
    total = count_result.scalar_one()
    
    # Calculate page from skip/limit
    page = (skip // limit) + 1 if limit > 0 else 1
    size = limit
    
    # Get paginated results
    query = query.offset(skip).limit(limit)
    result = await session.execute(query)
    customers = result.scalars().all()

    # Who registered each one. Resolved in one query over the page rather than
    # a lookup per row, and left as None where it was never recorded.
    names = {}
    ids = [c.created_by for c in customers if getattr(c, 'created_by', None)]
    if ids:
        # full_name or email. There is no `username` column on this table --
        # naming one took the whole customer list down with a 500 the moment
        # a customer existed with created_by set, which was the first one
        # added after that column shipped.
        #
        # An expanding bindparam rather than ANY(:ids): asyncpg wants a real
        # sequence for an array parameter and the codebase has been bitten by
        # this before (see customer_debt.outstanding_for_customer).
        rows = await session.execute(
            text("SELECT id, full_name, email FROM users WHERE id IN :ids")
            .bindparams(bindparam("ids", expanding=True)),
            {"ids": [str(i) for i in ids]})
        names = {str(r.id): (r.full_name or r.email) for r in rows}

    items = []
    for c in customers:
        item = CustomerSchema.model_validate(c)
        item.created_by_name = names.get(str(getattr(c, 'created_by', None) or ''))
        items.append(item)

    return PaginatedResponse(
        items=items,
        total=total,
        page=page,
        size=size,
        pages=(total + size - 1) // size if size > 0 else 1
    )

@router.get('/customers/{customer_id}', response_model=CustomerSchema)
async def get_customer(
    customer_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Get customer by ID"""
    result = await session.execute(select(Customer).where(Customer.id == customer_id))
    customer = result.scalars().first()
    
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")
    
    return customer

@router.put('/customers/{customer_id}', response_model=CustomerSchema)
async def update_customer(
    customer_id: UUID,
    customer_data: CustomerUpdate,
    session: AsyncSession = Depends(get_session)
):
    """Update customer"""
    result = await session.execute(select(Customer).where(Customer.id == customer_id))
    customer = result.scalars().first()
    
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")
    
    try:
        update_data = customer_data.dict(exclude_unset=True)
        for field, value in update_data.items():
            setattr(customer, field, value)
        
        await session.commit()
        await session.refresh(customer)
        return customer
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error updating customer: {str(e)}")

@router.delete('/customers/{customer_id}', response_model=ApiResponse)
async def delete_customer(
    customer_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Soft delete customer (set inactive)"""
    result = await session.execute(select(Customer).where(Customer.id == customer_id))
    customer = result.scalars().first()
    
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")
    
    try:
        customer.is_active = False
        await session.commit()
        return ApiResponse(message="Customer deactivated successfully")
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error deactivating customer: {str(e)}")

# Sales Order endpoints
@router.post('/orders', response_model=ApiResponse)
async def create_sales_order(
    order_data: SalesOrderCreate,
    session: AsyncSession = Depends(get_session),
    authorization: Optional[str] = Header(None)
):
    """Create a new sales order"""
    try:
        if not order_data.warehouse_id:
            raise HTTPException(status_code=400, detail="Warehouse selection is required")

        user_role = None
        user_id = None
        user_payload = None

        if authorization and authorization.startswith("Bearer "):
            token = authorization.replace("Bearer ", "")
            try:
                user_payload = await get_current_user(token, session)
                user_role = user_payload.get('role')
                user_id = user_payload.get('id')
            except HTTPException:
                raise
            except Exception as auth_error:
                raise HTTPException(
                    status_code=401,
                    detail=f"Invalid authentication context: {auth_error}",
                )

        # Verify customer exists
        customer_result = await session.execute(select(Customer).where(Customer.id == order_data.customer_id))
        customer = customer_result.scalars().first()
        if not customer:
            raise HTTPException(status_code=404, detail="Customer not found")

        if user_role and user_role != 'admin':
            try:
                user_uuid = uuid.UUID(user_id)
            except Exception:
                raise HTTPException(status_code=401, detail="Invalid user context")

            access_stmt = select(user_warehouses.c.warehouse_id).where(
                user_warehouses.c.user_id == user_uuid,
                user_warehouses.c.warehouse_id == order_data.warehouse_id,
            )
            access_result = await session.execute(access_stmt)
            if access_result.scalar_one_or_none() is None:
                raise HTTPException(status_code=403, detail="You do not have access to the selected warehouse")
        
        # Generate order number
        order_number = f"SO-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{str(uuid.uuid4())[:8].upper()}"
        
        # Create sales order
        order_dict = order_data.model_dump(exclude={'lines', 'order_type'})
        # An order cannot be created already paid.
        #
        # It used to be able to: the form carried a payment status, choosing
        # 'paid' set the flag and stamped payment_date, no invoice or Payment
        # row was written, and the screen then downloaded a receipt. Thirty
        # orders worth 2,655,370 were created that way -- each customer
        # holding a receipt saying PAID while their statement showed the full
        # amount outstanding, because the statement is computed from payments
        # and there were none.
        #
        # Taking money at the counter is a legitimate thing to do; declaring
        # it taken is not. Create the order, then record the payment through
        # /api/payment-reconciliation/order/{id}/take-payment, which writes an
        # invoice and a Payment row and returns the receipt figures.
        declared = (order_dict.pop('payment_status', None) or 'unpaid')
        if declared in ('paid', 'partial'):
            raise HTTPException(
                status_code=400,
                detail=("An order cannot be created already marked paid -- "
                        "that records no money anywhere and produces a "
                        "receipt nothing stands behind. Create the order, "
                        "then record the payment against it; the receipt "
                        "follows from the payment."))

        # created_by was resolved from the token at the top of this
        # function and then thrown away, which is why it is NULL on every
        # order ever raised and why "who created the order" showed nothing.
        order_dict.pop('created_by', None)
        sales_order = SalesOrder(
            order_number=order_number,
            payment_status='unpaid',
            created_by=(uuid.UUID(user_id) if user_id else None),
            **order_dict
        )
        session.add(sales_order)
        await session.flush()  # Get the ID
        
        # Create order lines and calculate total
        total_amount = 0
        order_lines = []
        
        for line_data in order_data.lines:
            # Verify product exists
            product_result = await session.execute(select(Product).where(Product.id == line_data.product_id))
            product = product_result.scalars().first()
            if not product:
                raise HTTPException(status_code=404, detail=f"Product {line_data.product_id} not found")
            
            # Round each line to the 2dp the column stores, THEN sum.
            # Previously total_amount summed the unrounded products while the
            # database rounded each line_total on insert, so the printed line
            # totals could sum to a different figure than the printed TOTAL
            # (three lines at 1.005 -> lines 3.03, total 3.02). That drift
            # propagated into invoices and was then absorbed by the payment
            # tolerance, which masked it rather than fixing it.
            line_total = money(line_data.quantity * line_data.unit_price)
            total_amount += line_total

            order_line = SalesOrderLine(
                sales_order_id=sales_order.id,
                **line_data.model_dump(),
                line_total=line_total
            )
            order_lines.append(order_line)
            session.add(order_line)

        await session.flush()  # order lines need ids before costing them

        # Snapshot cost of goods sold at the moment of sale. Recomputing this
        # later from the price list restates the profit of closed periods.
        for order_line in order_lines:
            await snapshot_line_cost(
                session,
                line_id=order_line.id,
                table='sales_order_lines',
                product_id=order_line.product_id,
                quantity=order_line.quantity,
                unit=order_line.unit,
                warehouse_id=sales_order.warehouse_id,
            )

        sales_order.total_amount = total_amount
        
        # Always deduct stock when a sales order is created (order commits inventory)
        sales_order.status = 'confirmed'
        await deduct_stock_for_order(session, sales_order)

        # Recognise the sale in the general ledger, in this same transaction:
        # revenue, receivable, and the cost of the goods just shipped. If the
        # posting fails the whole order rolls back, so stock can never move
        # without the books knowing. No-ops unless ACCOUNTING_POSTING_ENABLED.
        await post_sale(session, order_id=sales_order.id,
                        created_by=sales_order.created_by)

        # Mint the customer's delivery code HERE, at creation, so that the
        # customer has it before anybody sets off. Issued at the dispatch
        # desk it arrives too late to prove anything: a code first spoken
        # aloud by the person delivering the goods is not the customer's
        # proof that the goods arrived.
        #
        # Deliberately not fatal. An order must not fail to exist because a
        # code could not be minted -- the dispatch desk can still issue one.
        try:
            from app.services import fulfilment as _fulfil
            await _fulfil.issue_code(
                session, sales_order_id=sales_order.id,
                actor=SimpleNamespace(
                    id=sales_order.created_by,
                    full_name=(user_payload or {}).get("full_name"),
                    email=(user_payload or {}).get("email"),
                    role=user_role),
                at_creation=True)
        except Exception as _code_err:  # noqa: BLE001
            print(f"[sales] delivery code not issued at creation: {_code_err}")

        await session.commit()

        # Reload with relationships
        result = await session.execute(
            select(SalesOrder)
            .options(selectinload(SalesOrder.lines))
            .where(SalesOrder.id == sales_order.id)
        )
        order = result.scalars().first()
        
        # Fire push notification (non-blocking)
        try:
            fire_notification(notify_sale_created(
                order_number=order.order_number,
                customer_name=customer.name if customer else "Customer",
                total_amount=float(order.total_amount or 0),
                line_count=len(order.lines or []),
            ))
            if order.payment_status == 'paid':
                fire_notification(notify_payment_received(
                    order_number=order.order_number,
                    amount=float(order.total_amount or 0),
                    customer_name=customer.name if customer else "Customer",
                ))
        except Exception as _notif_err:
            print(f"[sales] notification dispatch error: {_notif_err}")
        
        return ApiResponse(
            message=f"Sales order {order.order_number} created successfully",
            data=SalesOrderSchema.model_validate(order)
        )
        
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error creating sales order: {str(e)}")

@router.get('/orders', response_model=PaginatedResponse[SalesOrderSchema])
async def list_sales_orders(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=1000),
    status: Optional[str] = Query(None),
    customer_id: Optional[UUID] = Query(None),
    date_from: Optional[date] = Query(
        None, description="Earliest order date to include (inclusive)."),
    date_to: Optional[date] = Query(
        None, description="Latest order date to include (inclusive)."),
    session: AsyncSession = Depends(get_session)
):
    """List sales orders with pagination and filters.

    `date_from` / `date_to` bound the period, inclusive at both ends, so a
    customer's transactions can be read for a chosen window instead of "the
    most recent hundred, whenever they were" -- which is what the screen showed
    before, and which silently truncates the history of an active customer.

    The period is measured on `order_date`, falling back to `created_at` for
    rows where it was never set. An order belongs to the day it was placed, not
    to the day somebody happened to type it in.
    """
    dated = func.coalesce(SalesOrder.order_date, SalesOrder.created_at)

    def _filtered(q):
        if status:
            q = q.where(SalesOrder.status == status)
        if customer_id:
            q = q.where(SalesOrder.customer_id == customer_id)
        if date_from:
            q = q.where(dated >= datetime.combine(date_from, time.min))
        if date_to:
            # The column is a timestamp, so the closing day is bounded by the
            # start of the NEXT day. Comparing against the bare date would drop
            # everything ordered after midnight on the day the user asked for.
            q = q.where(dated < datetime.combine(date_to, time.min)
                        + timedelta(days=1))
        return q

    query = _filtered(select(SalesOrder).options(selectinload(SalesOrder.lines)))

    # The count carries the SAME filters. When it did not, the screen reported a
    # total it was not showing and paging walked off the end of the result.
    count_query = _filtered(select(func.count(SalesOrder.id)))
    
    count_result = await session.execute(count_query)
    total = count_result.scalar_one()
    
    # Calculate page from skip/limit
    page = (skip // limit) + 1 if limit > 0 else 1
    size = limit
    
    # Get paginated results
    query = query.offset(skip).limit(limit).order_by(SalesOrder.created_at.desc())
    result = await session.execute(query)
    orders = result.scalars().all()
    
    return PaginatedResponse(
        items=orders,
        total=total,
        page=page,
        size=size,
        pages=(total + size - 1) // size if size > 0 else 1
    )


@router.get('/customer/{customer_id}/unpaid')
async def get_customer_unpaid_orders(
    customer_id: UUID,
    exclude_order_id: Optional[UUID] = Query(None),
    session: AsyncSession = Depends(get_session)
):
    """What a customer owes, per document, with line detail.

    Now backed by app.services.customer_debt so this agrees with the printed
    invoice. It previously summed each unpaid order's FULL total, which meant a
    customer who had paid ₦99,000 of a ₦100,000 order was shown as owing the
    whole ₦100,000 -- and it read `payment_status` (a denormalised flag) rather
    than the payments themselves, so a part-paid order that had not had its
    flag resynced was counted at full value or missed entirely. It also ignored
    legacy (pre-ERP) debts completely.

    `total_outstanding` is now the sum of real balances. The response keeps its
    original keys so existing callers keep working, with `balance` and
    `paid_amount` added per row -- `total_amount` remains the document's face
    value, which is not what is owed on a part-paid one.
    """
    try:
        debt = await outstanding_for_customer(
            session, customer_id=customer_id, exclude_order_id=exclude_order_id)

        unpaid_orders = [
            {
                "order_id": it["id"],
                "order_number": it["reference"],
                "order_date": it["date"],
                "payment_status": it["status"],
                "total_amount": it["original_amount"],
                "paid_amount": it["paid_amount"],
                "balance": it["balance"],
                "age_days": it["age_days"],
                "kind": it["kind"],
                "invoice_number": it["invoice_number"],
                "notes": it["description"],
                "lines": it["lines"],
            }
            for it in debt["items"]
        ]

        return {
            "customer_id": debt["customer_id"],
            "customer_name": debt["customer_name"],
            "unpaid_orders": unpaid_orders,
            "total_outstanding": float(debt["total_outstanding"]),
            "orders_outstanding": float(debt["orders_outstanding"]),
            "legacy_outstanding": float(debt["legacy_outstanding"]),
            "aging": {k: float(v) for k, v in debt["aging"].items()},
            "oldest_days": debt["oldest_days"],
            "credit_limit": float(debt["credit_limit"]),
            "credit_limit_exceeded": debt["credit_limit_exceeded"],
            "count": debt["count"],
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching unpaid orders: {str(e)}")


@router.get('/orders/{order_id}', response_model=ApiResponse)
async def get_sales_order(
    order_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Get sales order by ID"""
    result = await session.execute(
        select(SalesOrder)
        .options(selectinload(SalesOrder.lines))
        .where(SalesOrder.id == order_id)
    )
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    
    return ApiResponse(
        message="Sales order retrieved successfully",
        data=SalesOrderSchema.model_validate(order)
    )

@router.put('/orders/{order_id}', response_model=SalesOrderSchema)
async def update_sales_order(
    order_id: UUID,
    order_data: SalesOrderUpdate,
    session: AsyncSession = Depends(get_session)
):
    """Update sales order"""
    result = await session.execute(select(SalesOrder).where(SalesOrder.id == order_id))
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    
    try:
        old_status = order.status
        update_data = order_data.dict(exclude_unset=True)
        new_status = update_data.get('status', old_status)
        
        # The same hole on the way in as on the way out: this loop used to
        # set whatever the caller sent, and `payment_status` was one of the
        # fields the schema allowed. A PUT with {"payment_status": "paid"}
        # declared an order settled without a naira being recorded.
        if update_data.get('payment_status') in ('paid', 'partial'):
            raise HTTPException(
                status_code=400,
                detail=("Payment status is not something to be set. It is "
                        "derived from the payments recorded against the "
                        "order -- record the payment and the status follows."))
        update_data.pop('payment_status', None)

        for field, value in update_data.items():
            setattr(order, field, value)
        
        # Handle stock changes based on status transitions
        if old_status != new_status:
            # Cancelling fully unwinds stock AND the ledger, in real time.
            if new_status == 'cancelled':
                await cancel_order_effects(
                    session, order, reason=f"Order {order.order_number} cancelled")
            # Deduct stock when confirming an order
            elif old_status in ['pending', 'draft'] and new_status == 'confirmed':
                await deduct_stock_for_order(session, order)
            # Restore stock when reverting from confirmed to pending
            elif old_status == 'confirmed' and new_status in ['pending', 'draft']:
                await restore_stock_for_order(session, order)

        await session.commit()
        
        # Reload with relationships
        result = await session.execute(
            select(SalesOrder)
            .options(selectinload(SalesOrder.lines))
            .where(SalesOrder.id == order_id)
        )
        return result.scalars().first()
        
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error updating sales order: {str(e)}")

@router.post('/orders/{order_id}/cancel', response_model=ApiResponse)
async def cancel_sales_order(
    order_id: UUID,
    session: AsyncSession = Depends(get_session),
    reason: Optional[str] = None,
):
    """Cancel an order returned by the customer.

    Restores the stock, reverses the sale (and any payments) in the ledger, and
    marks the order CANCELLED — all in one transaction — so the returned order
    stops counting towards stock, revenue or receivables the moment it is
    cancelled. The record is kept (not deleted) so the reversal is auditable.
    """
    result = await session.execute(select(SalesOrder).where(SalesOrder.id == order_id))
    order = result.scalars().first()
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    try:
        changed = await cancel_order_effects(
            session, order, reason=reason or f"Order {order.order_number} cancelled")
        await session.commit()
        if not changed:
            return ApiResponse(message=f"Order {order.order_number} was already cancelled")
        return ApiResponse(message=f"Order {order.order_number} cancelled; stock restored and sales reversed")
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error cancelling order: {str(e)}")


@router.delete('/orders/{order_id}', response_model=ApiResponse)
async def delete_sales_order(
    order_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Permanently delete a sales order and all related records"""
    result = await session.execute(select(SalesOrder).where(SalesOrder.id == order_id))
    order = result.scalars().first()
    
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    
    try:
        # Restore stock if the order had stock deducted (confirmed/completed)
        if order.status in ['confirmed', 'completed']:
            await restore_stock_for_order(session, order)

        # Reverse the sale in the ledger BEFORE deleting the order, or the
        # posted revenue/receivable/COGS would be orphaned from the record that
        # produced them. The reversal entries stay in the immutable ledger; the
        # operational order records below are what get removed.
        if order.status != 'cancelled':
            await reverse_sale(
                session, order_id=order.id, order_number=order.order_number,
                reason=f"Order {order.order_number} deleted", created_by=order.created_by)

        # Delete in dependency order: payments → invoice_lines → invoices → order_lines → returned_stock → order
        # 1. Find related invoices
        inv_result = await session.execute(
            text("SELECT id FROM invoices WHERE sales_order_id = :oid"),
            {"oid": order.id}
        )
        invoice_ids = [row[0] for row in inv_result.fetchall()]
        
        if invoice_ids:
            # 2. Delete payments linked to those invoices
            for inv_id in invoice_ids:
                await session.execute(
                    text("DELETE FROM payments WHERE invoice_id = :iid"),
                    {"iid": inv_id}
                )
            # 3. Delete invoice lines
            for inv_id in invoice_ids:
                await session.execute(
                    text("DELETE FROM invoice_lines WHERE invoice_id = :iid"),
                    {"iid": inv_id}
                )
            # 4. Delete invoices
            await session.execute(
                text("DELETE FROM invoices WHERE sales_order_id = :oid"),
                {"oid": order.id}
            )
        
        # 5. Delete returned stock records
        await session.execute(
            text("DELETE FROM returned_stock WHERE sales_order_id = :oid"),
            {"oid": order.id}
        )
        
        # 6. Delete order lines
        await session.execute(
            text("DELETE FROM sales_order_lines WHERE sales_order_id = :oid"),
            {"oid": order.id}
        )
        
        # 7. Delete stock movements referencing this order
        await session.execute(
            text("DELETE FROM stock_movements WHERE reference LIKE :ref"),
            {"ref": f"%{order.order_number}%"}
        )
        
        # 8. Delete the order itself
        await session.delete(order)
        await session.commit()
        return ApiResponse(message=f"Sales order {order.order_number} permanently deleted and stock restored")
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error deleting sales order: {str(e)}")

# PDF imports
from fastapi.responses import StreamingResponse
import io
import os
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from reportlab.lib import colors


@router.get('/generate-invoice-pdf/{order_id}')
async def generate_invoice_pdf(
    order_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Generate PDF invoice for a sales order"""
    try:
        # Get sales order with related data
        order_result = await session.execute(
            select(SalesOrder)
            .options(
                selectinload(SalesOrder.customer),
                selectinload(SalesOrder.lines).selectinload(SalesOrderLine.product)
            )
            .where(SalesOrder.id == order_id)
        )
        order = order_result.scalars().first()
        
        if not order:
            raise HTTPException(status_code=404, detail="Sales order not found")
        
        # One page where it fits; see _render_fitted_pdf.
        styles = getSampleStyleSheet()

        statement = await invoice_statement(session, order_id=order_id)
        vat = await _invoice_vat(session, order)

        def build_story(scale):
            """A fresh story at the given scale. See _render_fitted_pdf."""
            def size(base):
                return round(base * scale, 1)

            story = _invoice_header_elements(order, styles, scale)
            story.extend(_bill_to_elements(order, styles, scale))

            items_data = [['Item', 'Qty', 'Unit Price', 'Total']]
            for line in order.lines:
                product_name = (line.product.name if line.product
                                else f"Product {line.product_id}")
                items_data.append([
                    Paragraph(f'<font size="{size(8.5)}">{product_name}</font>',
                              styles['Normal']),
                    f"{line.quantity:g}",
                    _naira(line.unit_price),
                    _naira(line.quantity * line.unit_price),
                ])
            # Subtotal, VAT, then the total. Both invoice routes carry
            # the same three rows: a customer who receives one document from
            # one route and one from the other must not see a different tax
            # position on each.
            items_data.append(['', '', 'Subtotal:', _naira(vat['subtotal'])])
            items_data.append(['', '', f"VAT @ {vat['rate_shown']}:",
                               _naira(vat['vat_total'])])
            items_data.append(['', '', 'TOTAL:',
                               _naira(order.total_amount)])
            if vat['paid'] > 0:
                items_data.append(['', '', 'Paid to date:',
                                   _naira(vat['paid'])])
                items_data.append(['', '', 'BALANCE DUE:',
                                   _naira(vat['balance_due'])])

            items_table = Table(
                items_data,
                colWidths=[3.5 * inch, 0.8 * inch, 1.3 * inch, 1.3 * inch],
                repeatRows=1)
            items_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), size(8.5)),
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0B1F4A')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, -1), (-1, -1), size(10)),
                ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#fee2e2')),
                ('GRID', (0, 0), (-1, -4), 0.5, colors.HexColor('#cbd5e1')),
                ('ALIGN', (3, -3), (-1, -1), 'RIGHT'),
                ('FONTNAME', (3, -3), (-1, -2), 'Helvetica-Bold'),
                ('LINEABOVE', (0, -1), (-1, -1), 1.2, colors.HexColor('#991b1b')),
                ('TOPPADDING', (0, 0), (-1, -1), 3 * scale),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 3 * scale),
            ]))
            story.append(items_table)

            if vat['part_paid']:
                story.append(Spacer(1, 4 * scale))
                story.append(Paragraph(
                    f'<font size="{size(8.5)}"><b>Part payment received.</b> '
                    f'{_naira(vat["paid"])} has been paid against this '
                    f'order; {_naira(vat["balance_due"])} remains due.'
                    f'</font>', styles['Normal']))

            if vat.get('note'):
                story.append(Spacer(1, 4 * scale))
                story.append(Paragraph(
                    f'<font size="{size(7.5)}" color="#334155">'
                    f'<b>VAT:</b> {vat["note"]}</font>', styles['Normal']))

            story.extend(_statement_pdf_elements(statement, styles, scale))
            # The accounts and the policy, as one block. They were two separate
            # sections; a customer who reads the account details and stops
            # reading is exactly the customer who then hands the cash to
            # whoever brought the invoice.
            story.extend(_payment_notice_pdf_elements(styles, scale))
            story.append(Paragraph(
                f'<para align="center"><font size="{size(7.5)}" '
                f'color="#64748B">Thank you for your business. '
                f'Computer-generated invoice -- no signature required.'
                f'</font></para>', styles['Normal']))
            return story

        buffer = _render_fitted_pdf(build_story)

        # Name file after customer + date
        cust_name = (order.customer.name if order.customer else 'Unknown').replace(' ', '_')
        inv_date = (order.order_date or datetime.now(timezone.utc)).strftime('%Y-%m-%d')
        safe_filename = f"Invoice-{cust_name}-{inv_date}.pdf"
        return StreamingResponse(
            buffer,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{safe_filename}"'}
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating PDF: {str(e)}")


@router.post('/process-order/{order_id}', response_model=ApiResponse)
async def process_order_and_deduct_stock(
    order_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Process sales order and automatically deduct stock"""
    try:
        # Import models needed for stock management
        from app.models import StockLevel, StockMovement, Warehouse, Product
        
        # Get sales order with lines and products
        order_result = await session.execute(
            select(SalesOrder)
            .options(
                selectinload(SalesOrder.lines).selectinload(SalesOrderLine.product)
            )
            .where(SalesOrder.id == order_id)
        )
        order = order_result.scalars().first()
        
        if not order:
            raise HTTPException(status_code=404, detail="Sales order not found")
        
        if order.status == 'completed':
            raise HTTPException(status_code=400, detail="Order already processed")

        if order.status == 'cancelled':
            raise HTTPException(
                status_code=400, detail="Cannot process a cancelled order")

        # Use the warehouse from the sales order itself
        if order.warehouse_id:
            warehouse_result = await session.execute(
                select(Warehouse).where(Warehouse.id == order.warehouse_id)
            )
            warehouse = warehouse_result.scalars().first()
        else:
            # Fallback: get first active warehouse
            warehouse_result = await session.execute(
                select(Warehouse).where(Warehouse.is_active == True)
            )
            warehouse = warehouse_result.scalars().first()

        if not warehouse:
            raise HTTPException(status_code=404, detail="No warehouse found for this order")

        # Stock was already committed when the order was created (see
        # create_sales_order, which sets status='confirmed' and calls
        # deduct_stock_for_order). This endpoint used to deduct a SECOND time,
        # because its only guard was status == 'completed' and creation left
        # the order at 'confirmed'. Every processed order therefore shipped
        # twice as much stock as it sold, and deleting the order restored only
        # one deduction -- so the shortfall was permanent.
        #
        # Processing is now purely a state transition. It reports low stock so
        # the UI keeps working, but moves no inventory.
        low_stock_items = []

        for line in order.lines:
            # Get current stock level
            stock_result = await session.execute(
                select(StockLevel).where(
                    StockLevel.product_id == line.product_id,
                    StockLevel.warehouse_id == warehouse.id
                )
            )
            stock_level = stock_result.scalars().first()

            # Read-only: report anything now at or below its reorder level so
            # the caller still gets restock warnings. No mutation here.
            if (stock_level and line.product and line.product.reorder_level
                    and stock_level.current_stock <= line.product.reorder_level):
                low_stock_items.append({
                    'product_id': str(line.product_id),
                    'product_name': line.product.name,
                    'current_stock': stock_level.current_stock,
                    'reorder_level': line.product.reorder_level
                })


        # Update order status
        order.status = 'completed'
        
        await session.commit()
        
        return ApiResponse(
            success=True,
            message=f'Order {order.order_number} processed successfully',
            data={
                'low_stock_items': low_stock_items,
                'items_processed': len(order.lines)
            }
        )
        
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Error processing order: {str(e)}"
        )


# Payment Management Endpoints
@router.patch('/orders/{order_id}/mark-paid', response_model=ApiResponse)
async def mark_order_paid(
    order_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Mark a sales order as paid and generate receipt"""
    try:
        # Get order with relationships
        result = await session.execute(
            select(SalesOrder)
            .options(selectinload(SalesOrder.lines), selectinload(SalesOrder.customer))
            .where(SalesOrder.id == order_id)
        )
        order = result.scalars().first()
        
        if not order:
            raise HTTPException(status_code=404, detail="Sales order not found")
        
        if order.payment_status == 'paid':
            return ApiResponse(
                message="Order already marked as paid",
                data=SalesOrderSchema.model_validate(order)
            )

        # Marking an order paid means cash was received, so it must produce an
        # actual Payment row against an actual Invoice.
        #
        # This endpoint used to set payment_status = 'paid' and nothing else --
        # no Payment, no Invoice, not even an import of Invoice in this module.
        # profits.py and payment-tracking both read from payments/invoices, so
        # every sale settled through here was invisible to them: profit
        # reported zero on it while the debtors list still chased the customer
        # for money they had already handed over.
        invoice_id = await ensure_invoice_for_order(
            session, order_id=order.id, created_by=order.created_by)

        remaining = (await session.execute(
            text("""
                SELECT i.total_amount - COALESCE((
                           SELECT SUM(p.amount) FROM payments p
                            WHERE p.invoice_id = i.id), 0) AS remaining
                  FROM invoices i WHERE i.id = :iid
            """),
            {"iid": str(invoice_id)},
        )).scalar()

        remaining = money(remaining)
        if remaining > 0:
            await record_payment(
                session,
                invoice_id=invoice_id,
                amount=remaining,
                payment_method='unspecified',
                reference=f"MARK-PAID-{order.order_number}",
                notes="Settled in full via order mark-paid",
            )
        else:
            # Already fully covered by existing payments; just resync the
            # derived flags rather than inventing a zero-value payment.
            await recompute_invoice_paid(session, invoice_id)

        await session.commit()
        await session.refresh(order)
        await session.refresh(order)
        
        # Fire payment notification
        try:
            customer_name = order.customer.name if order.customer else "Customer"
            fire_notification(notify_payment_received(
                order_number=order.order_number,
                amount=float(order.total_amount or 0),
                customer_name=customer_name,
            ))
        except Exception as _notif_err:
            print(f"[sales] notification dispatch error: {_notif_err}")
        
        return ApiResponse(
            message=f"Order {order.order_number} marked as paid. Receipt can be generated.",
            data=SalesOrderSchema.model_validate(order)
        )
        
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=f"Error updating payment status: {str(e)}")


@router.get('/orders/{order_id}/receipt')
@router.post('/orders/{order_id}/generate-receipt')
async def generate_receipt(
    order_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Generate PDF receipt for paid order"""
    try:
        # Get order with relationships
        result = await session.execute(
            select(SalesOrder)
            .options(
                selectinload(SalesOrder.lines).selectinload(SalesOrderLine.product),
                selectinload(SalesOrder.customer)
            )
            .where(SalesOrder.id == order_id)
        )
        order = result.scalars().first()
        
        if not order:
            raise HTTPException(status_code=404, detail="Sales order not found")
        
        # A receipt is evidence that money was received, so it is issued
        # from a Payment row and never from the flag. Thirty orders were
        # flagged paid with no payment behind them, and every one of those
        # customers holds a receipt saying PAID while their statement shows
        # the full amount outstanding. Reading the flag here is what let
        # that happen.
        paid_rows = (await session.execute(
            text("""SELECT COALESCE(SUM(p.amount), 0)
                      FROM payments p
                      JOIN invoices i ON i.id = p.invoice_id
                     WHERE i.sales_order_id = :o
                       AND i.status <> 'cancelled'"""),
            {"o": str(order_id)})).scalar() or 0

        if float(paid_rows) <= 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    "No payment has been recorded against this order, so a "
                    "receipt cannot be issued. Record the payment first "
                    "(full or part) and the receipt follows from it."
                    if order.payment_status == 'unpaid' else
                    f"{order.order_number} is flagged '{order.payment_status}' "
                    f"but has no payment record, so there is nothing to "
                    f"receipt. Resolve it under Payment Reconciliation: "
                    f"either record the payment that arrived, or clear the "
                    f"flag if it never did."))
        
        # Create PDF in memory
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=72, leftMargin=72, topMargin=72, bottomMargin=18)
        
        # Container for PDF elements
        elements = []
        styles = getSampleStyleSheet()
        
        # Add company logo - try multiple locations
        logo_paths = [
            '/app/company-logo.png',
            '/app/frontend/build/company-logo.png'
        ]
        logo_path = None
        for path in logo_paths:
            if os.path.exists(path):
                logo_path = path
                break
        if logo_path:
            img = Image(logo_path, width=1.5*inch, height=1.5*inch)
            elements.append(img)
            elements.append(Spacer(1, 12))
        
        # Title
        title = Paragraph('<b>PAYMENT RECEIPT</b>', styles['Title'])
        elements.append(title)
        elements.append(Spacer(1, 12))
        
        # Company and customer details
        company_info = f"""
        <b>BONNESANTE MEDICALS</b><br/>
        Phone: +234 702 575 5406, +234 707 679 3866<br/>
        Email: astrobsm@gmail.com
        """
        elements.append(Paragraph(company_info, styles['Normal']))
        elements.append(Spacer(1, 12))
        
        # Receipt details
        # Derived from the payment rows, not from payment_status. The flag
        # is what printed PAID on receipts for thirty orders where no money
        # was ever recorded.
        receipt_total = money(order.total_amount or 0)
        receipt_paid = money(paid_rows)
        receipt_balance = receipt_total - receipt_paid
        payment_label = ('PAID IN FULL' if receipt_balance <= 0
                         else 'PART PAYMENT')
        receipt_info = f"""
        <b>Receipt No:</b> {order.order_number}<br/>
        <b>Date:</b> {order.payment_date.strftime('%Y-%m-%d %H:%M') if order.payment_date else datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}<br/>
        <b>Customer:</b> {order.customer.name}<br/>
        <b>Payment Status:</b> {payment_label}
        """
        elements.append(Paragraph(receipt_info, styles['Normal']))
        elements.append(Spacer(1, 20))
        
        # Order lines table
        table_data = [['Product', 'Quantity', 'Unit', 'Unit Price', 'Total']]
        for line in order.lines:
            table_data.append([
                line.product.name,
                str(line.quantity),
                line.unit or 'units',
                _naira(line.unit_price),
                _naira(line.line_total)
            ])
        
        # Add total row
        table_data.append(['', '', '', 'ORDER TOTAL:',
                           _naira(receipt_total)])
        table_data.append(['', '', '', 'RECEIVED:', _naira(receipt_paid)])
        # The line that makes a part payment chaseable. Without it a customer
        # holds a receipt and neither side knows what is still owed.
        table_data.append(['', '', '',
                           'BALANCE OUTSTANDING:'
                           if receipt_balance > 0 else 'BALANCE:',
                           _naira(receipt_balance if receipt_balance > 0
                                  else 0)])
        
        table = Table(table_data, colWidths=[3*inch, 1*inch, 0.8*inch, 1.2*inch, 1.2*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#667eea')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -2), colors.beige),
            ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#d1fae5')),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        elements.append(table)
        elements.append(Spacer(1, 30))
        
        # WhatsApp payment evidence notice
        whatsapp_notice = Paragraph(
            '<b><font color="green">After making payment, kindly send evidence of payment via WhatsApp to: +234 702 575 5406</font></b>',
            styles['Normal']
        )
        if receipt_balance > 0:
            elements.append(Paragraph(
                f'<b>This is a part payment.</b> '
                f'{_naira(receipt_balance)} remains outstanding on '
                f'{order.order_number} and is still owed.',
                styles['Normal']))
            elements.append(Spacer(1, 12))

        elements.append(whatsapp_notice)
        elements.append(Spacer(1, 12))
        
        # Footer
        footer = Paragraph('Thank you for your business!<br/><i>This is a computer-generated receipt.</i>', styles['Normal'])
        elements.append(footer)
        
        # Build PDF
        doc.build(elements)
        buffer.seek(0)
        
        # Name file after customer + date
        cust_name = (order.customer.name if order.customer else 'Unknown').replace(' ', '_')
        rcpt_date = (order.payment_date or datetime.now(timezone.utc)).strftime('%Y-%m-%d')
        safe_filename = f"Receipt-{cust_name}-{rcpt_date}.pdf"
        return StreamingResponse(
            buffer,
            media_type='application/pdf',
            headers={'Content-Disposition': f'attachment; filename="{safe_filename}"'}
        )
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating receipt: {str(e)}")


async def _invoice_vat(session, order) -> dict:
    """The VAT position for an order, from how its products are classified.

    Not a constant. An invoice that prints "VAT 0%" because somebody typed a
    zero into the template says nothing about why, and the why is the whole
    claim: zero-rated supplies let the company recover input VAT, exempt ones
    do not. Printing the basis is what makes the position defensible when it
    is questioned, and it is read from the classification so the paper and
    the system can never say different things.

    Mixed baskets are handled honestly rather than averaged: the rate shown
    is only a single rate when every line genuinely carries it.
    """
    from app.services import vat as vat_svc

    rows = (await session.execute(text("""
        SELECT COALESCE(p.vat_treatment, 'UNCLASSIFIED') AS treatment,
               p.vat_treatment_basis AS basis,
               COALESCE(SUM(sol.line_total), 0) AS net
          FROM sales_order_lines sol
          LEFT JOIN products p ON p.id = sol.product_id
         WHERE sol.sales_order_id = :o
      GROUP BY COALESCE(p.vat_treatment, 'UNCLASSIFIED'), p.vat_treatment_basis
    """), {"o": str(order.id)})).mappings().all()

    subtotal = sum((r["net"] or 0) for r in rows)
    vat_total = Decimal("0.00")
    rate_shown = None
    basis = None

    treatments = {r["treatment"] for r in rows}
    for r in rows:
        if r["treatment"] == "STANDARD":
            vat_total += await vat_svc.vat_on(
                session, amount=r["net"], treatment="STANDARD")
        elif r["treatment"] == "ZERO_RATED" and not basis:
            basis = r["basis"]

    if treatments == {"ZERO_RATED"}:
        rate_shown = "0%"
        note = ("Zero-rated supply"
                + (f" -- {basis}" if basis else "")
                + ". No VAT is chargeable and none has been charged.")
    elif treatments == {"EXEMPT"}:
        rate_shown = "0%"
        note = "Exempt supply. No VAT is chargeable and none has been charged."
    elif treatments == {"UNCLASSIFIED"}:
        # No VAT is charged today either way, so the figure is right; the
        # wording simply does not claim a basis nobody has recorded.
        rate_shown = "0%"
        note = None
    elif len(treatments) == 1 and "STANDARD" in treatments:
        cfg = await vat_svc.config(session)
        rate_shown = f"{cfg['standard_rate']:g}%"
        note = None
    else:
        rate_shown = "mixed"
        note = ("This invoice covers supplies with different VAT treatments; "
                "the VAT shown is the sum of the lines that carry it.")

    # What has already been paid against this order. Without it an invoice
    # for a part-paid order prints the full amount due and asks the customer
    # again for money they have already handed over.
    paid = (await session.execute(
        text("""SELECT COALESCE(SUM(p.amount), 0)
                  FROM payments p
                  JOIN invoices i ON i.id = p.invoice_id
                 WHERE i.sales_order_id = :o AND i.status <> 'cancelled'"""),
        {"o": str(order.id)})).scalar() or 0
    paid = Decimal(str(paid))
    gross = Decimal(str(order.total_amount or 0))
    balance = gross - paid

    return {
        "subtotal": Decimal(str(subtotal)),
        "rate_shown": rate_shown,
        "vat_total": Decimal(str(vat_total)),
        "paid": paid,
        "balance_due": balance if balance > 0 else Decimal("0.00"),
        "part_paid": paid > 0 and balance > 0,
        "note": note,
    }


@router.get('/orders/{order_id}/invoice')
@router.post('/orders/{order_id}/generate-invoice')
async def generate_invoice(
    order_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Generate PDF invoice for unpaid order"""
    try:
        # Get order with relationships
        result = await session.execute(
            select(SalesOrder)
            .options(
                selectinload(SalesOrder.lines).selectinload(SalesOrderLine.product),
                selectinload(SalesOrder.customer)
            )
            .where(SalesOrder.id == order_id)
        )
        order = result.scalars().first()
        
        if not order:
            raise HTTPException(status_code=404, detail="Sales order not found")
        
        # One page where it fits; see _render_fitted_pdf.
        styles = getSampleStyleSheet()

        # Everything this customer already owed, and the single figure to pay.
        # Fetched here rather than passed in so every route that produces this
        # PDF gets it -- there is no code path that prints the invoice without
        # the balance the customer is actually being asked for.
        statement = await invoice_statement(session, order_id=order_id)
        vat = await _invoice_vat(session, order)

        def build_story(scale):
            """A fresh story at the given scale. See _render_fitted_pdf."""
            def size(base):
                return round(base * scale, 1)

            elements = _invoice_header_elements(order, styles, scale)
            elements.extend(_bill_to_elements(order, styles, scale))

            table_data = [['Product', 'Qty', 'Unit', 'Unit Price', 'Total']]
            for line in order.lines:
                table_data.append([
                    Paragraph(f'<font size="{size(8.5)}">'
                              f'{line.product.name}</font>', styles['Normal']),
                    f'{line.quantity:g}',
                    line.unit or 'units',
                    _naira(line.unit_price),
                    _naira(line.line_total),
                ])
            # Subtotal, VAT, then what is owed. A total with no VAT line
            # above it leaves the customer to guess whether tax is included.
            table_data.append(['', '', '', 'Subtotal:',
                               _naira(vat['subtotal'])])
            table_data.append(['', '', '',
                               f"VAT @ {vat['rate_shown']}:",
                               _naira(vat['vat_total'])])
            if vat['paid'] > 0:
                table_data.append(['', '', '', 'Order total:',
                                   _naira(order.total_amount)])
                table_data.append(['', '', '', 'Paid to date:',
                                   _naira(vat['paid'])])
                table_data.append(['', '', '', 'BALANCE DUE:',
                                   _naira(vat['balance_due'])])
            else:
                table_data.append(['', '', '', 'TOTAL DUE:',
                                   _naira(order.total_amount)])

            table = Table(
                table_data,
                colWidths=[2.9 * inch, 0.7 * inch, 0.8 * inch, 1.25 * inch,
                           1.25 * inch],
                repeatRows=1)
            table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), size(8.5)),
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0B1F4A')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#fee2e2')),
                ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, -1), (-1, -1), size(10)),
                ('GRID', (0, 0), (-1, -2), 0.5, colors.HexColor('#cbd5e1')),
                ('LINEABOVE', (0, -1), (-1, -1), 1.2, colors.HexColor('#991b1b')),
                ('TOPPADDING', (0, 0), (-1, -1), 3 * scale),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 3 * scale),
            ]))
            elements.append(table)

            if vat['part_paid']:
                elements.append(Spacer(1, 4 * scale))
                elements.append(Paragraph(
                    f'<font size="{size(8.5)}"><b>Part payment received.</b> '
                    f'{_naira(vat["paid"])} has been paid against this '
                    f'order; {_naira(vat["balance_due"])} remains due.'
                    f'</font>', styles['Normal']))

            if vat.get('note'):
                # Printed on the invoice itself, not kept in the system. A
                # zero rating that cannot state its basis is the first thing
                # an audit disallows, and the customer's copy is where it has
                # to appear.
                elements.append(Spacer(1, 4 * scale))
                elements.append(Paragraph(
                    f'<font size="{size(7.5)}" color="#334155">'
                    f'<b>VAT:</b> {vat["note"]}</font>', styles['Normal']))

            elements.extend(_statement_pdf_elements(statement, styles, scale))
            elements.append(Paragraph(
                f'<font size="{size(8.5)}"><b>Payment terms:</b> '
                f'due upon receipt.</font>', styles['Normal']))
            # Accounts and policy in one block -- see
            # _payment_notice_pdf_elements.
            elements.extend(_payment_notice_pdf_elements(styles, scale))
            elements.append(Paragraph(
                f'<para align="center"><font size="{size(7.5)}" '
                f'color="#64748B">Computer-generated invoice -- no signature '
                f'required.</font></para>', styles['Normal']))
            return elements

        buffer = _render_fitted_pdf(build_story)

        # Name file after customer + date
        cust_name = (order.customer.name if order.customer else 'Unknown').replace(' ', '_')
        inv_date = (order.order_date or datetime.now(timezone.utc)).strftime('%Y-%m-%d')
        safe_filename = f"Invoice-{cust_name}-{inv_date}.pdf"
        return StreamingResponse(
            buffer,
            media_type='application/pdf',
            headers={'Content-Disposition': f'attachment; filename="{safe_filename}"'}
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating invoice: {str(e)}")


# ---------------------------------------------------------------------------
# Outstanding-debt statement, rendered once for every invoice format
# ---------------------------------------------------------------------------
#
# Built here rather than inside each endpoint because there are three invoice
# formats (two A4 PDFs and a thermal print) and a customer who is quoted three
# different amounts payable will not pay any of them.
#
# The statement NEVER changes the invoice total. It is a separate section, the
# way a statement of account is -- see app.services.customer_debt for why
# folding prior debt into the invoice total would corrupt revenue, the ledger
# and MAPD's allocation.

# ReportLab's built-in Helvetica is a Latin-1 font and has no glyph for
# the naira sign, so every ₦ on a PDF invoice printed as a filled black
# box -- on every invoice this system has produced. The fix is the ISO
# code rather than an embedded Unicode font: it always renders, it is what
# a bank statement shows, and it cannot fail on a machine where a font
# file happens to be missing. The HTML formats keep the symbol, because a
# browser has the glyph.
NAIRA_PDF = 'NGN '


def _naira(value) -> str:
    return f'{NAIRA_PDF}{float(value or 0):,.2f}'


# ---------------------------------------------------------------------------
# Invoice layout: one page where it will fit, and a header that earns its space
# ---------------------------------------------------------------------------
#
# WHAT WAS WRONG
# --------------
# Both A4 invoices opened with a 1.5-inch square logo on a line of its own,
# then a title, then the address block, then the invoice details -- each on its
# own row, each followed by a half-inch spacer. That is roughly a third of the
# page spent before the first product line, which is why a three-line invoice
# ran to two pages. It also stretched a square logo to a fixed 1.5x1.5 box,
# distorting anything not square.
#
# THE HEADER NOW
# --------------
# Two columns. The company sits on the left, the logo top-right with the
# invoice number, date and status beneath it, right-aligned, so the eye lands
# on WHO this is from and WHICH invoice it is in one pass. The logo is sized to
# a height and keeps its own aspect ratio, so it sits on the same visual line as
# the company name rather than towering over it.
#
# FITTING ONE PAGE
# ----------------
# `_render_fitted_pdf` builds the document, asks ReportLab how many pages it
# used, and if it spilled, rebuilds a little tighter -- type and padding scaled
# down in steps. If a scale fits, that is what is returned.
#
# If NOTHING fits -- a forty-line order genuinely cannot go on one page -- the
# FULL-SIZE version is returned, not the most compressed one. Once a second page
# is unavoidable, shrinking the type buys nothing and costs the reader their
# eyesight. That is the whole of "one page where possible, two only when not".
#
# The story is built by a callable rather than passed in, because flowables
# carry layout state after a build and cannot be laid out twice.

# The floor is 0.76: at 8.5pt base type that is a shade under 6.5pt, which
# is the smallest an invoice should ever be asked to be read at. Content
# that will not fit at 0.76 takes a second page at FULL size instead.
FIT_SCALES = (1.0, 0.94, 0.88, 0.82, 0.76)

LOGO_PATHS = (
    '/app/company-logo.png',
    '/app/frontend/build/company-logo.png',
    os.path.join(os.path.dirname(__file__), '..', '..', 'company-logo.png'),
    os.path.join(os.path.dirname(__file__), '..', '..', '..',
                 'frontend', 'public', 'company-logo.png'),
)

COMPANY_NAME = "BONNESANTE MEDICALS"
COMPANY_ADDRESS = ("NO 6B PEACE AVENUE / 17A ISUOFIA STREET, "
                   "FEDERAL HOUSING ESTATE, TRANS EKULU, ENUGU")
COMPANY_CONTACT = ("Tel: +234 707 679 3866, +234 901 283 5413, "
                   "+234 702 575 5406<br/>Email: astrobsm@gmail.com")


def _logo_path():
    for path in LOGO_PATHS:
        if os.path.exists(path):
            return path
    return None


def _logo_flowable(height):
    """The logo at a given HEIGHT, keeping its own proportions.

    The old code forced it into a fixed square, which distorts any logo that
    is not one. Returns None when the file is not on this machine -- an invoice
    without a logo is a working invoice, and raising here would mean no invoice
    at all.
    """
    path = _logo_path()
    if not path:
        return None
    try:
        reader = ImageReader(path)
        width_px, height_px = reader.getSize()
        aspect = (width_px / height_px) if height_px else 1.0
    except Exception:
        aspect = 1.0
    return Image(path, width=height * aspect, height=height)


def _invoice_header_elements(order, styles, scale=1.0, *, title='INVOICE'):
    """Company on the left, logo and invoice identity top-right.

    One table rather than a stack of paragraphs, so the two blocks share the
    same vertical space instead of following one another down the page.
    """
    def size(base):
        return round(base * scale, 1)

    left = Paragraph(
        f'<b><font size="{size(15)}" color="#0B1F4A">{COMPANY_NAME}</font></b>'
        f'<br/><font size="{size(7.8)}">{COMPANY_ADDRESS}</font>'
        f'<br/><font size="{size(7.8)}">{COMPANY_CONTACT}</font>',
        styles['Normal'])

    due_date = (order.required_date.strftime('%d %b %Y')
                if order.required_date else 'Upon receipt')
    order_date = (order.order_date or datetime.now(timezone.utc))
    paid = getattr(order, 'payment_status', None) == 'paid'

    meta = Paragraph(
        f'<para align="right">'
        f'<b><font size="{size(16)}" color="#0B1F4A">{title}</font></b><br/>'
        f'<font size="{size(8.5)}"><b>No:</b> {order.order_number}</font><br/>'
        f'<font size="{size(8.5)}"><b>Date:</b> '
        f'{order_date.strftime("%d %b %Y")}</font><br/>'
        f'<font size="{size(8.5)}"><b>Due:</b> {due_date}</font><br/>'
        f'<font size="{size(8.5)}" color="{"#166534" if paid else "#991b1b"}">'
        f'<b>{"PAID" if paid else "UNPAID"}</b></font>'
        f'</para>',
        styles['Normal'])

    logo = _logo_flowable(0.62 * inch * scale)
    right = ([[logo], [meta]] if logo is not None else [[meta]])
    right_block = Table(right, colWidths=[2.5 * inch])
    right_block.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'RIGHT'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
    ]))

    header = Table([[left, right_block]], colWidths=[4.2 * inch, 2.7 * inch])
    header.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LINEBELOW', (0, 0), (-1, -1), 1.2, colors.HexColor('#0B1F4A')),
    ]))
    return [header, Spacer(1, 8 * scale)]


def _bill_to_elements(order, styles, scale=1.0):
    """Who the invoice is for, in one line per fact rather than a table."""
    customer = getattr(order, 'customer', None)

    def field(value, fallback=''):
        return value if value else fallback

    details = []
    if customer is not None:
        for label, value in (("Phone", getattr(customer, 'phone', None)),
                             ("Email", getattr(customer, 'email', None)),
                             ("Address", getattr(customer, 'address', None))):
            if value:
                details.append(f'{label}: {value}')

    size = round(8.5 * scale, 1)
    body = (f'<font size="{round(7.5 * scale, 1)}" color="#64748B">'
            f'<b>INVOICE TO</b></font><br/>'
            f'<b><font size="{round(11 * scale, 1)}">'
            f'{field(getattr(customer, "name", None), "Customer")}</font></b>')
    if details:
        body += (f'<br/><font size="{size}">'
                 + ' &nbsp;|&nbsp; '.join(details) + '</font>')

    return [Paragraph(body, styles['Normal']), Spacer(1, 8 * scale)]


def _render_fitted_pdf(build_story, *, pagesize=A4):
    """Build the document on one page if it will fit, else at full size.

    Returns a BytesIO positioned at the start. `build_story` is called with a
    scale factor and must return a FRESH list of flowables each time: a
    flowable carries layout state once built and cannot be laid out twice.
    """
    first_attempt = None
    for scale in FIT_SCALES:
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer, pagesize=pagesize,
            leftMargin=0.55 * inch, rightMargin=0.55 * inch,
            topMargin=0.5 * inch, bottomMargin=0.5 * inch,
            title='Invoice', author=COMPANY_NAME)
        doc.build(build_story(scale))
        if first_attempt is None:
            first_attempt = buffer
        if doc.page <= 1:
            buffer.seek(0)
            return buffer

    # Nothing fitted. Give back the readable one rather than the smallest --
    # once a second page is unavoidable, shrinking the type helps nobody.
    first_attempt.seek(0)
    return first_attempt


# ---------------------------------------------------------------------------
# Payment instructions, rendered identically on every invoice format
# ---------------------------------------------------------------------------
#
# Cash handed to a marketer is money the company may never see, and the
# customer who handed it over believes in good faith that they have paid. Both
# halves of that hurt: the loss, and a customer who will argue -- honestly --
# that the invoice is settled.
#
# So the bank details and the instruction not to pay anyone in person are ONE
# block, not two. Splitting them is how a customer reads "pay to Access Bank",
# stops reading, and hands the cash to whoever brought the invoice. The block
# is bordered and placed where somebody about to pay is already looking.
#
# THE TONE IS DELIBERATE. The customer has done nothing wrong and the staff are
# not accused of anything; the notice explains the company's payment policy,
# says plainly what the company can and cannot credit, and gives a number to
# call. A notice that reads as an accusation gets resented and ignored, and it
# would also be unfair to the many staff who have never touched a customer's
# cash.
#
# Written once and used by all three invoice formats, for the same reason
# `_statement_pdf_elements` is: a notice that appears on the A4 invoice but not
# on the thermal print is a notice that can be printed around.

COMPANY_ACCOUNTS = (
    ("ACCESS BANK NIG PLC", "1379643548", "BONNESANTE MEDICALS"),
    ("MONIEPOINT MFB", "8259518195", "BONNESANTE MEDICALS"),
)

PAYMENT_NOTICE_TITLE = "PAYMENT INTO COMPANY BANK ACCOUNTS ONLY"

PAYMENT_NOTICE_LEAD = (
    "Kindly make all payments directly into the Bonnesante Medicals bank "
    "accounts shown below. Please quote your invoice number."
)

PAYMENT_NOTICE_LINES = (
    "For your protection, no marketer, sales representative, driver or member "
    "of staff is authorised to receive cash or any payment on behalf of "
    "Bonnesante Medicals.",
    "A payment made in cash or into a personal account cannot be credited to "
    "your account. This invoice would remain unpaid, and any such payment is "
    "made at the payer's own risk.",
    "If any member of our staff offers to collect cash from you, please report "
    "it to us on +234 707 679 3866. We will treat your report in confidence, "
    "and we are grateful for it.",
)

PAYMENT_NOTICE_EVIDENCE = (
    "After payment, kindly send your evidence of payment via WhatsApp to "
    "+234 702 575 5406."
)


def _payment_notice_pdf_elements(styles, scale=1.0) -> list:
    """The payment block as ReportLab flowables: accounts and policy together.

    `scale` shrinks with the rest of the invoice when it is being fitted onto
    one page. It is bounded by FIT_SCALES, so the block cannot be squeezed to
    the point of being unreadable -- past that point the invoice takes a second
    page instead.
    """
    def size(base):
        return round(base * scale, 1)

    accounts = "<br/><br/>".join(
        f'<b><font size="{size(11)}">{bank}</font></b><br/>'
        f'<b><font size="{size(14)}">{number}</font></b>'
        f'<font size="{size(9)}">&nbsp;&nbsp;{name}</font>'
        for bank, number, name in COMPANY_ACCOUNTS)

    # The first line -- that nobody is authorised to collect payment -- is the
    # one the whole block exists for, so it is set bold and the rest is not.
    # Bolding everything is the same as bolding nothing.
    policy = "<br/><br/>".join(
        (f'<b><font size="{size(9.5)}">{line}</font></b>' if i == 0
         else f'<font size="{size(9.5)}">{line}</font>')
        for i, line in enumerate(PAYMENT_NOTICE_LINES))

    rows = [
        [Paragraph(f'<b><font size="{size(12)}" color="#ffffff">'
                   f'{PAYMENT_NOTICE_TITLE}</font></b>', styles['Normal'])],
        [Paragraph(f'<b><font size="{size(10)}">{PAYMENT_NOTICE_LEAD}</font></b>',
                   styles['Normal'])],
        [Paragraph(accounts, styles['Normal'])],
        [Paragraph(policy, styles['Normal'])],
        [Paragraph(f'<b><font size="{size(9)}" color="#166534">'
                   f'{PAYMENT_NOTICE_EVIDENCE}</font></b>', styles['Normal'])],
    ]
    block = Table(rows, colWidths=[6.9 * inch])
    block.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, 0), colors.HexColor('#991b1b')),
        ('BACKGROUND', (0, 1), (0, -1), colors.HexColor('#fff7f7')),
        ('BACKGROUND', (0, 2), (0, 2), colors.HexColor('#ffffff')),
        ('TOPPADDING', (0, 2), (0, 2), 8 * scale),
        ('BOTTOMPADDING', (0, 2), (0, 2), 8 * scale),
        ('BOX', (0, 0), (-1, -1), 2, colors.HexColor('#991b1b')),
        ('BOX', (0, 2), (0, 2), 1, colors.HexColor('#991b1b')),
        ('ALIGN', (0, 0), (0, 0), 'CENTER'),
        ('LEFTPADDING', (0, 0), (-1, -1), 9 * scale),
        ('RIGHTPADDING', (0, 0), (-1, -1), 9 * scale),
        ('TOPPADDING', (0, 0), (-1, -1), 6 * scale),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6 * scale),
    ]))
    # KeepTogether, because the accounts landing on page one and the policy on
    # page two is precisely the split this block exists to prevent: the
    # customer reads where to pay, never reads that nobody may collect it, and
    # hands the cash over. Better the whole block moves to the next page.
    return [Spacer(1, 12 * scale), KeepTogether(block), Spacer(1, 9 * scale)]


def _payment_notice_thermal_html() -> str:
    """The same block for the 80mm thermal print.

    Thermal paper is monochrome, so the weight has to come from the border,
    capitals and type size rather than from the colour the PDF uses.
    """
    accounts = "".join(
        f'<div style="margin:3px 0; padding:3px; border-bottom:1px dotted #000;">'
        f'<strong style="font-size:11px;">{bank}</strong><br>'
        f'<strong style="font-size:15px; letter-spacing:1px;">{number}</strong>'
        f'<br><span style="font-size:10px;">{name}</span></div>'
        for bank, number, name in COMPANY_ACCOUNTS)

    policy = "".join(
        f'<li style="margin-bottom:3px;'
        f'{" font-weight:bold;" if i == 0 else ""}">{line}</li>'
        for i, line in enumerate(PAYMENT_NOTICE_LINES))

    return f"""
<div style="border:3px solid #000; padding:6px; margin-top:8px; font-size:10px;
            line-height:1.4;">
    <div style="text-align:center; font-weight:bold; font-size:12px;
                border-bottom:2px solid #000; padding-bottom:3px;
                margin-bottom:4px;">{PAYMENT_NOTICE_TITLE}</div>
    <div style="font-weight:bold; font-size:11px;">{PAYMENT_NOTICE_LEAD}</div>
    {accounts}
    <ul style="margin:4px 0 0; padding-left:13px;">{policy}</ul>
    <div style="font-weight:bold; margin-top:4px;">
        {PAYMENT_NOTICE_EVIDENCE}</div>
</div>"""


def _statement_pdf_elements(stmt: dict, styles, scale=1.0) -> list:
    """ReportLab flowables for the previous-balance section. Empty if nothing owed."""
    if stmt["previous_outstanding"] <= 0:
        return []

    elements = [Spacer(1, 12 * scale)]
    heading = Paragraph(
        f'<b>PREVIOUS OUTSTANDING BALANCE</b> '
        f'<font size="8" color="#666666">'
        f'(as at {stmt["as_of"]}, excludes this invoice)</font>',
        styles['Heading3'])
    elements.append(heading)
    elements.append(Spacer(1, 4 * scale))

    rows = [['Ref', 'Date', 'Description', 'Invoiced', 'Paid', 'Balance']]
    for it in stmt["previous_items"]:
        # A legacy debt has no product lines, so its description carries the
        # detail. An order's detail is its products.
        if it["kind"] == "LEGACY":
            desc = (it["description"] or 'Brought-forward debt')[:38]
        else:
            names = ', '.join(
                f'{ln["product_name"]} x{ln["quantity"]:g}'
                for ln in it["lines"][:3])
            if len(it["lines"]) > 3:
                names += f' +{len(it["lines"]) - 3} more'
            desc = (names or 'No line detail')[:38]
        age = f' ({it["age_days"]}d)' if it["age_days"] is not None else ''
        rows.append([
            Paragraph(f'<font size="7">{it["reference"]}</font>', styles['Normal']),
            f'{(it["date"] or "")[:10]}{age}',
            Paragraph(f'<font size="7">{desc}</font>', styles['Normal']),
            _naira(it["original_amount"]),
            _naira(it["paid_amount"]),
            _naira(it["balance"]),
        ])
    rows.append(['', '', '', '', 'PREVIOUS BALANCE:',
                 _naira(stmt["previous_outstanding"])])

    table = Table(rows, colWidths=[1.05*inch, 1.15*inch, 2.4*inch,
                                   1.05*inch, 0.95*inch, 1.05*inch])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#92400e')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), round(7.5 * scale, 1)),
        ('ALIGN', (3, 0), (-1, -1), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 1), (-1, -2), colors.HexColor('#fffbeb')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#fde68a')),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#a16207')),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5 * scale),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5 * scale),
    ]))
    elements.append(table)

    # Aging: the first thing queried about an old balance is how old it is.
    aging = {k: v for k, v in stmt["aging"].items() if v > 0}
    if aging:
        labels = {'current': 'Current', 'days_1_30': '1-30 days',
                  'days_31_60': '31-60 days', 'days_61_90': '61-90 days',
                  'days_over_90': 'Over 90 days'}
        elements.append(Spacer(1, 4 * scale))
        elements.append(Paragraph(
            '<font size="8"><b>Age of balance:</b> '
            + ' &nbsp;|&nbsp; '.join(
                f'{labels.get(k, k)}: {_naira(v)}' for k, v in aging.items())
            + '</font>', styles['Normal']))

    # The single figure to settle.
    elements.append(Spacer(1, 6 * scale))
    payable = Table(
        [['THIS INVOICE', _naira(stmt["invoice_due"])],
         ['PREVIOUS BALANCE', _naira(stmt["previous_outstanding"])],
         ['TOTAL AMOUNT PAYABLE', _naira(stmt["total_payable"])]],
        colWidths=[5.2*inch, 1.7*inch])
    payable.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), round(9 * scale, 1)),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('ALIGN', (0, 0), (0, -1), 'RIGHT'),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, -1), (-1, -1), round(11.5 * scale, 1)),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#fee2e2')),
        ('TEXTCOLOR', (0, -1), (-1, -1), colors.HexColor('#991b1b')),
        ('LINEABOVE', (0, -1), (-1, -1), 1.2, colors.HexColor('#991b1b')),
        ('TOPPADDING', (0, 0), (-1, -1), 3 * scale),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3 * scale),
    ]))
    elements.append(KeepTogether(payable))

    if stmt.get("credit_limit_exceeded"):
        elements.append(Spacer(1, 4 * scale))
        elements.append(Paragraph(
            f'<font size="8" color="#991b1b"><b>Note:</b> total payable '
            f'exceeds the agreed credit limit of '
            f'{_naira(stmt["credit_limit"])}.</font>', styles['Normal']))

    return elements


def _statement_thermal_html(stmt: dict) -> str:
    """The same statement for the 80mm thermal print. Empty if nothing owed."""
    if stmt["previous_outstanding"] <= 0:
        return ""

    rows = ""
    for it in stmt["previous_items"]:
        age = f' ({it["age_days"]}d)' if it["age_days"] is not None else ''
        rows += (f'<tr><td>{it["reference"]}<br>'
                 f'<span style="font-size:8px">{(it["date"] or "")[:10]}{age}</span></td>'
                 f'<td class="right">{_naira(it["balance"])}</td></tr>')

    return f"""<div class="separator"></div>
<div style="font-weight:bold;font-size:11px;margin-bottom:2px">PREVIOUS OUTSTANDING</div>
<table class="items-table"><tbody>{rows}</tbody></table>
<div style="font-size:11px;text-align:right;font-weight:bold">
  Previous balance: {_naira(stmt["previous_outstanding"])}</div>
<div class="separator"></div>
<div style="font-size:11px;text-align:right">This invoice: {_naira(stmt["invoice_due"])}</div>
<div style="font-size:11px;text-align:right">Previous: {_naira(stmt["previous_outstanding"])}</div>
<div class="total-row">TOTAL PAYABLE: {_naira(stmt["total_payable"])}</div>"""


@router.get('/customers/{customer_id}/outstanding')
async def get_customer_outstanding(
    customer_id: UUID,
    exclude_order_id: Optional[UUID] = Query(
        None, description="Leave this order out (use when invoicing it)"),
    session: AsyncSession = Depends(get_session),
):
    """What this customer owes: every unsettled document, with real balances.

    Balances are computed from the payments received, not from
    `payment_status`, and legacy (pre-ERP) debts are included. This is the
    figure the invoice prints, so the screen and the paper agree.
    """
    result = await outstanding_for_customer(
        session, customer_id=customer_id, exclude_order_id=exclude_order_id)
    return to_floats(result)


@router.get('/orders/{order_id}/statement')
async def get_order_statement(
    order_id: UUID,
    session: AsyncSession = Depends(get_session),
):
    """This invoice plus everything previously owed, and the total payable."""
    return to_floats(await invoice_statement(session, order_id=order_id))


def _thermal_styles():
    """Shared CSS for 80mm thermal printer: Georgia font, 12px, company branding."""
    return """
@page { size: 80mm auto; margin: 2mm; }
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: Georgia, 'Times New Roman', serif; font-size: 12px; width: 76mm; max-width: 76mm; margin: 0 auto; padding: 2mm; color: #000; }
.logo { text-align: center; margin-bottom: 4px; }
.logo img { max-width: 50mm; max-height: 20mm; }
.company-name { text-align: center; font-weight: bold; font-size: 14px; margin-bottom: 2px; }
.company-info { text-align: center; font-size: 10px; margin-bottom: 6px; line-height: 1.3; }
.doc-title { text-align: center; font-weight: bold; font-size: 14px; border-top: 2px solid #000; border-bottom: 2px solid #000; padding: 3px 0; margin-bottom: 6px; }
.info-section { font-size: 11px; margin-bottom: 6px; line-height: 1.5; }
.info-section strong { font-weight: bold; }
.separator { border-top: 1px dashed #000; margin: 4px 0; }
.items-table { width: 100%; border-collapse: collapse; font-size: 10px; margin-bottom: 4px; }
.items-table th { background: #333; color: #fff; padding: 2px 3px; text-align: left; font-size: 10px; }
.items-table td { padding: 2px 3px; border-bottom: 1px solid #ddd; }
.items-table .right { text-align: right; }
.total-row { font-weight: bold; font-size: 12px; border-top: 2px solid #000; padding-top: 3px; margin-top: 3px; text-align: right; }
.payment-info { font-size: 10px; margin-top: 6px; line-height: 1.4; }
.payment-info strong { font-weight: bold; }
.whatsapp { font-size: 10px; margin-top: 4px; font-weight: bold; }
.footer { text-align: center; font-size: 9px; margin-top: 6px; font-style: italic; border-top: 1px solid #000; padding-top: 3px; }
.status-paid { font-weight: bold; }
.status-unpaid { font-weight: bold; }
@media print { body { width: 80mm; } @page { size: 80mm auto; margin: 2mm; } }
"""


def _thermal_header():
    """Shared header HTML for thermal prints."""
    return """<div class="logo"><img src="/company-logo.png" onerror="this.style.display='none'" alt="Logo"></div>
<div class="company-name">BONNESANTE MEDICALS</div>
<div class="company-info">NO 6B PEACE AVE/17A ISUOFIA ST, FED HOUSING TRANS EKULU, ENUGU<br>Tel: +234 702 575 5406, +234 707 679 3866<br>Email: astrobsm@gmail.com</div>"""


@router.get('/orders/{order_id}/thermal-receipt')
@router.post('/orders/{order_id}/thermal-receipt')
async def thermal_receipt(order_id: UUID, session: AsyncSession = Depends(get_session)):
    """Generate thermal-printer-optimized HTML receipt (80mm, Georgia 12pt, logo)."""
    try:
        from fastapi.responses import HTMLResponse
        result = await session.execute(
            select(SalesOrder)
            .options(
                selectinload(SalesOrder.lines).selectinload(SalesOrderLine.product),
                selectinload(SalesOrder.customer)
            )
            .where(SalesOrder.id == order_id)
        )
        order = result.scalars().first()
        if not order:
            raise HTTPException(status_code=404, detail="Sales order not found")
        if order.payment_status == 'unpaid':
            raise HTTPException(status_code=400, detail="Cannot print receipt for unpaid order")

        payment_label = 'PAID' if order.payment_status == 'paid' else 'PARTIAL PAYMENT'
        items_rows = ""
        for line in order.lines:
            items_rows += f"""<tr>
                <td>{line.product.name}</td>
                <td class="right">{line.quantity}</td>
                <td class="right">&#8358;{float(line.unit_price):,.2f}</td>
                <td class="right">&#8358;{float(line.line_total):,.2f}</td>
            </tr>"""

        receipt_date = order.payment_date.strftime('%Y-%m-%d %H:%M') if order.payment_date else datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')

        html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Receipt {order.order_number}</title>
<style>{_thermal_styles()}</style></head><body>
{_thermal_header()}
<div class="doc-title">PAYMENT RECEIPT</div>
<div class="info-section">
    <div><strong>Receipt #:</strong> {order.order_number}</div>
    <div><strong>Date:</strong> {receipt_date}</div>
    <div><strong>Customer:</strong> {order.customer.name}</div>
    <div><strong>Status:</strong> <span class="status-paid">{payment_label}</span></div>
</div>
<div class="separator"></div>
<table class="items-table">
    <thead><tr><th>Product</th><th>Qty</th><th>Price</th><th>Total</th></tr></thead>
    <tbody>{items_rows}</tbody>
</table>
<div class="total-row">TOTAL: &#8358;{float(order.total_amount):,.2f}</div>
<div class="separator"></div>
<div class="whatsapp">After payment, send evidence via WhatsApp: +234 702 575 5406</div>
<div class="footer">Thank you for your business!<br>AstroBSM - Bonnesante Medicals</div>
<script>window.onload=function(){{window.print();}}</script>
</body></html>"""
        return HTMLResponse(content=html)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating thermal receipt: {str(e)}")


@router.get('/orders/{order_id}/thermal-invoice')
@router.post('/orders/{order_id}/thermal-invoice')
async def thermal_invoice(order_id: UUID, session: AsyncSession = Depends(get_session)):
    """Generate thermal-printer-optimized HTML invoice (80mm, Georgia 12pt, logo)."""
    try:
        from fastapi.responses import HTMLResponse
        result = await session.execute(
            select(SalesOrder)
            .options(
                selectinload(SalesOrder.lines).selectinload(SalesOrderLine.product),
                selectinload(SalesOrder.customer)
            )
            .where(SalesOrder.id == order_id)
        )
        order = result.scalars().first()
        if not order:
            raise HTTPException(status_code=404, detail="Sales order not found")

        due_date = order.required_date.strftime('%Y-%m-%d') if order.required_date else 'Upon Receipt'
        payment_status_display = 'PAID' if order.payment_status == 'paid' else 'UNPAID'

        items_rows = ""
        for line in order.lines:
            items_rows += f"""<tr>
                <td>{line.product.name}</td>
                <td class="right">{line.quantity}</td>
                <td class="right">&#8358;{float(line.unit_price):,.2f}</td>
                <td class="right">&#8358;{float(line.line_total):,.2f}</td>
            </tr>"""

        statement = await invoice_statement(session, order_id=order_id)
        statement_html = _statement_thermal_html(statement)

        html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Invoice {order.order_number}</title>
<style>{_thermal_styles()}</style></head><body>
{_thermal_header()}
<div class="doc-title">INVOICE</div>
<div class="info-section">
    <div><strong>Invoice #:</strong> {order.order_number}</div>
    <div><strong>Date:</strong> {order.order_date.strftime('%Y-%m-%d')}</div>
    <div><strong>Due:</strong> {due_date}</div>
    <div><strong>Customer:</strong> {order.customer.name}</div>
    <div><strong>Status:</strong> <span class="status-unpaid">{payment_status_display}</span></div>
</div>
<div class="separator"></div>
<table class="items-table">
    <thead><tr><th>Product</th><th>Qty</th><th>Price</th><th>Total</th></tr></thead>
    <tbody>{items_rows}</tbody>
</table>
<div class="total-row">TOTAL DUE: &#8358;{float(order.total_amount):,.2f}</div>
{statement_html}
<div class="separator"></div>
<div class="payment-info"><strong>Payment Terms:</strong> due upon receipt.</div>
{_payment_notice_thermal_html()}
<div class="footer">AstroBSM - Bonnesante Medicals<br>Computer-generated invoice</div>
<script>window.onload=function(){{window.print();}}</script>
</body></html>"""
        return HTMLResponse(content=html)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating thermal invoice: {str(e)}")
