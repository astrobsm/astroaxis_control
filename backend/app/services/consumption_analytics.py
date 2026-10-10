"""What the factory actually used, and what that is costing.

QUANTITIES DO NOT ADD ACROSS UNITS
==================================
Five hundred pairs of gloves plus twenty litres of disinfectant is not five
hundred and twenty of anything. Every quantity total here is grouped BY
UNIT, and the only figure summed across the whole factory is money, because
naira is the one denominator every item shares.

A single "total consumables used" number would be meaningless and worse than
meaningless -- somebody would put it in a report.

THIN DATA IS REPORTED AS THIN
=============================
A trend drawn through two points is a straight line that says nothing, and a
month-on-month comparison against a month with four records is noise with a
percentage sign on it. Where there is not enough to say something, these
functions say so instead of returning a confident number.

OBSERVATIONS, NOT ACCUSATIONS
=============================
High usage is high usage. It might be a busy month, a new product, a
training week, a leaking bottle, or somebody taking gloves home. This module
reports the pattern and says what it is; it does not name a cause. The spec
is explicit about this and it is right: a system that cries theft loses the
benefit of being listened to.

POSTED RECORDS ONLY
===================
Drafts, submitted and approved records have not moved stock and are not
consumption yet. Counting them would double what posting then counts for
real.
"""
from __future__ import annotations

from datetime import date as date_type
from datetime import timedelta
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Below this many posted records, a trend or comparison is not worth drawing.
MIN_RECORDS_FOR_TREND = 3


def _q(value) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def _window(start: Optional[date_type], end: Optional[date_type]) -> tuple:
    """Default to the last 30 days, inclusive of both ends."""
    today = date_type.today()
    finish = end or today
    begin = start or (finish - timedelta(days=29))
    return begin, finish


async def _posted_records(session: AsyncSession, *, warehouse_id, begin, end
                          ) -> int:
    where = ["r.status = 'posted'", "r.record_date BETWEEN :a AND :b"]
    params = {"a": begin, "b": end}
    if warehouse_id:
        where.append("r.warehouse_id = :w")
        params["w"] = str(warehouse_id)
    return int((await session.execute(
        text(f"SELECT count(*) FROM consumption_records r "
             f" WHERE {' AND '.join(where)}"), params)).scalar() or 0)


async def summary(
    session: AsyncSession, *, warehouse_id: Optional[UUID] = None,
    start: Optional[date_type] = None, end: Optional[date_type] = None,
) -> dict:
    """What was used over the window, grouped by unit and costed.

    Quantities come back as a list per unit, deliberately. There is no
    grand total of quantity because there cannot be an honest one.
    """
    begin, finish = _window(start, end)
    where = ["r.status = 'posted'", "r.record_date BETWEEN :a AND :b"]
    params = {"a": begin, "b": finish}
    if warehouse_id:
        where.append("r.warehouse_id = :w")
        params["w"] = str(warehouse_id)
    clause = " AND ".join(where)

    rows = (await session.execute(
        text(f"""
            SELECT COALESCE(l.unit, rm.unit, 'unit') AS unit,
                   COALESCE(SUM(l.quantity_consumed), 0) AS consumed,
                   COALESCE(SUM(l.quantity_damaged), 0) AS damaged,
                   COALESCE(SUM((l.quantity_consumed + l.quantity_damaged)
                                * rm.unit_cost), 0) AS cost,
                   COUNT(DISTINCT l.raw_material_id) AS items
              FROM consumption_records r
              JOIN consumption_lines l ON l.record_id = r.id
              JOIN raw_materials rm ON rm.id = l.raw_material_id
             WHERE {clause}
               AND (l.quantity_consumed > 0 OR l.quantity_damaged > 0)
          GROUP BY COALESCE(l.unit, rm.unit, 'unit')
          ORDER BY 4 DESC"""), params)).mappings().all()

    records = await _posted_records(
        session, warehouse_id=warehouse_id, begin=begin, end=finish)

    by_unit, total_cost = [], Decimal("0")
    for r in rows:
        cost = _q(r["cost"])
        total_cost += cost
        by_unit.append({
            "unit": r["unit"],
            "consumed": float(_q(r["consumed"])),
            "damaged": float(_q(r["damaged"])),
            "items": int(r["items"]),
            "cost": float(cost),
        })

    days = (finish - begin).days + 1
    return {
        "from": str(begin), "to": str(finish), "days": days,
        "posted_records": records,
        # The one figure that CAN be summed across every item.
        "total_cost": float(total_cost),
        "cost_per_operating_day": (float(total_cost / records)
                                   if records else None),
        "by_unit": by_unit,
        "note": ("Quantities are grouped by unit because they do not add "
                 "across units — pairs of gloves and litres of disinfectant "
                 "are not the same thing. Cost is the only total that spans "
                 "every item."),
        "thin": records < MIN_RECORDS_FOR_TREND,
        "thin_note": (f"Only {records} posted record(s) in this window. "
                      f"Figures are what they are, but patterns drawn from "
                      f"them are not yet meaningful."
                      if records < MIN_RECORDS_FOR_TREND else None),
    }


