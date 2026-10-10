"""Raising a purchase request for consumables that have run low.

A REPLENISHMENT IS A PURCHASE REQUEST
=====================================
Not a parallel object with its own workflow. `purchase_requests` already has
a requester, an approver whose identity is real, a status machine through to
received, and line items carrying an item id, quantity, unit and cost. A
second register of things the company intends to buy would eventually
disagree with the first, and procurement would have to watch both.

So this module composes rather than invents: it reads what the consumables
dashboard already computes and writes a purchase request out of it.

A REQUEST IS NOT STOCK
======================
Nothing here touches a balance. An approved request is a promise to buy, an
order is a promise to deliver, and only a receipt is stock. `on_order` is
reported so nobody orders the same gloves twice -- never so the figure can
be added to what is available.

WHY IT REFUSES TO RAISE A SECOND REQUEST
========================================
If 10 boxes are already approved and waiting, raising another request for
the same item does not make them arrive faster; it makes 20 boxes arrive.
The duplicate is refused by default and can be overridden deliberately,
because occasionally the first order really has been forgotten.
"""
from __future__ import annotations

import uuid
from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import consumables as items

# Statuses in which a request still represents goods that are coming. A
# rejected or received request is not outstanding.
OPEN_STATUSES = ("submitted", "approved", "ordered", "partially_received")


def _q(value) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def _name(actor) -> Optional[str]:
    if actor is None:
        return None
    return (getattr(actor, "full_name", None)
            or getattr(actor, "username", None))


async def on_order(session: AsyncSession, *,
                   warehouse_id: Optional[UUID] = None) -> dict:
    """Quantity already requested and not yet received, per material.

    Read from the request lines rather than stored anywhere. A stored copy
    would need maintaining every time a request changed status, and would be
    wrong the first time somebody forgot.
    """
    where = ["lower(r.status) = ANY(:open)", "r.source = 'consumables'",
             "i.item_id IS NOT NULL"]
    params = {"open": list(OPEN_STATUSES)}
    if warehouse_id:
        where.append("r.warehouse_id = :w")
        params["w"] = str(warehouse_id)

    rows = (await session.execute(
        text(f"""SELECT i.item_id, COALESCE(SUM(i.quantity), 0) AS qty,
                        COUNT(DISTINCT r.id) AS requests
                   FROM purchase_requests r
                   JOIN purchase_request_items i ON i.request_id = r.id
                  WHERE {' AND '.join(where)}
               GROUP BY i.item_id"""), params)).mappings().all()
    return {str(r["item_id"]): {"quantity": float(_q(r["qty"])),
                                "requests": int(r["requests"])}
            for r in rows}


async def suggestions(session: AsyncSession, *,
                      warehouse_id: Optional[UUID] = None) -> list:
    """What to order, with anything already on order deducted.

    Suggesting 10 boxes when 10 are already approved and in transit is how a
    store ends up with twenty.
    """
    pending = await on_order(session, warehouse_id=warehouse_id)
    out = []
    for item in await items.overview(session, warehouse_id=warehouse_id):
        suggested = _q(item.get("suggested_order"))
        already = _q(pending.get(item["raw_material_id"], {}).get("quantity"))
        remaining = suggested - already

        if suggested <= 0 and already <= 0:
            continue

        entry = dict(item)
        entry["on_order"] = float(already)
        entry["open_requests"] = (
            pending.get(item["raw_material_id"], {}).get("requests", 0))
        entry["still_to_order"] = float(remaining if remaining > 0 else 0)
        entry["covered"] = remaining <= 0 and already > 0
        if (entry["still_to_order"] > 0
                and item.get("units_per_purchase_unit")):
            boxes = items.to_purchase_units(
                remaining, item["units_per_purchase_unit"])
            entry["still_to_order_purchase_units"] = (
                float(boxes) if boxes is not None else None)
        out.append(entry)
    return out


