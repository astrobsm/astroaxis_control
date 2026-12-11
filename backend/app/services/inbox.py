"""What needs attention across the business, derived live.

WHY NOTHING HERE IS STORED
==========================
Every item is computed from the tables that already hold the truth. A stored
notification is a copy of a fact that lives elsewhere, and it begins rotting the
moment it is written -- the corrective action gets closed, the licence gets
renewed, the batch gets released, and the stored row still says otherwise. A
list that is wrong twice a week is a list people stop reading, which is worse
than not having built it.

So this module runs queries. It is slower than reading a table and it cannot be
stale.

SEVERITY MEANS WHAT IT SAYS
===========================
CRITICAL is reserved for things that are actively unsafe or actively losing
money right now: recalled stock still sitting in the field, a critical
corrective action left open. If everything urgent-ish were critical, the word
would stop carrying information and the genuinely dangerous item would sit in a
list of forty red rows.

CRITICAL items cannot be snoozed at all. Everything else can be snoozed, but
only for a period -- `snoozed_until` is NOT NULL in the schema, so there is no
dismiss-forever, and an item that is still true comes back.

A BROKEN CHECK COSTS ONLY ITS OWN ITEMS
=======================================
Each condition is a separate query against a different part of the schema, and
they run inside separate savepoints -- see `_gather`. Run as a plain list of
awaits, the first one to fail took the whole list with it, and a short list
reads as "nothing needs attention" at the exact moment that is least true.
A condition that fails now adds an item saying the list is incomplete, and the
payload carries `incomplete` so the screen can say so too.

THIS MODULE SENDS NOTHING
=========================
See migration e0123456789d. Push subscriptions live in a file that is destroyed
on every deploy, are not tied to users, and the only send path broadcasts to
everyone. Surfacing things in the app is honest; a "notification sent" record
for a message nobody received would not be.
"""
from __future__ import annotations

import logging

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
_ORDER = {s: i for i, s in enumerate(SEVERITIES)}

# Categories that reveal the company's commercial position with a distributor --
# who is failing, what they claim to have sold, whose licence has lapsed.
COMMERCIAL_CATEGORIES = {
    "COMPLIANCE", "TERRITORY", "SELL_THROUGH", "PERFORMANCE", "ORDERING",
}
# Categories anyone in the building needs regardless of role. A recalled batch
# sitting in a warehouse has to be visible to the people in that warehouse, and
# a picker needs to know what is about to expire. Filtering these out to protect
# commercial confidentiality would hide a safety problem from the people
# standing next to it.
OPERATIONAL_CATEGORIES = {"RECALL", "STOCK", "PRODUCTION", "SYSTEM"}

MAX_SNOOZE_DAYS = 90


def _item(key, severity, title, detail, *, category, entity_id=None,
          due=None, action=None) -> dict:
    return {
        "key": key, "severity": severity, "title": title, "detail": detail,
        "category": category,
        "entity_id": str(entity_id) if entity_id else None,
        "due": str(due) if due else None,
        "action": action,
        "snoozeable": severity != "CRITICAL",
    }


# ---------------------------------------------------------------------------
# The sources
# ---------------------------------------------------------------------------

def _qty(n, unit=None) -> str:
    """A quantity as somebody would say it: no trailing zeros, unit attached."""
    if n is None:
        return "unknown"
    shown = f"{float(n):,.2f}".rstrip("0").rstrip(".")
    return f"{shown} {unit}" if unit else shown


