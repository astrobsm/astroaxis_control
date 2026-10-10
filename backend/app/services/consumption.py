"""The end-of-day consumables record: open it, fill it in, post it once.

POSTING IS THE ONLY THING THAT MOVES STOCK
==========================================
Opening a record, typing into it, submitting it and approving it all change
nothing anybody can count. `post` is the single place a movement is written,
and it writes through `apply_stock_movement` -- the same locking, balance-
updating ledger function everything else uses. There is no second stock
balance here that could disagree with the first.

IDEMPOTENT BY THE DATABASE, NOT BY A CHECK
==========================================
`posting_reference` is UNIQUE, and `post` claims it in the same UPDATE that
sets the status:

    UPDATE ... SET status='posted', posting_reference=:ref
     WHERE id=:id AND status='approved'

A double-clicked button, a retried request and a sync retry all race for
that row. One wins; the rest see zero rows affected and return without
writing a movement. Checking the status first and writing afterwards leaves
a window both requests pass through, which is how consumption gets deducted
twice.

RECEIPTS ARE SHOWN, NOT POSTED
==============================
A delivery that arrived during the day is already in the ledger -- whoever
received it put it there. The record displays receipts so the day's
arithmetic reads correctly, and posts only consumption and damage. Posting
receipts again would add the same cartons a second time.

So `receipts` is read from `stock_movements`, never stored. A stored copy
would be a second version of a fact that already exists.

THE SHELF DOES NOT OVERWRITE THE LEDGER
=======================================
If the count says 74 and the arithmetic says 80, the difference is recorded
against the line and left for somebody to explain. Setting the balance to 74
would destroy the only evidence that six went missing.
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

from app.services import messaging as msg
from app.services.inventory import apply_stock_movement

OPEN_STATUSES = ("draft", "returned")


def _q(value) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def _name(actor) -> Optional[str]:
    if actor is None:
        return None
    return (getattr(actor, "full_name", None)
            or getattr(actor, "username", None))


def _id(actor) -> Optional[str]:
    return str(actor.id) if actor is not None else None


async def _event(session: AsyncSession, *, record_id, event: str, actor=None,
                 detail: Optional[str] = None, reason: Optional[str] = None,
                 from_status: Optional[str] = None,
                 to_status: Optional[str] = None) -> None:
    await session.execute(
        text("""INSERT INTO consumption_events
                    (record_id, event, from_status, to_status, detail, reason,
                     actor_id, actor_name)
                VALUES (:r, :e, :f, :t, :d, :rs, :ai, :an)"""),
        {"r": str(record_id), "e": event, "f": from_status, "t": to_status,
         "d": detail, "rs": reason, "ai": _id(actor), "an": _name(actor)})


# ---------------------------------------------------------------------------
# Opening
# ---------------------------------------------------------------------------

async def open_record(
    session: AsyncSession, *, warehouse_id: UUID,
    record_date: Optional[date_type] = None, shift: Optional[str] = None,
    actor=None,
) -> dict:
    """Start a day's record, loaded with every active consumable.

    Every tracked item appears, including ones used none of. A day that
    simply omits an item is indistinguishable from a day nobody looked at
    it, and the spec is explicit that zero usage is a fact worth recording.
    """
    on = record_date or date_type.today()

    existing = (await session.execute(
        text("""SELECT id, record_number, status FROM consumption_records
                 WHERE warehouse_id = :w AND record_date = :d
                   AND COALESCE(shift, '') = COALESCE(:s, '')
                   AND status <> 'reversed'"""),
        {"w": str(warehouse_id), "d": on, "s": shift})).mappings().first()
    if existing:
        return {"record_id": str(existing["id"]),
                "record_number": existing["record_number"],
                "status": existing["status"], "reused": True,
                "detail": (f"{existing['record_number']} already covers that "
                           f"day and is {existing['status']}.")}

    warehouse = (await session.execute(
        text("SELECT name FROM warehouses WHERE id = :w"),
        {"w": str(warehouse_id)})).scalar()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    record_id = uuid.uuid4()
    number = f"EOD-{on.strftime('%y%m%d')}-{uuid.uuid4().hex[:5].upper()}"

    await session.execute(
        text("""INSERT INTO consumption_records
                    (id, record_number, warehouse_id, record_date, shift,
                     status, recorded_by, recorded_by_name)
                VALUES (:i, :n, :w, :d, :s, 'draft', :by, :byn)"""),
        {"i": str(record_id), "n": number, "w": str(warehouse_id), "d": on,
         "s": shift, "by": _id(actor), "byn": _name(actor)})

    # The opening balance is a statement about a moment that has passed, so
    # it is snapshotted. Recomputing it tomorrow would give a different
    # answer and silently change what the record says happened.
    items = (await session.execute(
        text("""SELECT rm.id, rm.unit,
                       COALESCE(sl.current_stock, 0) AS on_hand
                  FROM raw_materials rm
             LEFT JOIN stock_levels sl
                    ON sl.raw_material_id = rm.id
                   AND sl.warehouse_id = :w
                 WHERE rm.is_consumable AND rm.is_active
              ORDER BY rm.name"""),
        {"w": str(warehouse_id)})).mappings().all()

    for item in items:
        await session.execute(
            text("""INSERT INTO consumption_lines
                        (record_id, raw_material_id, opening_balance, unit)
                    VALUES (:r, :m, :o, :u)"""),
            {"r": str(record_id), "m": str(item["id"]),
             "o": float(_q(item["on_hand"])), "u": item["unit"]})

    await _event(session, record_id=record_id, event="OPENED", actor=actor,
                 to_status="draft",
                 detail=(f"{len(items)} consumable(s) at {warehouse} "
                         f"on {on}."))

    return {"record_id": str(record_id), "record_number": number,
            "status": "draft", "reused": False, "lines": len(items),
            "detail": (f"{number} opened with {len(items)} item(s). Nothing "
                       f"has been deducted — that happens when it is "
                       f"posted.")}


async def _receipts(session: AsyncSession, *, warehouse_id, on: date_type
                    ) -> dict:
    """What arrived that day, read from the ledger rather than stored.

    Whoever received the delivery already posted it. Storing a second copy
    here would create two versions of one fact.
    """
    rows = (await session.execute(
        text("""SELECT sm.raw_material_id,
                       COALESCE(SUM(sm.quantity), 0) AS received
                  FROM stock_movements sm
                 WHERE sm.warehouse_id = :w
                   AND sm.raw_material_id IS NOT NULL
                   AND sm.created_at::date = :d
                   AND sm.movement_type IN
                       ('IN','TRANSIT_IN','TRANSFER_IN','RETURN','ADJUST_IN')
              GROUP BY sm.raw_material_id"""),
        {"w": str(warehouse_id), "d": on})).mappings().all()
    return {str(r["raw_material_id"]): _q(r["received"]) for r in rows}


async def detail(session: AsyncSession, *, record_id: UUID) -> dict:
    """One record, with the day's arithmetic worked out."""
    head = (await session.execute(
        text("""SELECT r.*, w.name AS warehouse_name
                  FROM consumption_records r
             LEFT JOIN warehouses w ON w.id = r.warehouse_id
                 WHERE r.id = :i"""),
        {"i": str(record_id)})).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Record not found.")

    received = await _receipts(session, warehouse_id=head["warehouse_id"],
                               on=head["record_date"])

    rows = (await session.execute(
        text("""SELECT l.*, rm.name, rm.sku, rm.reorder_level,
                       rm.critical_level
                  FROM consumption_lines l
                  JOIN raw_materials rm ON rm.id = l.raw_material_id
                 WHERE l.record_id = :r
              ORDER BY rm.name"""),
        {"r": str(record_id)})).mappings().all()

    lines, flagged = [], 0
    for r in rows:
        opening = _q(r["opening_balance"])
        got = received.get(str(r["raw_material_id"]), Decimal("0"))
        used = _q(r["quantity_consumed"])
        damaged = _q(r["quantity_damaged"])
        expected = opening + got - used - damaged
        physical = (_q(r["physical_closing"])
                    if r["physical_closing"] is not None else None)
        variance = (physical - expected) if physical is not None else None
        if variance is not None and variance != 0:
            flagged += 1

        lines.append({
            "line_id": str(r["id"]),
            "raw_material_id": str(r["raw_material_id"]),
            "name": r["name"], "sku": r["sku"], "unit": r["unit"],
            "opening_balance": float(opening),
            "receipts": float(got),
            "quantity_consumed": float(used),
            "quantity_damaged": float(damaged),
            "damage_reason": r["damage_reason"],
            "expected_closing": float(expected),
            "physical_closing": float(physical) if physical is not None else None,
            "variance": float(variance) if variance is not None else None,
            "discrepancy_reason": r["discrepancy_reason"],
            "remarks": r["remarks"],
            "reorder_level": (float(_q(r["reorder_level"]))
                              if r["reorder_level"] is not None else None),
        })

    h = dict(head)
    h["id"] = str(h["id"])
    h["can_edit"] = h["status"] in OPEN_STATUSES
    h["lines_with_variance"] = flagged

    events = (await session.execute(
        text("""SELECT event, from_status, to_status, detail, reason,
                       actor_name, created_at
                  FROM consumption_events WHERE record_id = :r
              ORDER BY created_at"""),
        {"r": str(record_id)})).mappings().all()

    return {"record": h, "lines": lines, "events": [dict(e) for e in events]}


