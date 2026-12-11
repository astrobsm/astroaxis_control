"""Approving a run, issuing the materials, and recording what was really used.

THE ARITHMETIC THAT MATTERS
===========================
Every movement here is a DIFFERENCE, never a total. Three places could each
deduct the full quantity by accident, and each would quietly empty a store:

    approve        deducts min(required, available)  -> deducted_quantity
    top up         deducts required - deducted_quantity
    record actuals deducts actual - deducted_quantity (or returns the excess)

`deducted_quantity` is the running total of what has actually left stock for
this run. Nothing reads `quantity_required` to decide how much to move.

WHY A SHORT RUN IS APPROVED AT ALL
==================================
Refusing approval because a drum is late stops the paperwork, not the
factory. Production gets made anyway and the system finds out afterwards, or
not at all. So a run may be approved with a reason, whatever is in the store
is issued, and the rest is owed and visible until it arrives.

The reason is required by a CHECK, not by politeness: an override nobody has
to justify is an override nobody can question, and this one commits the
company to buying materials.

ACTUALS ARE WHAT THE BATCH REALLY TOOK
======================================
A recipe says 159.309 kg of paraffin. The operator poured 162. Both numbers
matter: the first is what was costed, the second is what left the store, and
the variance between them is the thing a production manager actually wants
to see. Recording actuals moves stock by the difference and records why.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import batches
from app.services import messaging as msg
from app.services.inventory import apply_stock_movement


def _as_date(value):
    """A date from whatever the caller sent.

    The API hands these over as ISO strings and the service compares them
    against real dates. Comparing a string to a date does not raise in
    Python -- it just orders them wrongly -- so the coercion happens here,
    once, rather than being assumed at each comparison.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _money(value) -> Decimal:
    return Decimal(str(value or 0))


def _actor_name(actor) -> Optional[str]:
    if actor is None:
        return None
    return (getattr(actor, "full_name", None)
            or getattr(actor, "username", None))


def _actor_id(actor) -> Optional[str]:
    return str(actor.id) if actor is not None else None


async def _event(session: AsyncSession, *, order_id, event: str,
                 detail: Optional[str] = None, reason: Optional[str] = None,
                 raw_material_id=None, quantity=None, actor=None) -> None:
    await session.execute(
        text("""INSERT INTO production_order_events
                    (production_order_id, event, detail, reason,
                     raw_material_id, quantity, actor_id, actor_name)
                VALUES (:o, :e, :d, :r, :rm, :q, :ai, :an)"""),
        {"o": str(order_id), "e": event, "d": detail, "r": reason,
         "rm": str(raw_material_id) if raw_material_id else None,
         "q": quantity, "ai": _actor_id(actor), "an": _actor_name(actor)})


async def _next_order_number(session: AsyncSession) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m")
    return f"PR-{stamp}-{uuid.uuid4().hex[:6].upper()}"


async def _available(session: AsyncSession, *, warehouse_id, raw_material_id
                     ) -> Decimal:
    """Stock this run can actually have: on hand, less what is reserved."""
    row = (await session.execute(
        text("""SELECT current_stock, COALESCE(reserved_stock, 0) AS reserved
                  FROM stock_levels
                 WHERE warehouse_id = :w AND raw_material_id = :r
                 FOR UPDATE"""),
        {"w": str(warehouse_id), "r": str(raw_material_id)})).mappings().first()
    if row is None:
        return Decimal("0")
    return _money(row["current_stock"]) - _money(row["reserved"])


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------

async def _batch_number(session: AsyncSession, *, sku: str) -> str:
    """SKU, date, and a per-day sequence: HWG-CTN-261010-01.

    Readable off a carton, sortable, and it says on sight which product and
    which day. A random string would be unique and useless to the person
    holding the goods during a recall.
    """
    stamp = datetime.now(timezone.utc).strftime("%y%m%d")
    prefix = (sku or "BATCH").strip().upper() + "-" + stamp
    used = (await session.execute(
        text("SELECT count(*) FROM product_batches "
             " WHERE batch_number LIKE :p"),
        {"p": prefix + "-%"})).scalar() or 0
    return "%s-%02d" % (prefix, used + 1)


async def _plan(session: AsyncSession, *, product_id: UUID, quantity,
                warehouse_id: UUID):
    """What the run needs, costed from the BOM as it stands right now."""
    bom_id = (await session.execute(
        text("SELECT id FROM boms WHERE product_id = :p"),
        {"p": str(product_id)})).scalar()
    if not bom_id:
        raise HTTPException(status_code=404,
                            detail="No BOM defined for this product.")

    product = (await session.execute(
        text("SELECT id, name, sku FROM products WHERE id = :p"),
        {"p": str(product_id)})).mappings().first()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found.")

    warehouse = (await session.execute(
        text("SELECT id, name FROM warehouses WHERE id = :w"),
        {"w": str(warehouse_id)})).mappings().first()
    if warehouse is None:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    lines = (await session.execute(
        text("""SELECT l.raw_material_id, l.qty_per_unit,
                       rm.name, rm.unit, rm.unit_cost
                  FROM bom_lines l
                  JOIN raw_materials rm ON rm.id = l.raw_material_id
                 WHERE l.bom_id = :b"""),
        {"b": str(bom_id)})).mappings().all()
    if not lines:
        raise HTTPException(
            status_code=400,
            detail="That BOM has no lines, so nothing can be issued.")

    qty = Decimal(str(quantity))
    plan, total_cost = [], Decimal("0")
    for line in lines:
        required = qty * _money(line["qty_per_unit"])
        total_cost += required * _money(line["unit_cost"])
        plan.append({**dict(line), "required": required})
    return product, warehouse, plan, total_cost


