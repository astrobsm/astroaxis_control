"""
Payment Tracking & Reconciliation API
Unified payment system tied to invoices -> sales_orders -> customers
Tracks partial payments, balances, debt reminders, WhatsApp messages
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text, func, and_
from app.db import get_session
from app.services.receivables import (
    # Both of these are aliased because the ROUTE HANDLERS below are named
    # record_payment and delete_payment. A module-level def shadows an import
    # of the same name, so the un-aliased version resolved to the handler
    # itself: `record_payment(session, invoice_id=invoice_id, ...)` bound
    # `session` positionally to the handler's own `invoice_id` parameter and
    # then got it again by keyword -- "got multiple values for argument
    # 'invoice_id'" -- so no payment could be recorded from this screen at all.
    record_payment as record_payment_svc,
    delete_payment as delete_payment_svc,
    recompute_invoice_paid, reconciliation_report,
    revenue_between, outstanding_receivables, ensure_invoice_for_order)
from app.services.customer_debt import (
    outstanding_for_customer, outstanding_all_customers)
from app.models import Invoice, InvoiceLine, Payment, SalesOrder, SalesOrderLine, Customer, Product, StockLevel, StockMovement
from uuid import UUID
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Optional
import uuid

from app.api.notifications import fire_notification, notify_payment_received

router = APIRouter(prefix='/api/payment-tracking')


# ─── AUTO-CREATE INVOICE FROM SALES ORDER ────────────────────────────────────
@router.post('/invoices/from-order/{order_id}')
async def create_invoice_from_order(
    order_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Auto-create an invoice from a sales order, copying all lines"""
    try:
        # Check if invoice already exists for this order
        existing = await session.execute(
            select(Invoice).where(Invoice.sales_order_id == order_id)
        )
        existing_inv = existing.scalars().first()
        if existing_inv:
            # Return existing invoice info
            paid_result = await session.execute(
                select(func.coalesce(func.sum(Payment.amount), 0)).where(Payment.invoice_id == existing_inv.id)
            )
            total_paid = paid_result.scalar()
            return {
                "message": "Invoice already exists for this order",
                "invoice": {
                    "id": str(existing_inv.id),
                    "invoice_number": existing_inv.invoice_number,
                    "total_amount": float(existing_inv.total_amount or 0),
                    "paid_amount": float(total_paid),
                    "balance": float((existing_inv.total_amount or 0) - total_paid),
                    "status": existing_inv.status,
                    "due_date": existing_inv.due_date.isoformat() if existing_inv.due_date else None,
                }
            }

        # Get the sales order with lines
        order_result = await session.execute(
            select(SalesOrder).where(SalesOrder.id == order_id)
        )
        order = order_result.scalars().first()
        if not order:
            raise HTTPException(status_code=404, detail="Sales order not found")

        lines_result = await session.execute(
            select(SalesOrderLine).where(SalesOrderLine.sales_order_id == order_id)
        )
        lines = lines_result.scalars().all()

        # Generate invoice number
        inv_number = f"INV-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{str(uuid.uuid4())[:8].upper()}"

        # Due date = 14 days from now (2 weeks)
        due_date = datetime.now(timezone.utc) + timedelta(days=14)

        # Create invoice
        invoice = Invoice(
            id=uuid.uuid4(),
            invoice_number=inv_number,
            customer_id=order.customer_id,
            sales_order_id=order.id,
            invoice_date=datetime.now(timezone.utc),
            due_date=due_date,
            total_amount=order.total_amount or 0,
            paid_amount=0,
            status='pending',
            notes=f"Auto-generated from order {order.order_number}"
        )
        session.add(invoice)
        await session.flush()

        # Copy order lines to invoice lines
        for line in lines:
            inv_line = InvoiceLine(
                id=uuid.uuid4(),
                invoice_id=invoice.id,
                product_id=line.product_id,
                quantity=line.quantity,
                unit_price=line.unit_price,
                line_total=line.line_total
            )
            session.add(inv_line)

        # Deduct stock if the order hasn't been confirmed yet (safety net).
        #
        # The old version silently skipped the deduction when stock was
        # insufficient (`if stock_level and current_stock >= quantity`) while
        # still marking the order 'confirmed' -- so an under-stocked order was
        # invoiced and confirmed with its goods never leaving inventory. Let
        # the service raise instead, so the shortfall surfaces.
        if order.status not in ('confirmed', 'completed', 'shipped', 'delivered'):
            for line in lines:
                await apply_stock_movement(
                    session,
                    warehouse_id=order.warehouse_id,
                    product_id=line.product_id,
                    movement_type='OUT',
                    quantity=Decimal(str(line.quantity)),
                    reference=f"Invoice: {inv_number}",
                    notes=f"Stock deducted on invoice generation for order {order.order_number}",
                    created_by=order.created_by,
                )
            order.status = 'confirmed'

        await session.commit()

        return {
            "message": f"Invoice {inv_number} created successfully",
            "invoice": {
                "id": str(invoice.id),
                "invoice_number": inv_number,
                "total_amount": float(invoice.total_amount or 0),
                "paid_amount": 0.0,
                "balance": float(invoice.total_amount or 0),
                "status": "pending",
                "due_date": due_date.isoformat(),
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=f"Error creating invoice: {str(e)}")


# ─── LIST INVOICES ───────────────────────────────────────────────────────────
@router.get('/invoices')
async def list_invoices(
    customer_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    session: AsyncSession = Depends(get_session)
):
    """List all invoices with payment summary"""
    try:
        filters = []
        params = {}
        if customer_id:
            filters.append("i.customer_id = :customer_id")
            params["customer_id"] = customer_id
        if status:
            filters.append("i.status = :status")
            params["status"] = status

        where_clause = "WHERE " + " AND ".join(filters) if filters else ""

        sql = text(f"""
            SELECT 
                i.id, i.invoice_number, i.customer_id, i.sales_order_id,
                i.invoice_date, i.due_date, i.total_amount, i.status, i.notes, i.created_at,
                c.name as customer_name, c.phone as customer_phone, c.email as customer_email,
                so.order_number,
                COALESCE(SUM(p.amount), 0) as total_paid
            FROM invoices i
            JOIN customers c ON c.id = i.customer_id
            LEFT JOIN sales_orders so ON so.id = i.sales_order_id
            LEFT JOIN payments p ON p.invoice_id = i.id
            {where_clause}
            GROUP BY i.id, i.invoice_number, i.customer_id, i.sales_order_id,
                     i.invoice_date, i.due_date, i.total_amount, i.status, i.notes, i.created_at,
                     c.name, c.phone, c.email, so.order_number
            ORDER BY i.created_at DESC
        """)
        result = await session.execute(sql, params)
        rows = result.fetchall()

        invoices = []
        for r in rows:
            total_amount = float(r.total_amount or 0)
            total_paid = float(r.total_paid or 0)
            balance = total_amount - total_paid
            invoices.append({
                "id": str(r.id),
                "invoice_number": r.invoice_number,
                "customer_id": str(r.customer_id),
                "customer_name": r.customer_name,
                "customer_phone": r.customer_phone,
                "customer_email": r.customer_email,
                "sales_order_id": str(r.sales_order_id) if r.sales_order_id else None,
                "order_number": r.order_number,
                "invoice_date": r.invoice_date.isoformat() if r.invoice_date else None,
                "due_date": r.due_date.isoformat() if r.due_date else None,
                "total_amount": total_amount,
                "total_paid": total_paid,
                "balance": balance,
                "status": r.status,
                "is_overdue": r.due_date and r.due_date < datetime.now(timezone.utc) and balance > 0,
                "notes": r.notes,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            })

        return {"items": invoices, "total": len(invoices)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error listing invoices: {str(e)}")


# ─── GET INVOICE DETAIL WITH PAYMENT HISTORY ────────────────────────────────
@router.get('/invoices/{invoice_id}')
async def get_invoice_detail(
    invoice_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Get full invoice detail with all payments, order lines, balance"""
    try:
        # Get invoice
        inv_result = await session.execute(
            select(Invoice).where(Invoice.id == invoice_id)
        )
        inv = inv_result.scalars().first()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found")

        # Customer
        cust_result = await session.execute(select(Customer).where(Customer.id == inv.customer_id))
        cust = cust_result.scalars().first()

        # Order
        order = None
        if inv.sales_order_id:
            order_result = await session.execute(select(SalesOrder).where(SalesOrder.id == inv.sales_order_id))
            order = order_result.scalars().first()

        # Invoice lines with product names
        lines_sql = text("""
            SELECT il.id, il.product_id, il.quantity, il.unit_price, il.line_total,
                   p.name as product_name, p.sku
            FROM invoice_lines il
            JOIN products p ON p.id = il.product_id
            WHERE il.invoice_id = :invoice_id
        """)
        lines_result = await session.execute(lines_sql, {"invoice_id": str(invoice_id)})
        lines = [
            {
                "id": str(r.id), "product_id": str(r.product_id),
                "product_name": r.product_name, "sku": r.sku,
                "quantity": float(r.quantity), "unit_price": float(r.unit_price),
                "line_total": float(r.line_total)
            } for r in lines_result.fetchall()
        ]

        # Payments
        payments_sql = text("""
            SELECT id, payment_method, amount, payment_date, reference, notes, created_at
            FROM payments WHERE invoice_id = :invoice_id
            ORDER BY payment_date ASC
        """)
        payments_result = await session.execute(payments_sql, {"invoice_id": str(invoice_id)})
        payments = []
        running_balance = float(inv.total_amount or 0)
        for r in payments_result.fetchall():
            amt = float(r.amount)
            running_balance -= amt
            payments.append({
                "id": str(r.id), "payment_method": r.payment_method,
                "amount": amt, "payment_date": r.payment_date.isoformat() if r.payment_date else None,
                "reference": r.reference, "notes": r.notes,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "running_balance": max(running_balance, 0),
            })

        total_paid = sum(p["amount"] for p in payments)
        balance = float(inv.total_amount or 0) - total_paid

        return {
            "invoice": {
                "id": str(inv.id), "invoice_number": inv.invoice_number,
                "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
                "due_date": inv.due_date.isoformat() if inv.due_date else None,
                "total_amount": float(inv.total_amount or 0),
                "total_paid": total_paid,
                "balance": max(balance, 0),
                "status": inv.status,
                "is_overdue": inv.due_date and inv.due_date < datetime.now(timezone.utc) and balance > 0,
                "notes": inv.notes,
            },
            "customer": {
                "id": str(cust.id) if cust else None,
                "name": cust.name if cust else "Unknown",
                "phone": cust.phone if cust else None,
                "email": cust.email if cust else None,
                "address": cust.address if cust else None,
            },
            "order": {
                "id": str(order.id) if order else None,
                "order_number": order.order_number if order else None,
                "order_date": order.order_date.isoformat() if order and order.order_date else None,
                "status": order.status if order else None,
            } if order else None,
            "lines": lines,
            "payments": payments,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting invoice detail: {str(e)}")


# ─── RECORD PAYMENT AGAINST INVOICE ─────────────────────────────────────────
@router.post('/invoices/{invoice_id}/payments')
async def record_payment(
    invoice_id: UUID,
    payment_data: dict,
    session: AsyncSession = Depends(get_session)
):
    """Record a payment against an invoice. Auto-calculates balance and updates statuses."""
    try:
        # Validate
        amount = float(payment_data.get("amount", 0))
        if amount <= 0:
            raise HTTPException(status_code=400, detail="Payment amount must be greater than zero")

        payment_method = payment_data.get("payment_method", "bank_transfer")
        reference = payment_data.get("reference", "")
        notes = payment_data.get("notes", "")
        payment_date_str = payment_data.get("payment_date")
        
        if payment_date_str:
            payment_date = datetime.fromisoformat(payment_date_str.replace('Z', '+00:00'))
        else:
            payment_date = datetime.now(timezone.utc)

        # Recording a payment locks the invoice, validates against the live
        # SUM(payments), inserts the row, and recomputes every derived value
        # (invoice.paid_amount, invoice.status, order.payment_status) from the
        # payment rows.
        #
        # The old inline version read the paid total on an UNLOCKED invoice,
        # so two operators recording the final payment at the same moment both
        # saw paid=0, both passed the overpayment guard, and both inserted --
        # leaving twice the invoice total in `payments` while paid_amount
        # showed the correct figure. profits.py reads payments, so revenue
        # doubled on that sale with nothing to indicate why.
        result = await record_payment_svc(
            session,
            invoice_id=invoice_id,
            amount=amount,
            payment_method=payment_method,
            reference=reference,
            notes=notes,
            payment_date=payment_date,
        )
        new_total_paid = float(result["total_paid"])
        new_balance = float(result["balance"])

        inv = (await session.execute(
            select(Invoice).where(Invoice.id == invoice_id))).scalars().first()

        await session.commit()

        # Fire payment received notification (non-blocking)
        try:
            customer_name = "Customer"
            order_number = getattr(inv, 'invoice_number', None) or str(inv.id)
            if inv.sales_order_id:
                so_res = await session.execute(
                    select(SalesOrder).where(SalesOrder.id == inv.sales_order_id)
                )
                so = so_res.scalars().first()
                if so:
                    order_number = so.order_number or order_number
                    if so.customer_id:
                        cust_res = await session.execute(
                            select(Customer).where(Customer.id == so.customer_id)
                        )
                        cust = cust_res.scalars().first()
                        if cust and cust.name:
                            customer_name = cust.name
            fire_notification(notify_payment_received(
                order_number=order_number,
                amount=float(amount),
                customer_name=customer_name,
            ))
        except Exception as _notif_err:
            print(f"[payment_tracking] notification dispatch error: {_notif_err}")

        return {
            "message": f"Payment of NGN {amount:,.2f} recorded successfully",
            "payment": {
                "id": str(payment.id),
                "amount": amount,
                "payment_date": payment_date.isoformat(),
                "payment_method": payment_method,
                "reference": reference,
            },
            "invoice_summary": {
                "total_amount": total_amount,
                "total_paid": new_total_paid,
                "balance": max(new_balance, 0),
                "status": inv.status,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=f"Error recording payment: {str(e)}")


# ─── DELETE PAYMENT ──────────────────────────────────────────────────────────
@router.delete('/payments/{payment_id}')
async def delete_payment(
    payment_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Delete a payment and recalculate invoice balance"""
    try:
        # Deletion recomputes the invoice from the payments that remain,
        # rather than subtracting the deleted amount from a cached total.
        result = await delete_payment_svc(session, payment_id=payment_id)
        await session.commit()
        return {
            "message": "Payment deleted and balances recalculated",
            "invoice_id": str(result["invoice_id"]),
            "total_paid": float(result["total_paid"]),
            "balance": float(result["balance"]),
            "status": result["status"],
        }
    except HTTPException:
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=f"Error deleting payment: {str(e)}")


# ─── HELPER: Check if legacy_debts table exists ─────────────────────────────
async def _legacy_debts_table_exists(session: AsyncSession) -> bool:
    try:
        check = await session.execute(text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'legacy_debts')"
        ))
        return check.scalar() or False
    except Exception:
        return False