# ---------------------------------------------------------------------------
# Filling in
# ---------------------------------------------------------------------------

async def save_lines(
    session: AsyncSession, *, record_id: UUID, lines: list, actor=None,
    remarks: Optional[str] = None,
) -> dict:
    """Save the day's figures. Moves no stock.

    `lines` is a list of {line_id, quantity_consumed, quantity_damaged,
    damage_reason, physical_closing, discrepancy_reason, remarks}.
    """
    head = (await session.execute(
        text("SELECT status, record_number FROM consumption_records "
             " WHERE id = :i FOR UPDATE"),
        {"i": str(record_id)})).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Record not found.")
    if head["status"] not in OPEN_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(f"{head['record_number']} is {head['status']} and can no "
                    f"longer be edited. Corrections go through a reversal."))

    known = {str(r[0]) for r in (await session.execute(
        text("SELECT id FROM consumption_lines WHERE record_id = :r"),
        {"r": str(record_id)})).all()}

    saved = 0
    for line in lines:
        line_id = str(line.get("line_id"))
        if line_id not in known:
            raise HTTPException(
                status_code=400,
                detail="A line on this form is not part of this record.")

        used = _q(line.get("quantity_consumed"))
        damaged = _q(line.get("quantity_damaged"))
        if used < 0 or damaged < 0:
            raise HTTPException(
                status_code=400,
                detail="A negative quantity cannot have been used.")
        reason = (line.get("damage_reason") or "").strip() or None
        if damaged > 0 and (not reason or len(reason) < 3):
            raise HTTPException(
                status_code=400,
                detail=("Damaged stock needs a reason. Writing it off "
                        "destroys value with no counterparty, and an "
                        "unexplained write-off cannot be told from theft."))

        physical = line.get("physical_closing")
        await session.execute(
            text("""UPDATE consumption_lines
                       SET quantity_consumed = :u, quantity_damaged = :d,
                           damage_reason = :dr,
                           physical_closing = :pc,
                           discrepancy_reason = :drr,
                           remarks = :rm
                     WHERE id = :i AND record_id = :r"""),
            {"u": float(used), "d": float(damaged), "dr": reason,
             "pc": (float(_q(physical)) if physical not in (None, "")
                    else None),
             "drr": (line.get("discrepancy_reason") or "").strip() or None,
             "rm": (line.get("remarks") or "").strip() or None,
             "i": line_id, "r": str(record_id)})
        saved += 1

    await session.execute(
        text("""UPDATE consumption_records
                   SET remarks = COALESCE(:rm, remarks), updated_at = NOW()
                 WHERE id = :i"""),
        {"rm": remarks, "i": str(record_id)})
    await _event(session, record_id=record_id, event="SAVED", actor=actor,
                 detail=f"{saved} line(s) saved. Nothing deducted yet.")
    return {"saved": saved,
            "detail": (f"Saved. {saved} line(s) recorded — no stock has "
                       f"moved, and none will until this is posted.")}