async def create_order(
    session: AsyncSession, *, product_id: UUID, quantity: float,
    warehouse_id: UUID, actor=None, notes: Optional[str] = None,
    expiry_date=None,
) -> dict:
    """Open a production order. Issues a batch number; moves no stock.

    A DRAFT exists so the requirement sheet can be printed, carried to the
    store and argued about before a drum is opened. The old console
    calculated into thin air: close the tab and the figures were gone, and
    nothing tied the paper in somebody's hand to anything the system knew
    about.
    """
    if quantity is None or float(quantity) <= 0:
        raise HTTPException(status_code=400,
                            detail="Quantity must be greater than zero.")

    product, warehouse, plan, total_cost = await _plan(
        session, product_id=product_id, quantity=quantity,
        warehouse_id=warehouse_id)

    order_id = uuid.uuid4()
    number = await _next_order_number(session)

    # The batch number goes on the paperwork the operator carries and on the
    # goods as they are made. Issuing it only at output would leave the floor
    # inventing its own numbering, which is how a recall becomes untraceable.
    if expiry_date is None:
        months = int(await msg.get_setting(
            session, "PRODUCT_SHELF_LIFE_MONTHS", 24) or 24)
        expiry_date = date.today() + timedelta(days=int(round(months * 30.44)))

    batch_number = await _batch_number(session, sku=product["sku"])
    batch = await batches.create_batch(
        session, product_id=product_id, batch_number=batch_number,
        manufactured_on=date.today(), expiry_date=expiry_date,
        origin="PRODUCTION", origin_reference=number,
        notes="Opened with production order " + number + ".", actor=actor)

    await session.execute(
        text("""INSERT INTO production_orders
                    (id, order_number, product_id, quantity_planned, status,
                     warehouse_id, output_warehouse_id, batch_id,
                     batch_number, expiry_date, total_material_cost, notes,
                     created_by, created_at)
                VALUES (:i, :n, :p, :q, 'draft', :w, :w, :bid, :bn, :exp,
                        :cost, :notes, :by, NOW())"""),
        {"i": str(order_id), "n": number, "p": str(product_id),
         "q": float(quantity), "w": str(warehouse_id),
         "bid": batch["id"], "bn": batch_number, "exp": expiry_date,
         "cost": float(total_cost), "notes": notes, "by": _actor_id(actor)})

    for item in plan:
        await session.execute(
            text("""INSERT INTO production_order_materials
                        (id, production_order_id, raw_material_id,
                         quantity_required, deducted_quantity,
                         shortage_at_approval, qty_per_unit, unit, unit_cost,
                         warehouse_id)
                    VALUES (gen_random_uuid(), :o, :r, :req, 0, 0,
                            :qpu, :u, :cost, :w)"""),
            {"o": str(order_id), "r": str(item["raw_material_id"]),
             "req": float(item["required"]),
             "qpu": float(_money(item["qty_per_unit"])), "u": item["unit"],
             "cost": float(_money(item["unit_cost"])),
             "w": str(warehouse_id)})

    await _event(session, order_id=order_id, event="CREATED", actor=actor,
                 detail=("%s units of %s from %s. Nothing issued yet."
                         % (quantity, product["name"], warehouse["name"])))
    await _event(session, order_id=order_id, event="BATCH_ISSUED",
                 actor=actor, detail="Batch " + batch_number + ".")

    return {
        "production_order_id": str(order_id),
        "order_number": number,
        "batch_number": batch_number,
        "product_name": product["name"],
        "quantity": float(quantity),
        "warehouse": warehouse["name"],
        "status": "draft",
        "expiry_date": str(expiry_date),
        "total_material_cost": float(total_cost),
        "detail": (number + " created with batch " + batch_number
                   + ". Nothing has been taken from the store yet -- print "
                     "the requirement sheet, then approve when you are ready "
                     "to issue."),
    }


# ---------------------------------------------------------------------------
# Approving
# ---------------------------------------------------------------------------