async def _consumables_running_out(session: AsyncSession) -> list[dict]:
    """Factory consumables at or below their thresholds.

    Read through `consumables.overview` instead of querying the balances
    again. A second copy of that arithmetic would drift from the dashboard
    within a month and then neither figure would be trusted.

    Severity follows whether anybody has acted yet, not only the number on
    the shelf. An item that is out of stock with a purchase request already
    open is waiting on a delivery, which no amount of flagging will hurry.
    An item that is out with nothing on order is waiting on a person, and
    that is the one worth interrupting somebody for.

    Items whose shortfall an open request already covers are dropped
    entirely. An attention list that will not clear when you do the right
    thing is a list people stop reading.
    """
    from app.services import consumables, replenishment

    rows = await consumables.overview(session)
    if not rows:
        return []
    on_order = await replenishment.on_order(session)

    out = []
    for r in rows:
        state = r["status"]
        if state not in ("out_of_stock", "critical", "low_stock"):
            continue

        ordered = float(
            (on_order.get(r["raw_material_id"]) or {}).get("quantity") or 0)
        gap = r.get("suggested_order")
        covered = (ordered >= gap) if gap else (ordered > 0)

        where = r["warehouse_name"] or "an unassigned location"
        unit = r["unit"]
        coming = (f" {_qty(ordered, unit)} is on order."
                  if ordered > 0 else " Nothing is on order.")
        runway = ""
        if r.get("days_remaining") is not None:
            runway = (f" At the recent rate of use that is about "
                      f"{_qty(r['days_remaining'])} day(s) of cover.")
        ask = ""
        if r.get("suggested_order_purchase_units") is not None:
            ask = (f" Suggested order: "
                   f"{_qty(r['suggested_order_purchase_units'])} "
                   f"{r.get('purchase_unit') or 'unit'}(s).")

        if state == "low_stock":
            if covered:
                continue
            out.append(_item(
                f"consumable_reorder:{r['raw_material_id']}:"
                f"{r['warehouse_id'] or 'none'}",
                "MEDIUM",
                f"{r['name']} has reached its reorder level",
                f"{_qty(r['available'], unit)} available at {where}, at or "
                f"below the reorder level of "
                f"{_qty(r['reorder_level'], unit)}.{coming}{runway}{ask}",
                category="STOCK", entity_id=r["raw_material_id"],
                action="Open Consumables and raise a purchase request"))
            continue

        # Out of stock, or at the critical level.
        if state == "out_of_stock":
            severity = "HIGH" if covered else "CRITICAL"
            title = f"{r['name']} is out of stock"
            detail = (f"Nothing available at {where}, so none can be issued "
                      f"to a production run.{coming}{ask}")
        else:
            severity = "HIGH"
            title = f"{r['name']} is down to a critical level"
            detail = (f"{_qty(r['available'], unit)} available at {where}, at "
                      f"or below the critical level of "
                      f"{_qty(r['critical_level'], unit)}.{coming}"
                      f"{runway}{ask}")

        out.append(_item(
            f"consumable_short:{r['raw_material_id']}:"
            f"{r['warehouse_id'] or 'none'}",
            severity, title, detail,
            category="STOCK", entity_id=r["raw_material_id"],
            action="Open Consumables and raise a purchase request"))

    return out