# ─── DEBTORS DASHBOARD ──────────────────────────────────────────────────────
@router.get('/debtors')
async def get_debtors_dashboard(
    session: AsyncSession = Depends(get_session)
):
    """Every customer who owes anything, by the one shared definition.

    This used to sum INVOICES and merge previous debts filtered by their
    stored `status` flag. Invoices are created lazily here, so unpaid orders
    with no invoice row were missing entirely -- the same gap that made this
    screen disagree with the customer's own printed statement.
    """
    try:
        rows = await outstanding_all_customers(session)
        debtors = [{
            "customer_id": r["customer_id"],
            "customer_name": r["customer_name"],
            "phone": r["phone"],
            "email": r["email"],
            "address": r["address"],
            # Named for the old shape so the existing screen keeps working.
            "invoice_count": r["order_count"],
            "total_invoiced": float(r["total_billed"]),
            "total_paid": float(r["total_paid"]),
            "balance": float(r["total_balance"]),
            "orders_balance": float(r["orders_balance"]),
            "credited": float(r["orders_credited"]),
            "legacy_debt_count": r["legacy_count"],
            "legacy_debt_total": float(r["legacy_billed"]),
            "legacy_debt_paid": float(r["legacy_paid"]),
            "legacy_debt_balance": float(r["legacy_balance"]),
            "is_overdue": r["is_overdue"],
            "days_overdue": r["days_overdue"],
            "earliest_due_date": r["earliest_due"],
            "last_invoice_date": r["newest_date"],
            "oldest_days": r["oldest_days"],
        } for r in rows]

        return {
            "debtors": debtors,
            "total_debtors": len(debtors),
            "total_outstanding": sum(d["balance"] for d in debtors),
        }
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Error fetching debtors: {str(e)}")


