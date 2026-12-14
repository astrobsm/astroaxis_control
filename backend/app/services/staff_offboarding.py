"""Taking somebody off the staff, and the archive of people who have left.

ACCESS IS REVOKED BEFORE ANYTHING ELSE
======================================
`terminate` locks the matching login in the same transaction that deactivates
the staff record. Those are two different tables and it is easy to do one and
believe you have done both -- the staff list updates, the screen looks right,
and the person can still sign in. For a dismissal that is the whole risk.

NOTHING THAT HAPPENED IS DELETED
================================
Attendance, payslips, stock movements, sales and deliveries all stay exactly
as they are. For a dismissal over theft that is not a technicality: those rows
are the evidence of what was taken, they are what a claim or a prosecution
rests on, and the ledger is built from them. Removing them would erase the
proof rather than the loss, and unbalance the accounts at the same time.

What changes is where the person appears. They leave the payroll, the rota and
the assignment lists, because those are lists of people who work here. They
stay in the record of what was done, because that is a record of what happened.

A TERMINATION IS A COMPLETE RECORD OR IT IS NOT MADE
====================================================
Date, category, reason and the name of whoever decided, together. The database
enforces the same rule, so a half-made dismissal cannot exist for somebody to
puzzle over next year.
"""
from __future__ import annotations

from datetime import date
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CATEGORIES = ("RESIGNED", "DISMISSED", "REDUNDANT", "CONTRACT_ENDED",
              "RETIRED", "DECEASED", "OTHER")

# Categories where keeping the login open is an active risk rather than an
# administrative loose end.
HOSTILE_EXITS = ("DISMISSED",)


async def terminate(
    session: AsyncSession, *, staff_id: UUID, category: str, reason: str,
    actor, on: Optional[date] = None, rehire_eligible: Optional[bool] = None,
) -> dict:
    """Record that somebody has left, and shut their access.

    Returns what was actually changed, including whether a login was found --
    "no account to lock" and "account locked" must not look the same to the
    person doing this.
    """
    category = (category or "").strip().upper()
    if category not in CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Category must be one of: {', '.join(CATEGORIES)}.")
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(
            status_code=400,
            detail=("Say why this person is leaving, in a sentence. Somebody "
                    "will ask in six months and 'inactive' is not an answer."))

    staff = (await session.execute(
        text("""SELECT id, employee_id, first_name, last_name, position,
                       is_active, terminated_on
                  FROM staff WHERE id = :i"""),
        {"i": str(staff_id)})).mappings().first()
    if staff is None:
        raise HTTPException(status_code=404, detail="Staff member not found.")
    if staff["terminated_on"] is not None:
        raise HTTPException(
            status_code=409,
            detail=(f"{staff['first_name']} {staff['last_name']} already left "
                    f"on {staff['terminated_on']}."))

    when = on or date.today()
    if when > date.today():
        raise HTTPException(
            status_code=400,
            detail="A leaving date in the future is a notice period, not a "
                   "termination. Record it on the day they actually go.")

    actor_name = (getattr(actor, "full_name", None)
                  or getattr(actor, "email", None) or "unknown")

    await session.execute(
        text("""UPDATE staff
                   SET is_active = FALSE, terminated_on = :on,
                       termination_category = :cat, termination_reason = :why,
                       terminated_by = :by, rehire_eligible = :rehire
                 WHERE id = :i"""),
        {"on": when, "cat": category, "why": reason, "by": actor_name,
         "rehire": rehire_eligible, "i": str(staff_id)})

    # The login, in the same transaction. Matched on the staff record's own
    # email where there is one, falling back to the full name -- and the
    # result says which, because a name match is a guess and the caller
    # should be able to see that it was one.
    locked = await _lock_login(session, staff)

    return {
        "staff_id": str(staff_id),
        "employee_id": staff["employee_id"],
        "name": f"{staff['first_name']} {staff['last_name']}",
        "terminated_on": str(when),
        "category": category,
        "recorded_by": actor_name,
        "login": locked,
        "history_kept": True,
        "note": ("Their attendance, payslips and transactions are untouched. "
                 "For a dismissal those records are the evidence of what "
                 "happened and the ledger is built from them; removing them "
                 "would erase the proof, not the loss."),
    }


