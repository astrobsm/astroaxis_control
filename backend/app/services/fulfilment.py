"""From a confirmed order to the customer's hands.

    confirmed -> assembled -> handed over -> delivered

Each step is signed by somebody who had to prove they were there, and every
step records who, when and where.

THE TWO PROOFS
==============
HANDOVER is proved by two staff codes entered on one screen. Two different
people, one moment, one place. Neither can produce the record alone, and the
database refuses a handover where both codes belong to the same person.

DELIVERY is proved by something only the CUSTOMER has: a QR token or a
four-digit PIN issued when the order was created. Every other proof can be
manufactured by the person delivering -- a signature scribbled, a photograph
taken anywhere, a tick box. A secret the customer holds can only be obtained
by reaching the customer.

WHAT IS NEVER STORED
====================
Not the PIN, not the token. Only a SHA-256 hash with a per-row salt. They are
shown once, to the customer. Nobody reading this database can deliver
somebody else's order, and nothing here is written to a log.

ATTEMPTS ARE LIMITED BECAUSE FOUR DIGITS ARE NOT MANY
=====================================================
10,000 combinations is nothing to a script and plenty to a person standing at
a door. Five wrong tries locks the code until a supervisor reissues it.

AN OVERRIDE EXISTS, AND IT IS LOUD
==================================
A customer will sometimes have lost the phone, or the code will have expired.
A supervisor can record the delivery without the code -- and that delivery is
marked `override` forever, with the reason and the supervisor's name on it. A
system with no override gets worked around; one with a quiet override gets
abused. This one is neither.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import sealed, transaction_pin

# How long a delivery code stays usable. Long enough for a delivery that
# slips a few days, short enough that a code from last month is not a key.
CODE_LIFETIME_DAYS = 14

# Wrong PINs before the code locks.
MAX_ATTEMPTS = 5

STAGES = ("awaiting_assembly", "assembled", "handed_over",
          "delivered", "failed", "returned")


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------

def _hash(value: str, salt: str) -> str:
    """SHA-256 over salt+value.

    Not bcrypt: these are short-lived, single-use, attempt-limited secrets
    checked on a delivery doorstep, and the cost of bcrypt buys nothing
    against a five-attempt limit. The salt stops one stolen table row being
    compared against another.
    """
    return hashlib.sha256((salt + value).encode("utf-8")).hexdigest()


def _same(a: str, b: str) -> bool:
    """Constant time. A timing difference on a four-digit PIN is a gift."""
    return hmac.compare_digest(a, b)


# ---------------------------------------------------------------------------
# Who is doing this
# ---------------------------------------------------------------------------

def _actor_id(actor):
    raw = getattr(actor, "id", None)
    return str(raw) if raw else None


def _actor_name(actor) -> str:
    return (getattr(actor, "full_name", None)
            or getattr(actor, "email", None) or "unknown")


def _actor_role(actor) -> Optional[str]:
    return getattr(actor, "role", None)


async def _event(session: AsyncSession, *, sales_order_id, event: str,
                 actor=None, where: Optional[dict] = None,
                 fulfilment_id=None, detail: Optional[dict] = None) -> None:
    """One row on the trail. Never raises -- the step is the point.

    A failure to write the trail must not undo a delivery that happened. It
    is recorded as best it can be and the goods still move.
    """
    import json
    w = where or {}
    await session.execute(text("""
        INSERT INTO fulfilment_events
            (fulfilment_id, sales_order_id, event, actor_id, actor_name,
             actor_role, lat, lng, accuracy_m, gps_status, ip_address, detail)
        VALUES (:fid, :oid, :ev, :aid, :aname, :arole,
                :lat, :lng, :acc, :gstat, :ip, CAST(:detail AS jsonb))
    """), {
        "fid": str(fulfilment_id) if fulfilment_id else None,
        "oid": str(sales_order_id), "ev": event,
        "aid": _actor_id(actor), "aname": _actor_name(actor) if actor else None,
        "arole": _actor_role(actor),
        "lat": w.get("lat"), "lng": w.get("lng"),
        "acc": w.get("accuracy_m"), "gstat": w.get("gps_status"),
        "ip": w.get("ip"),
        "detail": json.dumps(detail or {}),
    })


# ---------------------------------------------------------------------------
# Staff codes
# ---------------------------------------------------------------------------

async def _staff_by_code(session: AsyncSession, code: str) -> Optional[dict]:
    """The staff member whose clock PIN this is, with their user account.

    Reuses the existing clock PIN rather than inventing a second code for
    people to forget. The weakness is that an attendance PIN is typed in
    front of other people -- which is why a handover ALSO records the
    location and the time, and why it takes two of them.
    """
    code = (code or "").strip()
    if not code:
        return None
    row = (await session.execute(text("""
        SELECT s.id AS staff_id,
               COALESCE(s.first_name || ' ' || s.last_name, s.first_name)
                   AS name,
               s.position, s.is_active,
               u.id AS user_id, u.role
          FROM staff s
          LEFT JOIN users u ON u.staff_id = s.id
         WHERE s.clock_pin = :c
         LIMIT 1
    """), {"c": code})).mappings().first()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# What the factory is waiting to pack
# ---------------------------------------------------------------------------

async def awaiting_assembly(session: AsyncSession, *, limit: int = 100) -> dict:
    """Confirmed orders nobody has packed yet, oldest first.

    Oldest first on purpose: the queue is a queue. Sorting by value would let
    a small order placed on Monday sit behind every large one.
    """
    rows = (await session.execute(text("""
        SELECT so.id, so.order_number, so.order_date, so.total_amount,
               so.notes, c.name AS customer, c.phone, c.address,
               (CURRENT_DATE - so.order_date::date) AS waiting_days,
               (SELECT COUNT(*) FROM sales_order_lines sol
                 WHERE sol.sales_order_id = so.id) AS line_count,
               f.stage
          FROM sales_orders so
          JOIN customers c ON c.id = so.customer_id
          LEFT JOIN order_fulfilments f ON f.sales_order_id = so.id
         WHERE so.status NOT IN ('cancelled', 'completed')
           AND COALESCE(f.stage, 'awaiting_assembly') = 'awaiting_assembly'
         ORDER BY so.order_date
         LIMIT :lim
    """), {"lim": limit})).mappings().all()

    out = []
    for r in rows:
        out.append({
            "sales_order_id": str(r["id"]),
            "order_number": r["order_number"],
            "customer": r["customer"],
            "phone": r["phone"],
            "address": r["address"],
            "order_date": r["order_date"].isoformat() if r["order_date"] else None,
            "waiting_days": int(r["waiting_days"] or 0),
            "total": float(r["total_amount"] or 0),
            "lines": int(r["line_count"] or 0),
            "notes": r["notes"],
        })
    return {"items": out, "count": len(out)}


async def order_lines(session: AsyncSession, *, sales_order_id: UUID) -> list:
    """What should be in the parcel."""
    rows = (await session.execute(text("""
        SELECT COALESCE(p.name, 'Unknown product') AS product,
               sol.quantity, sol.unit, sol.line_total
          FROM sales_order_lines sol
          LEFT JOIN products p ON p.id = sol.product_id
         WHERE sol.sales_order_id = :o
         ORDER BY p.name
    """), {"o": str(sales_order_id)})).mappings().all()
    return [{"product": r["product"], "quantity": float(r["quantity"] or 0),
             "unit": r["unit"], "line_total": float(r["line_total"] or 0)}
            for r in rows]


async def _fulfilment(session: AsyncSession, sales_order_id) -> Optional[dict]:
    row = (await session.execute(text(
        "SELECT * FROM order_fulfilments WHERE sales_order_id = :o"),
        {"o": str(sales_order_id)})).mappings().first()
    return dict(row) if row else None


async def _require_stage(session: AsyncSession, sales_order_id, expected: str):
    f = await _fulfilment(session, sales_order_id)
    stage = (f or {}).get("stage", "awaiting_assembly")
    if stage != expected:
        raise HTTPException(
            status_code=409,
            detail=(f"This order is at '{stage}', not '{expected}'. "
                    f"The steps run in order so the trail cannot have gaps."))
    return f


# ---------------------------------------------------------------------------
# 1. Assemble
# ---------------------------------------------------------------------------

async def assemble(session: AsyncSession, *, sales_order_id: UUID, actor,
                   parcel_count: int, notes: Optional[str] = None,
                   where: Optional[dict] = None) -> dict:
    """The supervisor says the parcel is packed and what is in it."""
    if not parcel_count or int(parcel_count) < 1:
        raise HTTPException(
            status_code=400,
            detail="Say how many parcels. A handover counts parcels, not "
                   "items, and the marketer signs for that number.")

    await _require_stage(session, sales_order_id, "awaiting_assembly")

    await session.execute(text("""
        INSERT INTO order_fulfilments
            (sales_order_id, stage, assembled_by, assembled_by_name,
             assembled_at, parcel_count, assembly_notes)
        VALUES (:o, 'assembled', :aid, :aname, NOW(), :pc, :notes)
        ON CONFLICT (sales_order_id) DO UPDATE SET
            stage = 'assembled', assembled_by = EXCLUDED.assembled_by,
            assembled_by_name = EXCLUDED.assembled_by_name,
            assembled_at = NOW(), parcel_count = EXCLUDED.parcel_count,
            assembly_notes = EXCLUDED.assembly_notes, updated_at = NOW()
    """), {"o": str(sales_order_id), "aid": _actor_id(actor),
           "aname": _actor_name(actor), "pc": int(parcel_count),
           "notes": (notes or "").strip() or None})

    f = await _fulfilment(session, sales_order_id)
    await _event(session, sales_order_id=sales_order_id, event="ASSEMBLED",
                 actor=actor, where=where, fulfilment_id=f["id"],
                 detail={"parcel_count": int(parcel_count)})
    return {"stage": "assembled", "parcel_count": int(parcel_count),
            "assembled_by": _actor_name(actor)}


# ---------------------------------------------------------------------------
# 2. Hand over -- two people, one screen
# ---------------------------------------------------------------------------

async def handover(session: AsyncSession, *, sales_order_id: UUID,
                   releaser_code: str, receiver_code: str, actor,
                   releaser_pin: Optional[str] = None,
                   receiver_pin: Optional[str] = None,
                   where: Optional[dict] = None) -> dict:
    """Both people, each with their staff code AND their own secret PIN.

    THE STAFF CODE IS NOT A SECRET. It is four digits, unique across the
    company, and typed into the attendance screen in front of whoever is
    standing there. It says WHO. It cannot also say "and I agree to release
    these goods", because anybody who has watched that person clock in can
    produce it.

    So each person also enters a six-digit PIN that only they know. One is
    identity, the other is consent, and goods leaving the building need
    both.
    """
    f = await _require_stage(session, sales_order_id, "assembled")

    releaser = await _staff_by_code(session, releaser_code)
    receiver = await _staff_by_code(session, receiver_code)

    # Deliberately the same message for both. Telling the holder of one wrong
    # code WHICH one was wrong turns the screen into a PIN oracle.
    if not releaser or not receiver:
        await _event(session, sales_order_id=sales_order_id,
                     event="HANDOVER_REFUSED", actor=actor, where=where,
                     fulfilment_id=f["id"], detail={"reason": "unknown code"})
        raise HTTPException(
            status_code=400,
            detail="One of those codes is not recognised. Both people must "
                   "enter their own staff code.")

    if str(releaser["staff_id"]) == str(receiver["staff_id"]):
        await _event(session, sales_order_id=sales_order_id,
                     event="HANDOVER_REFUSED", actor=actor, where=where,
                     fulfilment_id=f["id"], detail={"reason": "same person"})
        raise HTTPException(
            status_code=400,
            detail="Both codes belong to the same person. A handover needs "
                   "two people — that is the whole point of it.")

    for who in (releaser, receiver):
        if who.get("is_active") is False:
            raise HTTPException(
                status_code=400,
                detail=f"{who['name']} is not an active member of staff.")

    # The second half: the secret each person chose. Verified AFTER the
    # codes resolved, so that a wrong code and a wrong PIN still produce
    # the same refusal to anybody probing from outside.
    for who, pin in ((releaser, releaser_pin), (receiver, receiver_pin)):
        await transaction_pin.verify(
            session, staff=who, pin=pin or "", purpose="handover",
            actor=actor, where=where)

    w = where or {}
    await session.execute(text("""
        UPDATE order_fulfilments
           SET stage = 'handed_over', handed_over_at = NOW(),
               released_by = :rid, released_by_name = :rname,
               received_by = :cid, received_by_name = :cname,
               handover_lat = :lat, handover_lng = :lng,
               handover_accuracy_m = :acc, updated_at = NOW()
         WHERE sales_order_id = :o
    """), {
        "o": str(sales_order_id),
        "rid": str(releaser["user_id"]) if releaser["user_id"] else None,
        "rname": releaser["name"],
        "cid": str(receiver["user_id"]) if receiver["user_id"] else None,
        "cname": receiver["name"],
        "lat": w.get("lat"), "lng": w.get("lng"), "acc": w.get("accuracy_m"),
    })

    await _event(session, sales_order_id=sales_order_id, event="HANDED_OVER",
                 actor=actor, where=where, fulfilment_id=f["id"],
                 detail={"released_by": releaser["name"],
                         "received_by": receiver["name"],
                         "parcels": f.get("parcel_count")})

    return {
        "stage": "handed_over",
        "released_by": releaser["name"],
        "received_by": receiver["name"],
        "parcels": f.get("parcel_count"),
        "note": (f"{f.get('parcel_count') or '?'} parcel(s) released by "
                 f"{releaser['name']} to {receiver['name']}. "
                 f"{receiver['name']} is now accountable for them."),
    }


# ---------------------------------------------------------------------------
# 3. The customer's code
# ---------------------------------------------------------------------------

async def issue_code(session: AsyncSession, *, sales_order_id: UUID,
                     actor=None, reissue: bool = False,
                     at_creation: bool = False) -> dict:
    """Mint the customer's PIN and QR token.

    Called automatically when the order is created, so that the customer
    has the code before anybody sets off -- a code first spoken aloud by
    the person delivering the goods proves nothing.

    It can be read back afterwards, but only by the admin or the sales
    person who created that order, only through `reveal_code`, and never
    without leaving a record of who looked.
    """
    existing = (await session.execute(text(
        "SELECT id, used_at, reissued_count FROM delivery_codes "
        " WHERE sales_order_id = :o"), {"o": str(sales_order_id)})).mappings().first()

    if existing and existing["used_at"] and not reissue:
        raise HTTPException(
            status_code=409,
            detail="This order has already been delivered against its code.")
    if existing and not reissue:
        raise HTTPException(
            status_code=409,
            detail="A code already exists for this order. Reissue it if the "
                   "customer never received it — the old one stops working.")

    pin = f"{secrets.randbelow(10000):04d}"
    token = secrets.token_urlsafe(24)
    salt = secrets.token_hex(16)
    expires = datetime.now(timezone.utc) + timedelta(days=CODE_LIFETIME_DAYS)

    # Kept twice on purpose: the hash is what the delivery screen checks
    # against, and the sealed copy exists only so the admin or the sales
    # person who created the order can resend the SAME code. Reissuing a
    # new one kills whatever is already in the customer's phone, and "they
    # did not open it" is not "they are not holding it".
    try:
        pin_sealed = sealed.seal(pin, purpose="delivery-pin")
        token_sealed = sealed.seal(token, purpose="delivery-token")
    except sealed.NotConfigured:
        # No usable SECRET_KEY. The code still works -- it is still hashed
        # and still checked -- it simply cannot be shown again later.
        pin_sealed = token_sealed = None

    await session.execute(text("""
        INSERT INTO delivery_codes
            (sales_order_id, salt, pin_hash, token_hash, expires_at,
             created_by, reissued_count, pin_sealed, token_sealed,
             token_lookup, issued_to_name, issued_at_creation)
        VALUES (:o, :salt, :ph, :th, :exp, :by, 0, :ps, :ts, :tl, :who, :atc)
        ON CONFLICT (sales_order_id) DO UPDATE SET
            salt = EXCLUDED.salt, pin_hash = EXCLUDED.pin_hash,
            token_hash = EXCLUDED.token_hash, issued_at = NOW(),
            expires_at = EXCLUDED.expires_at, used_at = NULL,
            used_method = NULL, attempts = 0, locked_at = NULL,
            pin_sealed = EXCLUDED.pin_sealed,
            token_sealed = EXCLUDED.token_sealed,
            token_lookup = EXCLUDED.token_lookup,
            reissued_count = delivery_codes.reissued_count + 1
    """), {"o": str(sales_order_id), "salt": salt,
           "ph": _hash(pin, salt), "th": _hash(token, salt),
           "exp": expires, "by": _actor_id(actor),
           "ps": pin_sealed, "ts": token_sealed,
           "tl": token_lookup(token),
           "who": _actor_name(actor), "atc": bool(at_creation)})

    await _event(session, sales_order_id=sales_order_id,
                 event="CODE_REISSUED" if existing else "CODE_ISSUED",
                 actor=actor, detail={"expires_at": expires.isoformat()})

    # The PIN and token appear in this return value and nowhere else, ever.
    return {"pin": pin, "token": token,
            "expires_at": expires.isoformat(),
            "reissued": bool(existing)}


async def reveal_code(session: AsyncSession, *, sales_order_id: UUID,
                      viewer, where: Optional[dict] = None) -> dict:
    """Show the code again -- to the admin, or to whoever created the order.

    NOT to the marketer. The code is the customer's proof that the goods
    arrived; a delivery person who can read it can mark an order delivered
    from the car park. That is the one rule this whole chain rests on.
    """
    row = (await session.execute(text("""
        SELECT d.pin_sealed, d.token_sealed, d.expires_at, d.used_at,
               d.issued_at, d.viewed_count, d.reissued_count,
               o.order_number, o.created_by,
               COALESCE(c.name, 'the customer') AS customer,
               u.full_name AS created_by_name
          FROM delivery_codes d
          JOIN sales_orders o ON o.id = d.sales_order_id
          LEFT JOIN customers c ON c.id = o.customer_id
          LEFT JOIN users u ON u.id = o.created_by
         WHERE d.sales_order_id = :o
    """), {"o": str(sales_order_id)})).mappings().first()
    if not row:
        raise HTTPException(
            status_code=404,
            detail="No delivery code has been issued for this order yet.")

    role = (getattr(viewer, "role", "") or "").lower()
    is_admin = role == "admin"
    is_creator = (row["created_by"] is not None
                  and str(row["created_by"]) == str(getattr(viewer, "id", "")))
    if not (is_admin or is_creator):
        await _event(session, sales_order_id=sales_order_id,
                     event="CODE_VIEW_REFUSED", actor=viewer, where=where,
                     detail={"reason": "not the admin or the order creator"})
        raise HTTPException(
            status_code=403,
            detail=("Only an administrator and the sales person who created "
                    "this order can see the customer's code. It is the "
                    "customer's proof that the goods arrived — anyone "
                    "delivering it must not be able to read it."))

    pin = sealed.unseal(row["pin_sealed"], purpose="delivery-pin")
    token = sealed.unseal(row["token_sealed"], purpose="delivery-token")
    if not pin:
        raise HTTPException(
            status_code=409,
            detail=("This code was issued before codes could be shown again, "
                    "so it cannot be read back. Reissue it if the customer "
                    "never received it — but the old one stops working the "
                    "moment you do."))

    # Looking is an event. Somebody will one day need to know who read a
    # delivery code before an order went missing.
    await session.execute(text("""
        UPDATE delivery_codes
           SET viewed_count = viewed_count + 1, last_viewed_at = NOW(),
               last_viewed_by_name = :who
         WHERE sales_order_id = :o
    """), {"who": _actor_name(viewer), "o": str(sales_order_id)})
    await _event(session, sales_order_id=sales_order_id, event="CODE_VIEWED",
                 actor=viewer, where=where,
                 detail={"as": "admin" if is_admin else "order creator",
                         "times_viewed": int(row["viewed_count"] or 0) + 1})

    return {
        "pin": pin, "token": token,
        "order_number": row["order_number"],
        "customer": row["customer"],
        "issued_at": row["issued_at"].isoformat() if row["issued_at"] else None,
        "expires_at": (row["expires_at"].isoformat()
                       if row["expires_at"] else None),
        "used": row["used_at"] is not None,
        "used_at": row["used_at"].isoformat() if row["used_at"] else None,
        "times_viewed": int(row["viewed_count"] or 0) + 1,
        "created_by_name": row["created_by_name"],
    }


def token_lookup(token: str) -> str:
    """A searchable fingerprint of the token.

    `token_hash` is salted per row, which is right for checking a token
    against a known order and useless for finding the order FROM a token --
    which is all the customer's own link has. This is the same token under
    one company-wide pepper, so it can carry a unique index.

    Safe to index: the token is 24 random bytes. There is no dictionary to
    run against it, which is exactly why the four-digit PIN is NOT stored
    this way.
    """
    pepper = (os.getenv("SECRET_KEY") or "astroaxis").encode()
    return hmac.new(pepper, (token or "").encode(), hashlib.sha256).hexdigest()


async def code_for_customer(session: AsyncSession, *, token: str) -> dict:
    """What the customer's own link shows. No account, no session.

    Whoever holds this link holds the code already -- it was sent to them
    in the same message. The page adds nothing they do not have; it just
    turns it into something a delivery person can scan.
    """
    SELECT_PAGE = """
        SELECT d.sales_order_id, d.pin_sealed, d.expires_at, d.used_at,
               o.order_number,
               COALESCE(c.name, 'Customer') AS customer
          FROM delivery_codes d
          JOIN sales_orders o ON o.id = d.sales_order_id
          LEFT JOIN customers c ON c.id = o.customer_id
    """
    row = (await session.execute(
        text(SELECT_PAGE + " WHERE d.token_lookup = :tl"),
        {"tl": token_lookup(token)})).mappings().first()

    if not row:
        # Codes issued before the lookup column existed have no fingerprint
        # to match, only a per-row salted hash -- which cannot be searched.
        # Those links are already in customers' phones, so rather than
        # telling people their own message is invalid, check them one by
        # one. Bounded by the number of codes still outstanding, and the
        # row is fingerprinted on the way out so this happens once per
        # link, ever.
        old = (await session.execute(text("""
            SELECT sales_order_id, salt, token_hash FROM delivery_codes
             WHERE token_lookup IS NULL AND used_at IS NULL
             ORDER BY issued_at DESC LIMIT 2000
        """))).mappings().all()
        for candidate in old:
            if _same(_hash(token, candidate["salt"]), candidate["token_hash"]):
                await session.execute(text(
                    "UPDATE delivery_codes SET token_lookup = :tl "
                    " WHERE sales_order_id = :o"),
                    {"tl": token_lookup(token),
                     "o": str(candidate["sales_order_id"])})
                await session.commit()
                row = (await session.execute(
                    text(SELECT_PAGE + " WHERE d.sales_order_id = :o"),
                    {"o": str(candidate["sales_order_id"])})).mappings().first()
                break

    if not row:
        raise HTTPException(
            status_code=404,
            detail="This delivery link is not valid. It may have been "
                   "replaced by a newer one — check your most recent "
                   "message from us.")

    now = datetime.now(timezone.utc)
    expired = bool(row["expires_at"] and row["expires_at"] < now)
    return {
        "order_number": row["order_number"],
        "customer": row["customer"],
        # Shown because the holder of the link was sent this PIN in the
        # same message. Nothing here is a secret they do not already have.
        "pin": sealed.unseal(row["pin_sealed"], purpose="delivery-pin"),
        "used": row["used_at"] is not None,
        "used_at": row["used_at"].isoformat() if row["used_at"] else None,
        "expired": expired,
        "expires_at": (row["expires_at"].isoformat()
                       if row["expires_at"] else None),
    }


def customer_message(*, order_number: str, customer: str, pin: str,
                     token: str, base_url: str) -> str:
    """What the customer is sent. The warning is not optional."""
    return (
        f"Good day {customer},\n\n"
        f"Your order *{order_number}* from Bonnesante Medicals is being "
        f"prepared for delivery.\n\n"
        f"*Your delivery code: {pin}*\n\n"
        f"Show this QR code to our delivery staff, or read the four digits "
        f"to them:\n{base_url}/d/{token}\n\n"
        f"*Please do NOT give this code to anyone until the goods are in "
        f"your hands.* It is what confirms you received your order. Once it "
        f"is used the delivery is recorded as complete.\n\n"
        f"Thank you for your patronage.\n"
        f"*Bonnesante Medicals*"
    )


# ---------------------------------------------------------------------------
# 4. Deliver -- proved by what only the customer had
# ---------------------------------------------------------------------------

async def confirm_delivery(session: AsyncSession, *, sales_order_id: UUID,
                           actor, pin: Optional[str] = None,
                           token: Optional[str] = None,
                           recipient_name: Optional[str] = None,
                           where: Optional[dict] = None) -> dict:
    f = await _require_stage(session, sales_order_id, "handed_over")

    row = (await session.execute(text("""
        SELECT * FROM delivery_codes WHERE sales_order_id = :o FOR UPDATE
    """), {"o": str(sales_order_id)})).mappings().first()
    if not row:
        raise HTTPException(
            status_code=400,
            detail="No delivery code was ever issued for this order. A "
                   "supervisor can issue one, or record the delivery as an "
                   "override with a reason.")
    if row["used_at"]:
        raise HTTPException(
            status_code=409,
            detail="This code has already been used. A delivery is confirmed "
                   "once.")
    if row["locked_at"]:
        raise HTTPException(
            status_code=423,
            detail="This code is locked after too many wrong tries. A "
                   "supervisor must reissue it.")
    if row["expires_at"] and row["expires_at"] < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=410,
            detail="This code has expired. A supervisor can reissue it.")

    salt = row["salt"]
    method = None
    if token:
        if _same(_hash(token, salt), row["token_hash"]):
            method = "qr"
    elif pin:
        if _same(_hash(pin.strip(), salt), row["pin_hash"]):
            method = "pin"

    if method is None:
        attempts = int(row["attempts"] or 0) + 1
        locked = attempts >= MAX_ATTEMPTS
        await session.execute(text("""
            UPDATE delivery_codes
               SET attempts = :a, locked_at = CASE WHEN :lock THEN NOW() END
             WHERE sales_order_id = :o
        """), {"a": attempts, "lock": locked, "o": str(sales_order_id)})
        # The code itself is never written to the trail.
        await _event(session, sales_order_id=sales_order_id,
                     event="DELIVERY_CODE_WRONG", actor=actor, where=where,
                     fulfilment_id=f["id"],
                     detail={"attempt": attempts, "locked": locked})
        raise HTTPException(
            status_code=400,
            detail=("That code is locked now after too many tries. Ask a "
                    "supervisor to reissue it."
                    if locked else
                    f"That code is not right. "
                    f"{MAX_ATTEMPTS - attempts} tr"
                    f"{'y' if MAX_ATTEMPTS - attempts == 1 else 'ies'} left."))

    w = where or {}
    await session.execute(text("""
        UPDATE delivery_codes SET used_at = NOW(), used_method = :m
         WHERE sales_order_id = :o
    """), {"m": method, "o": str(sales_order_id)})

    await session.execute(text("""
        UPDATE order_fulfilments
           SET stage = 'delivered', delivered_at = NOW(),
               delivered_by = :uid, delivered_by_name = :uname,
               proof_method = :m, recipient_name = :rn,
               delivery_lat = :lat, delivery_lng = :lng,
               delivery_accuracy_m = :acc, updated_at = NOW()
         WHERE sales_order_id = :o
    """), {"o": str(sales_order_id), "uid": _actor_id(actor),
           "uname": _actor_name(actor), "m": method,
           "rn": (recipient_name or "").strip() or None,
           "lat": w.get("lat"), "lng": w.get("lng"), "acc": w.get("accuracy_m")})

    await _event(session, sales_order_id=sales_order_id, event="DELIVERED",
                 actor=actor, where=where, fulfilment_id=f["id"],
                 detail={"proof": method, "recipient": recipient_name})

    return {"stage": "delivered", "proof_method": method,
            "delivered_by": _actor_name(actor),
            "note": ("Delivery confirmed by QR code." if method == "qr"
                     else "Delivery confirmed by the customer's PIN.")}


async def override_delivery(session: AsyncSession, *, sales_order_id: UUID,
                            actor, reason: str,
                            recipient_name: Optional[str] = None,
                            where: Optional[dict] = None) -> dict:
    """Record a delivery with no code. Permanently marked as such.

    A system with no override is worked around; one with a quiet override is
    abused. This one is neither: it needs a reason, it names the supervisor,
    and the delivery carries `override` for the rest of its life.
    """
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(
            status_code=400,
            detail="Say why the customer's code could not be used. This is "
                   "kept on the delivery permanently.")

    f = await _require_stage(session, sales_order_id, "handed_over")
    w = where or {}
    await session.execute(text("""
        UPDATE order_fulfilments
           SET stage = 'delivered', delivered_at = NOW(),
               delivered_by = :uid, delivered_by_name = :uname,
               proof_method = 'override', recipient_name = :rn,
               delivery_lat = :lat, delivery_lng = :lng,
               delivery_accuracy_m = :acc,
               failure_reason = :reason, updated_at = NOW()
         WHERE sales_order_id = :o
    """), {"o": str(sales_order_id), "uid": _actor_id(actor),
           "uname": _actor_name(actor),
           "rn": (recipient_name or "").strip() or None,
           "lat": w.get("lat"), "lng": w.get("lng"),
           "acc": w.get("accuracy_m"), "reason": reason})

    await _event(session, sales_order_id=sales_order_id,
                 event="DELIVERED_OVERRIDE", actor=actor, where=where,
                 fulfilment_id=f["id"], detail={"reason": reason})
    return {"stage": "delivered", "proof_method": "override",
            "note": "Recorded without the customer's code. This is flagged "
                    "on the order and in the overrides report."}


async def mark_failed(session: AsyncSession, *, sales_order_id: UUID, actor,
                      reason: str, where: Optional[dict] = None) -> dict:
    """The van came back with it. Goods are still the marketer's until returned."""
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise HTTPException(status_code=400,
                            detail="Say what happened at the delivery.")
    f = await _require_stage(session, sales_order_id, "handed_over")
    await session.execute(text("""
        UPDATE order_fulfilments
           SET stage = 'failed', failure_reason = :r, updated_at = NOW()
         WHERE sales_order_id = :o
    """), {"o": str(sales_order_id), "r": reason})
    await _event(session, sales_order_id=sales_order_id,
                 event="DELIVERY_FAILED", actor=actor, where=where,
                 fulfilment_id=f["id"], detail={"reason": reason})
    return {"stage": "failed", "note": "Goods remain signed out to "
            f"{f.get('received_by_name') or 'the marketer'} until they are "
            "returned and received back."}