async def create_request(
    session: AsyncSession, *, warehouse_id: UUID, lines: list, actor=None,
    priority: str = "normal", needed_by: Optional[date_type] = None,
    justification: Optional[str] = None, allow_duplicate: bool = False,
) -> dict:
    """Raise a purchase request for consumables.

    `lines` is a list of {raw_material_id, quantity, notes}. Nothing is
    deducted, reserved or promised to anybody by this: it is a request.
    """
    if actor is None:
        raise HTTPException(status_code=401,
                            detail="Raising a request needs a signed-in user.")
    if not lines:
        raise HTTPException(status_code=400,
                            detail="A request with no items is not a request.")

    warehouse = (await session.execute(
        text("SELECT name FROM warehouses WHERE id = :w"),
        {"w": str(warehouse_id)})).scalar()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    pending = await on_order(session, warehouse_id=warehouse_id)

    prepared, total = [], Decimal("0")
    for line in lines:
        material_id = str(line.get("raw_material_id"))
        quantity = _q(line.get("quantity"))
        if quantity <= 0:
            raise HTTPException(
                status_code=400,
                detail="Every line needs a quantity above zero.")

        row = (await session.execute(
            text("""SELECT name, unit, unit_cost, is_consumable,
                           purchase_unit, stock_units_per_purchase_unit
                      FROM raw_materials WHERE id = :i"""),
            {"i": material_id})).mappings().first()
        if row is None:
            raise HTTPException(status_code=404,
                                detail="One of those materials does not exist.")
        if not row["is_consumable"]:
            raise HTTPException(
                status_code=400,
                detail=(f"{row['name']} is not tracked as a factory "
                        f"consumable. Mark it as one first, so it has "
                        f"thresholds to be judged against."))

        if not allow_duplicate and material_id in pending:
            already = pending[material_id]
            raise HTTPException(status_code=400, detail={
                "error": "Already on order",
                "material": row["name"],
                "on_order": already["quantity"],
                "open_requests": already["requests"],
                "message": (f"{already['quantity']:g} {row['unit'] or 'units'} "
                            f"of {row['name']} are already on order across "
                            f"{already['requests']} open request(s). Raising "
                            f"another does not make them arrive sooner — it "
                            f"makes twice as many arrive.")})

        cost = _q(row["unit_cost"])
        line_total = quantity * cost
        total += line_total
        prepared.append({
            "item_id": material_id, "name": row["name"],
            "unit": row["unit"], "quantity": quantity,
            "unit_cost": cost, "line_total": line_total,
            "notes": (line.get("notes") or "").strip() or None,
        })

    request_id = uuid.uuid4()
    number = (f"PR-{datetime.now(timezone.utc).strftime('%Y%m%d')}-"
              f"{uuid.uuid4().hex[:8].upper()}")

    await session.execute(
        text("""INSERT INTO purchase_requests
                    (id, request_number, requested_by, requested_by_id,
                     department, category, priority, title, justification,
                     total_estimated_cost, warehouse_id, source, needed_by,
                     status)
                VALUES (:i, :n, :rb, :rbid, 'Factory', 'consumables', :pri,
                        :title, :just, :cost, :w, 'consumables', :nb,
                        'submitted')"""),
        {"i": str(request_id), "n": number, "rb": _name(actor),
         "rbid": str(actor.id), "pri": priority,
         "title": (f"Factory consumables for {warehouse} — "
                   f"{len(prepared)} item(s)"),
         "just": (justification or "").strip() or
                 "Stock at or below the configured reorder level.",
         "cost": float(total), "w": str(warehouse_id), "nb": needed_by})

    for item in prepared:
        await session.execute(
            text("""INSERT INTO purchase_request_items
                        (id, request_id, item_type, item_name, item_id,
                         quantity, unit, estimated_unit_cost,
                         estimated_total, notes)
                    VALUES (gen_random_uuid(), :r, 'raw_material', :n, :i,
                            :q, :u, :uc, :tt, :notes)"""),
            {"r": str(request_id), "n": item["name"], "i": item["item_id"],
             "q": float(item["quantity"]), "u": item["unit"],
             "uc": float(item["unit_cost"]),
             "tt": float(item["line_total"]), "notes": item["notes"]})

    return {
        "request_id": str(request_id),
        "request_number": number,
        "warehouse": warehouse,
        "lines": len(prepared),
        "total_estimated_cost": float(total),
        "status": "submitted",
        "detail": (
            f"{number} raised for {len(prepared)} item(s) at {warehouse}, "
            f"estimated {total:,.2f}. Nothing has been ordered and no stock "
            f"has changed — it is waiting for approval."),
    }


async def listing(session: AsyncSession, *, status: Optional[str] = None,
                  limit: int = 60) -> list:
    """Consumable replenishment requests, newest first.

    Status is reported as it stands, not interpreted. Approved does not mean
    ordered and ordered does not mean received, and a screen that blurs them
    is how somebody waits for goods nobody has bought.
    """
    where = ["r.source = 'consumables'"]
    params = {"l": max(1, min(int(limit), 300))}
    if status and status.lower() != "all":
        if status.lower() == "open":
            where.append("lower(r.status) = ANY(:open)")
            params["open"] = list(OPEN_STATUSES)
        else:
            where.append("lower(r.status) = :s")
            params["s"] = status.lower()

    rows = (await session.execute(
        text(f"""
            SELECT r.id, r.request_number, r.status, r.priority,
                   r.requested_by, r.approved_by, r.approved_at,
                   r.rejection_reason, r.total_estimated_cost, r.needed_by,
                   r.created_at, w.name AS warehouse_name,
                   (SELECT count(*) FROM purchase_request_items i
                     WHERE i.request_id = r.id) AS line_count
              FROM purchase_requests r
         LEFT JOIN warehouses w ON w.id = r.warehouse_id
             WHERE {' AND '.join(where)}
          ORDER BY r.created_at DESC
             LIMIT :l"""), params)).mappings().all()
    return [dict(r) | {"id": str(r["id"])} for r in rows]


async def detail(session: AsyncSession, *, request_id: UUID) -> dict:
    """One request and its lines."""
    head = (await session.execute(
        text("""SELECT r.*, w.name AS warehouse_name
                  FROM purchase_requests r
             LEFT JOIN warehouses w ON w.id = r.warehouse_id
                 WHERE r.id = :i"""),
        {"i": str(request_id)})).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Request not found.")

    lines = (await session.execute(
        text("""SELECT i.id, i.item_name, i.item_id, i.quantity, i.unit,
                       i.estimated_unit_cost, i.estimated_total, i.notes,
                       rm.purchase_unit, rm.stock_units_per_purchase_unit
                  FROM purchase_request_items i
             LEFT JOIN raw_materials rm ON rm.id = i.item_id
                 WHERE i.request_id = :r
              ORDER BY i.item_name"""),
        {"r": str(request_id)})).mappings().all()

    out = []
    for line in lines:
        entry = dict(line) | {"id": str(line["id"]),
                              "item_id": (str(line["item_id"])
                                          if line["item_id"] else None)}
        if line["stock_units_per_purchase_unit"]:
            boxes = items.to_purchase_units(
                line["quantity"], line["stock_units_per_purchase_unit"])
            entry["purchase_quantity"] = float(boxes) if boxes else None
        out.append(entry)

    h = dict(head)
    h["id"] = str(h["id"])
    h["is_open"] = (h["status"] or "").lower() in OPEN_STATUSES
    return {"request": h, "lines": out}