async def approve_order(
    session: AsyncSession, *, order_id: UUID, actor=None,
    reason: Optional[str] = None,
) -> dict:
    """Issue materials against an order that already exists.

    Works off the snapshot taken at creation, not off the BOM: the order was
    costed when it was opened, and a recipe edited in between must not
    silently change what this run is issued.
    """
    order = (await session.execute(
        text("""SELECT o.id, o.order_number, o.status, o.warehouse_id,
                       o.quantity_planned, o.batch_number,
                       p.name AS product_name
                  FROM production_orders o
                  JOIN products p ON p.id = o.product_id
                 WHERE o.id = :i FOR UPDATE OF o"""),
        {"i": str(order_id)})).mappings().first()
    if order is None:
        raise HTTPException(status_code=404,
                            detail="Production order not found.")
    if (order["status"] or "").upper() not in ("DRAFT", "PLANNED"):
        raise HTTPException(
            status_code=400,
            detail=order["order_number"] + " is already " + str(order["status"]) + ".")

    lines = (await session.execute(
        text("""SELECT m.raw_material_id, m.quantity_required, m.unit_cost,
                       rm.name, rm.unit
                  FROM production_order_materials m
                  JOIN raw_materials rm ON rm.id = m.raw_material_id
                 WHERE m.production_order_id = :o"""),
        {"o": str(order_id)})).mappings().all()

    plan, shortages = [], []
    for line in lines:
        required = _money(line["quantity_required"])
        available = await _available(
            session, warehouse_id=order["warehouse_id"],
            raw_material_id=line["raw_material_id"])
        issue = min(required, max(Decimal("0"), available))
        short = required - issue
        plan.append({**dict(line), "required": required, "issue": issue,
                     "short": short})
        if short > 0:
            shortages.append({
                "raw_material_name": line["name"],
                "required": float(required),
                "available": float(max(Decimal("0"), available)),
                "shortage": float(short)})

    if shortages:
        allowed = await msg.get_setting(
            session, "PRODUCTION_ALLOW_SHORT_APPROVAL", True)
        if not allowed:
            raise HTTPException(status_code=400, detail={
                "error": "Insufficient stock for production",
                "shortages": shortages})
        if len((reason or "").strip()) < 5:
            raise HTTPException(status_code=400, detail={
                "error": "Insufficient stock for production",
                "needs_reason": True,
                "shortages": shortages,
                "message": ("This run can still be approved, but a reason is "
                            "required because stock is short. Say why, and "
                            "what is available will be issued now.")})

    issued_any = False
    for item in plan:
        if item["issue"] > 0:
            issued_any = True
            await apply_stock_movement(
                session, warehouse_id=order["warehouse_id"],
                raw_material_id=item["raw_material_id"],
                movement_type="PRODUCTION_OUT", quantity=item["issue"],
                unit_cost=_money(item["unit_cost"]),
                reference=(str(order["order_number"]) + ": "
                           + str(order["quantity_planned"]) + " units of "
                           + str(order["product_name"])),
                created_by=(actor.id if actor is not None else None))
        await session.execute(
            text("""UPDATE production_order_materials
                       SET deducted_quantity = :d, shortage_at_approval = :s
                     WHERE production_order_id = :o
                       AND raw_material_id = :r"""),
            {"d": float(item["issue"]), "s": float(item["short"]),
             "o": str(order_id), "r": str(item["raw_material_id"])})

    short_approval = bool(shortages)
    await session.execute(
        text("""UPDATE production_orders
                   SET status = 'approved', approved_by = :by,
                       approved_by_name = :byn, approved_at = NOW(),
                       approved_with_shortage = :short, approval_reason = :r,
                       materials_deducted_at =
                           CASE WHEN :short THEN NULL ELSE NOW() END
                 WHERE id = :i"""),
        {"by": _actor_id(actor), "byn": _actor_name(actor),
         "short": short_approval, "r": (reason or "").strip() or None,
         "i": str(order_id)})

    await _event(
        session, order_id=order_id,
        event="APPROVED_SHORT" if short_approval else "APPROVED",
        actor=actor, reason=(reason or "").strip() or None,
        detail=(str(len(shortages)) + " material(s) short; what was "
                "available has been issued." if shortages
                else "All materials issued."))
    if issued_any:
        await _event(
            session, order_id=order_id,
            event="PARTIALLY_DEDUCTED" if shortages else "DEDUCTED",
            actor=actor,
            detail=("Issued what the store could supply."
                    if shortages else "All materials issued."))

    return {
        "production_order_id": str(order_id),
        "order_number": order["order_number"],
        "batch_number": order["batch_number"],
        "product_name": order["product_name"],
        "quantity": float(order["quantity_planned"]),
        "approved_with_shortage": short_approval,
        "shortages": shortages,
        "detail": (
            str(order["order_number"]) + " approved. Everything the store "
            "had has been issued; " + str(len(shortages)) + " material(s) "
            "are still owed and will be deducted when stock arrives."
            if short_approval else
            str(order["order_number"]) + " approved and all materials issued."),
    }


async def approve(
    session: AsyncSession, *, product_id: UUID, quantity: float,
    warehouse_id: UUID, actor=None, reason: Optional[str] = None,
    notes: Optional[str] = None,
) -> dict:
    """Open an order and approve it in one step.

    Kept because the production console still works this way. The two halves
    are separate functions so the newer flow -- create, print, argue, then
    approve -- uses the same code rather than a parallel copy.
    """
    created = await create_order(
        session, product_id=product_id, quantity=quantity,
        warehouse_id=warehouse_id, actor=actor, notes=notes)
    approved = await approve_order(
        session, order_id=UUID(created["production_order_id"]),
        actor=actor, reason=reason)
    merged = dict(created)
    merged.update(approved)
    merged["total_material_cost"] = created["total_material_cost"]
    return merged


# ---------------------------------------------------------------------------
# Issuing the rest
# ---------------------------------------------------------------------------

async def outstanding(session: AsyncSession, *,
                      order_id: Optional[UUID] = None) -> list:
    """Runs that are approved but still owed materials."""
    where = "o.approved_at IS NOT NULL AND o.materials_deducted_at IS NULL"
    params = {}
    if order_id:
        where += " AND o.id = :i"
        params["i"] = str(order_id)

    rows = (await session.execute(
        text(f"""
            SELECT o.id, o.order_number, o.quantity_planned, o.approval_reason,
                   o.approved_at, o.approved_by_name,
                   p.name AS product_name, w.name AS warehouse_name,
                   m.raw_material_id, rm.name AS material, rm.unit,
                   m.quantity_required, m.deducted_quantity,
                   (m.quantity_required - m.deducted_quantity) AS still_owed,
                   COALESCE(sl.current_stock, 0)
                     - COALESCE(sl.reserved_stock, 0) AS available_now
              FROM production_orders o
              JOIN products p ON p.id = o.product_id
         LEFT JOIN warehouses w ON w.id = o.warehouse_id
              JOIN production_order_materials m
                     ON m.production_order_id = o.id
              JOIN raw_materials rm ON rm.id = m.raw_material_id
         LEFT JOIN stock_levels sl
                     ON sl.warehouse_id = o.warehouse_id
                    AND sl.raw_material_id = m.raw_material_id
             WHERE {where}
               AND m.deducted_quantity < m.quantity_required
          ORDER BY o.approved_at, rm.name"""), params)).mappings().all()

    runs = {}
    for r in rows:
        run = runs.setdefault(str(r["id"]), {
            "production_order_id": str(r["id"]),
            "order_number": r["order_number"],
            "product_name": r["product_name"],
            "warehouse_name": r["warehouse_name"],
            "quantity": float(r["quantity_planned"]),
            "approved_at": r["approved_at"],
            "approved_by": r["approved_by_name"],
            "approval_reason": r["approval_reason"],
            "owed": [],
        })
        owed = _money(r["still_owed"])
        available = _money(r["available_now"])
        run["owed"].append({
            "raw_material_id": str(r["raw_material_id"]),
            "material": r["material"],
            "unit": r["unit"],
            "still_owed": float(owed),
            "available_now": float(max(Decimal("0"), available)),
            "can_issue_now": float(min(owed, max(Decimal("0"), available))),
        })

    for run in runs.values():
        run["fully_issuable"] = all(
            o["can_issue_now"] >= o["still_owed"] for o in run["owed"])
    return list(runs.values())