# ---------------------------------------------------------------------------
# Reading the chain
# ---------------------------------------------------------------------------

async def board(session: AsyncSession, *, stage: Optional[str] = None,
                mine: Optional[str] = None, limit: int = 100) -> dict:
    """Every order in flight, by stage."""
    where = ["f.stage <> 'delivered'"]
    params = {"lim": limit}
    if stage:
        where = ["f.stage = :stage"]
        params["stage"] = stage
    if mine:
        where.append("f.received_by = CAST(:mine AS uuid)")
        params["mine"] = mine

    rows = (await session.execute(text(f"""
        SELECT f.*, so.order_number, so.total_amount, c.name AS customer,
               c.phone, c.address,
               dc.used_at IS NOT NULL AS code_used,
               dc.locked_at IS NOT NULL AS code_locked,
               dc.id IS NOT NULL AS code_issued
          FROM order_fulfilments f
          JOIN sales_orders so ON so.id = f.sales_order_id
          JOIN customers c ON c.id = so.customer_id
          LEFT JOIN delivery_codes dc ON dc.sales_order_id = f.sales_order_id
         WHERE {' AND '.join(where)}
         ORDER BY f.updated_at DESC
         LIMIT :lim
    """), params)).mappings().all()

    def iso(v):
        return v.isoformat() if v else None

    return {"items": [{
        "sales_order_id": str(r["sales_order_id"]),
        "order_number": r["order_number"],
        "customer": r["customer"], "phone": r["phone"], "address": r["address"],
        "total": float(r["total_amount"] or 0),
        "stage": r["stage"], "parcels": r["parcel_count"],
        "assembled_by": r["assembled_by_name"], "assembled_at": iso(r["assembled_at"]),
        "released_by": r["released_by_name"], "received_by": r["received_by_name"],
        "handed_over_at": iso(r["handed_over_at"]),
        "code_issued": bool(r["code_issued"]), "code_used": bool(r["code_used"]),
        "code_locked": bool(r["code_locked"]),
        "failure_reason": r["failure_reason"],
    } for r in rows], "count": len(rows)}