async def _consumption_records_waiting(session: AsyncSession) -> list[dict]:
    """End-of-day records that have stopped moving.

    A record changes stock only when it is posted. Until then every
    consumables figure on every screen is the figure from before that day's
    work, so a record left sitting is not merely an unfinished task -- it is
    a stock level that is quietly wrong, and it gets wronger each day.

    That is why an approved-but-unposted record is reported alongside one
    waiting to be checked. The checking is done; the stock is still untouched.
    """
    rows = (await session.execute(
        text("""SELECT c.id, c.record_number, c.record_date, c.status,
                       w.name AS warehouse,
                       (CURRENT_DATE - c.record_date) AS days_old,
                       COUNT(l.id) AS lines
                  FROM consumption_records c
             LEFT JOIN warehouses w ON w.id = c.warehouse_id
             LEFT JOIN consumption_lines l ON l.record_id = c.id
                 WHERE c.status IN ('submitted', 'approved', 'returned')
              GROUP BY c.id, c.record_number, c.record_date, c.status,
                       w.name"""))).mappings().all()

    wording = {
        "submitted": ("is waiting to be checked",
                      "Check the figures and approve or return it"),
        "approved": ("was approved but never posted",
                     "Post it so the stock figures catch up"),
        "returned": ("was sent back for correction",
                     "Correct the figures and submit it again"),
    }

    out = []
    for r in rows:
        days = int(r["days_old"] or 0)
        # Stale stock is the harm, and it is a function of age rather than
        # of which step the record is stuck on.
        severity = "HIGH" if days >= 2 else "MEDIUM"
        said, action = wording[r["status"]]
        age = ("recorded today" if days <= 0 else
               "recorded yesterday" if days == 1 else
               f"{days} days old")

        out.append(_item(
            f"consumption_waiting:{r['id']}", severity,
            f"End-of-day record {r['record_number']} {said}",
            f"{r['warehouse'] or 'Unknown location'}, {r['record_date']} "
            f"({age}), {r['lines']} item(s). Consumables stock will not "
            f"reflect this day's use until the record is posted.",
            category="PRODUCTION", entity_id=r["id"],
            due=r["record_date"], action=action))

    return out


async def _recalled_stock_still_out(session: AsyncSession) -> list[dict]:
    """Recalled batches with stock somewhere other than a company shelf.

    The most serious thing this module reports. A recalled batch the app has
    blocked from despatch is contained; a recalled batch sitting in a
    distributor's store is not, and somebody has to go and get it.
    """
    rows = (await session.execute(
        text("""
            SELECT b.id, b.batch_number, p.name AS product,
                   COUNT(DISTINCT w.id) AS locations,
                   COALESCE(SUM(CASE WHEN sm.movement_type IN
                       ('IN','RETURN','TRANSFER_IN','PRODUCTION_IN',
                        'DAMAGE_TRANSFER_IN','ADJUST_IN')
                       THEN sm.quantity ELSE -sm.quantity END), 0) AS on_hand
              FROM product_batches b
              JOIN products p ON p.id = b.product_id
              JOIN stock_movements sm ON sm.batch_id = b.id
              JOIN warehouses w ON w.id = sm.warehouse_id
             WHERE b.status = 'RECALLED'
             GROUP BY b.id, b.batch_number, p.name
            HAVING COALESCE(SUM(CASE WHEN sm.movement_type IN
                       ('IN','RETURN','TRANSFER_IN','PRODUCTION_IN',
                        'DAMAGE_TRANSFER_IN','ADJUST_IN')
                       THEN sm.quantity ELSE -sm.quantity END), 0) > 0
        """))).mappings().all()

    return [
        _item(f"recalled_stock:{r['id']}", "CRITICAL",
              f"Recalled batch {r['batch_number']} still has stock on hand",
              f"{r['product']}: {r['on_hand']} units across {r['locations']} "
              f"location(s). Despatch is blocked, but the goods have to be "
              f"collected or destroyed.",
              category="RECALL", entity_id=r["id"],
              action="Open the batch and work the recall trace")
        for r in rows
    ]


async def _critical_corrective_actions(session: AsyncSession) -> list[dict]:
    rows = (await session.execute(
        text("""SELECT ca.id, ca.action_reference, ca.finding, ca.severity,
                       ca.deadline, d.legal_name
                  FROM facility_corrective_actions ca
                  JOIN distributors d ON d.id = ca.distributor_id
                 WHERE ca.status <> 'CLOSED'
                   AND (ca.severity = 'CRITICAL'
                        OR ca.deadline < CURRENT_DATE)"""))).mappings().all()

    out = []
    for r in rows:
        overdue = r["deadline"] and r["deadline"] < date.today()
        severity = "CRITICAL" if r["severity"] == "CRITICAL" else "HIGH"
        out.append(_item(
            f"corrective_action:{r['id']}", severity,
            f"{'Overdue' if overdue else 'Critical'} corrective action at "
            f"{r['legal_name']}",
            (r["finding"] or "")[:200],
            category="COMPLIANCE", entity_id=r["id"], due=r["deadline"],
            action="Close it with evidence of the fix"))
    return out