async def top_up(session: AsyncSession, *, order_id: UUID, actor=None) -> dict:
    """Issue whatever is owed and now in stock.

    Deducts `required - already deducted`, never the full requirement. This
    is the call that runs after a delivery arrives.
    """
    order = (await session.execute(
        text("""SELECT o.id, o.order_number, o.warehouse_id,
                       o.materials_deducted_at, p.name AS product_name,
                       o.quantity_planned
                  FROM production_orders o
                  JOIN products p ON p.id = o.product_id
                 WHERE o.id = :i FOR UPDATE OF o"""),
        {"i": str(order_id)})).mappings().first()
    if order is None:
        raise HTTPException(status_code=404, detail="Production run not found.")
    if order["materials_deducted_at"] is not None:
        return {"issued": [], "still_owed": [],
                "detail": "Everything for this run has already been issued."}

    lines = (await session.execute(
        text("""SELECT m.raw_material_id, m.quantity_required,
                       m.deducted_quantity, m.unit_cost, rm.name, rm.unit
                  FROM production_order_materials m
                  JOIN raw_materials rm ON rm.id = m.raw_material_id
                 WHERE m.production_order_id = :o
                   AND m.deducted_quantity < m.quantity_required"""),
        {"o": str(order_id)})).mappings().all()

    issued, still_owed = [], []
    for line in lines:
        owed = _money(line["quantity_required"]) - _money(line["deducted_quantity"])
        available = await _available(
            session, warehouse_id=order["warehouse_id"],
            raw_material_id=line["raw_material_id"])
        take = min(owed, max(Decimal("0"), available))

        if take > 0:
            await apply_stock_movement(
                session, warehouse_id=order["warehouse_id"],
                raw_material_id=line["raw_material_id"],
                movement_type="PRODUCTION_OUT", quantity=take,
                unit_cost=_money(line["unit_cost"]),
                reference=f"{order['order_number']}: outstanding materials",
                created_by=(actor.id if actor is not None else None))
            await session.execute(
                text("""UPDATE production_order_materials
                           SET deducted_quantity = deducted_quantity + :q
                         WHERE production_order_id = :o
                           AND raw_material_id = :r"""),
                {"q": float(take), "o": str(order_id),
                 "r": str(line["raw_material_id"])})
            issued.append({"material": line["name"], "unit": line["unit"],
                           "quantity": float(take)})

        if owed - take > 0:
            still_owed.append({"material": line["name"], "unit": line["unit"],
                               "quantity": float(owed - take)})

    remaining = (await session.execute(
        text("""SELECT count(*) FROM production_order_materials
                 WHERE production_order_id = :o
                   AND deducted_quantity < quantity_required"""),
        {"o": str(order_id)})).scalar()

    if remaining == 0:
        await session.execute(
            text("UPDATE production_orders SET materials_deducted_at = NOW() "
                 " WHERE id = :i"), {"i": str(order_id)})

    if issued:
        await _event(session, order_id=order_id, event="TOPPED_UP",
                     actor=actor,
                     detail=f"Issued {len(issued)} outstanding material(s).")

    return {
        "issued": issued, "still_owed": still_owed,
        "fully_issued": remaining == 0,
        "detail": ("All outstanding materials have now been issued."
                   if remaining == 0 else
                   f"{len(issued)} issued; {len(still_owed)} still owed."),
    }


# ---------------------------------------------------------------------------
# What the batch really used
# ---------------------------------------------------------------------------