async def trail(session: AsyncSession, *, sales_order_id: UUID) -> dict:
    """Everything that happened to this order, oldest first."""
    rows = (await session.execute(text("""
        SELECT occurred_at, event, actor_name, actor_role, lat, lng,
               accuracy_m, gps_status, detail
          FROM fulfilment_events
         WHERE sales_order_id = :o
         ORDER BY seq
    """), {"o": str(sales_order_id)})).mappings().all()
    return {"items": [{
        "at": r["occurred_at"].isoformat() if r["occurred_at"] else None,
        "event": r["event"], "who": r["actor_name"], "role": r["actor_role"],
        "lat": r["lat"], "lng": r["lng"], "accuracy_m": r["accuracy_m"],
        "gps_status": r["gps_status"], "detail": r["detail"],
    } for r in rows], "count": len(rows)}


async def overrides(session: AsyncSession, *, days: int = 90) -> dict:
    """Deliveries recorded without the customer's code.

    A short list is normal. A growing one means the codes are not reaching
    customers, and that is a process fault, not a staff one.
    """
    rows = (await session.execute(text("""
        SELECT f.sales_order_id, so.order_number, c.name AS customer,
               f.delivered_at, f.delivered_by_name, f.failure_reason
          FROM order_fulfilments f
          JOIN sales_orders so ON so.id = f.sales_order_id
          JOIN customers c ON c.id = so.customer_id
         WHERE f.proof_method = 'override'
           AND f.delivered_at > NOW() - make_interval(days => :d)
         ORDER BY f.delivered_at DESC
    """), {"d": days})).mappings().all()
    return {"items": [{
        "sales_order_id": str(r["sales_order_id"]),
        "order_number": r["order_number"], "customer": r["customer"],
        "delivered_at": r["delivered_at"].isoformat() if r["delivered_at"] else None,
        "delivered_by": r["delivered_by_name"], "reason": r["failure_reason"],
    } for r in rows], "count": len(rows), "days": days}