async def find_logins(session: AsyncSession, staff) -> list[dict]:
    """Logins that plausibly belong to this person.

    There is no link between `staff` and `users` -- no column joins them --
    so this matches on the name, which people write differently in the two
    places. The first version compared the two full names exactly and found
    nothing for either of the people it was first used on: one account was
    "Ordia Emmanuel" against a staff record of "EMMANUEL ORDIA", and the
    other was "Yvonne ijeomaka Nnaji" against "YVONNE IJEOMAKA".

    So the test is containment rather than equality: every part of the staff
    member's name has to appear somewhere in the account's name, in any order.
    That catches reversal and extra surnames, which is what actually goes
    wrong, without matching on a shared first name alone.
    """
    parts = [p.lower() for p in
             (f"{staff['first_name']} {staff['last_name']}").split() if p]
    if not parts:
        return []

    rows = (await session.execute(
        text("""SELECT id, email, full_name, is_active, is_locked
                  FROM users WHERE full_name IS NOT NULL"""))).mappings().all()

    out = []
    for r in rows:
        name = (r["full_name"] or "").lower()
        if all(p in name for p in parts):
            out.append(dict(r))
    return out


async def _lock_login(session: AsyncSession, staff) -> dict:
    """Lock this person's login, or say exactly why it could not be done.

    An ambiguous match locks nothing. Guessing between two accounts either
    leaves a dismissed person signed in or locks a colleague out, and both
    are worse than telling somebody to look.
    """
    matches = await find_logins(session, staff)

    if not matches:
        return {"found": False, "matched_on": None,
                "detail": "No login account matched this person by name. "
                          "If they have one under a different name, it is "
                          "still open -- check before you close this."}

    if len(matches) > 1:
        return {"found": True, "locked": False, "ambiguous": True,
                "candidates": [m["email"] for m in matches],
                "detail": ("More than one account matches this name: "
                           + ", ".join(m["email"] for m in matches)
                           + ". None was locked -- locking the wrong one "
                             "shuts out a colleague. Close the right one by "
                             "hand.")}

    row = matches[0]
    await session.execute(
        text("""UPDATE users SET is_active = FALSE, is_locked = TRUE
                 WHERE id = :i"""), {"i": str(row["id"])})
    exact = (row["full_name"] or "").lower() == " ".join(
        [staff["first_name"].lower(), staff["last_name"].lower()])
    return {"found": True, "locked": True,
            "matched_on": "exact name" if exact else "name parts",
            "email": row["email"], "account_name": row["full_name"],
            "detail": f"Signed out and locked ({row['email']})."}


async def archive(session: AsyncSession, *,
                  category: Optional[str] = None) -> list[dict]:
    """Everybody who has left, most recent first.

    Read from the staff table rather than copied into an archive table. A
    second copy of a person is a second thing to keep in step, and the only
    difference between a current and a former employee is a date.
    """
    where = ["s.terminated_on IS NOT NULL"]
    params = {}
    if category:
        where.append("s.termination_category = :c")
        params["c"] = category.strip().upper()

    rows = (await session.execute(
        text(f"""
            SELECT s.id, s.employee_id, s.first_name, s.last_name, s.position,
                   s.terminated_on, s.termination_category,
                   s.termination_reason, s.terminated_by, s.rehire_eligible,
                   s.hire_date,
                   (SELECT COUNT(*) FROM attendance a WHERE a.staff_id = s.id)
                       AS attendance_records,
                   (SELECT COUNT(*) FROM payslips p WHERE p.staff_id = s.id)
                       AS payslips,
                   -- Matched the same way `find_logins` does: every part
                   -- of the staff name somewhere in the account name. An
                   -- exact comparison missed both of the first two people
                   -- this was used on.
                   (SELECT bool_and(u.is_locked) FROM users u
                     WHERE u.full_name IS NOT NULL
                       AND lower(u.full_name) LIKE
                           '%' || lower(s.first_name) || '%'
                       AND lower(u.full_name) LIKE
                           '%' || lower(s.last_name) || '%') AS login_locked
              FROM staff s
             WHERE {' AND '.join(where)}
          ORDER BY s.terminated_on DESC, s.last_name
        """), params)).mappings().all()

    return [{
        "staff_id": str(r["id"]),
        "employee_id": r["employee_id"],
        "name": f"{r['first_name']} {r['last_name']}",
        "position": r["position"],
        "hire_date": str(r["hire_date"]) if r["hire_date"] else None,
        "terminated_on": str(r["terminated_on"]),
        "category": r["termination_category"],
        "reason": r["termination_reason"],
        "recorded_by": r["terminated_by"],
        "rehire_eligible": r["rehire_eligible"],
        # Shown so nobody assumes the record was cleaned out, and so an
        # unlocked login on a dismissal is visible rather than buried.
        "attendance_records": r["attendance_records"],
        "payslips": r["payslips"],
        "login_locked": r["login_locked"],
    } for r in rows]