async def record_actuals(
    session: AsyncSession, *, order_id: UUID, actuals: dict,
    quantity_produced: Optional[float] = None, actor=None,
    note: Optional[str] = None,
) -> dict:
    """Record what was really added, and move stock by the difference.

    `actuals` maps raw_material_id -> quantity actually used.

    Stock moves by `actual - already deducted`. Deducting the actual in full
    would charge the store twice for everything already issued, which is the
    single most expensive mistake available in this module.
    """
    order = (await session.execute(
        text("""SELECT id, order_number, warehouse_id, approved_at
                  FROM production_orders WHERE id = :i FOR UPDATE"""),
        {"i": str(order_id)})).mappings().first()
    if order is None:
        raise HTTPException(status_code=404, detail="Production run not found.")
    # No approval check. Recording what was used IS the approval when nothing
    # has been issued yet -- see `first_issue` below. Demanding approval
    # first forced a plant that runs the batch and then writes it up to
    # perform a step that means nothing to them, and there was no button for
    # it on an order the older module created.

    lines = (await session.execute(
        text("""SELECT m.raw_material_id, m.quantity_required,
                       m.deducted_quantity, m.unit_cost, rm.name, rm.unit
                  FROM production_order_materials m
                  JOIN raw_materials rm ON rm.id = m.raw_material_id
                 WHERE m.production_order_id = :o"""),
        {"o": str(order_id)})).mappings().all()
    known = {str(l["raw_material_id"]): l for l in lines}

    # TWO WAYS TO RUN A PLANT, AND BOTH ARE HONEST
    # Either the store issues against a plan and the batch reconciles
    # afterwards, or the batch is run and written up and the deduction
    # happens then. The second is how a small plant actually works, and it
    # needs no separate approval step: `delta = actual - already_issued`, and
    # when nothing has been issued that IS the whole quantity.
    #
    # So this call doubles as the approval when it is the first thing to
    # touch stock. Saying so matters -- an operation that silently approves
    # an order is one nobody can predict.
    first_issue = all(_money(l["deducted_quantity"]) == 0 for l in lines)

    unknown = [k for k in actuals if str(k) not in known]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=(f"{len(unknown)} material(s) are not on this run. "
                    f"Add them to the BOM first, or correct the entry."))

    movements, variances = [], []
    for rm_id, line in known.items():
        if rm_id not in {str(k) for k in actuals}:
            continue
        actual = _money(actuals[rm_id] if rm_id in actuals
                        else actuals[UUID(rm_id)])
        if actual < 0:
            raise HTTPException(
                status_code=400,
                detail=f"{line['name']}: a negative quantity cannot have been used.")

        already = _money(line["deducted_quantity"])
        delta = actual - already

        if delta > 0:
            await apply_stock_movement(
                session, warehouse_id=order["warehouse_id"],
                raw_material_id=UUID(rm_id),
                movement_type="PRODUCTION_OUT", quantity=delta,
                unit_cost=_money(line["unit_cost"]),
                reference=f"{order['order_number']}: additional material used",
                created_by=(actor.id if actor is not None else None))
            movements.append({"material": line["name"], "direction": "out",
                              "quantity": float(delta)})
        elif delta < 0:
            # Less was used than was issued, so the remainder goes back. A
            # run that quietly keeps the difference is how a store develops
            # an unexplained surplus months later.
            # PRODUCTION_IN, not RETURN: RETURN is used here for finished
            # goods coming back from customers (38 rows, none of them a raw
            # material), and borrowing it would corrupt that reporting.
            # PRODUCTION_IN is the registered inbound counterpart of
            # PRODUCTION_OUT, and a row carrying a raw_material_id can only
            # mean material coming back off the floor.
            await apply_stock_movement(
                session, warehouse_id=order["warehouse_id"],
                raw_material_id=UUID(rm_id),
                movement_type="PRODUCTION_IN", quantity=abs(delta),
                unit_cost=_money(line["unit_cost"]),
                reference=f"{order['order_number']}: unused material returned",
                created_by=(actor.id if actor is not None else None))
            movements.append({"material": line["name"], "direction": "in",
                              "quantity": float(abs(delta))})

        await session.execute(
            text("""UPDATE production_order_materials
                       SET quantity_consumed = :a,
                           deducted_quantity = :a,
                           variance_note = COALESCE(:n, variance_note)
                     WHERE production_order_id = :o
                       AND raw_material_id = :r"""),
            {"a": float(actual), "n": note, "o": str(order_id), "r": rm_id})

        planned = _money(line["quantity_required"])
        variances.append({
            "material": line["name"], "unit": line["unit"],
            "planned": float(planned), "actual": float(actual),
            "variance": float(actual - planned),
            "variance_pct": (float((actual - planned) / planned * 100)
                             if planned else None),
        })

    # Status only moves to 'completed' once output is known. Recording what
    # went IN does not mean the run is finished -- the cartons have not been
    # counted yet, and a run marked complete disappears from the list before
    # anybody records what it made.
    approved_now = first_issue and order["approved_at"] is None
    await session.execute(
        text("""UPDATE production_orders
                   SET actuals_recorded_at = NOW(), actuals_recorded_by = :by,
                       quantity_produced = COALESCE(:qp, quantity_produced),
                       materials_deducted_at =
                           COALESCE(materials_deducted_at, NOW()),
                       approved_at = COALESCE(approved_at, NOW()),
                       approved_by = COALESCE(approved_by, :by),
                       approved_by_name = COALESCE(approved_by_name, :byn),
                       status = CASE WHEN output_recorded_at IS NOT NULL
                                     THEN 'completed' ELSE 'approved' END
                 WHERE id = :i"""),
        {"by": _actor_id(actor), "byn": _actor_name(actor),
         "qp": quantity_produced, "i": str(order_id)})

    if approved_now:
        await _event(
            session, order_id=order_id, event="APPROVED", actor=actor,
            detail=("Approved by recording actual usage: the quantities "
                    "entered were deducted from the store."))

    await _event(session, order_id=order_id, event="ACTUALS_RECORDED",
                 actor=actor, reason=note,
                 detail=f"Actual usage recorded for {len(variances)} material(s).")
    if movements:
        await _event(session, order_id=order_id, event="VARIANCE_POSTED",
                     actor=actor,
                     detail=(f"{len(movements)} stock adjustment(s) posted for "
                             f"the difference between planned and actual."))

    over = [v for v in variances if v["variance"] > 0]
    under = [v for v in variances if v["variance"] < 0]
    total_out = sum(m["quantity"] for m in movements if m["direction"] == "out")
    return {
        "order_number": order["order_number"],
        "variances": variances,
        "movements": movements,
        "approved_now": approved_now,
        "detail": (
            (f"Recorded and deducted. {len(variances)} material(s) came out "
             f"of the store at the quantities you entered, and "
             f"{order['order_number']} is now approved. "
             f"{len(over)} over the recipe, {len(under)} under.")
            if approved_now else
            (f"Recorded. {len(over)} material(s) over the recipe, "
             f"{len(under)} under. Stock has been adjusted by the difference "
             f"only — nothing was deducted twice.")),
    }


async def detail(session: AsyncSession, *, order_id: UUID) -> dict:
    """One run: what was planned, what was issued, what was used, and why."""
    order = (await session.execute(
        text("""SELECT o.*, p.name AS product_name, w.name AS warehouse_name
                  FROM production_orders o
                  JOIN products p ON p.id = o.product_id
             LEFT JOIN warehouses w ON w.id = o.warehouse_id
                 WHERE o.id = :i"""),
        {"i": str(order_id)})).mappings().first()
    if order is None:
        raise HTTPException(status_code=404, detail="Production run not found.")

    materials = (await session.execute(
        text("""SELECT rm.name AS material, m.unit, m.qty_per_unit,
                       m.quantity_required, m.deducted_quantity,
                       m.quantity_consumed, m.shortage_at_approval,
                       m.unit_cost, m.raw_material_id, m.variance_note,
                       (m.quantity_required - m.deducted_quantity) AS still_owed
                  FROM production_order_materials m
                  JOIN raw_materials rm ON rm.id = m.raw_material_id
                 WHERE m.production_order_id = :o
              ORDER BY m.quantity_required DESC"""),
        {"o": str(order_id)})).mappings().all()

    events = (await session.execute(
        text("""SELECT event, detail, reason, actor_name, created_at
                  FROM production_order_events
                 WHERE production_order_id = :o ORDER BY created_at"""),
        {"o": str(order_id)})).mappings().all()

    return {
        "order": dict(order) | {"id": str(order["id"])},
        "materials": [dict(m) | {"raw_material_id": str(m["raw_material_id"])}
                      for m in materials],
        "events": [dict(e) for e in events],
    }