async def by_item(
    session: AsyncSession, *, warehouse_id: Optional[UUID] = None,
    start: Optional[date_type] = None, end: Optional[date_type] = None,
    limit: int = 50,
) -> list:
    """Per item: what was used, what was spoiled, and what it cost.

    Ordered by cost, because that is the only ordering that means the same
    thing for gloves and disinfectant.
    """
    begin, finish = _window(start, end)
    where = ["r.status = 'posted'", "r.record_date BETWEEN :a AND :b"]
    params = {"a": begin, "b": finish, "l": max(1, min(int(limit), 200))}
    if warehouse_id:
        where.append("r.warehouse_id = :w")
        params["w"] = str(warehouse_id)

    rows = (await session.execute(
        text(f"""
            SELECT rm.id, rm.name, rm.sku,
                   COALESCE(l.unit, rm.unit, 'unit') AS unit,
                   rm.unit_cost,
                   COALESCE(SUM(l.quantity_consumed), 0) AS consumed,
                   COALESCE(SUM(l.quantity_damaged), 0) AS damaged,
                   COUNT(DISTINCT r.record_date) AS days_used,
                   COALESCE(SUM((l.quantity_consumed + l.quantity_damaged)
                                * rm.unit_cost), 0) AS cost
              FROM consumption_records r
              JOIN consumption_lines l ON l.record_id = r.id
              JOIN raw_materials rm ON rm.id = l.raw_material_id
             WHERE {' AND '.join(where)}
               AND (l.quantity_consumed > 0 OR l.quantity_damaged > 0)
          GROUP BY rm.id, rm.name, rm.sku, COALESCE(l.unit, rm.unit, 'unit'),
                   rm.unit_cost
          ORDER BY cost DESC
             LIMIT :l"""), params)).mappings().all()

    total_cost = sum(_q(r["cost"]) for r in rows) or Decimal("1")
    out = []
    for r in rows:
        consumed = _q(r["consumed"])
        damaged = _q(r["damaged"])
        made = consumed + damaged
        out.append({
            "raw_material_id": str(r["id"]),
            "name": r["name"], "sku": r["sku"], "unit": r["unit"],
            "consumed": float(consumed),
            "damaged": float(damaged),
            "days_used": int(r["days_used"]),
            "cost": float(_q(r["cost"])),
            "share_of_cost_pct": float(_q(r["cost"]) / total_cost * 100),
            # Of what left the store for this item, how much was spoiled
            # rather than used. A different question from "how much did we
            # use", and the one that points at a problem.
            "waste_pct": (float(damaged / made * 100) if made > 0 else None),
            "average_per_day_used": (float(consumed / int(r["days_used"]))
                                     if r["days_used"] else None),
        })
    return out


async def daily(
    session: AsyncSession, *, warehouse_id: Optional[UUID] = None,
    start: Optional[date_type] = None, end: Optional[date_type] = None,
) -> dict:
    """Cost per day, and quantity per day per unit.

    Only days with a posted record appear. A day with no record is a day
    nobody wrote up, which is not the same as a day nothing was used, and
    plotting it as zero would invent a dip that never happened.
    """
    begin, finish = _window(start, end)
    where = ["r.status = 'posted'", "r.record_date BETWEEN :a AND :b"]
    params = {"a": begin, "b": finish}
    if warehouse_id:
        where.append("r.warehouse_id = :w")
        params["w"] = str(warehouse_id)

    rows = (await session.execute(
        text(f"""
            SELECT r.record_date,
                   COALESCE(l.unit, rm.unit, 'unit') AS unit,
                   COALESCE(SUM(l.quantity_consumed), 0) AS consumed,
                   COALESCE(SUM(l.quantity_damaged), 0) AS damaged,
                   COALESCE(SUM((l.quantity_consumed + l.quantity_damaged)
                                * rm.unit_cost), 0) AS cost
              FROM consumption_records r
              JOIN consumption_lines l ON l.record_id = r.id
              JOIN raw_materials rm ON rm.id = l.raw_material_id
             WHERE {' AND '.join(where)}
          GROUP BY r.record_date, COALESCE(l.unit, rm.unit, 'unit')
          ORDER BY r.record_date"""), params)).mappings().all()

    days: dict = {}
    for r in rows:
        day = days.setdefault(str(r["record_date"]), {
            "date": str(r["record_date"]), "cost": 0.0, "by_unit": []})
        day["cost"] += float(_q(r["cost"]))
        day["by_unit"].append({
            "unit": r["unit"],
            "consumed": float(_q(r["consumed"])),
            "damaged": float(_q(r["damaged"]))})

    series = list(days.values())
    return {
        "from": str(begin), "to": str(finish),
        "days": series,
        "plottable": len(series) >= MIN_RECORDS_FOR_TREND,
        "note": ("Only days with a posted record appear. A missing day is a "
                 "day nobody wrote up, not a day nothing was used — "
                 "plotting it as zero would invent a dip that never "
                 "happened."
                 if len(series) else "No posted records in this window."),
    }