async def _expiring_documents(session: AsyncSession, within: int) -> list[dict]:
    rows = (await session.execute(
        text("""SELECT doc.id, doc.doc_type, doc.expiry_date, d.legal_name,
                       (doc.expiry_date < CURRENT_DATE) AS expired
                  FROM distributor_documents doc
                  JOIN distributors d ON d.id = doc.distributor_id
                 WHERE doc.expiry_date IS NOT NULL
                   AND doc.expiry_date <= CURRENT_DATE + CAST(:w AS integer)
                   AND doc.verification_status <> 'REJECTED'
                   AND d.status IN ('ACTIVE','APPROVED')"""),
        {"w": within})).mappings().all()

    return [
        _item(f"document_expiry:{r['id']}",
              "HIGH" if r["expired"] else "MEDIUM",
              f"{r['doc_type'].replace('_', ' ').title()} "
              f"{'has expired' if r['expired'] else 'expires soon'} — "
              f"{r['legal_name']}",
              f"Expiry {r['expiry_date']}.",
              category="COMPLIANCE", entity_id=r["id"], due=r["expiry_date"],
              action="Collect the renewal and verify it")
        for r in rows
    ]


async def _expiring_batches(session: AsyncSession, within: int) -> list[dict]:
    rows = (await session.execute(
        text("""
            SELECT b.id, b.batch_number, b.expiry_date, p.name AS product,
                   (b.expiry_date < CURRENT_DATE) AS expired,
                   COALESCE(SUM(CASE WHEN sm.movement_type IN
                       ('IN','RETURN','TRANSFER_IN','PRODUCTION_IN',
                        'DAMAGE_TRANSFER_IN','ADJUST_IN')
                       THEN sm.quantity ELSE -sm.quantity END), 0) AS on_hand
              FROM product_batches b
              JOIN products p ON p.id = b.product_id
              JOIN stock_movements sm ON sm.batch_id = b.id
             WHERE b.expiry_date IS NOT NULL
               AND b.expiry_date <= CURRENT_DATE + CAST(:w AS integer)
               AND b.status NOT IN ('CONSUMED','RECALLED')
             GROUP BY b.id, b.batch_number, b.expiry_date, p.name
            HAVING COALESCE(SUM(CASE WHEN sm.movement_type IN
                       ('IN','RETURN','TRANSFER_IN','PRODUCTION_IN',
                        'DAMAGE_TRANSFER_IN','ADJUST_IN')
                       THEN sm.quantity ELSE -sm.quantity END), 0) > 0
        """), {"w": within})).mappings().all()

    return [
        _item(f"batch_expiry:{r['id']}",
              "HIGH" if r["expired"] else "MEDIUM",
              f"Batch {r['batch_number']} "
              f"{'has expired' if r['expired'] else 'expires soon'} with stock "
              f"on hand",
              f"{r['product']}: {r['on_hand']} units, expiry "
              f"{r['expiry_date']}."
              + (" Despatch is already blocked." if r["expired"] else ""),
              category="STOCK", entity_id=r["id"], due=r["expiry_date"],
              action="Write off, return, or sell through first")
        for r in rows
    ]