# ---------------------------------------------------------------------------
# What came out
# ---------------------------------------------------------------------------

def performance(planned, good, damaged) -> dict:
    """Efficiency and loss, computed on read and never stored.

    Both are arithmetic over three numbers that ARE stored. A stored
    percentage is a copy of a fact that lives somewhere else, and the moment
    somebody corrects a damage figure the stored copy becomes a lie that
    still looks authoritative. Migration e0123456789d sets out the rule.

    Two different questions, deliberately kept apart:

      yield_efficiency  good / planned   -- did we get what we set out to make
      loss_percentage   damaged / made   -- of what we made, how much spoiled

    A run that makes 90 good and 10 damaged against a plan of 100 is 90%
    efficient and lost 10%. A run that makes 90 good and 0 damaged against a
    plan of 100 is also 90% efficient but lost nothing -- the shortfall went
    somewhere else, and collapsing the two would hide that.
    """
    planned = _money(planned)
    good = _money(good)
    damaged = _money(damaged)
    made = good + damaged
    return {
        "planned": float(planned),
        "good": float(good),
        "damaged": float(damaged),
        "total_made": float(made),
        "yield_efficiency_pct": (float(good / planned * 100)
                                 if planned > 0 else None),
        "loss_percentage_pct": (float(damaged / made * 100)
                                if made > 0 else None),
        "shortfall": float(planned - made),
    }