# ---------------------------------------------------------------------------
# The workflow
# ---------------------------------------------------------------------------

async def _transition(session: AsyncSession, *, record_id, expected: tuple,
                      to_status: str, actor, event: str,
                      reason: Optional[str] = None,
                      extra_sql: str = "") -> dict:
    head = (await session.execute(
        text("SELECT status, record_number FROM consumption_records "
             " WHERE id = :i FOR UPDATE"),
        {"i": str(record_id)})).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Record not found.")
    if head["status"] not in expected:
        raise HTTPException(
            status_code=400,
            detail=(f"{head['record_number']} is {head['status']}; this step "
                    f"expects {' or '.join(expected)}."))

    await session.execute(
        text(f"""UPDATE consumption_records
                    SET status = :s, updated_at = NOW() {extra_sql}
                  WHERE id = :i"""),
        {"s": to_status, "i": str(record_id), "by": _id(actor),
         "byn": _name(actor), "reason": reason})
    await _event(session, record_id=record_id, event=event, actor=actor,
                 from_status=head["status"], to_status=to_status,
                 reason=reason)
    return {"record_number": head["record_number"], "status": to_status}


async def submit(session: AsyncSession, *, record_id: UUID, actor=None) -> dict:
    """Hand the record on for checking."""
    out = await _transition(
        session, record_id=record_id, expected=OPEN_STATUSES,
        to_status="submitted", actor=actor, event="SUBMITTED",
        extra_sql=", submitted_at = NOW()")
    return out | {"detail": (f"{out['record_number']} submitted. Still no "
                             f"stock has moved.")}