async def _applications_waiting(session: AsyncSession) -> list[dict]:
    rows = (await session.execute(
        text("""SELECT a.id, a.application_number, a.submitted_at,
                       d.legal_name, t.code AS territory
                  FROM distributor_applications a
                  JOIN distributors d ON d.id = a.distributor_id
                  LEFT JOIN territories t ON t.id = a.territory_id
                 WHERE a.status IN ('SUBMITTED','UNDER_REVIEW')
                   AND a.kind = 'TERRITORY'"""))).mappings().all()

    out = []
    for r in rows:
        waiting = ((datetime.now(timezone.utc) - r["submitted_at"]).days
                   if r["submitted_at"] else 0)
        out.append(_item(
            f"application_waiting:{r['id']}",
            "HIGH" if waiting > 14 else "MEDIUM",
            f"{r['legal_name']} is waiting on {r['territory'] or 'a territory'}",
            f"{r['application_number']} submitted {waiting} day(s) ago.",
            category="TERRITORY", entity_id=r["id"],
            action="Review and decide it"))
    return out


async def _unverified_sales(session: AsyncSession) -> list[dict]:
    """Claims nobody has checked, and the discrepancies among them."""
    row = (await session.execute(
        text("""SELECT COUNT(*) AS n,
                       COUNT(*) FILTER (WHERE stock_discrepancy) AS mismatched,
                       COALESCE(SUM(total_amount), 0) AS amount
                  FROM distributor_sales
                 WHERE provenance = 'REPORTED'
                   AND sold_on >= CURRENT_DATE - 90"""))).mappings().first()

    out = []
    if row["n"]:
        out.append(_item(
            "unverified_sales:rolling90", "MEDIUM",
            f"{row['n']} reported sale(s) have not been checked",
            f"NGN {Decimal(row['amount']):,.2f} claimed in the last 90 days "
            f"and counting toward nothing until somebody verifies it.",
            category="SELL_THROUGH",
            action="Verify against invoices, or dispute"))
    if row["mismatched"]:
        out.append(_item(
            "sales_stock_mismatch:rolling90", "HIGH",
            f"{row['mismatched']} sale(s) report more sold than was shipped",
            "Either the shipment record is incomplete or the report is "
            "inflated. Both are worth finding out.",
            category="SELL_THROUGH",
            action="Compare shipments against the reported sales"))
    return out


async def _performance_reviews(session: AsyncSession) -> list[dict]:
    rows = (await session.execute(
        text("""SELECT r.id, r.review_reference, r.opened_on, d.legal_name
                  FROM distributor_performance_reviews r
                  JOIN distributors d ON d.id = r.distributor_id
                 WHERE r.status IN ('OPEN','IN_PROGRESS')"""))).mappings().all()

    return [
        _item(f"review_open:{r['id']}",
              "HIGH" if (date.today() - r["opened_on"]).days > 30 else "MEDIUM",
              f"Performance review open for {r['legal_name']}",
              f"{r['review_reference']} opened {r['opened_on']} "
              f"({(date.today() - r['opened_on']).days} days ago).",
              category="PERFORMANCE", entity_id=r["id"],
              action="Close it with an outcome")
        for r in rows
    ]


async def _expiring_order_links(session: AsyncSession) -> list[dict]:
    rows = (await session.execute(
        text("""SELECT l.id, l.label, l.expires_at, d.legal_name
                  FROM distributor_order_links l
                  JOIN distributors d ON d.id = l.distributor_id
                 WHERE l.revoked_at IS NULL
                   AND l.expires_at BETWEEN NOW() AND NOW() + INTERVAL '14 days'
                   AND d.status = 'ACTIVE'"""))).mappings().all()

    return [
        _item(f"link_expiring:{r['id']}", "LOW",
              f"Ordering link for {r['legal_name']} expires soon",
              f"\"{r['label']}\" expires "
              f"{r['expires_at']:%d %b %Y}. They will not be able to order "
              f"after that.",
              category="ORDERING", entity_id=r["id"],
              action="Issue a replacement before it lapses")
        for r in rows
    ]