async def record_output(
    session: AsyncSession, *, order_id: UUID, quantity_good: float,
    quantity_damaged: float = 0, damage_reason: Optional[str] = None,
    warehouse_id: Optional[UUID] = None, expiry_date=None, actor=None,
    notes: Optional[str] = None, batch_number: Optional[str] = None,
    manufactured_on=None, require_batch_details: bool = False,
) -> dict:
    """Record what the run produced. Good units become stock; damage is written off.

    THE GOOD UNITS ENTER STOCK AGAINST THE BATCH
    Not against the product in general. A finished-goods receipt with no
    batch cannot be recalled, and a recall that cannot name the cartons is a
    recall of everything.

    DAMAGE IS NOT STOCK
    Damaged output never enters `stock_levels`. It is written to
    `damaged_stock`, which is where write-offs are already recorded, so it
    cannot be sold by accident and still shows up in loss reporting.

    THE DATES COME FROM THE OPERATOR
    `manufactured_on` used to be `date.today()` -- the day the figures were
    typed in, which is not the day the goods were made and is wrong every
    time output is written up the next morning. Expiry was derived from a
    shelf-life setting that nobody confirmed. Both are now taken from the
    person recording the run, and `require_batch_details` makes them
    compulsory for anything entered through the production screen.

    They are captured even when the order already carries a batch. Under the
    old code that branch was skipped entirely, so an order created by the
    newer flow recorded no dates at all.
    """
    order = (await session.execute(
        text("""SELECT o.id, o.order_number, o.status, o.product_id,
                       o.quantity_planned, o.batch_id, o.batch_number,
                       o.output_warehouse_id, o.warehouse_id,
                       o.output_recorded_at, p.name AS product_name
                  FROM production_orders o
                  JOIN products p ON p.id = o.product_id
                 WHERE o.id = :i FOR UPDATE OF o"""),
        {"i": str(order_id)})).mappings().first()
    if order is None:
        raise HTTPException(status_code=404,
                            detail="Production order not found.")
    if order["output_recorded_at"] is not None:
        raise HTTPException(
            status_code=400,
            detail=("Output has already been recorded for "
                    + str(order["order_number"]) + ". Correct it rather than "
                    "recording it twice -- the first entry already put stock "
                    "on the shelf."))
    # 'planned' is accepted because the older production module creates
    # orders in that state and never approves them through this service.
    # Refusing would mean every order made the old way could never report
    # what it produced. 'draft' is NOT accepted: that is this module's own
    # state and it has an Approve button standing right next to it.
    if (order["status"] or "").lower() not in (
            "planned", "approved", "in_progress"):
        raise HTTPException(
            status_code=400,
            detail=("Output cannot be recorded against "
                    + str(order["order_number"]) + ", which is "
                    + str(order["status"]) + "."
                    + (" Approve it first, which issues the materials."
                       if (order["status"] or "").lower() == "draft" else "")))

    good = _money(quantity_good)
    damaged = _money(quantity_damaged)
    if good < 0 or damaged < 0:
        raise HTTPException(status_code=400,
                            detail="Output quantities cannot be negative.")
    if damaged > 0 and len((damage_reason or "").strip()) < 3:
        raise HTTPException(
            status_code=400,
            detail=("Damaged output needs a reason. Writing off stock "
                    "destroys value with no counterparty, and an unexplained "
                    "write-off cannot be told apart from theft afterwards."))

    # A batch that cannot say when it was made or when it expires cannot be
    # recalled on either, and expiry is what the sales desk is asked about.
    if require_batch_details:
        missing = [name for name, value in (
            ("batch number", (batch_number or "").strip()),
            ("manufacturing date", manufactured_on),
            ("expiry date", expiry_date),
        ) if not value]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=("Recording output needs the " + ", ".join(missing)
                        + ". These travel with the goods onto the invoice and "
                          "are what a recall is traced by."))

    if manufactured_on is not None and expiry_date is not None:
        if _as_date(expiry_date) <= _as_date(manufactured_on):
            raise HTTPException(
                status_code=400,
                detail="The expiry date has to be after the manufacturing date.")
    if manufactured_on is not None and _as_date(manufactured_on) > date.today():
        raise HTTPException(
            status_code=400,
            detail="Goods cannot have been manufactured in the future.")

    store = warehouse_id or order["output_warehouse_id"] or order["warehouse_id"]
    if store is None:
        raise HTTPException(status_code=400,
                            detail="No warehouse to receive the output.")

    # EVERY RUN LEAVES WITH A BATCH
    # Orders created by the older production module carry none, and finished
    # goods with no batch cannot be recalled -- a recall that cannot name the
    # cartons is a recall of everything. So one is issued here if the order
    # arrived without it: the operator's own number if they typed one,
    # otherwise generated the same way the newer flow generates it.
    batch_id = order["batch_id"]
    batch_no = order["batch_number"]
    if batch_id is None:
        product = (await session.execute(
            text("SELECT sku FROM products WHERE id = :p"),
            {"p": str(order["product_id"])})).mappings().first()
        number = (batch_number or "").strip() or await _batch_number(
            session, sku=(product or {}).get("sku") or "BATCH")
        if expiry_date is None:
            months = int(await msg.get_setting(
                session, "PRODUCT_SHELF_LIFE_MONTHS", 24) or 24)
            expiry_date = date.today() + timedelta(
                days=int(round(months * 30.44)))
        made = await batches.create_batch(
            session, product_id=order["product_id"], batch_number=number,
            manufactured_on=(_as_date(manufactured_on)
                             if manufactured_on else date.today()),
            expiry_date=expiry_date,
            origin="PRODUCTION",
            origin_reference=str(order["order_number"]),
            notes="Issued when output was recorded for "
                  + str(order["order_number"]) + ".",
            actor=actor)
        batch_id = made["id"]
        batch_no = number
        await session.execute(
            text("""UPDATE production_orders
                       SET batch_id = :b, batch_number = :n
                     WHERE id = :i"""),
            {"b": batch_id, "n": number, "i": str(order_id)})
        await _event(session, order_id=order_id, event="BATCH_ISSUED",
                     actor=actor,
                     detail="Batch " + number + " issued at output.")

    else:
        # The order arrived with a batch, so the branch above was skipped and
        # under the old code nothing recorded the dates at all. Fill in what
        # the batch is missing; never silently overwrite a date somebody has
        # already set, because that is a correction and it needs to be a
        # deliberate one.
        existing = (await session.execute(
            text("""SELECT manufactured_on, expiry_date, batch_number
                      FROM product_batches WHERE id = :b"""),
            {"b": str(batch_id)})).mappings().first()
        if existing is not None:
            sets, params = [], {"b": str(batch_id)}
            if existing["manufactured_on"] is None and manufactured_on:
                sets.append("manufactured_on = :m")
                params["m"] = _as_date(manufactured_on)
            if existing["expiry_date"] is None and expiry_date:
                sets.append("expiry_date = :e")
                params["e"] = _as_date(expiry_date)
            if sets:
                await session.execute(
                    text("UPDATE product_batches SET "
                         + ", ".join(sets) + " WHERE id = :b"), params)
                await _event(
                    session, order_id=order_id, event="BATCH_DATES_RECORDED",
                    actor=actor,
                    detail=("Manufacture and expiry recorded for batch "
                            + str(existing["batch_number"]) + "."))
            # A date already on the batch that disagrees with what the
            # operator typed is worth saying out loud rather than ignoring.
            elif manufactured_on and existing["manufactured_on"] and (
                    _as_date(manufactured_on) != existing["manufactured_on"]):
                raise HTTPException(
                    status_code=409,
                    detail=("Batch " + str(existing["batch_number"])
                            + " is already recorded as made on "
                            + existing["manufactured_on"].isoformat()
                            + ". Correct the batch itself rather than "
                              "recording a different date here."))

    if good > 0:
        await apply_stock_movement(
            session, warehouse_id=store, product_id=order["product_id"],
            movement_type="PRODUCTION_IN", quantity=good,
            reference=(str(order["order_number"]) + ": batch " + str(batch_no)),
            batch_id=batch_id,
            created_by=(actor.id if actor is not None else None))

    if damaged > 0:
        # Written off, not shelved. damaged_stock is where write-offs already
        # live, so this shows up in loss reporting rather than quietly
        # becoming sellable inventory.
        await session.execute(
            text("""INSERT INTO damaged_stock
                        (id, warehouse_id, product_id, quantity, damage_type,
                         damage_reason, damage_date, disposal_status, notes)
                    VALUES (gen_random_uuid(), :w, :p, :q, 'PRODUCTION_LOSS',
                            :r, CURRENT_DATE, 'PENDING', :n)"""),
            {"w": str(store), "p": str(order["product_id"]),
             "q": float(damaged), "r": (damage_reason or "").strip(),
             "n": "From production order " + str(order["order_number"])})

    await session.execute(
        text("""UPDATE production_orders
                   SET quantity_good = :g, quantity_damaged = :d,
                       quantity_produced = :g, damage_reason = :r,
                       output_recorded_at = NOW(), output_recorded_by = :by,
                       output_warehouse_id = :w, status = 'completed',
                       actual_end_date = COALESCE(actual_end_date, NOW()),
                       expiry_date = COALESCE(:exp, expiry_date),
                       notes = COALESCE(:notes, notes)
                 WHERE id = :i"""),
        {"g": float(good), "d": float(damaged),
         "r": (damage_reason or "").strip() or None,
         "by": _actor_id(actor), "w": str(store), "exp": expiry_date,
         "notes": notes, "i": str(order_id)})

    if batch_id:
        await session.execute(
            text("""UPDATE product_batches
                       SET quantity_produced = :q, updated_at = NOW()
                     WHERE id = :b"""),
            {"q": float(good), "b": str(batch_id)})

    stats = performance(order["quantity_planned"], good, damaged)

    await _event(session, order_id=order_id, event="OUTPUT_RECORDED",
                 actor=actor, quantity=float(good),
                 detail=("%s good into stock against batch %s."
                         % (good, batch_no)))
    if damaged > 0:
        await _event(session, order_id=order_id, event="DAMAGE_RECORDED",
                     actor=actor, quantity=float(damaged),
                     reason=(damage_reason or "").strip(),
                     detail="%s units written off." % damaged)

    # Goods cannot appear from nothing. If nothing was ever issued against
    # this order, raw material stock is untouched and the books will not
    # balance -- said plainly rather than left for somebody to discover at a
    # stock count.
    issued = (await session.execute(
        text("""SELECT COALESCE(sum(deducted_quantity), 0)
                  FROM production_order_materials
                 WHERE production_order_id = :o"""),
        {"o": str(order_id)})).scalar()
    materials_untouched = _money(issued) == 0

    eff = stats["yield_efficiency_pct"]
    loss = stats["loss_percentage_pct"]
    return {
        "order_number": order["order_number"],
        "batch_number": batch_no,
        "performance": stats,
        "detail": (
            "Recorded. " + str(good) + " good units are in stock under batch "
            + str(batch_no)
            + (", " + str(damaged) + " written off" if damaged else "")
            + ". Yield "
            + ("%.1f%%" % eff if eff is not None else "n/a")
            + ", loss "
            + ("%.1f%%" % loss if loss is not None else "n/a") + "."),
        "materials_untouched": materials_untouched,
        "warning": ("No materials were ever issued against this order, so raw "
                    "material stock has NOT been reduced. The finished goods "
                    "are on the shelf but nothing was consumed to make them."
                    if materials_untouched else None),
    }


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