async def approve(session: AsyncSession, *, record_id: UUID, actor=None) -> dict:
    """Check somebody else's figures.

    The person who recorded a day cannot be the one who checks it, when the
    policy requires a check at all. A record checked by its own author is a
    record nobody checked.
    """
    head = (await session.execute(
        text("SELECT recorded_by, record_number FROM consumption_records "
             " WHERE id = :i"), {"i": str(record_id)})).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Record not found.")

    required = await msg.get_setting(
        session, "CONSUMPTION_REQUIRE_APPROVAL", True)
    if (required and head["recorded_by"] and actor is not None
            and str(head["recorded_by"]) == str(actor.id)):
        raise HTTPException(
            status_code=403,
            detail=("You recorded these figures, so you cannot also be the "
                    "one who checks them. A record checked by its own author "
                    "is a record nobody checked."))

    out = await _transition(
        session, record_id=record_id, expected=("submitted",),
        to_status="approved", actor=actor, event="APPROVED",
        extra_sql=(", verified_by = :by, verified_by_name = :byn, "
                   "verified_at = NOW()"))
    return out | {"detail": (f"{out['record_number']} approved. Post it to "
                             f"deduct the stock.")}


async def send_back(session: AsyncSession, *, record_id: UUID, reason: str,
                    actor=None) -> dict:
    """Return a record for correction, with a reason."""
    if len((reason or "").strip()) < 3:
        raise HTTPException(
            status_code=400,
            detail="Say what needs correcting, or the record comes straight "
                   "back unchanged.")
    out = await _transition(
        session, record_id=record_id, expected=("submitted", "approved"),
        to_status="returned", actor=actor, event="RETURNED",
        reason=reason.strip(), extra_sql=", return_reason = :reason")
    return out | {"detail": f"{out['record_number']} returned for correction."}


# ---------------------------------------------------------------------------
# Posting -- the only thing here that moves stock
# ---------------------------------------------------------------------------