async def _unfit_but_trading(session: AsyncSession) -> list[dict]:
    """Active distributors with no agreement in force.

    Trading without a signed agreement is a commercial exposure that nothing
    else on the screen would surface.
    """
    rows = (await session.execute(
        text("""SELECT d.id, d.legal_name
                  FROM distributors d
                 WHERE d.status = 'ACTIVE'
                   AND NOT EXISTS (
                       SELECT 1 FROM distributor_agreements a
                        WHERE a.distributor_id = d.id
                          AND a.status = 'ACTIVE')"""))).mappings().all()

    return [
        _item(f"no_agreement:{r['id']}", "HIGH",
              f"{r['legal_name']} is trading with no agreement in force",
              "There is no signed contract governing this relationship.",
              category="COMPLIANCE", entity_id=r["id"],
              action="Draft, issue and countersign an agreement")
        for r in rows
    ]


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

async def _gather(session: AsyncSession, sources: list) -> tuple:
    """Run every condition, and say plainly if one of them could not run.

    Each condition is a separate query against a different part of the
    schema. Run as a plain list of awaits, the first one to raise took the
    whole list with it -- and a caller that swallowed the error showed an
    empty list, which reads as "nothing needs attention" when the truth is
    "nobody knows". The recalled-batch items live in this list. That is not
    an acceptable way for it to fail.

    Two things make a failure survivable. Each condition runs inside its own
    savepoint, because one failed statement poisons the transaction for every
    query after it, so catching the error is not on its own enough to keep
    the session usable. And a condition that fails adds an item saying so,
    rather than quietly shortening the list.
    """
    items, failures = [], []
    for name, run in sources:
        try:
            async with session.begin_nested():
                items.extend(await run())
        except Exception:
            logger.exception("attention list: condition %r failed", name)
            failures.append(name)

    if failures:
        items.append(_item(
            "attention_incomplete", "HIGH",
            "Part of this list could not be worked out",
            f"{len(failures)} of {len(sources)} checks did not run "
            f"({', '.join(sorted(failures))}). Anything of those kinds is "
            f"missing here, so treat this list as incomplete rather than as "
            f"all clear until somebody has looked at the logs.",
            category="SYSTEM",
            action="Report this -- the list is not telling you everything"))

    return items, failures


async def attention_items(
    session: AsyncSession, *, user=None, within_days: int = 60,
    include_snoozed: bool = False, severity: Optional[str] = None,
) -> dict:
    """Everything needing attention, computed now.

    Nothing here is read from a notifications table, because there is not one.
    See the module docstring.
    """
    from app.api.auth import DISTRIBUTION_ROLES
    may_see_commercial = (
        user is None or getattr(user, "role", None) in DISTRIBUTION_ROLES)

    sources = [
        ("recalled stock", lambda: _recalled_stock_still_out(session)),
        ("corrective actions", lambda: _critical_corrective_actions(session)),
        ("expiring documents", lambda: _expiring_documents(session, within_days)),
        ("expiring batches", lambda: _expiring_batches(session, within_days)),
        ("applications", lambda: _applications_waiting(session)),
        ("unverified sales", lambda: _unverified_sales(session)),
        ("performance reviews", lambda: _performance_reviews(session)),
        ("order links", lambda: _expiring_order_links(session)),
        ("unfit distributors", lambda: _unfit_but_trading(session)),
        ("consumables", lambda: _consumables_running_out(session)),
        ("end-of-day records", lambda: _consumption_records_waiting(session)),
    ]
    items, failed_checks = await _gather(session, sources)

    snoozed_keys: dict = {}
    if user is not None:
        rows = (await session.execute(
            text("""SELECT item_key, snoozed_until FROM
                        attention_acknowledgements
                     WHERE user_id = :u AND snoozed_until > NOW()"""),
            {"u": str(user.id)})).mappings().all()
        snoozed_keys = {r["item_key"]: r["snoozed_until"] for r in rows}

    # Roles outside distribution see the operational items only. They still see
    # every recalled batch and every expiring one -- see the category notes.
    withheld = 0
    if not may_see_commercial:
        before = len(items)
        items = [i for i in items if i["category"] in OPERATIONAL_CATEGORIES]
        withheld = before - len(items)

    shown, hidden = [], 0
    for item in items:
        until = snoozed_keys.get(item["key"])
        # A CRITICAL item is shown even if it was snoozed while it was minor.
        # Severity is recomputed every time, so an item that has got worse
        # reappears rather than staying hidden under an old decision.
        if until and item["severity"] != "CRITICAL" and not include_snoozed:
            hidden += 1
            continue
        if until:
            item = {**item, "snoozed_until": until.isoformat()}
        if severity and item["severity"] != severity:
            continue
        shown.append(item)

    shown.sort(key=lambda i: (_ORDER[i["severity"]], i["due"] or "9999"))

    counts = {s: sum(1 for i in shown if i["severity"] == s)
              for s in SEVERITIES}

    return {
        "items": shown,
        "counts": counts,
        "total": len(shown),
        "snoozed_hidden": hidden,
        "withheld_by_role": withheld,
        # The caller is told the list is partial so it can say so on screen.
        # A count that silently undercounts is worse than no count.
        "incomplete": bool(failed_checks),
        "failed_checks": sorted(failed_checks),
        "sees_commercial_items": may_see_commercial,
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "note": ("This list is computed from live data every time it is opened. "
                 "Nothing here is stored, so nothing can be out of date -- an "
                 "item disappears the moment the underlying problem is fixed. "
                 "The app does not send these anywhere; see the module notes on "
                 "why push notifications would reach the wrong people."
                 + ("" if may_see_commercial else
                    f" {withheld} item(s) about distributor commercial "
                    f"performance are not shown to your role; recalls and "
                    f"stock always are.")),
    }