async def compare(
    session: AsyncSession, *, warehouse_id: Optional[UUID] = None,
    start: Optional[date_type] = None, end: Optional[date_type] = None,
) -> dict:
    """This window against the one immediately before it, of equal length.

    Refuses to express a change as a percentage when either side is thin.
    A hundred percent rise from one record to two is arithmetic, not a
    trend.
    """
    begin, finish = _window(start, end)
    length = (finish - begin).days + 1
    prev_end = begin - timedelta(days=1)
    prev_begin = prev_end - timedelta(days=length - 1)

    now = await summary(session, warehouse_id=warehouse_id,
                        start=begin, end=finish)
    before = await summary(session, warehouse_id=warehouse_id,
                           start=prev_begin, end=prev_end)

    comparable = (now["posted_records"] >= MIN_RECORDS_FOR_TREND
                  and before["posted_records"] >= MIN_RECORDS_FOR_TREND)

    change = None
    if comparable and before["total_cost"] > 0:
        change = ((now["total_cost"] - before["total_cost"])
                  / before["total_cost"] * 100)

    return {
        "current": now,
        "previous": before,
        "cost_change_pct": change,
        "comparable": comparable,
        "note": (None if comparable else
                 (f"Not comparable yet: {now['posted_records']} record(s) in "
                  f"this window against {before['posted_records']} in the "
                  f"one before. At least {MIN_RECORDS_FOR_TREND} on each "
                  f"side are needed before a change means anything.")),
    }


async def variances(
    session: AsyncSession, *, warehouse_id: Optional[UUID] = None,
    start: Optional[date_type] = None, end: Optional[date_type] = None,
) -> list:
    """Where the shelf disagreed with the arithmetic.

    Reported as an observation. A repeated shortfall on one item is worth
    somebody looking at; it is not evidence of anything on its own, and this
    does not suggest otherwise.
    """
    begin, finish = _window(start, end)
    where = ["r.status = 'posted'", "r.record_date BETWEEN :a AND :b",
             "l.physical_closing IS NOT NULL"]
    params = {"a": begin, "b": finish}
    if warehouse_id:
        where.append("r.warehouse_id = :w")
        params["w"] = str(warehouse_id)

    rows = (await session.execute(
        text(f"""
            SELECT rm.id, rm.name, COALESCE(l.unit, rm.unit) AS unit,
                   r.record_date, r.record_number,
                   l.opening_balance, l.quantity_consumed,
                   l.quantity_damaged, l.physical_closing,
                   l.discrepancy_reason
              FROM consumption_records r
              JOIN consumption_lines l ON l.record_id = r.id
              JOIN raw_materials rm ON rm.id = l.raw_material_id
             WHERE {' AND '.join(where)}
          ORDER BY r.record_date DESC, rm.name"""), params)).mappings().all()

    # Receipts have to be added back in to reproduce the expected closing
    # the record showed at the time.
    out = []
    for r in rows:
        received = _q((await session.execute(
            text("""SELECT COALESCE(SUM(quantity), 0) FROM stock_movements
                     WHERE raw_material_id = :r AND created_at::date = :d
                       AND movement_type IN
                           ('IN','TRANSIT_IN','TRANSFER_IN','RETURN',
                            'ADJUST_IN')"""),
            {"r": str(r["id"]), "d": r["record_date"]})).scalar())
        expected = (_q(r["opening_balance"]) + received
                    - _q(r["quantity_consumed"]) - _q(r["quantity_damaged"]))
        counted = _q(r["physical_closing"])
        if counted == expected:
            continue
        out.append({
            "raw_material_id": str(r["id"]),
            "name": r["name"], "unit": r["unit"],
            "record_date": str(r["record_date"]),
            "record_number": r["record_number"],
            "expected": float(expected),
            "counted": float(counted),
            "variance": float(counted - expected),
            "reason": r["discrepancy_reason"],
        })

    # A one-off is noise. The same item, repeatedly, is a question.
    counts: dict = {}
    for entry in out:
        counts[entry["raw_material_id"]] = counts.get(
            entry["raw_material_id"], 0) + 1
    for entry in out:
        entry["occurrences_in_window"] = counts[entry["raw_material_id"]]
        entry["repeated"] = counts[entry["raw_material_id"]] > 1
    return out


async def wastage(
    session: AsyncSession, *, warehouse_id: Optional[UUID] = None,
    start: Optional[date_type] = None, end: Optional[date_type] = None,
) -> list:
    """Items being spoiled rather than used, worst share first.

    Share rather than quantity: ten pairs of gloves out of ten thousand is
    nothing, and ten out of twenty is a problem with how they are stored.
    """
    rows = await by_item(session, warehouse_id=warehouse_id,
                         start=start, end=end, limit=200)
    spoiled = [r for r in rows if (r["damaged"] or 0) > 0]
    spoiled.sort(key=lambda r: (r["waste_pct"] or 0), reverse=True)
    return spoiled
