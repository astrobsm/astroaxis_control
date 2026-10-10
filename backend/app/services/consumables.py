"""Factory consumables: units, stock status, and what to reorder.

ONE UNIT PER MATERIAL, EVERYWHERE
================================
Gloves are bought by the box of fifty and used by the pair. The rule that
keeps that from corrupting every figure is narrow and absolute:

    STOCK IS ALWAYS HELD IN THE STOCK UNIT.
    Conversion happens once, at the purchasing boundary, and never again.

`to_stock_units` exists for the moment a delivery is received. Nothing
downstream of that ever sees a box, so nothing downstream can mistake one
for a pair. `to_purchase_units` goes the other way for a single purpose --
telling somebody how many boxes to order -- and is a presentation detail,
never a stored quantity.

AVAILABLE IS NOT ON HAND
========================
The spec is explicit and the existing code already agrees: reserved stock is
not stock this run can have. Everything here reads
`current_stock - reserved_stock`, the same figure `custody` and
`production_runs` use. A second definition of "available" would eventually
disagree with the first.

FOUR STATUSES WITH NO GAPS BETWEEN THEM
=======================================
    out_of_stock  available <= 0
    critical      available <= critical_level
    low_stock     available <= reorder_level
    normal        anything else

Evaluated in that order, and the boundaries are inclusive. The spec is
specific: stock AT the reorder point has reached it. An exclusive comparison
leaves an item sitting exactly on its threshold looking healthy.

AVERAGES ARE REFUSED, NOT GUESSED
=================================
Below a configured minimum of history, `average_daily_use` returns None and
every figure derived from it returns None too. An estimate from three days
of data is a guess wearing a number, and a days-remaining figure nobody can
trust is worse than an honest blank -- somebody will plan around it.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import messaging as msg

STATUSES = ("normal", "low_stock", "critical", "out_of_stock")


def _q(value) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def to_stock_units(quantity, per_purchase_unit) -> Decimal:
    """Boxes to pairs. Used once, when a delivery is received.

    Deliberately not applied anywhere else: the ledger has never heard of a
    box and never will.
    """
    factor = _q(per_purchase_unit)
    if factor <= 0:
        raise HTTPException(
            status_code=400,
            detail="This material has no conversion, so a purchase unit "
                   "cannot be turned into stock units.")
    return _q(quantity) * factor


def to_purchase_units(quantity, per_purchase_unit) -> Optional[Decimal]:
    """Pairs to boxes, for telling somebody what to order.

    A presentation figure only. Returns None when there is no conversion,
    rather than silently pretending one stock unit is one purchase unit.
    """
    factor = _q(per_purchase_unit)
    if factor <= 0:
        return None
    return _q(quantity) / factor


def status_of(available, *, reorder_level=None, critical_level=None) -> str:
    """Where this item sits, with inclusive boundaries.

    Stock AT the reorder point has reached it. An exclusive comparison would
    leave an item sitting exactly on its threshold looking healthy, which is
    the one moment it most needs flagging.
    """
    available = _q(available)
    if available <= 0:
        return "out_of_stock"
    if critical_level is not None and available <= _q(critical_level):
        return "critical"
    if reorder_level is not None and available <= _q(reorder_level):
        return "low_stock"
    return "normal"


def suggested_order(available, *, target_level=None) -> Optional[Decimal]:
    """Target minus available, never negative.

    Returns None with no target, because "order some" is not a quantity and
    a dashboard that invents one teaches people to ignore it.
    """
    if target_level is None:
        return None
    gap = _q(target_level) - _q(available)
    return gap if gap > 0 else Decimal("0")


async def _settings(session: AsyncSession) -> tuple:
    lookback = int(await msg.get_setting(
        session, "CONSUMABLES_LOOKBACK_DAYS", 30) or 30)
    minimum = int(await msg.get_setting(
        session, "CONSUMABLES_MIN_DAYS_HISTORY", 7) or 7)
    return lookback, minimum


async def average_daily_use(
    session: AsyncSession, *, raw_material_id: UUID,
    warehouse_id: Optional[UUID] = None,
) -> dict:
    """How much of this goes out on an average day, or an honest refusal.

    Counts PRODUCTION_OUT and OUT movements over the lookback window. The
    denominator is days with a recorded movement, not calendar days: a
    factory that was shut on Sunday did not use zero gloves that day, it
    used none because nobody was there, and dividing by the closed days
    understates every estimate built on top.
    """
    lookback, minimum = await _settings(session)

    where = ["sm.raw_material_id = :r",
             "sm.movement_type IN ('OUT','PRODUCTION_OUT')",
             "sm.created_at >= NOW() - (:days || ' days')::interval"]
    params = {"r": str(raw_material_id), "days": str(lookback)}
    if warehouse_id:
        where.append("sm.warehouse_id = :w")
        params["w"] = str(warehouse_id)

    row = (await session.execute(
        text(f"""SELECT COALESCE(SUM(sm.quantity), 0) AS used,
                        COUNT(DISTINCT sm.created_at::date) AS active_days
                   FROM stock_movements sm
                  WHERE {' AND '.join(where)}"""), params)).mappings().first()

    used = _q(row["used"])
    days = int(row["active_days"] or 0)

    if days < minimum:
        return {
            "average": None,
            "basis": "operating_days",
            "active_days": days,
            "lookback_days": lookback,
            "detail": (f"Only {days} day(s) of recorded usage in the last "
                       f"{lookback}. At least {minimum} are needed before an "
                       f"average means anything."),
        }

    return {
        "average": float(used / days),
        "basis": "operating_days",
        "active_days": days,
        "lookback_days": lookback,
        "total_used": float(used),
        "detail": (f"{used} used across {days} operating day(s) in the last "
                   f"{lookback}."),
    }


def days_remaining(available, average) -> Optional[float]:
    """How long the stock lasts, or None if that cannot honestly be said."""
    if average is None or _q(average) <= 0:
        return None
    return float(_q(available) / _q(average))


async def overview(
    session: AsyncSession, *, warehouse_id: Optional[UUID] = None,
    status: Optional[str] = None, include_inactive: bool = False,
) -> list:
    """Every consumable, with where it stands and what to order.

    One query for the balances, then per-item history only for the items
    that need it -- a dashboard that issues a query per row is a dashboard
    that stops being opened.
    """
    where = ["rm.is_consumable"]
    params = {}
    if not include_inactive:
        where.append("rm.is_active")
    if warehouse_id:
        where.append("sl.warehouse_id = :w")
        params["w"] = str(warehouse_id)

    rows = (await session.execute(
        text(f"""
            SELECT rm.id, rm.name, rm.sku, rm.unit, rm.category,
                   rm.purchase_unit, rm.stock_units_per_purchase_unit,
                   rm.reorder_level, rm.critical_level, rm.target_level,
                   rm.lead_time_days, rm.unit_cost,
                   w.id AS warehouse_id, w.name AS warehouse_name,
                   COALESCE(sl.current_stock, 0) AS on_hand,
                   COALESCE(sl.reserved_stock, 0) AS reserved,
                   (SELECT max(sm.created_at) FROM stock_movements sm
                     WHERE sm.raw_material_id = rm.id
                       AND sm.movement_type IN ('IN','TRANSIT_IN','TRANSFER_IN')
                   ) AS last_received_at,
                   (SELECT max(sm.created_at) FROM stock_movements sm
                     WHERE sm.raw_material_id = rm.id
                       AND sm.movement_type IN ('OUT','PRODUCTION_OUT')
                   ) AS last_used_at
              FROM raw_materials rm
         LEFT JOIN stock_levels sl ON sl.raw_material_id = rm.id
         LEFT JOIN warehouses w ON w.id = sl.warehouse_id
             WHERE {' AND '.join(where)}
          ORDER BY rm.name"""), params)).mappings().all()

    out = []
    for r in rows:
        available = _q(r["on_hand"]) - _q(r["reserved"])
        state = status_of(available, reorder_level=r["reorder_level"],
                          critical_level=r["critical_level"])
        suggestion = suggested_order(available, target_level=r["target_level"])

        item = {
            "raw_material_id": str(r["id"]),
            "name": r["name"],
            "sku": r["sku"],
            "unit": r["unit"],
            "category": r["category"],
            "warehouse_id": str(r["warehouse_id"]) if r["warehouse_id"] else None,
            "warehouse_name": r["warehouse_name"],
            "on_hand": float(_q(r["on_hand"])),
            "reserved": float(_q(r["reserved"])),
            "available": float(available),
            "reorder_level": (float(_q(r["reorder_level"]))
                              if r["reorder_level"] is not None else None),
            "critical_level": (float(_q(r["critical_level"]))
                               if r["critical_level"] is not None else None),
            "target_level": (float(_q(r["target_level"]))
                             if r["target_level"] is not None else None),
            "status": state,
            "needs_attention": state != "normal",
            "suggested_order": (float(suggestion)
                                if suggestion is not None else None),
            "purchase_unit": r["purchase_unit"],
            "units_per_purchase_unit": (
                float(_q(r["stock_units_per_purchase_unit"]))
                if r["stock_units_per_purchase_unit"] is not None else None),
            "last_received_at": r["last_received_at"],
            "last_used_at": r["last_used_at"],
            "lead_time_days": r["lead_time_days"],
        }

        # How many boxes to order, said in the unit somebody actually orders
        # in. A purchasing figure, never a stored one.
        if suggestion is not None and r["stock_units_per_purchase_unit"]:
            boxes = to_purchase_units(
                suggestion, r["stock_units_per_purchase_unit"])
            item["suggested_order_purchase_units"] = (
                float(boxes) if boxes is not None else None)

        # Usage history only where it changes a decision.
        if state != "normal":
            usage = await average_daily_use(
                session, raw_material_id=r["id"],
                warehouse_id=r["warehouse_id"])
            item["average_daily_use"] = usage["average"]
            item["usage_basis"] = usage["detail"]
            item["days_remaining"] = days_remaining(available, usage["average"])
        else:
            item["average_daily_use"] = None
            item["days_remaining"] = None

        out.append(item)

    if status and status.lower() != "all":
        wanted = status.lower()
        if wanted == "attention":
            out = [i for i in out if i["needs_attention"]]
        else:
            out = [i for i in out if i["status"] == wanted]
    return out


async def classify(
    session: AsyncSession, *, raw_material_id: UUID, is_consumable: bool,
    purchase_unit: Optional[str] = None,
    units_per_purchase_unit: Optional[float] = None,
    reorder_level: Optional[float] = None,
    critical_level: Optional[float] = None,
    target_level: Optional[float] = None,
    lead_time_days: Optional[int] = None,
    actor=None,
) -> dict:
    """Mark a material as a factory consumable and set its thresholds.

    Does not create materials. An item that is not in the inventory yet is a
    gap in the inventory, and inventing a second place to register one is
    how two registers start disagreeing about what exists.
    """
    row = (await session.execute(
        text("SELECT id, name, unit FROM raw_materials WHERE id = :i"),
        {"i": str(raw_material_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Raw material not found.")

    if purchase_unit and not units_per_purchase_unit:
        raise HTTPException(
            status_code=400,
            detail=(f"How many {row['unit'] or 'units'} are in one "
                    f"{purchase_unit}? A purchase unit without a conversion "
                    f"invites somebody to enter boxes where pairs belong."))
    if units_per_purchase_unit is not None and units_per_purchase_unit <= 0:
        raise HTTPException(status_code=400,
                            detail="A conversion has to be greater than zero.")

    thresholds = {"reorder": reorder_level, "critical": critical_level,
                  "target": target_level}
    if (critical_level is not None and reorder_level is not None
            and critical_level > reorder_level):
        raise HTTPException(
            status_code=400,
            detail="Critical cannot be above the reorder level — it is the "
                   "point past which it is no longer merely low.")
    if (target_level is not None and reorder_level is not None
            and target_level < reorder_level):
        raise HTTPException(
            status_code=400,
            detail="The target has to be at or above the reorder level, or "
                   "replenishing would leave the item still flagged.")

    await session.execute(
        text("""UPDATE raw_materials
                   SET is_consumable = :c,
                       purchase_unit = :pu,
                       stock_units_per_purchase_unit = :upu,
                       reorder_level = COALESCE(:rl, reorder_level),
                       critical_level = COALESCE(:cl, critical_level),
                       target_level = COALESCE(:tl, target_level),
                       lead_time_days = COALESCE(:ltd, lead_time_days)
                 WHERE id = :i"""),
        {"c": is_consumable,
         "pu": purchase_unit or None,
         "upu": units_per_purchase_unit,
         "rl": reorder_level, "cl": critical_level, "tl": target_level,
         "ltd": lead_time_days, "i": str(raw_material_id)})

    return {
        "raw_material_id": str(raw_material_id),
        "name": row["name"],
        "is_consumable": is_consumable,
        "detail": (
            f"{row['name']} is now tracked as a factory consumable."
            + (f" Bought by the {purchase_unit} of "
               f"{units_per_purchase_unit:g} {row['unit'] or 'units'}."
               if purchase_unit else "")
            if is_consumable else
            f"{row['name']} is no longer tracked as a factory consumable."),
        "thresholds": {k: v for k, v in thresholds.items() if v is not None},
    }
