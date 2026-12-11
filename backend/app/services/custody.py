"""Chain of custody: one person releases goods, a different person accepts them.

THE ONE RULE
============
`received_by` may not equal `dispatched_by`. Enforced here, and again by a
CHECK constraint, because a custody chain where both signatures can be the
same hand records nothing that a determined person could not simply assert.

This is the stock equivalent of the only separation-of-duties control that
previously existed in this system -- `wallet.py` refusing to let somebody
decide their own request for funds. Goods deserve the same.

IN TRANSIT IS A REAL QUANTITY
=============================
Stock leaves the sender the moment it is dispatched and arrives only when
somebody accepts it. In between it is in transit: owned by neither store,
visible to both, and counted by `in_transit()`.

The alternative -- leave it with the sender until acknowledged -- makes a van
that never arrived look like full shelves, which is precisely the failure a
custody chain exists to catch.

The figure is DERIVED (dispatched minus received, over open transfers), not
stored. A stored copy of a fact that lives elsewhere starts rotting the
moment somebody corrects a receipt.

WHAT ARRIVED IS WHAT IS RECORDED
================================
The receiver enters the quantity that actually turned up. A shortfall is not
absorbed by the sending store and not quietly credited to the receiving one:
it stays on the transfer as an open discrepancy until a named person
explains it. Silently reconciling a difference is how stock losses become
invisible.

SEVEN HAND-OFFS, ONE MECHANISM
==============================
    GOODS_IN             supplier        -> factory store
    RAW_TO_PRODUCTION    factory store   -> the floor
    PRODUCTION_TO_STORE  the floor       -> finished goods
    STORE_TO_SALES       finished goods  -> sales warehouse
    SALES_TO_VEHICLE     sales warehouse -> a vehicle
    DAMAGE_RETURN        anywhere        -> a damage store
    WAREHOUSE            anything else

They differ in who is allowed to release and who is allowed to accept, and
in nothing else. One mechanism, seven policies.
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

# Who may release, and who may accept, each kind of hand-off.
#
# Admin appears in every list because somebody has to be able to unstick a
# process at eight in the evening. That is a deliberate trade, not an
# oversight: the audit log names them either way.
KINDS: dict[str, dict] = {
    "GOODS_IN": {
        "label": "Supplier delivery into the factory store",
        "release": ("admin", "procurement", "sales_staff"),
        "accept": ("admin", "factory_supervisor", "production_staff"),
    },
    "RAW_TO_PRODUCTION": {
        "label": "Raw materials out to production",
        "release": ("admin", "factory_supervisor"),
        "accept": ("admin", "factory_supervisor", "production_staff"),
    },
    "PRODUCTION_TO_STORE": {
        "label": "Finished goods into the factory store",
        "release": ("admin", "factory_supervisor", "production_staff"),
        "accept": ("admin", "factory_supervisor"),
    },
    "STORE_TO_SALES": {
        "label": "Finished goods out to a sales warehouse",
        "release": ("admin", "factory_supervisor"),
        "accept": ("admin", "sales_staff"),
    },
    "SALES_TO_VEHICLE": {
        "label": "Goods loaded onto a vehicle for delivery",
        "release": ("admin", "sales_staff"),
        "accept": ("admin", "warehouse_logistics", "sales_staff"),
        # The ONE hand-off that moves no stock. Goods for a delivery leave
        # stock_levels when the invoice is raised, in payment_tracking.py --
        # services/delivery.py says so in capitals for the same reason.
        # Deducting again at loading would take the same cartons out twice,
        # quietly, in a way that is almost impossible to unpick afterwards
        # because both deductions look legitimate.
        #
        # So this records the two signatures the manifest never had, and
        # leaves the goods where the invoice put them.
        "moves_stock": False,
        "needs_manifest": True,
    },
    "DAMAGE_RETURN": {
        "label": "Damaged goods returned to a damage store",
        "release": ("admin", "factory_supervisor", "sales_staff",
                    "production_staff", "warehouse_logistics"),
        "accept": ("admin", "factory_supervisor", "sales_staff"),
    },
    "WAREHOUSE": {
        "label": "Warehouse to warehouse",
        "release": ("admin", "factory_supervisor", "sales_staff"),
        "accept": ("admin", "factory_supervisor", "sales_staff"),
    },
}

CONDITIONS = ("good", "short", "over", "damaged", "rejected")


# Releasing goods to a vehicle is the last moment anybody from this company
# holds the cartons. After that the next person to look at the batch number is
# the customer. So this is where the batch and the expiry get checked against
# the physical goods rather than against the record that was already believed.
#
# Internal warehouse moves are not on this list: the goods stay in the
# company's hands and the next custody step checks them again anyway.
CONFIRM_BATCH_BEFORE_RELEASE = ("SALES_TO_VEHICLE",)


def _money(value) -> Decimal:
    return Decimal(str(value or 0))


def _name(actor) -> Optional[str]:
    if actor is None:
        return None
    return (getattr(actor, "full_name", None)
            or getattr(actor, "username", None))


def _role(actor) -> Optional[str]:
    return getattr(actor, "role", None) if actor is not None else None


def _id(actor) -> Optional[str]:
    return str(actor.id) if actor is not None else None


async def _event(session: AsyncSession, *, transfer_id, event: str,
                 actor=None, detail: Optional[str] = None,
                 reason: Optional[str] = None,
                 from_status: Optional[str] = None,
                 to_status: Optional[str] = None) -> None:
    await session.execute(
        text("""INSERT INTO stock_transfer_events
                    (transfer_id, event, from_status, to_status, detail,
                     reason, actor_id, actor_name, actor_role)
                VALUES (:t, :e, :f, :s, :d, :r, :ai, :an, :ar)"""),
        {"t": str(transfer_id), "e": event, "f": from_status, "s": to_status,
         "d": detail, "r": reason, "ai": _id(actor), "an": _name(actor),
         "ar": _role(actor)})


def _may(actor, kind: str, action: str) -> None:
    """Refuse early and say which role would be allowed.

    'Permission denied' tells somebody nothing. Naming the roles tells them
    who to go and find.
    """
    allowed = KINDS[kind][action]
    role = (_role(actor) or "").lower()
    if role not in allowed:
        raise HTTPException(
            status_code=403,
            detail=(f"Your role ({role or 'unknown'}) cannot {action} a "
                    f"{KINDS[kind]['label'].lower()}. Allowed: "
                    f"{', '.join(allowed)}."))


async def _number(session: AsyncSession, kind: str) -> str:
    prefix = {"GOODS_IN": "GRN", "RAW_TO_PRODUCTION": "RMI",
              "PRODUCTION_TO_STORE": "FGI", "STORE_TO_SALES": "STS",
              "SALES_TO_VEHICLE": "LOD", "DAMAGE_RETURN": "DMR",
              }.get(kind, "TRF")
    stamp = datetime.now(timezone.utc).strftime("%y%m%d")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:6].upper()}"


async def _warehouse(session: AsyncSession, warehouse_id) -> dict:
    row = (await session.execute(
        text("SELECT id, name FROM warehouses WHERE id = :w"),
        {"w": str(warehouse_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    return dict(row)


# ---------------------------------------------------------------------------
# Releasing
# ---------------------------------------------------------------------------

async def dispatch(
    session: AsyncSession, *, kind: str, from_warehouse_id: UUID,
    to_warehouse_id: UUID, lines: list, reason: str, actor=None,
    carrier_name: Optional[str] = None, carrier_phone: Optional[str] = None,
    vehicle_details: Optional[str] = None, waybill_number: Optional[str] = None,
    notes: Optional[str] = None, manifest_id: Optional[UUID] = None,
) -> dict:
    """Release goods. They leave the sender now and arrive on acceptance.

    `lines` is a list of dicts, each naming EITHER product_id OR
    raw_material_id, plus `quantity` and optionally `batch_id` and `unit`.

    For the kinds in `CONFIRM_BATCH_BEFORE_RELEASE`, each product line must
    also carry `confirmed_batch_number` and `confirmed_expiry_date` -- what
    the person releasing the goods actually read off the cartons. They are
    checked against the batch record and the release is refused if the two
    disagree, because that disagreement is exactly what nobody wants to
    discover during a recall.
    """
    kind = (kind or "WAREHOUSE").upper()
    if kind not in KINDS:
        raise HTTPException(status_code=400,
                            detail=f"Unknown kind of transfer: {kind}.")
    _may(actor, kind, "release")

    if actor is None:
        raise HTTPException(
            status_code=401,
            detail="Releasing goods needs a signed-in user, by definition.")
    if str(from_warehouse_id) == str(to_warehouse_id):
        raise HTTPException(
            status_code=400,
            detail="A transfer needs two different stores.")
    if not lines:
        raise HTTPException(status_code=400,
                            detail="A transfer with no items is not a transfer.")
    if len((reason or "").strip()) < 3:
        raise HTTPException(
            status_code=400,
            detail="Say why these goods are moving. A movement nobody can "
                   "explain afterwards is the one worth explaining now.")

    spec = KINDS[kind]
    moves_stock = spec.get("moves_stock", True)
    if spec.get("needs_manifest") and manifest_id is None:
        raise HTTPException(
            status_code=400,
            detail=("A van load belongs to a delivery run. Pick the manifest "
                    "these goods are being loaded for, so the same cartons "
                    "are not tracked in two places that can disagree."))
    if manifest_id is not None:
        exists = (await session.execute(
            text("SELECT manifest_number FROM delivery_manifests "
                 " WHERE id = :m"), {"m": str(manifest_id)})).scalar()
        if not exists:
            raise HTTPException(status_code=404,
                                detail="That delivery manifest does not exist.")

    source = await _warehouse(session, from_warehouse_id)
    target = await _warehouse(session, to_warehouse_id)

    transfer_id = uuid.uuid4()
    number = await _number(session, kind)

    await session.execute(
        text("""INSERT INTO warehouse_transfers
                    (id, transfer_number, from_warehouse_id, to_warehouse_id,
                     reason, status, transfer_kind, notes,
                     created_by, dispatched_by, dispatched_by_name,
                     dispatched_at, carrier_name, carrier_phone,
                     vehicle_details, waybill_number, manifest_id,
                     moves_stock, created_at, updated_at)
                VALUES (:i, :n, :f, :t, :r, 'in_transit', :k, :notes,
                        :by, :by, :byn, NOW(), :cn, :cp, :vd, :wb, :mf,
                        :ms, NOW(), NOW())"""),
        {"i": str(transfer_id), "n": number, "f": str(from_warehouse_id),
         "t": str(to_warehouse_id), "r": reason.strip(), "k": kind,
         "notes": notes, "by": _id(actor), "byn": _name(actor),
         "cn": carrier_name, "cp": carrier_phone, "vd": vehicle_details,
         "wb": waybill_number,
         "mf": str(manifest_id) if manifest_id else None,
         "ms": moves_stock})

    recorded = []
    for raw in lines:
        product_id = raw.get("product_id")
        material_id = raw.get("raw_material_id")
        if bool(product_id) == bool(material_id):
            raise HTTPException(
                status_code=400,
                detail="Each line names either a product or a raw material, "
                       "not both and not neither.")
        qty = _money(raw.get("quantity"))
        if qty <= 0:
            raise HTTPException(status_code=400,
                                detail="Every line needs a quantity above zero.")

        confirmed_batch = (raw.get("confirmed_batch_number") or "").strip()
        confirmed_expiry = raw.get("confirmed_expiry_date")

        if kind in CONFIRM_BATCH_BEFORE_RELEASE and product_id:
            if not raw.get("batch_id"):
                raise HTTPException(
                    status_code=400,
                    detail=("Goods going onto a vehicle have to name their "
                            "batch. A delivery that cannot say which batch "
                            "it carried cannot be recalled afterwards."))
            if not confirmed_batch or not confirmed_expiry:
                raise HTTPException(
                    status_code=400,
                    detail=("Read the batch number and expiry date off the "
                            "cartons and enter them before releasing. This is "
                            "the last point at which anybody here sees the "
                            "goods."))

            on_record = (await session.execute(
                text("""SELECT batch_number, expiry_date, status
                          FROM product_batches WHERE id = :b"""),
                {"b": str(raw["batch_id"])})).mappings().first()
            if on_record is None:
                raise HTTPException(status_code=404,
                                    detail="That batch does not exist.")
            # The point of reading the carton is to catch the case where the
            # shelf and the record disagree. Saying so now is cheap; finding
            # out during a recall is not.
            if (on_record["batch_number"] or "").strip() != confirmed_batch:
                raise HTTPException(
                    status_code=409,
                    detail=("The cartons say batch " + confirmed_batch
                            + " but the record says "
                            + str(on_record["batch_number"])
                            + ". Do not dispatch until that is resolved."))
            if (on_record["expiry_date"] is not None
                    and str(on_record["expiry_date"])[:10]
                    != str(confirmed_expiry)[:10]):
                raise HTTPException(
                    status_code=409,
                    detail=("The cartons expire " + str(confirmed_expiry)[:10]
                            + " but the record says "
                            + str(on_record["expiry_date"])
                            + ". Do not dispatch until that is resolved."))

        await session.execute(
            text("""INSERT INTO stock_transfer_lines
                        (transfer_id, product_id, raw_material_id, batch_id,
                         unit, dispatched_quantity, unit_cost,
                         confirmed_batch_number, confirmed_expiry_date,
                         batch_confirmed_at, batch_confirmed_by,
                         batch_confirmed_name)
                    VALUES (:t, :p, :m, :b, :u, :q, :c, :cb, :ce,
                            :cat, :by, :byname)"""),
            {"t": str(transfer_id),
             "p": str(product_id) if product_id else None,
             "m": str(material_id) if material_id else None,
             "b": str(raw["batch_id"]) if raw.get("batch_id") else None,
             "u": raw.get("unit"), "q": float(qty),
             "c": raw.get("unit_cost"),
             "cb": confirmed_batch or None,
             "ce": confirmed_expiry or None,
             # Decided here rather than in a CASE. Binding one parameter both
             # as a column value and inside a comparison leaves asyncpg unable
             # to deduce a single type for it and it refuses the statement --
             # the same trap documented in messaging.set_consent.
             "cat": (datetime.now(timezone.utc) if confirmed_batch else None),
             "by": _id(actor) if confirmed_batch else None,
             "byname": _name(actor) if confirmed_batch else None})

        if moves_stock:
            # Out of the sender now. Waiting for acknowledgement before
            # deducting would leave the sending store showing goods that are
            # on a van.
            await apply_stock_movement(
                session, warehouse_id=from_warehouse_id,
                product_id=UUID(str(product_id)) if product_id else None,
                raw_material_id=UUID(str(material_id)) if material_id else None,
                movement_type="TRANSIT_OUT", quantity=qty,
                unit_cost=raw.get("unit_cost"),
                batch_id=UUID(str(raw["batch_id"])) if raw.get("batch_id") else None,
                reference=f"{number}: {source['name']} -> {target['name']}",
                created_by=actor.id)
        recorded.append({"quantity": float(qty)})

    await _event(session, transfer_id=transfer_id, event="CREATED",
                 actor=actor, to_status="in_transit",
                 detail=(f"{len(recorded)} line(s) released from "
                         f"{source['name']} for {target['name']}."))
    await _event(session, transfer_id=transfer_id, event="DISPATCHED",
                 actor=actor, from_status="draft", to_status="in_transit",
                 reason=reason.strip(),
                 detail=(f"Carrier: {carrier_name}." if carrier_name
                         else "No carrier named."))

    return {
        "transfer_id": str(transfer_id),
        "transfer_number": number,
        "kind": kind,
        "from_warehouse": source["name"],
        "to_warehouse": target["name"],
        "lines": len(recorded),
        "status": "in_transit",
        "moves_stock": moves_stock,
        "detail": (
            f"{number} released by {_name(actor)}. The goods are in transit "
            f"and belong to neither store until somebody at {target['name']} "
            f"accepts them."
            if moves_stock else
            f"{number} released by {_name(actor)}. This records who handed "
            f"the goods over and who takes them; the stock itself left when "
            f"the invoice was raised, so nothing is deducted again here."),
    }


# ---------------------------------------------------------------------------
# Accepting
# ---------------------------------------------------------------------------

async def receive(
    session: AsyncSession, *, transfer_id: UUID, lines: dict, actor=None,
    receipt_condition: Optional[str] = None,
    receipt_notes: Optional[str] = None,
) -> dict:
    """Accept goods. `lines` maps stock_transfer_lines.id -> quantity arrived.

    The quantity entered is the quantity recorded. A difference raises a
    discrepancy; it is never absorbed by either store.
    """
    if actor is None:
        raise HTTPException(status_code=401,
                            detail="Accepting goods needs a signed-in user.")

    transfer = (await session.execute(
        text("""SELECT t.*, wf.name AS from_name, wt.name AS to_name
                  FROM warehouse_transfers t
             LEFT JOIN warehouses wf ON wf.id = t.from_warehouse_id
             LEFT JOIN warehouses wt ON wt.id = t.to_warehouse_id
                 WHERE t.id = :i FOR UPDATE OF t"""),
        {"i": str(transfer_id)})).mappings().first()
    if transfer is None:
        raise HTTPException(status_code=404, detail="Transfer not found.")

    status = (transfer["status"] or "").lower()
    if status != "in_transit":
        raise HTTPException(
            status_code=400,
            detail=(f"{transfer['transfer_number']} is {status}, so there is "
                    f"nothing in transit to accept."))

    kind = transfer["transfer_kind"] or "WAREHOUSE"
    _may(actor, kind, "accept")

    # THE RULE.
    two_party = await msg.get_setting(
        session, "CUSTODY_TWO_PARTY_REQUIRED", True)
    if two_party and str(transfer["dispatched_by"]) == str(actor.id):
        raise HTTPException(
            status_code=403,
            detail=("You released these goods, so you cannot also be the one "
                    "who confirms they arrived. Somebody at "
                    f"{transfer['to_name']} has to accept them."))

    existing = (await session.execute(
        text("""SELECT id, product_id, raw_material_id, batch_id,
                       dispatched_quantity, unit_cost
                  FROM stock_transfer_lines WHERE transfer_id = :t"""),
        {"t": str(transfer_id)})).mappings().all()
    by_id = {str(l["id"]): l for l in existing}

    unknown = [k for k in lines if str(k) not in by_id]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"{len(unknown)} line(s) are not on this transfer.")

    block = await msg.get_setting(
        session, "CUSTODY_BLOCK_ON_DISCREPANCY", False)

    discrepancies, landed = [], []
    for line_id, line in by_id.items():
        sent = _money(line["dispatched_quantity"])
        got = _money(lines.get(line_id, lines.get(UUID(line_id), sent)))
        if got < 0:
            raise HTTPException(
                status_code=400,
                detail="A negative quantity cannot have arrived.")

        difference = got - sent
        if difference != 0 and block:
            raise HTTPException(
                status_code=400,
                detail=(f"{sent} was sent and {got} entered. Receipts must "
                        f"match while CUSTODY_BLOCK_ON_DISCREPANCY is on."))

        condition = ("good" if difference == 0
                     else "short" if difference < 0 else "over")
        await session.execute(
            text("""UPDATE stock_transfer_lines
                       SET received_quantity = :q, line_condition = :c
                     WHERE id = :i"""),
            {"q": float(got), "c": condition, "i": line_id})

        if got > 0:
            # A van load adds nothing either: the goods never left
            # stock_levels through this record, so they cannot arrive back
            # into it. What is recorded is that the driver took them.
            if transfer["moves_stock"]:
                await apply_stock_movement(
                    session, warehouse_id=transfer["to_warehouse_id"],
                    product_id=line["product_id"],
                    raw_material_id=line["raw_material_id"],
                    movement_type="TRANSIT_IN", quantity=got,
                    unit_cost=line["unit_cost"], batch_id=line["batch_id"],
                    reference=(f"{transfer['transfer_number']}: accepted at "
                               f"{transfer['to_name']}"),
                    created_by=actor.id)
            landed.append({"line_id": line_id, "quantity": float(got)})

        if difference != 0:
            discrepancies.append({
                "line_id": line_id,
                "sent": float(sent),
                "received": float(got),
                "difference": float(difference),
            })

    has_discrepancy = bool(discrepancies)
    await session.execute(
        text("""UPDATE warehouse_transfers
                   SET status = 'received', received_by = :by,
                       received_by_name = :byn, received_at = NOW(),
                       receipt_condition = :rc, receipt_notes = :rn,
                       has_discrepancy = :hd, updated_at = NOW()
                 WHERE id = :i"""),
        {"by": _id(actor), "byn": _name(actor),
         "rc": (receipt_condition or ("short" if has_discrepancy else "good")),
         "rn": receipt_notes, "hd": has_discrepancy, "i": str(transfer_id)})

    await _event(
        session, transfer_id=transfer_id,
        event="PARTIALLY_RECEIVED" if has_discrepancy else "RECEIVED",
        actor=actor, from_status="in_transit", to_status="received",
        detail=(f"{len(landed)} line(s) accepted at {transfer['to_name']}."))

    if has_discrepancy:
        # The shortfall lands nowhere. It is not deducted from the sender
        # again, not credited to the receiver, and not written off. Somebody
        # has to say what happened to it.
        await _event(
            session, transfer_id=transfer_id, event="DISCREPANCY_RAISED",
            actor=actor,
            detail=(f"{len(discrepancies)} line(s) did not match what was "
                    f"sent. The difference is unaccounted for until it is "
                    f"explained."))

    return {
        "transfer_number": transfer["transfer_number"],
        "received_by": _name(actor),
        "lines_accepted": len(landed),
        "discrepancies": discrepancies,
        "has_discrepancy": has_discrepancy,
        "detail": (
            f"{transfer['transfer_number']} accepted by {_name(actor)}. "
            + (f"{len(discrepancies)} line(s) differ from what was sent — "
               f"the difference is recorded and unresolved until somebody "
               f"explains it."
               if has_discrepancy else "Everything sent arrived.")),
    }


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

async def in_transit(session: AsyncSession, *,
                     warehouse_id: Optional[UUID] = None) -> list:
    """Goods that have left one store and not yet arrived at another.

    Derived, not stored: a van that never arrived cannot be made to look like
    full shelves, and correcting a receipt corrects this at the same moment.
    """
    where = ["lower(t.status) = 'in_transit'"]
    params = {}
    if warehouse_id:
        where.append("(t.from_warehouse_id = :w OR t.to_warehouse_id = :w)")
        params["w"] = str(warehouse_id)

    rows = (await session.execute(
        text(f"""
            SELECT t.id, t.transfer_number, t.transfer_kind, t.dispatched_at,
                   t.dispatched_by_name, t.carrier_name, t.vehicle_details,
                   t.waybill_number, t.reason,
                   wf.name AS from_warehouse, wt.name AS to_warehouse,
                   l.id AS line_id, l.dispatched_quantity, l.unit,
                   COALESCE(p.name, rm.name) AS item,
                   COALESCE(p.sku, rm.sku) AS sku,
                   b.batch_number,
                   EXTRACT(EPOCH FROM (NOW() - t.dispatched_at)) / 3600
                     AS hours_in_transit
              FROM warehouse_transfers t
              JOIN stock_transfer_lines l ON l.transfer_id = t.id
         LEFT JOIN warehouses wf ON wf.id = t.from_warehouse_id
         LEFT JOIN warehouses wt ON wt.id = t.to_warehouse_id
         LEFT JOIN products p ON p.id = l.product_id
         LEFT JOIN raw_materials rm ON rm.id = l.raw_material_id
         LEFT JOIN product_batches b ON b.id = l.batch_id
             WHERE {' AND '.join(where)}
          ORDER BY t.dispatched_at"""), params)).mappings().all()

    runs: dict = {}
    for r in rows:
        run = runs.setdefault(str(r["id"]), {
            "transfer_id": str(r["id"]),
            "transfer_number": r["transfer_number"],
            "kind": r["transfer_kind"],
            "kind_label": KINDS.get(r["transfer_kind"], {}).get("label"),
            "from_warehouse": r["from_warehouse"],
            "to_warehouse": r["to_warehouse"],
            "dispatched_at": r["dispatched_at"],
            "dispatched_by": r["dispatched_by_name"],
            "carrier_name": r["carrier_name"],
            "vehicle_details": r["vehicle_details"],
            "waybill_number": r["waybill_number"],
            "reason": r["reason"],
            "hours_in_transit": (float(r["hours_in_transit"])
                                 if r["hours_in_transit"] is not None else None),
            "lines": [],
        })
        run["lines"].append({
            "line_id": str(r["line_id"]),
            "item": r["item"],
            "sku": r["sku"],
            "unit": r["unit"],
            "batch_number": r["batch_number"],
            "quantity": float(_money(r["dispatched_quantity"])),
        })
    return list(runs.values())


async def discrepancies(session: AsyncSession, *,
                        unresolved_only: bool = True) -> list:
    """Differences between what was sent and what arrived, still unexplained."""
    where = ["t.has_discrepancy"]
    if unresolved_only:
        where.append("t.discrepancy_resolved_at IS NULL")

    rows = (await session.execute(
        text(f"""
            SELECT t.id, t.transfer_number, t.transfer_kind, t.received_at,
                   t.dispatched_by_name, t.received_by_name,
                   t.discrepancy_resolution, t.discrepancy_resolved_at,
                   wf.name AS from_warehouse, wt.name AS to_warehouse,
                   l.id AS line_id, l.dispatched_quantity,
                   l.received_quantity, l.line_condition, l.unit,
                   COALESCE(p.name, rm.name) AS item
              FROM warehouse_transfers t
              JOIN stock_transfer_lines l ON l.transfer_id = t.id
         LEFT JOIN warehouses wf ON wf.id = t.from_warehouse_id
         LEFT JOIN warehouses wt ON wt.id = t.to_warehouse_id
         LEFT JOIN products p ON p.id = l.product_id
         LEFT JOIN raw_materials rm ON rm.id = l.raw_material_id
             WHERE {' AND '.join(where)}
               AND l.received_quantity IS DISTINCT FROM l.dispatched_quantity
          ORDER BY t.received_at DESC"""))).mappings().all()

    out: dict = {}
    for r in rows:
        entry = out.setdefault(str(r["id"]), {
            "transfer_id": str(r["id"]),
            "transfer_number": r["transfer_number"],
            "kind": r["transfer_kind"],
            "from_warehouse": r["from_warehouse"],
            "to_warehouse": r["to_warehouse"],
            "dispatched_by": r["dispatched_by_name"],
            "received_by": r["received_by_name"],
            "received_at": r["received_at"],
            "resolved_at": r["discrepancy_resolved_at"],
            "resolution": r["discrepancy_resolution"],
            "lines": [],
        })
        sent = _money(r["dispatched_quantity"])
        got = _money(r["received_quantity"])
        entry["lines"].append({
            "line_id": str(r["line_id"]),
            "item": r["item"],
            "unit": r["unit"],
            "sent": float(sent),
            "received": float(got),
            "difference": float(got - sent),
            "condition": r["line_condition"],
        })
    return list(out.values())


async def resolve_discrepancy(
    session: AsyncSession, *, transfer_id: UUID, resolution: str, actor=None,
) -> dict:
    """Close a discrepancy with an explanation. The figures are not changed.

    Resolving says what happened; it does not make the difference go away.
    Correcting the stock, if that is what is needed, is a separate adjustment
    with its own movement and its own actor.
    """
    if len((resolution or "").strip()) < 10:
        raise HTTPException(
            status_code=400,
            detail=("Explain what happened to the difference, in a sentence. "
                    "A resolution nobody can read is not a resolution."))

    row = (await session.execute(
        text("""SELECT transfer_number, has_discrepancy,
                       discrepancy_resolved_at
                  FROM warehouse_transfers WHERE id = :i FOR UPDATE"""),
        {"i": str(transfer_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Transfer not found.")
    if not row["has_discrepancy"]:
        raise HTTPException(status_code=400,
                            detail="That transfer has no discrepancy.")
    if row["discrepancy_resolved_at"] is not None:
        return {"detail": "That discrepancy has already been explained."}

    await session.execute(
        text("""UPDATE warehouse_transfers
                   SET discrepancy_resolved_at = NOW(),
                       discrepancy_resolved_by = :by,
                       discrepancy_resolution = :r, updated_at = NOW()
                 WHERE id = :i"""),
        {"by": _id(actor), "r": resolution.strip(), "i": str(transfer_id)})
    await _event(session, transfer_id=transfer_id,
                 event="DISCREPANCY_RESOLVED", actor=actor,
                 reason=resolution.strip())
    return {"transfer_number": row["transfer_number"],
            "detail": ("Explained and closed. The quantities are unchanged — "
                       "correcting stock is a separate adjustment.")}


async def detail(session: AsyncSession, *, transfer_id: UUID) -> dict:
    """One transfer: what moved, who released it, who accepted it, and when."""
    header = (await session.execute(
        text("""SELECT t.*, wf.name AS from_warehouse, wt.name AS to_warehouse
                  FROM warehouse_transfers t
             LEFT JOIN warehouses wf ON wf.id = t.from_warehouse_id
             LEFT JOIN warehouses wt ON wt.id = t.to_warehouse_id
                 WHERE t.id = :i"""),
        {"i": str(transfer_id)})).mappings().first()
    if header is None:
        raise HTTPException(status_code=404, detail="Transfer not found.")

    lines = (await session.execute(
        text("""SELECT l.id, l.dispatched_quantity, l.received_quantity,
                       l.unit, l.line_condition, l.line_notes,
                       COALESCE(p.name, rm.name) AS item,
                       COALESCE(p.sku, rm.sku) AS sku,
                       b.batch_number
                  FROM stock_transfer_lines l
             LEFT JOIN products p ON p.id = l.product_id
             LEFT JOIN raw_materials rm ON rm.id = l.raw_material_id
             LEFT JOIN product_batches b ON b.id = l.batch_id
                 WHERE l.transfer_id = :t
              ORDER BY l.created_at"""),
        {"t": str(transfer_id)})).mappings().all()

    events = (await session.execute(
        text("""SELECT event, from_status, to_status, detail, reason,
                       actor_name, actor_role, created_at
                  FROM stock_transfer_events
                 WHERE transfer_id = :t ORDER BY created_at"""),
        {"t": str(transfer_id)})).mappings().all()

    h = dict(header)
    h["id"] = str(h["id"])
    h["kind_label"] = KINDS.get(h.get("transfer_kind"), {}).get("label")
    return {
        "transfer": h,
        "lines": [dict(l) | {"id": str(l["id"])} for l in lines],
        "events": [dict(e) for e in events],
    }