async def post(session: AsyncSession, *, record_id: UUID, actor=None) -> dict:
    """Write the day's movements. Exactly once, whatever the caller does.

    The reference is claimed in the same UPDATE that sets the status, so two
    requests racing cannot both win. The loser sees zero rows and returns
    without writing anything.
    """
    head = (await session.execute(
        text("""SELECT id, record_number, status, warehouse_id, record_date,
                       posting_reference
                  FROM consumption_records WHERE id = :i FOR UPDATE"""),
        {"i": str(record_id)})).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Record not found.")

    if head["status"] == "posted":
        return {"record_number": head["record_number"], "posted": False,
                "already": True,
                "detail": (f"{head['record_number']} was already posted. "
                           f"Nothing was deducted a second time.")}

    required = await msg.get_setting(
        session, "CONSUMPTION_REQUIRE_APPROVAL", True)
    allowed_from = ("approved",) if required else ("approved", "submitted")
    if head["status"] not in allowed_from:
        raise HTTPException(
            status_code=400,
            detail=(f"{head['record_number']} is {head['status']}; only "
                    f"{' or '.join(allowed_from)} records can be posted."))

    lines = (await session.execute(
        text("""SELECT l.id, l.raw_material_id, l.quantity_consumed,
                       l.quantity_damaged, l.damage_reason, l.unit,
                       l.physical_closing, l.opening_balance,
                       rm.name, rm.unit_cost
                  FROM consumption_lines l
                  JOIN raw_materials rm ON rm.id = l.raw_material_id
                 WHERE l.record_id = :r"""),
        {"r": str(record_id)})).mappings().all()

    moving = [l for l in lines
              if _q(l["quantity_consumed"]) > 0 or _q(l["quantity_damaged"]) > 0]
    if not moving:
        raise HTTPException(
            status_code=400,
            detail=("Nothing was used or damaged on this record, so there is "
                    "nothing to post. Return it if that is wrong."))

    # Check every line before moving any of it. Refusing halfway leaves a
    # record that is neither posted nor not.
    allow_negative = await msg.get_setting(
        session, "CONSUMPTION_ALLOW_NEGATIVE", False)
    if not allow_negative:
        shortages = []
        for line in moving:
            needed = _q(line["quantity_consumed"]) + _q(line["quantity_damaged"])
            available = _q((await session.execute(
                text("""SELECT COALESCE(current_stock, 0)
                          FROM stock_levels
                         WHERE warehouse_id = :w AND raw_material_id = :r"""),
                {"w": str(head["warehouse_id"]),
                 "r": str(line["raw_material_id"])})).scalar())
            if needed > available:
                shortages.append({
                    "name": line["name"],
                    "needed": float(needed),
                    "available": float(available),
                    "short_by": float(needed - available)})
        if shortages:
            raise HTTPException(status_code=400, detail={
                "error": "More was recorded than the store holds",
                "shortages": shortages,
                "message": ("A negative balance is a sign the records are "
                            "wrong, not a fact about the shelf. Correct the "
                            "figures, or record the difference as a counted "
                            "discrepancy.")})

    # Claim the posting. UNIQUE on posting_reference plus the status in the
    # WHERE means exactly one caller gets past here.
    reference = f"EOD-{head['record_number']}"
    claimed = await session.execute(
        text("""UPDATE consumption_records
                   SET status = 'posted', posted_at = NOW(),
                       posted_by = :by, posted_by_name = :byn,
                       posting_reference = :ref, updated_at = NOW()
                 WHERE id = :i AND status = ANY(:from_statuses)
             RETURNING id"""),
        {"by": _id(actor), "byn": _name(actor), "ref": reference,
         "i": str(record_id), "from_statuses": list(allowed_from)})
    if claimed.rowcount == 0:
        return {"record_number": head["record_number"], "posted": False,
                "already": True,
                "detail": (f"{head['record_number']} was posted by another "
                           f"request. Nothing was deducted twice.")}

    consumed_total, damaged_total = Decimal("0"), Decimal("0")
    for line in moving:
        used = _q(line["quantity_consumed"])
        damaged = _q(line["quantity_damaged"])

        if used > 0:
            await apply_stock_movement(
                session, warehouse_id=head["warehouse_id"],
                raw_material_id=line["raw_material_id"],
                movement_type="PRODUCTION_OUT", quantity=used,
                unit_cost=line["unit_cost"],
                reference=f"{reference}: consumed",
                created_by=(actor.id if actor is not None else None),
                allow_negative=bool(allow_negative))
            consumed_total += used

        if damaged > 0:
            # Written off, not consumed. Separate movement type so loss
            # reporting can tell the two apart -- a factory using more than
            # it should and a factory spoiling what it has are different
            # problems with different answers.
            await apply_stock_movement(
                session, warehouse_id=head["warehouse_id"],
                raw_material_id=line["raw_material_id"],
                movement_type="DAMAGE", quantity=damaged,
                unit_cost=line["unit_cost"],
                reference=f"{reference}: {line['damage_reason']}",
                created_by=(actor.id if actor is not None else None),
                allow_negative=bool(allow_negative))
            damaged_total += damaged

    # A physical count that disagrees is recorded and left for somebody to
    # explain. Setting the balance to match would destroy the only evidence
    # that something went missing.
    variances = 0
    received = await _receipts(session, warehouse_id=head["warehouse_id"],
                               on=head["record_date"])
    for line in lines:
        if line["physical_closing"] is None:
            continue
        expected = (_q(line["opening_balance"])
                    + received.get(str(line["raw_material_id"]), Decimal("0"))
                    - _q(line["quantity_consumed"])
                    - _q(line["quantity_damaged"]))
        if _q(line["physical_closing"]) != expected:
            variances += 1

    if variances:
        await _event(
            session, record_id=record_id, event="DISCREPANCY_RAISED",
            actor=actor,
            detail=(f"{variances} line(s) counted differently from the "
                    f"arithmetic. The balances are unchanged — the "
                    f"difference is recorded for review."))

    await _event(session, record_id=record_id, event="POSTED", actor=actor,
                 from_status=head["status"], to_status="posted",
                 detail=(f"{len(moving)} line(s): {consumed_total} consumed, "
                         f"{damaged_total} written off."))

    return {
        "record_number": head["record_number"],
        "posted": True,
        "posting_reference": reference,
        "lines_posted": len(moving),
        "total_consumed": float(consumed_total),
        "total_damaged": float(damaged_total),
        "variances": variances,
        "detail": (
            f"{head['record_number']} posted. {consumed_total} consumed and "
            f"{damaged_total} written off across {len(moving)} item(s)."
            + (f" {variances} line(s) were counted differently from the "
               f"arithmetic — the balances are unchanged and the difference "
               f"is recorded." if variances else "")),
    }