async def snooze(
    session: AsyncSession, *, item_key: str, days: int, reason: Optional[str],
    user,
) -> dict:
    """Hide one item from one person, for a bounded time.

    Refuses CRITICAL items: recalled stock in the field is not something one
    person gets to decide nobody else needs to see.
    """
    if user is None:
        raise HTTPException(status_code=403, detail="A user is required.")
    if not 1 <= days <= MAX_SNOOZE_DAYS:
        raise HTTPException(
            status_code=400,
            detail=f"Snooze between 1 and {MAX_SNOOZE_DAYS} days. There is no "
                   f"permanent dismissal: an item that is still true comes "
                   f"back.")

    current = await attention_items(session, user=user, include_snoozed=True)
    match = next((i for i in current["items"] if i["key"] == item_key), None)
    if match is None:
        raise HTTPException(
            status_code=404,
            detail="That item is not on the list; it may already be resolved.")
    if match["severity"] == "CRITICAL":
        raise HTTPException(
            status_code=403,
            detail=("Critical items cannot be snoozed. Fix the underlying "
                    "problem and it disappears on its own."))

    until = datetime.now(timezone.utc) + timedelta(days=days)
    await session.execute(
        text("""
            INSERT INTO attention_acknowledgements
                (id, item_key, user_id, snoozed_until, reason,
                 severity_at_snooze)
            VALUES (gen_random_uuid(), :k, :u, :until, :r, :sev)
            ON CONFLICT (item_key, user_id) DO UPDATE
               SET snoozed_until = EXCLUDED.snoozed_until,
                   reason = EXCLUDED.reason,
                   severity_at_snooze = EXCLUDED.severity_at_snooze
        """),
        {"k": item_key, "u": str(user.id), "until": until, "r": reason,
         "sev": match["severity"]},
    )
    return {"item_key": item_key, "snoozed_until": until.isoformat(),
            "note": "It will reappear then, or sooner if it becomes critical."}


async def unsnooze(session: AsyncSession, *, item_key: str, user) -> dict:
    await session.execute(
        text("""DELETE FROM attention_acknowledgements
                 WHERE item_key = :k AND user_id = :u"""),
        {"k": item_key, "u": str(user.id)})
    return {"item_key": item_key, "snoozed": False}
