"""The six-digit secret a member of staff uses to authorise a transaction.

IDENTITY AND CONSENT ARE TWO DIFFERENT THINGS
=============================================
The staff code says WHO. It is four digits, unique across the company, and
typed into the attendance screen in front of whoever is standing there --
so it cannot also mean "and I agree to this". The PIN here is the second
half: something only that person knows.

Both are asked for together. Neither alone releases anything.

THE RULES THAT MATTER
=====================
* The PIN is never stored, logged, echoed back, or put in an error message.
* A wrong PIN and an unknown staff code produce the SAME refusal. Telling
  somebody which half they got wrong turns the screen into an oracle for
  the other half.
* Five wrong tries locks that person's PIN for fifteen minutes. A million
  possibilities is a lot for a human at a keyboard and nothing at all for a
  script, and this is the difference.
* A PIN an admin set is marked `must_change`: somebody else knows it, so it
  works once and then has to be replaced.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PIN_LENGTH = 6
MAX_ATTEMPTS = 5
LOCKOUT_MINUTES = 15

# Deliberately one message for every way the pair can be wrong.
REFUSED = ("That staff code and PIN do not match. Check both and try "
           "again — after five wrong tries the PIN locks for a quarter "
           "of an hour.")


def _hash(pin: str) -> str:
    return bcrypt.hashpw(pin.encode(), bcrypt.gensalt(rounds=12)).decode()


def _matches(pin: str, stored: str) -> bool:
    try:
        return bcrypt.checkpw(pin.encode(), (stored or "").encode())
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Choosing one
# ---------------------------------------------------------------------------

def _runs(pin: str) -> bool:
    """123456 and 654321 and everything like them."""
    digits = [int(c) for c in pin]
    ups = all(b - a == 1 for a, b in zip(digits, digits[1:]))
    downs = all(a - b == 1 for a, b in zip(digits, digits[1:]))
    return ups or downs


def check_strength(pin: str, *, clock_pin: Optional[str] = None) -> str:
    """Refuse the PINs that get guessed, and say why in words.

    This is not a password policy for its own sake. A six-digit PIN has a
    million possibilities, but people do not pick from a million: they pick
    000000, their year of birth, or the four digits they already use to
    clock in with two more stuck on.
    """
    pin = (pin or "").strip()
    if not re.fullmatch(r"\d{6}", pin):
        raise HTTPException(
            status_code=400,
            detail="The PIN is exactly six digits — numbers only.")
    if len(set(pin)) == 1:
        raise HTTPException(
            status_code=400,
            detail="Six of the same digit is the first thing anybody tries.")
    if _runs(pin):
        raise HTTPException(
            status_code=400,
            detail="That is six digits in a row. Pick something that is not "
                   "a sequence.")
    if pin in ("123456", "654321", "111222", "121212", "123123", "112233",
               "000111", "696969", "123321", "456789", "987654"):
        raise HTTPException(
            status_code=400,
            detail="That is one of the most commonly chosen PINs. Pick "
                   "another.")
    if pin[:3] == pin[3:]:
        raise HTTPException(
            status_code=400,
            detail="The second half repeats the first. Pick six digits that "
                   "are not three digits twice.")
    if clock_pin and clock_pin in pin:
        raise HTTPException(
            status_code=400,
            detail="That contains your staff code. The whole point of this "
                   "PIN is that it is the half nobody has seen you type.")
    return pin


# ---------------------------------------------------------------------------
# The trail
# ---------------------------------------------------------------------------

def _actor_id(actor):
    raw = getattr(actor, "id", None) if actor else None
    return str(raw) if raw else None


async def _event(session: AsyncSession, *, staff_id, staff_name, event: str,
                 purpose: Optional[str] = None, actor=None,
                 where: Optional[dict] = None, detail: Optional[dict] = None):
    w = where or {}
    await session.execute(text("""
        INSERT INTO transaction_pin_events
            (staff_id, staff_name, event, purpose, detail, actor_id,
             actor_name, lat, lng, gps_status, accuracy_m, ip)
        VALUES (:sid, :sname, :e, :p, CAST(:d AS jsonb), :aid, :aname,
                :lat, :lng, :gs, :acc, :ip)
    """), {
        "sid": str(staff_id) if staff_id else None, "sname": staff_name,
        "e": event, "p": purpose,
        "d": json.dumps(detail) if detail else None,
        "aid": _actor_id(actor),
        "aname": (getattr(actor, "full_name", None)
                  or getattr(actor, "email", None)) if actor else None,
        "lat": w.get("lat"), "lng": w.get("lng"),
        "gs": w.get("gps_status"), "acc": w.get("accuracy_m"),
        "ip": w.get("ip"),
    })


# ---------------------------------------------------------------------------
# Reading the state
# ---------------------------------------------------------------------------

async def _staff_of_user(session: AsyncSession, user) -> Optional[dict]:
    sid = getattr(user, "staff_id", None)
    if not sid:
        return None
    row = (await session.execute(text("""
        SELECT s.id, s.clock_pin, s.is_active,
               COALESCE(s.first_name || ' ' || s.last_name, s.first_name)
                   AS name
          FROM staff s WHERE s.id = :i
    """), {"i": str(sid)})).mappings().first()
    return dict(row) if row else None


async def _pin_row(session: AsyncSession, staff_id) -> Optional[dict]:
    row = (await session.execute(text(
        "SELECT * FROM staff_transaction_pins WHERE staff_id = :i"),
        {"i": str(staff_id)})).mappings().first()
    return dict(row) if row else None


async def _staff_by_code(session: AsyncSession, code: str) -> Optional[dict]:
    """The staff member whose clock PIN this is."""
    code = (code or "").strip()
    if not code:
        return None
    row = (await session.execute(text("""
        SELECT s.id, s.clock_pin, s.is_active,
               COALESCE(s.first_name || ' ' || s.last_name, s.first_name)
                   AS name
          FROM staff s WHERE s.clock_pin = :c LIMIT 1
    """), {"c": code})).mappings().first()
    return dict(row) if row else None


async def _outstanding(session: AsyncSession) -> int:
    """Active staff who still have no PIN -- the dispatch backlog."""
    return (await session.execute(text("""
        SELECT COUNT(*) FROM staff s
         WHERE s.is_active IS NOT FALSE
           AND NOT EXISTS (SELECT 1 FROM staff_transaction_pins p
                            WHERE p.staff_id = s.id)
    """))).scalar() or 0


async def status(session: AsyncSession, *, user) -> dict:
    """What the app needs to decide whether to prompt at sign-in.

    MOST STAFF HERE HAVE NO ACCOUNT. Twelve active staff, three logins,
    and `users.staff_id` empty on all three -- so a design that could only
    set a PIN for the staff row an account is LINKED to would have
    prompted nobody and refused every handover with no way out.

    So an account without a link can still set a PIN by naming the staff
    code it is for. The trade-off is explicit: anybody who knows a
    colleague's clock PIN could claim that colleague's transaction PIN
    before they do. It is allowed only while no PIN exists for that
    person, it is written to the append-only trail with who was signed in
    and where, and an admin can reset it. Against the alternative --
    nobody can release goods at all -- that is the better failure.
    """
    staff = await _staff_of_user(session, user)
    if not staff:
        outstanding = await _outstanding(session)
        return {
            "applies": outstanding > 0,
            "linked": False,
            "needs_staff_code": True,
            "is_set": False,
            "must_set": outstanding > 0,
            "must_change": False,
            "staff_without_pin": outstanding,
            "reason": ("This account is not linked to a staff record, so "
                       "say which staff code the PIN is for."),
        }

    row = await _pin_row(session, staff["id"])
    locked = bool(row and row["locked_until"]
                  and row["locked_until"] > datetime.now(timezone.utc))
    return {
        "applies": True,
        "linked": True,
        "needs_staff_code": False,
        "staff_name": staff["name"],
        "is_set": bool(row),
        "must_set": not row,
        "must_change": bool(row and row["must_change"]),
        "set_at": row["set_at"].isoformat() if row else None,
        "last_used_at": (row["last_used_at"].isoformat()
                         if row and row["last_used_at"] else None),
        "locked": locked,
        "locked_until": (row["locked_until"].isoformat()
                         if locked else None),
    }


# ---------------------------------------------------------------------------
# Setting one
# ---------------------------------------------------------------------------

async def set_pin(session: AsyncSession, *, user, pin: str, confirm: str,
                  current_pin: Optional[str] = None,
                  staff_code: Optional[str] = None,
                  where: Optional[dict] = None) -> dict:
    """The person chooses their own. Changing one needs the old one."""
    staff = await _staff_of_user(session, user)
    claimed = False
    if not staff:
        # No link on this account, so the staff code says who the PIN is
        # for. See the note in status() for why this is allowed.
        staff = await _staff_by_code(session, staff_code or "")
        claimed = True
        if not staff:
            raise HTTPException(
                status_code=400,
                detail="That staff code is not recognised. Enter the four "
                       "digits you clock in with.")
        if staff.get("is_active") is False:
            raise HTTPException(
                status_code=400,
                detail=f"{staff['name']} is not an active member of staff.")

    if (pin or "") != (confirm or ""):
        raise HTTPException(
            status_code=400,
            detail="The two PINs do not match. Type it again.")

    pin = check_strength(pin, clock_pin=staff.get("clock_pin"))
    existing = await _pin_row(session, staff["id"])

    if claimed and existing and not current_pin:
        # Somebody already set one for this staff code. Only the person
        # holding it may replace it -- otherwise a known clock PIN would
        # be enough to take over a colleague's authorisation.
        raise HTTPException(
            status_code=409,
            detail=f"{staff['name']} already has a transaction PIN. Enter "
                   f"the current one to change it, or ask an admin to "
                   f"reset it.")

    if existing and not existing["must_change"]:
        # Changing a PIN you already have needs the one you have. Otherwise
        # a borrowed phone with a live session is a new PIN.
        if not current_pin:
            raise HTTPException(
                status_code=400,
                detail="Enter your current PIN to change it.")
        if not _matches(current_pin, existing["pin_hash"]):
            await _event(session, staff_id=staff["id"],
                         staff_name=staff["name"], event="refused",
                         purpose="change", actor=user, where=where)
            raise HTTPException(status_code=400, detail=REFUSED)
        if _matches(pin, existing["pin_hash"]):
            raise HTTPException(
                status_code=400,
                detail="That is the PIN you already have. Pick a new one.")

    name = getattr(user, "full_name", None) or getattr(user, "email", None)
    await session.execute(text("""
        INSERT INTO staff_transaction_pins
            (staff_id, pin_hash, set_by, set_by_name, must_change,
             failed_attempts, locked_until)
        VALUES (:sid, :h, :uid, :un, FALSE, 0, NULL)
        ON CONFLICT (staff_id) DO UPDATE
           SET pin_hash = EXCLUDED.pin_hash,
               set_by = EXCLUDED.set_by,
               set_by_name = EXCLUDED.set_by_name,
               must_change = FALSE,
               failed_attempts = 0,
               locked_until = NULL,
               updated_at = NOW()
    """), {"sid": str(staff["id"]), "h": _hash(pin),
           "uid": _actor_id(user), "un": name})

    await _event(session, staff_id=staff["id"], staff_name=staff["name"],
                 event=("changed" if existing else "set"), actor=user,
                 where=where,
                 # Worth seeing later: a PIN set from an account that is
                 # not the person's own is a PIN somebody claimed.
                 detail={"claimed_by_staff_code": True} if claimed else None)
    return {"ok": True, "is_set": True,
            "staff_name": staff["name"],
            # So a shared terminal can say how many people are still
            # waiting without a second round trip.
            "staff_without_pin": await _outstanding(session),
            "note": ("PIN changed." if existing else
                     "PIN set. You will be asked for it, along with your "
                     "staff code, whenever you release or receive goods.")}


async def admin_reset(session: AsyncSession, *, actor, staff_id,
                      temporary_pin: str,
                      where: Optional[dict] = None) -> dict:
    """For somebody who has forgotten theirs, or has no account at all.

    The temporary PIN is marked `must_change`, because an admin typing a
    PIN for somebody else means it is not a secret.
    """
    row = (await session.execute(text(
        "SELECT id, clock_pin, COALESCE(first_name || ' ' || last_name, "
        "first_name) AS name FROM staff WHERE id = :i"),
        {"i": str(staff_id)})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No such member of staff.")

    temporary_pin = check_strength(temporary_pin, clock_pin=row["clock_pin"])
    name = getattr(actor, "full_name", None) or getattr(actor, "email", None)
    await session.execute(text("""
        INSERT INTO staff_transaction_pins
            (staff_id, pin_hash, set_by, set_by_name, must_change,
             failed_attempts, locked_until)
        VALUES (:sid, :h, :uid, :un, TRUE, 0, NULL)
        ON CONFLICT (staff_id) DO UPDATE
           SET pin_hash = EXCLUDED.pin_hash,
               set_by = EXCLUDED.set_by,
               set_by_name = EXCLUDED.set_by_name,
               must_change = TRUE,
               failed_attempts = 0,
               locked_until = NULL,
               updated_at = NOW()
    """), {"sid": str(row["id"]), "h": _hash(temporary_pin),
           "uid": _actor_id(actor), "un": name})

    await _event(session, staff_id=row["id"], staff_name=row["name"],
                 event="reset", actor=actor, where=where,
                 detail={"must_change": True})
    return {"ok": True, "staff": row["name"],
            "note": (f"Temporary PIN set for {row['name']}. Give it to them "
                     f"in person — they must change it the first time they "
                     f"use it.")}


async def unlock(session: AsyncSession, *, actor, staff_id,
                 where: Optional[dict] = None) -> dict:
    """Clear a lockout without changing the PIN."""
    row = (await session.execute(text(
        "UPDATE staff_transaction_pins "
        "   SET failed_attempts = 0, locked_until = NULL, updated_at = NOW() "
        " WHERE staff_id = :i RETURNING staff_id"),
        {"i": str(staff_id)})).first()
    if not row:
        raise HTTPException(
            status_code=404, detail="That person has no PIN set.")
    await _event(session, staff_id=staff_id, staff_name=None,
                 event="unlocked", actor=actor, where=where)
    return {"ok": True, "note": "They can try again now."}


# ---------------------------------------------------------------------------
# Using one
# ---------------------------------------------------------------------------

async def verify(session: AsyncSession, *, staff: dict, pin: str,
                 purpose: str, actor=None,
                 where: Optional[dict] = None) -> None:
    """Raise unless this PIN belongs to this member of staff, right now.

    `staff` is the row the staff CODE resolved to. Passing it in rather
    than looking it up again keeps the refusal identical whether the code
    was wrong or the PIN was: the caller has already failed to resolve the
    code and raised the same message.
    """
    staff_id = staff.get("id") or staff.get("staff_id")
    name = staff.get("name")
    row = await _pin_row(session, staff_id)

    if not row:
        await _event(session, staff_id=staff_id, staff_name=name,
                     event="refused", purpose=purpose, actor=actor,
                     where=where, detail={"reason": "no pin set"})
        raise HTTPException(
            status_code=400,
            # This message is read with a lorry waiting, so it has to say
            # what to do rather than what went wrong. Most staff here have
            # no login, so "sign in and set one" was the wrong advice.
            detail=f"{name or 'That person'} has not set a transaction PIN "
                   f"yet. Open Dispatch -> Who can sign -> Set a PIN, enter "
                   f"their staff code, and let them type six digits "
                   f"themselves. An admin can issue a temporary one instead.")

    now = datetime.now(timezone.utc)
    if row["locked_until"] and row["locked_until"] > now:
        mins = max(1, int((row["locked_until"] - now).total_seconds() // 60))
        raise HTTPException(
            status_code=429,
            detail=f"{name or 'That PIN'} is locked for another {mins} "
                   f"minute(s) after too many wrong tries.")

    if not _matches((pin or "").strip(), row["pin_hash"]):
        attempts = int(row["failed_attempts"] or 0) + 1
        lock_to = (now + timedelta(minutes=LOCKOUT_MINUTES)
                   if attempts >= MAX_ATTEMPTS else None)
        await session.execute(text(
            "UPDATE staff_transaction_pins "
            "   SET failed_attempts = :a, locked_until = :l, updated_at = NOW()"
            " WHERE staff_id = :i"),
            {"a": attempts, "l": lock_to, "i": str(staff_id)})
        await _event(session, staff_id=staff_id, staff_name=name,
                     event=("locked" if lock_to else "refused"),
                     purpose=purpose, actor=actor, where=where,
                     detail={"attempt": attempts})
        if lock_to:
            raise HTTPException(
                status_code=429,
                detail=f"Too many wrong tries. {name or 'That PIN'} is "
                       f"locked for {LOCKOUT_MINUTES} minutes.")
        raise HTTPException(status_code=400, detail=REFUSED)

    await session.execute(text(
        "UPDATE staff_transaction_pins "
        "   SET failed_attempts = 0, locked_until = NULL, "
        "       last_used_at = NOW() WHERE staff_id = :i"),
        {"i": str(staff_id)})
    await _event(session, staff_id=staff_id, staff_name=name,
                 event="verified", purpose=purpose, actor=actor, where=where)


async def trail(session: AsyncSession, *, staff_id=None, days: int = 30,
                limit: int = 200) -> dict:
    """Who used a PIN, who got it wrong, and where they were standing."""
    since = datetime.now(timezone.utc) - timedelta(
        days=max(1, min(int(days or 30), 365)))
    where = ["created_at >= :since"]
    params = {"since": since, "lim": max(1, min(int(limit or 200), 1000))}
    if staff_id:
        where.append("staff_id = CAST(:sid AS uuid)")
        params["sid"] = str(staff_id)
    rows = (await session.execute(text(f"""
        SELECT staff_name, event, purpose, detail, actor_name, lat, lng,
               gps_status, accuracy_m, created_at
          FROM transaction_pin_events
         WHERE {' AND '.join(where)}
         ORDER BY seq DESC LIMIT :lim
    """), params)).mappings().all()
    return {"events": [{
        "staff": r["staff_name"], "event": r["event"],
        "purpose": r["purpose"], "detail": r["detail"],
        "actor": r["actor_name"], "lat": r["lat"], "lng": r["lng"],
        "gps_status": r["gps_status"],
        "accuracy_m": (round(float(r["accuracy_m"]))
                       if r["accuracy_m"] is not None else None),
        "at": r["created_at"].isoformat() if r["created_at"] else None,
    } for r in rows]}