async def reverse(session: AsyncSession, *, record_id: UUID, reason: str,
                  actor=None) -> dict:
    """Undo a posted record by posting its opposite. Nothing is deleted.

    Correcting the books by rewriting history is what an audit trail exists
    to prevent, so both the original movements and their mirror remain.
    """
    if len((reason or "").strip()) < 5:
        raise HTTPException(
            status_code=400,
            detail="Say why this is being reversed, in a sentence.")

    head = (await session.execute(
        text("""SELECT record_number, status, warehouse_id, posting_reference
                  FROM consumption_records WHERE id = :i FOR UPDATE"""),
        {"i": str(record_id)})).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Record not found.")
    if head["status"] != "posted":
        raise HTTPException(
            status_code=400,
            detail=f"{head['record_number']} is {head['status']}, not posted.")

    lines = (await session.execute(
        text("""SELECT l.raw_material_id, l.quantity_consumed,
                       l.quantity_damaged, rm.unit_cost
                  FROM consumption_lines l
                  JOIN raw_materials rm ON rm.id = l.raw_material_id
                 WHERE l.record_id = :r"""),
        {"r": str(record_id)})).mappings().all()

    for line in lines:
        used = _q(line["quantity_consumed"])
        damaged = _q(line["quantity_damaged"])
        if used > 0:
            await apply_stock_movement(
                session, warehouse_id=head["warehouse_id"],
                raw_material_id=line["raw_material_id"],
                movement_type="PRODUCTION_IN", quantity=used,
                unit_cost=line["unit_cost"],
                reference=f"Reversal of {head['posting_reference']}",
                created_by=(actor.id if actor is not None else None))
        if damaged > 0:
            await apply_stock_movement(
                session, warehouse_id=head["warehouse_id"],
                raw_material_id=line["raw_material_id"],
                movement_type="ADJUST_IN", quantity=damaged,
                unit_cost=line["unit_cost"],
                reference=f"Reversal of {head['posting_reference']}",
                created_by=(actor.id if actor is not None else None))

    await session.execute(
        text("""UPDATE consumption_records
                   SET status = 'reversed', reversed_at = NOW(),
                       reversed_by = :by, reversal_reason = :r,
                       updated_at = NOW()
                 WHERE id = :i"""),
        {"by": _id(actor), "r": reason.strip(), "i": str(record_id)})
    await _event(session, record_id=record_id, event="REVERSED", actor=actor,
                 from_status="posted", to_status="reversed",
                 reason=reason.strip())

    return {"record_number": head["record_number"],
            "detail": ("Reversed. The original movements stand and their "
                       "mirror has been posted; the day can now be recorded "
                       "again.")}


async def listing(session: AsyncSession, *, status: Optional[str] = None,
                  limit: int = 60) -> list:
    """Records, newest day first."""
    where, params = [], {"l": max(1, min(int(limit), 300))}
    if status and status.lower() != "all":
        where.append("lower(r.status) = :s")
        params["s"] = status.lower()
    clause = ("WHERE " + " AND ".join(where)) if where else ""

    rows = (await session.execute(
        text(f"""
            SELECT r.id, r.record_number, r.record_date, r.shift, r.status,
                   r.recorded_by_name, r.verified_by_name, r.posted_at,
                   r.remarks, w.name AS warehouse_name,
                   (SELECT count(*) FROM consumption_lines l
                     WHERE l.record_id = r.id) AS line_count,
                   (SELECT COALESCE(sum(l.quantity_consumed), 0)
                      FROM consumption_lines l WHERE l.record_id = r.id)
                     AS total_consumed,
                   (SELECT COALESCE(sum(l.quantity_damaged), 0)
                      FROM consumption_lines l WHERE l.record_id = r.id)
                     AS total_damaged
              FROM consumption_records r
         LEFT JOIN warehouses w ON w.id = r.warehouse_id
            """ + clause + """
          ORDER BY r.record_date DESC, r.created_at DESC
             LIMIT :l"""), params)).mappings().all()
    return [dict(r) | {"id": str(r["id"])} for r in rows]
