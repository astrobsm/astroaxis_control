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
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import messaging as msg
from app.services.inventory import apply_stock_movement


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
# Approving
# ---------------------------------------------------------------------------

async def approve(
    session: AsyncSession, *, product_id: UUID, quantity: float,
    warehouse_id: UUID, actor=None, reason: Optional[str] = None,
    notes: Optional[str] = None,
) -> dict:
    """Approve a run, issuing whatever the store can supply today.

    If anything is short, `reason` is required and the run is approved with
    the shortfall recorded and owed.
    """
    if quantity is None or float(quantity) <= 0:
        raise HTTPException(status_code=400,
                            detail="Quantity must be greater than zero.")

    bom_id = (await session.execute(
        text("SELECT id FROM boms WHERE product_id = :p"),
        {"p": str(product_id)})).scalar()
    if not bom_id:
        raise HTTPException(status_code=404,
                            detail="No BOM defined for this product.")

    product = (await session.execute(
        text("SELECT id, name FROM products WHERE id = :p"),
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
        raise HTTPException(status_code=400,
                            detail="That BOM has no lines, so nothing can be issued.")

    qty = Decimal(str(quantity))

    # Work out the whole picture before moving anything, so the decision to
    # refuse is made once rather than halfway through issuing.
    plan, shortages, total_cost = [], [], Decimal("0")
    for line in lines:
        required = (qty * _money(line["qty_per_unit"]))
        available = await _available(
            session, warehouse_id=warehouse_id,
            raw_material_id=line["raw_material_id"])
        issue = min(required, max(Decimal("0"), available))
        short = required - issue
        total_cost += required * _money(line["unit_cost"])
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
        if not (reason or "").strip() or len((reason or "").strip()) < 5:
            raise HTTPException(status_code=400, detail={
                "error": "Insufficient stock for production",
                "needs_reason": True,
                "shortages": shortages,
                "message": ("This run can still be approved, but a reason is "
                            "required because stock is short. Say why, and "
                            "what is available will be issued now.")})

    order_id = uuid.uuid4()
    number = await _next_order_number(session)
    short_approval = bool(shortages)

    await session.execute(
        text("""INSERT INTO production_orders
                    (id, order_number, product_id, quantity_planned, status,
                     warehouse_id, approved_by, approved_by_name, approved_at,
                     approved_with_shortage, approval_reason,
                     total_material_cost, notes, created_by, created_at)
                VALUES (:i, :n, :p, :q, 'APPROVED', :w, :by, :byn, NOW(),
                        :short, :reason, :cost, :notes, :by, NOW())"""),
        {"i": str(order_id), "n": number, "p": str(product_id), "q": float(qty),
         "w": str(warehouse_id), "by": _actor_id(actor),
         "byn": _actor_name(actor), "short": short_approval,
         "reason": (reason or "").strip() or None,
         "cost": float(total_cost), "notes": notes})

    issued_any = False
    for item in plan:
        await session.execute(
            text("""INSERT INTO production_order_materials
                        (id, production_order_id, raw_material_id,
                         quantity_required, deducted_quantity,
                         shortage_at_approval, qty_per_unit, unit, unit_cost,
                         warehouse_id)
                    VALUES (gen_random_uuid(), :o, :r, :req, :ded, :short,
                            :qpu, :u, :cost, :w)"""),
            {"o": str(order_id), "r": str(item["raw_material_id"]),
             "req": float(item["required"]), "ded": float(item["issue"]),
             "short": float(item["short"]),
             "qpu": float(_money(item["qty_per_unit"])), "u": item["unit"],
             "cost": float(_money(item["unit_cost"])),
             "w": str(warehouse_id)})

        if item["issue"] > 0:
            issued_any = True
            await apply_stock_movement(
                session, warehouse_id=warehouse_id,
                raw_material_id=item["raw_material_id"],
                movement_type="PRODUCTION_OUT",
                quantity=item["issue"],
                unit_cost=_money(item["unit_cost"]),
                reference=f"{number}: {qty} units of {product['name']}",
                created_by=(actor.id if actor is not None else None))

    if not shortages:
        await session.execute(
            text("UPDATE production_orders SET materials_deducted_at = NOW() "
                 " WHERE id = :i"), {"i": str(order_id)})

    await _event(
        session, order_id=order_id,
        event="APPROVED_SHORT" if short_approval else "APPROVED",
        actor=actor, reason=(reason or "").strip() or None,
        detail=(f"{qty} units of {product['name']} from {warehouse['name']}."
                + (f" {len(shortages)} material(s) short; what was available "
                   f"has been issued." if shortages else "")))
    if issued_any:
        await _event(
            session, order_id=order_id,
            event="PARTIALLY_DEDUCTED" if shortages else "DEDUCTED",
            actor=actor,
            detail=("Issued what the store could supply."
                    if shortages else "All materials issued."))

    return {
        "production_order_id": str(order_id),
        "order_number": number,
        "product_name": product["name"],
        "quantity": float(qty),
        "warehouse": warehouse["name"],
        "approved_with_shortage": short_approval,
        "shortages": shortages,
        "total_material_cost": float(total_cost),
        "detail": (
            f"{number} approved. Everything the store had has been issued; "
            f"{len(shortages)} material(s) are still owed and will be "
            f"deducted when stock arrives."
            if short_approval else
            f"{number} approved and all materials issued."),
    }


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
    if order["approved_at"] is None:
        raise HTTPException(
            status_code=400,
            detail="This run has not been approved, so nothing was used yet.")

    lines = (await session.execute(
        text("""SELECT m.raw_material_id, m.quantity_required,
                       m.deducted_quantity, m.unit_cost, rm.name, rm.unit
                  FROM production_order_materials m
                  JOIN raw_materials rm ON rm.id = m.raw_material_id
                 WHERE m.production_order_id = :o"""),
        {"o": str(order_id)})).mappings().all()
    known = {str(l["raw_material_id"]): l for l in lines}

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

    await session.execute(
        text("""UPDATE production_orders
                   SET actuals_recorded_at = NOW(), actuals_recorded_by = :by,
                       quantity_produced = COALESCE(:qp, quantity_produced),
                       materials_deducted_at =
                           COALESCE(materials_deducted_at, NOW()),
                       status = 'COMPLETED'
                 WHERE id = :i"""),
        {"by": _actor_id(actor), "qp": quantity_produced, "i": str(order_id)})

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
    return {
        "order_number": order["order_number"],
        "variances": variances,
        "movements": movements,
        "detail": (
            f"Recorded. {len(over)} material(s) over the recipe, "
            f"{len(under)} under. Stock has been adjusted by the difference "
            f"only — nothing was deducted twice."),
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