@router.get('/debtors/{customer_id}')
async def get_customer_debt_detail(
    customer_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Full debt detail for a customer: all invoices, legacy debts, all payments, balances, timeline"""
    try:
        # Customer info
        cust_result = await session.execute(select(Customer).where(Customer.id == customer_id))
        cust = cust_result.scalars().first()
        if not cust:
            raise HTTPException(status_code=404, detail="Customer not found")

        # All invoices for this customer
        inv_sql = text("""
            SELECT i.id, i.invoice_number, i.sales_order_id, i.invoice_date, i.due_date,
                   i.total_amount, i.status, i.notes,
                   so.order_number, so.order_date,
                   COALESCE(SUM(p.amount), 0) as total_paid
            FROM invoices i
            LEFT JOIN sales_orders so ON so.id = i.sales_order_id
            LEFT JOIN payments p ON p.invoice_id = i.id
            WHERE i.customer_id = :customer_id AND i.status != 'cancelled'
            GROUP BY i.id, i.invoice_number, i.sales_order_id, i.invoice_date, i.due_date,
                     i.total_amount, i.status, i.notes, so.order_number, so.order_date
            ORDER BY i.invoice_date DESC
        """)
        inv_result = await session.execute(inv_sql, {"customer_id": str(customer_id)})
        invoices = []
        grand_total = 0
        grand_paid = 0

        for r in inv_result.fetchall():
            total = float(r.total_amount or 0)
            paid = float(r.total_paid or 0)
            balance = total - paid
            grand_total += total
            grand_paid += paid

            invoices.append({
                "id": str(r.id),
                "invoice_number": r.invoice_number,
                "order_number": r.order_number,
                "order_date": r.order_date.isoformat() if r.order_date else None,
                "invoice_date": r.invoice_date.isoformat() if r.invoice_date else None,
                "due_date": r.due_date.isoformat() if r.due_date else None,
                "total_amount": total,
                "paid_amount": paid,
                "total_paid": paid,
                "balance": max(balance, 0),
                "status": r.status,
                "is_overdue": r.due_date and r.due_date < datetime.now(timezone.utc) and balance > 0,
                "debt_type": "invoice",
            })

        # All payments by this customer (across all invoices)
        pay_sql = text("""
            SELECT p.id, p.invoice_id, p.payment_method, p.amount, p.payment_date, 
                   p.reference, p.notes, i.invoice_number
            FROM payments p
            JOIN invoices i ON i.id = p.invoice_id
            WHERE i.customer_id = :customer_id
            ORDER BY p.payment_date ASC
        """)
        pay_result = await session.execute(pay_sql, {"customer_id": str(customer_id)})
        payments = [
            {
                "id": str(r.id), "invoice_id": str(r.invoice_id),
                "invoice_number": r.invoice_number,
                "payment_method": r.payment_method, "amount": float(r.amount),
                "payment_date": r.payment_date.isoformat() if r.payment_date else None,
                "reference": r.reference, "notes": r.notes,
                "debt_type": "invoice",
            } for r in pay_result.fetchall()
        ]

        # Legacy debts for this customer
        legacy_debts = []
        legacy_payments = []
        has_legacy = await _legacy_debts_table_exists(session)
        if has_legacy:
            ld_sql = text("""
                SELECT ld.id, ld.debt_number, ld.description, ld.original_amount, ld.debt_date,
                       ld.due_date, ld.status, ld.notes,
                       COALESCE(SUM(ldp.amount), 0) as total_paid
                FROM legacy_debts ld
                LEFT JOIN legacy_debt_payments ldp ON ldp.legacy_debt_id = ld.id
                WHERE ld.customer_id = :customer_id
                GROUP BY ld.id, ld.debt_number, ld.description, ld.original_amount,
                         ld.debt_date, ld.due_date, ld.status, ld.notes
                ORDER BY ld.debt_date DESC
            """)
            ld_result = await session.execute(ld_sql, {"customer_id": str(customer_id)})

            for r in ld_result.fetchall():
                total = float(r.original_amount or 0)
                paid = float(r.total_paid or 0)
                balance = total - paid
                grand_total += total
                grand_paid += paid

                is_overdue = r.due_date and r.due_date < datetime.now(timezone.utc).date() and balance > 0.01

                legacy_debts.append({
                    "id": str(r.id),
                    "debt_number": r.debt_number,
                    "description": r.description,
                    "original_amount": total,
                    "total_amount": total,
                    "paid_amount": paid,
                    "total_paid": paid,
                    "balance": max(balance, 0),
                    "debt_date": r.debt_date.isoformat() if r.debt_date else None,
                    "due_date": r.due_date.isoformat() if r.due_date else None,
                    "status": r.status,
                    "notes": r.notes or '',
                    "is_overdue": bool(is_overdue),
                    "debt_type": "legacy",
                })

            # Legacy debt payments
            ldp_sql = text("""
                SELECT ldp.id, ldp.legacy_debt_id, ldp.amount, ldp.payment_method,
                       ldp.payment_date, ldp.reference, ldp.notes, ld.debt_number
                FROM legacy_debt_payments ldp
                JOIN legacy_debts ld ON ld.id = ldp.legacy_debt_id
                WHERE ld.customer_id = :customer_id
                ORDER BY ldp.payment_date ASC
            """)
            ldp_result = await session.execute(ldp_sql, {"customer_id": str(customer_id)})
            legacy_payments = [
                {
                    "id": str(r.id), "legacy_debt_id": str(r.legacy_debt_id),
                    "invoice_number": r.debt_number,
                    "payment_method": r.payment_method, "amount": float(r.amount),
                    "payment_date": r.payment_date.isoformat() if r.payment_date else None,
                    "reference": r.reference or '', "notes": r.notes or '',
                    "debt_type": "legacy",
                } for r in ldp_result.fetchall()
            ]

        grand_balance = grand_total - grand_paid

        # THE BALANCE. Asked of `customer_debt`, which owns the definition of
        # a debt in this system, so this screen and the statement printed on
        # the customer's invoice cannot disagree.
        #
        # They used to. This endpoint summed INVOICES, and invoices are
        # created lazily here -- an unpaid order has no invoice row until
        # somebody generates one. MALAKI PHARMARCY's invoice said 1,055,200
        # and this screen said 802,700; the difference was a single order
        # with no invoice row yet. The invoice-based figure also never
        # subtracted returned goods, so it chased customers for stock sitting
        # back in the warehouse.
        position = await outstanding_for_customer(
            session, customer_id=customer_id)

        # Merge all payments sorted by date
        all_payments = payments + legacy_payments
        all_payments.sort(key=lambda p: p.get("payment_date") or "")

        return {
            "customer": {
                "id": str(cust.id), "name": cust.name, "phone": cust.phone,
                "email": cust.email, "address": cust.address,
            },
            "summary": {
                # Lifetime history, from the documents actually raised. These
                # deliberately do NOT subtract to the balance below: an order
                # with no invoice yet is absent here but owed, and returned
                # goods reduce the balance without being a payment.
                "lifetime_billed": grand_total,
                "lifetime_paid": grand_paid,
                "invoice_count": len(invoices),
                "legacy_debt_count": len(legacy_debts),
                "payment_count": len(all_payments),

                # The balance, from the one definition.
                "total_balance": float(position["total_outstanding"]),
                "orders_balance": float(position["orders_outstanding"]),
                "previous_balance": float(position["legacy_outstanding"]),
                "unsettled_count": position["count"],
                "oldest_days": position["oldest_days"],
                "credit_limit": float(position["credit_limit"]),
                "credit_limit_exceeded": position["credit_limit_exceeded"],
            },
            # Every unsettled document, which sums EXACTLY to total_balance.
            # Orders with no invoice row appear here; nothing else shows them.
            "unsettled": position["items"],
            "aging": {k: float(v) for k, v in position["aging"].items()},
            "invoices": invoices,
            "legacy_debts": legacy_debts,
            "payments": all_payments,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching customer debt detail: {str(e)}")


# ─── WHATSAPP REMINDER MESSAGE GENERATOR ────────────────────────────────────
@router.get('/debtors/{customer_id}/reminder')
async def generate_reminder_message(
    customer_id: UUID,
    session: AsyncSession = Depends(get_session)
):
    """Generate a WhatsApp debt reminder message with full breakdown and item details - includes legacy debts"""
    try:
        import urllib.parse

        # Customer
        cust_result = await session.execute(select(Customer).where(Customer.id == customer_id))
        cust = cust_result.scalars().first()
        if not cust:
            raise HTTPException(status_code=404, detail="Customer not found")

        # Asked once, of the one definition. The guard below used to test an
        # invoice query, so a customer whose only debt was an order with no
        # invoice row yet was told "No outstanding debt" and never chased.
        position = await outstanding_for_customer(session, customer_id=customer_id)
        if not position["items"]:
            return {
                "message": "No outstanding debt for this customer.",
                "whatsapp_message": None,
                "whatsapp_url": None,
                "summary": None,
            }

        # ── Build a warm, professional, polite WhatsApp message ──
        #
        # Every document comes from `customer_debt`, the one definition of
        # what a customer owes. This used to run its own invoice-based query,
        # so a customer could be sent a reminder for LESS than the statement
        # printed on their own invoice -- an unpaid order has no invoice row
        # until somebody generates one. Being told two different figures by
        # the same supplier is how a conversation about money goes wrong.
        today = datetime.now(timezone.utc).date()

        lines = []
        lines.append(f"Good day {cust.name},")
        lines.append("")
        lines.append("We hope you are doing well! We truly value your partnership with *Bonnesante Medicals* and appreciate your continued patronage.")
        lines.append("")
        lines.append("We are writing to kindly bring to your attention the following outstanding balance(s) on your account. We understand that oversights happen, so this is just a gentle reminder to help keep your records up to date.")
        lines.append("")
        lines.append("*ACCOUNT STATEMENT - OUTSTANDING BALANCES*")
        lines.append("\u2501" * 31)

        grand_total = 0.0
        grand_paid = 0.0
        overdue_count = 0

        previous = [i for i in position["items"] if i["kind"] == "LEGACY"]
        orders = [i for i in position["items"] if i["kind"] == "ORDER"]

        if previous:
            lines.append("")
            lines.append("*PREVIOUS / OUTSTANDING DEBTS*")
            lines.append("\u2500" * 29)

        for it in previous:
            grand_total += it["original_amount"]
            grand_paid += it["paid_amount"]
            overdue = it["due_date"] and it["due_date"][:10] < today.isoformat()
            if overdue:
                overdue_count += 1

            lines.append("")
            lines.append(f"Previous Debt: *{it['reference']}*")
            if it["description"]:
                lines.append(f"Description: {it['description']}")
            lines.append(f"Date: {it['date'][:10] if it['date'] else 'N/A'}")
            if it["due_date"]:
                lines.append(f"Due Date: {it['due_date'][:10]}")
            if overdue and it["age_days"] is not None:
                lines.append(f"Status: Overdue by {it['age_days']} day(s)")
            lines.append(f"Original Amount: NGN {it['original_amount']:,.2f}")
            if it["paid_amount"] > 0:
                lines.append(f"Amount Paid (Thank you!): NGN {it['paid_amount']:,.2f}")
            lines.append(f"*Outstanding Balance: NGN {it['balance']:,.2f}*")
            lines.append("\u2500" * 27)

        if orders:
            lines.append("")
            lines.append("*ORDERS SUPPLIED*")
            lines.append("\u2500" * 29)

        for it in orders:
            grand_total += it["original_amount"]
            grand_paid += it["paid_amount"]
            overdue = it["due_date"] and it["due_date"][:10] < today.isoformat()
            if overdue:
                overdue_count += 1

            lines.append("")
            # The invoice number where one has been raised, the order number
            # where it has not. Quoting a blank reference invites the reply
            # "which invoice?" and stalls the collection for a week.
            if it["invoice_number"]:
                lines.append(f"Invoice: *{it['invoice_number']}*")
                lines.append(f"Order Ref: {it['reference']}")
            else:
                lines.append(f"Order: *{it['reference']}*")
            lines.append(f"Date: {it['date'][:10] if it['date'] else 'N/A'}")
            if it["due_date"]:
                lines.append(f"Due Date: {it['due_date'][:10]}")
            if overdue and it["age_days"] is not None:
                lines.append(f"Status: Overdue by {it['age_days']} day(s)")

            if it["lines"]:
                lines.append("Items supplied:")
                for item in it["lines"]:
                    qty = item["quantity"]
                    qty = int(qty) if float(qty) == int(float(qty)) else float(qty)
                    lines.append(
                        f"  - {item['product_name']} x{qty} @ NGN "
                        f"{item['unit_price']:,.2f} = NGN {item['line_total']:,.2f}")

            lines.append(f"Order Total: NGN {it['original_amount']:,.2f}")
            if it["paid_amount"] > 0:
                lines.append(f"Amount Paid (Thank you!): NGN {it['paid_amount']:,.2f}")
            # Returned goods are shown as their own line. A customer who sent
            # stock back and sees only a smaller balance assumes a payment
            # they do not remember making, and rings up to query it.
            if it.get("credited_amount"):
                lines.append(
                    f"Less goods returned: NGN {it['credited_amount']:,.2f}")
            lines.append(f"*Outstanding Balance: NGN {it['balance']:,.2f}*")
            lines.append("\u2500" * 27)

        grand_balance = float(position["total_outstanding"])
        lines.append("")
        lines.append(f"*TOTAL OUTSTANDING BALANCE: NGN {grand_balance:,.2f}*")
        if grand_paid > 0:
            lines.append(f"(We acknowledge your previous payments totalling NGN {grand_paid:,.2f} - thank you!)")
        lines.append("")

        if overdue_count > 0:
            lines.append(f"We noticed {overdue_count} item(s) {'is' if overdue_count == 1 else 'are'} past the due date. We would be grateful if you could kindly arrange payment at your earliest convenience to keep your account in good standing.")
            lines.append("")

        lines.append("For your convenience, payment can be made to any of the following accounts:")
        lines.append("")
        lines.append("*Moniepoint Microfinance Bank*")
        lines.append("Account Name: Bonnesante Medicals")
        lines.append("Account Number: 8259518195")
        lines.append("")
        lines.append("*Access Bank Nigeria*")
        lines.append("Account Name: Bonnesante Medicals")
        lines.append("Account Number: 1379643548")
        lines.append("")
        lines.append("Please kindly include the invoice/debt reference number as your payment reference so we can update your account promptly.")
        lines.append("")
        lines.append("After making payment, kindly send evidence of payment via WhatsApp to: *+234 702 575 5406*")
        lines.append("")
        lines.append("If you have already made this payment, please disregard this message and accept our sincere apologies for any inconvenience. We would also appreciate it if you could share the payment receipt so we can reconcile your account.")
        lines.append("")
        lines.append("Should you have any questions or need to discuss a payment arrangement, please do not hesitate to reach out. We are always happy to assist!")
        lines.append("")
        lines.append("Thank you so much for your continued trust and patronage. We look forward to serving you again soon!")
        lines.append("")
        lines.append("Warm regards,")
        lines.append("*Bonnesante Medicals*")
        lines.append("Tel: +234 707 679 3866 | +234 901 283 5413")

        message_text = "\n".join(lines)

        # Generate WhatsApp URL
        phone = cust.phone
        whatsapp_url = None
        if phone:
            clean_phone = phone.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
            if clean_phone.startswith("0"):
                clean_phone = "234" + clean_phone[1:]
            elif not clean_phone.startswith("+") and not clean_phone.startswith("234"):
                clean_phone = "234" + clean_phone
            clean_phone = clean_phone.replace("+", "")
            encoded_msg = urllib.parse.quote(message_text)
            whatsapp_url = f"https://wa.me/{clean_phone}?text={encoded_msg}"

        return {
            "customer_name": cust.name,
            "customer_phone": cust.phone,
            "total_balance": grand_balance,
            "invoice_count": len(orders),
            "legacy_debt_count": len(previous),
            "message": message_text,
            "whatsapp_message": message_text,
            "whatsapp_url": whatsapp_url,
            "summary": {
                "total_invoiced": grand_total,
                "total_paid": grand_paid,
                "outstanding_balance": grand_balance,
                "overdue_invoices": overdue_count,
                "total_invoices": position["count"],
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating reminder: {str(e)}")


# ─── OVERDUE REMINDERS (auto-generated for invoices 14+ days old) ────────────
@router.get('/reminders')
async def get_overdue_reminders(
    session: AsyncSession = Depends(get_session)
):
    """Get all customers with overdue invoices (due date passed) for reminder sending"""
    try:
        sql = text("""
            SELECT 
                c.id as customer_id, c.name as customer_name, c.phone, c.email,
                COUNT(DISTINCT i.id) as overdue_invoices,
                COALESCE(SUM(i.total_amount), 0) as total_invoiced,
                COALESCE(SUM(
                    (SELECT COALESCE(SUM(p.amount), 0) FROM payments p WHERE p.invoice_id = i.id)
                ), 0) as total_paid,
                MIN(i.due_date) as earliest_due_date
            FROM customers c
            JOIN invoices i ON i.customer_id = c.id
            WHERE i.status NOT IN ('cancelled', 'paid')
              AND i.due_date < NOW()
              AND (i.total_amount - COALESCE(
                  (SELECT COALESCE(SUM(p.amount), 0) FROM payments p WHERE p.invoice_id = i.id)
              , 0)) > 0.01
            GROUP BY c.id, c.name, c.phone, c.email
            ORDER BY (COALESCE(SUM(i.total_amount), 0) - COALESCE(SUM(
                (SELECT COALESCE(SUM(p.amount), 0) FROM payments p WHERE p.invoice_id = i.id)
            ), 0)) DESC
        """)
        result = await session.execute(sql)
        rows = result.fetchall()

        reminders = []
        for r in rows:
            total = float(r.total_invoiced or 0)
            paid = float(r.total_paid or 0)
            balance = total - paid
            days_overdue = (datetime.now(timezone.utc) - r.earliest_due_date).days if r.earliest_due_date else 0

            reminders.append({
                "customer_id": str(r.customer_id),
                "customer_name": r.customer_name,
                "phone": r.phone,
                "email": r.email,
                "overdue_invoices": r.overdue_invoices,
                "total_invoiced": total,
                "total_paid": paid,
                "balance": balance,
                "days_overdue": max(days_overdue, 0),
            })

        return {"reminders": reminders, "total": len(reminders)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching reminders: {str(e)}")


# ─── PAYMENT RECONCILIATION SUMMARY ─────────────────────────────────────────
@router.get('/reconciliation')
async def payment_reconciliation(
    session: AsyncSession = Depends(get_session)
):
    """Overall payment reconciliation summary (includes legacy debts)"""
    try:
        sql = text("""
            SELECT
                COUNT(DISTINCT i.id) as total_invoices,
                COALESCE(SUM(DISTINCT i.total_amount), 0) as grand_total_invoiced,
                (SELECT COALESCE(SUM(p.amount), 0) FROM payments p 
                 JOIN invoices inv ON inv.id = p.invoice_id WHERE inv.status != 'cancelled') as grand_total_paid,
                COUNT(DISTINCT CASE WHEN i.status = 'paid' THEN i.id END) as fully_paid_invoices,
                COUNT(DISTINCT CASE WHEN i.status = 'partial' THEN i.id END) as partially_paid_invoices,
                COUNT(DISTINCT CASE WHEN i.status = 'pending' THEN i.id END) as unpaid_invoices,
                COUNT(DISTINCT CASE WHEN i.status NOT IN ('cancelled', 'paid') 
                    AND i.due_date < NOW() THEN i.id END) as overdue_invoices
            FROM invoices i
            WHERE i.status != 'cancelled'
        """)
        result = await session.execute(sql)
        r = result.fetchone()

        total_invoiced = float(r.grand_total_invoiced or 0)
        total_paid = float(r.grand_total_paid or 0)

        # Add legacy debts to the reconciliation
        legacy_total = 0
        legacy_paid = 0
        legacy_count = 0
        has_legacy = await _legacy_debts_table_exists(session)
        if has_legacy:
            ld_sql = text("""
                SELECT 
                    COUNT(*) as ld_count,
                    COALESCE(SUM(original_amount), 0) as ld_total,
                    COALESCE(SUM(paid_amount), 0) as ld_paid
                FROM legacy_debts
            """)
            ld_result = await session.execute(ld_sql)
            ld_r = ld_result.fetchone()
            legacy_count = ld_r.ld_count or 0
            legacy_total = float(ld_r.ld_total or 0)
            legacy_paid = float(ld_r.ld_paid or 0)

        combined_invoiced = total_invoiced + legacy_total
        combined_paid = total_paid + legacy_paid

        return {
            "total_invoices": (r.total_invoices or 0) + legacy_count,
            "total_invoiced": combined_invoiced,
            "total_paid": combined_paid,
            "total_outstanding": combined_invoiced - combined_paid,
            "fully_paid": r.fully_paid_invoices or 0,
            "partially_paid": r.partially_paid_invoices or 0,
            "unpaid": r.unpaid_invoices or 0,
            "overdue": r.overdue_invoices or 0,
            "collection_rate": round((combined_paid / combined_invoiced * 100) if combined_invoiced > 0 else 0, 1),
            "legacy_debts": legacy_count,
            "legacy_total": legacy_total,
            "legacy_paid": legacy_paid,
            "legacy_balance": legacy_total - legacy_paid,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching reconciliation: {str(e)}")


# ─── RECONCILIATION: are the derived caches in step with the payment rows? ───
@router.get('/reconciliation/audit')
async def revenue_reconciliation_audit(
    session: AsyncSession = Depends(get_session)
):
    """Report every place the derived money values disagree with `payments`.

    `payments` rows are the single source of truth for cash received;
    invoices.paid_amount and sales_orders.payment_status are caches derived
    from them. Anything reported here is historical drift created before that
    rule was enforced -- most likely orders settled through the old
    sales.py mark-paid path, which wrote no Payment row at all.

    Run this before trusting any financial report, and before the accounting
    module posts journals: a general ledger built on rows that do not
    reconcile produces a trial balance that cannot be explained.
    """
    report = await reconciliation_report(session)
    report["healthy"] = (report["drifted_count"] == 0
                         and report["orphan_count"] == 0)
    report["summary"] = (
        "All invoices reconcile with their payment rows."
        if report["healthy"] else
        f"{report['drifted_count']} invoice(s) have a cached paid_amount that "
        f"disagrees with their payments, and {report['orphan_count']} order(s) "
        f"are flagged paid/partial with no invoice "
        f"(₦{report['unrecognised_revenue']:,.2f} of revenue no profit report "
        f"has ever seen)."
    )
    return report