async def list_orders(
    session: AsyncSession, *, status: Optional[str] = None, limit: int = 100,
) -> list:
    """Every order, newest first, with its performance worked out on read."""
    where, params = [], {"l": max(1, min(int(limit), 500))}
    if status and status.upper() != "ALL":
        where.append("upper(o.status) = :s")
        params["s"] = status.upper()
    clause = ("WHERE " + " AND ".join(where)) if where else ""

    rows = (await session.execute(
        text("""
            SELECT o.id, o.order_number, o.status, o.batch_number,
                   o.quantity_planned, o.quantity_good, o.quantity_damaged,
                   o.total_material_cost, o.approved_with_shortage,
                   o.approval_reason, o.approved_by_name, o.approved_at,
                   o.created_at, o.output_recorded_at, o.expiry_date,
                   o.materials_deducted_at, o.damage_reason,
                   p.name AS product_name, p.sku AS product_sku,
                   w.name AS warehouse_name,
                   (SELECT count(*) FROM production_order_materials m
                     WHERE m.production_order_id = o.id
                       AND m.deducted_quantity < m.quantity_required)
                     AS materials_owed
              FROM production_orders o
              JOIN products p ON p.id = o.product_id
         LEFT JOIN warehouses w ON w.id = o.warehouse_id
            """ + clause + """
          ORDER BY o.created_at DESC
             LIMIT :l"""), params)).mappings().all()

    out = []
    for r in rows:
        d = dict(r)
        d["id"] = str(d["id"])
        d["performance"] = (
            performance(d["quantity_planned"], d["quantity_good"],
                        d["quantity_damaged"])
            if d["output_recorded_at"] is not None else None)
        d["can_approve"] = (d["status"] or "").upper() in ("DRAFT", "PLANNED")
        d["can_record_output"] = (d["status"] or "").upper() in (
            "APPROVED", "IN_PROGRESS")
        out.append(d)
    return out


async def requirements_sheet(session: AsyncSession, *, order_id: UUID) -> dict:
    """The saved order's requirements, shaped for the CSV and PDF renderers.

    Built from the SNAPSHOT on the order, not recalculated from the BOM. The
    sheet somebody printed last week has to still say what it said, even if
    the recipe has been corrected since -- which the Hera BOM just was.
    """
    order = (await session.execute(
        text("""SELECT o.id, o.order_number, o.status, o.quantity_planned,
                       o.batch_number, o.warehouse_id, o.total_material_cost,
                       o.approved_with_shortage, o.expiry_date,
                       p.name AS product_name, p.sku AS product_sku,
                       w.name AS warehouse_name
                  FROM production_orders o
                  JOIN products p ON p.id = o.product_id
             LEFT JOIN warehouses w ON w.id = o.warehouse_id
                 WHERE o.id = :i"""),
        {"i": str(order_id)})).mappings().first()
    if order is None:
        raise HTTPException(status_code=404,
                            detail="Production order not found.")

    rows = (await session.execute(
        text("""SELECT m.raw_material_id, m.quantity_required,
                       m.deducted_quantity, m.qty_per_unit, m.unit,
                       m.unit_cost, rm.name, rm.sku,
                       COALESCE(sl.current_stock, 0)
                         - COALESCE(sl.reserved_stock, 0) AS available
                  FROM production_order_materials m
                  JOIN raw_materials rm ON rm.id = m.raw_material_id
             LEFT JOIN stock_levels sl
                         ON sl.warehouse_id = m.warehouse_id
                        AND sl.raw_material_id = m.raw_material_id
                 WHERE m.production_order_id = :o
              ORDER BY m.quantity_required DESC"""),
        {"o": str(order_id)})).mappings().all()

    requirements, shortages, total = [], [], Decimal("0")
    for r in rows:
        required = _money(r["quantity_required"])
        available = max(Decimal("0"), _money(r["available"]))
        line_cost = required * _money(r["unit_cost"])
        total += line_cost
        requirements.append({
            "raw_material_id": str(r["raw_material_id"]),
            "raw_material_name": r["name"],
            "raw_material_sku": r["sku"],
            "qty_per_unit": float(_money(r["qty_per_unit"])),
            "required_quantity": float(required),
            "unit": r["unit"],
            "unit_cost": float(_money(r["unit_cost"])),
            "line_cost": float(line_cost),
            "available_stock": float(available),
            "sufficient_stock": available >= required,
        })
        if available < required:
            shortages.append({
                "raw_material_name": r["name"],
                "required": float(required),
                "available": float(available),
                "shortage": float(required - available)})

    qty = _money(order["quantity_planned"])
    return {
        "product_id": None,
        "product_name": order["product_name"],
        "product_sku": order["product_sku"],
        "order_number": order["order_number"],
        "batch_number": order["batch_number"],
        "quantity_to_produce": float(qty),
        "requirements": requirements,
        "total_material_cost": float(total),
        "cost_per_unit": float(total / qty) if qty else 0.0,
        "can_produce": not shortages,
        "shortages": shortages,
        "warehouse_id": str(order["warehouse_id"]) if order["warehouse_id"] else None,
        "warehouse_name": order["warehouse_name"],
        "calculated_at": datetime.now(timezone.utc).isoformat(),
    }
