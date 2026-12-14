"""Duties given out, requests sent up, and what people said about both.

ONE OBJECT, TWO DIRECTIONS
==========================
A TASK is created by a manager and assigned to somebody.
A REQUEST is raised by a member of staff and lands unassigned in the admin's
queue, where it is either done, assigned to somebody, or declined.

An assigned request is a task. Keeping them in one table means a request
never has to be copied into a task and then kept in step with it.

THE STORY IS NOT THE STATE
==========================
`work_updates` is append-only. What somebody reported on Monday cannot be
edited on Friday when the work turns out to be late. The task row carries
where things stand now; the updates carry how it got there, and the two are
different questions.

EVIDENCE HANGS OFF AN UPDATE
============================
A photograph is evidence OF something somebody said. Attaching it to the
task alone would lose which report it belonged to.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

STATUSES = ("open", "in_progress", "blocked", "done", "cancelled")
PRIORITIES = ("low", "normal", "high", "urgent")

# What a piece of work may become, from where. Reopening is allowed, because
# work is sometimes reported done and is not.
TRANSITIONS = {
    "open": {"in_progress", "blocked", "done", "cancelled"},
    "in_progress": {"blocked", "done", "cancelled", "open"},
    "blocked": {"in_progress", "open", "cancelled", "done"},
    "done": {"open"},          # reopened
    "cancelled": {"open"},
}


def _id(actor):
    raw = getattr(actor, "id", None)
    return str(raw) if raw else None


def _name(actor) -> Optional[str]:
    return (getattr(actor, "full_name", None)
            or getattr(actor, "email", None)) if actor else None


def _role(actor) -> Optional[str]:
    return getattr(actor, "role", None) if actor else None


async def _ref(session: AsyncSession, origin: str) -> str:
    """TSK-20261210-0007 / REQ-20261210-0003. Readable on a phone call.

    Taken from a counter, not from COUNT(*) of today's rows. Two people
    creating a task in the same second would both read the same count and
    the second insert would die on the unique index; deleting or backdating
    a row would make the next reference collide with one already issued.
    The UPDATE below takes a row lock, so concurrent callers queue.
    """
    prefix = "REQ" if origin == "request" else "TSK"
    n = (await session.execute(text("""
        INSERT INTO work_ref_counters (day, prefix, n)
        VALUES (CURRENT_DATE, :p, 1)
        ON CONFLICT (day, prefix) DO UPDATE
           SET n = work_ref_counters.n + 1
        RETURNING n
    """), {"p": prefix})).scalar()
    return f"{prefix}-{datetime.now(timezone.utc):%Y%m%d}-{int(n):04d}"


async def _add_update(session: AsyncSession, *, work_item_id, kind: str,
                      body: Optional[str], actor, percent: Optional[int] = None,
                      where: Optional[dict] = None):
    w = where or {}
    row = (await session.execute(text("""
        INSERT INTO work_updates
            (work_item_id, kind, body, percent, author_id, author_name,
             author_role, lat, lng, gps_status, accuracy_m)
        VALUES (:w, :k, :b, :p, :aid, :an, :ar, :lat, :lng, :gs, :acc)
        RETURNING id
    """), {"w": str(work_item_id), "k": kind, "b": body, "p": percent,
           "aid": _id(actor), "an": _name(actor), "ar": _role(actor),
           "lat": w.get("lat"), "lng": w.get("lng"),
           "gs": w.get("gps_status"), "acc": w.get("accuracy_m")})).scalar()
    return row


async def _get(session: AsyncSession, work_item_id) -> dict:
    row = (await session.execute(text(
        "SELECT * FROM work_items WHERE id = :i"),
        {"i": str(work_item_id)})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="That item does not exist.")
    return dict(row)


async def _person(session: AsyncSession, user_id) -> dict:
    row = (await session.execute(text(
        "SELECT id, full_name, email, role, is_active FROM users WHERE id = :i"),
        {"i": str(user_id)})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No such user.")
    if row["is_active"] is False:
        raise HTTPException(
            status_code=400,
            detail=f"{row['full_name'] or row['email']} is not an active user.")
    return dict(row)


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------

async def create(session: AsyncSession, *, actor, title: str,
                 details: Optional[str] = None, origin: str = "task",
                 assigned_to: Optional[UUID] = None,
                 priority: str = "normal", category: Optional[str] = None,
                 due_at: Optional[datetime] = None,
                 where: Optional[dict] = None) -> dict:
    title = (title or "").strip()
    if len(title) < 3:
        raise HTTPException(
            status_code=400,
            detail="Give it a title somebody could recognise on a list.")
    if priority not in PRIORITIES:
        raise HTTPException(status_code=400, detail="Unknown priority.")
    if origin not in ("task", "request"):
        raise HTTPException(status_code=400, detail="Unknown kind.")

    person = await _person(session, assigned_to) if assigned_to else None
    ref = await _ref(session, origin)

    row = (await session.execute(text("""
        INSERT INTO work_items
            (ref, origin, title, details, priority, category, status,
             assigned_to, assigned_to_name, assigned_by, assigned_by_name,
             assigned_at, raised_by, raised_by_name, due_at,
             created_lat, created_lng, created_gps_status,
             created_accuracy_m)
        VALUES (:ref, :origin, :title, :details, :prio, :cat, 'open',
                :ato, :aton, :aby, :abyn,
                CASE WHEN :ato_set THEN NOW() END,
                :rby, :rbyn, :due,
                :lat, :lng, :gs, :acc)
        RETURNING id
    """), {
        "ref": ref, "origin": origin, "title": title,
        "details": (details or "").strip() or None,
        "prio": priority, "cat": (category or "").strip() or None,
        "ato": str(person["id"]) if person else None,
        "aton": (person["full_name"] or person["email"]) if person else None,
        "aby": _id(actor) if person else None,
        "abyn": _name(actor) if person else None,
        "ato_set": bool(person),
        "rby": _id(actor), "rbyn": _name(actor),
        "due": due_at,
        # Where the person was standing when they raised it. A request
        # filed from the factory floor and one filed from home are
        # different facts, and only one of them is visible without this.
        "lat": (where or {}).get("lat"),
        "lng": (where or {}).get("lng"),
        "gs": (where or {}).get("gps_status"),
        "acc": (where or {}).get("accuracy_m"),
    })).scalar()

    await _add_update(
        session, work_item_id=row, kind="status", actor=actor, where=where,
        body=(f"{'Request raised' if origin == 'request' else 'Task created'}"
              + (f" and assigned to {person['full_name'] or person['email']}"
                 if person else
                 (" — waiting to be assigned" if origin == "request" else ""))))

    return {"id": str(row), "ref": ref, "origin": origin,
            "assigned_to": (person["full_name"] if person else None),
            "note": ("Raised. It is on the admin's queue until somebody is "
                     "assigned." if origin == "request" and not person
                     else "Created.")}


async def assign(session: AsyncSession, *, work_item_id: UUID, actor,
                 assigned_to: UUID, note: Optional[str] = None,
                 where: Optional[dict] = None) -> dict:
    item = await _get(session, work_item_id)
    if item["status"] in ("done", "cancelled"):
        raise HTTPException(
            status_code=409,
            detail=f"This is {item['status']}. Reopen it before assigning it.")

    person = await _person(session, assigned_to)
    previous = item.get("assigned_to_name")

    await session.execute(text("""
        UPDATE work_items
           SET assigned_to = :ato, assigned_to_name = :aton,
               assigned_by = :aby, assigned_by_name = :abyn,
               assigned_at = NOW(), updated_at = NOW()
         WHERE id = :i
    """), {"ato": str(person["id"]),
           "aton": person["full_name"] or person["email"],
           "aby": _id(actor), "abyn": _name(actor), "i": str(work_item_id)})

    who = person["full_name"] or person["email"]
    await _add_update(
        session, work_item_id=work_item_id, kind="reassigned", actor=actor,
        where=where,
        body=((f"Moved from {previous} to {who}." if previous
               else f"Assigned to {who}.")
              + (f" {note.strip()}" if note and note.strip() else "")))

    return {"assigned_to": who, "previously": previous,
            "note": f"{who} will see this when they next open the app."}


# ---------------------------------------------------------------------------
# Working on it
# ---------------------------------------------------------------------------

async def add_update(session: AsyncSession, *, work_item_id: UUID, actor,
                     body: str, percent: Optional[int] = None,
                     where: Optional[dict] = None) -> dict:
    body = (body or "").strip()
    if not body and percent is None:
        raise HTTPException(
            status_code=400, detail="Say something, or set the progress.")
    item = await _get(session, work_item_id)

    # Reporting progress on something nobody has started starts it. Asking a
    # person to press "start" and then "update" is a step that only exists
    # to satisfy the software.
    if item["status"] == "open":
        await session.execute(text(
            "UPDATE work_items SET status = 'in_progress', "
            "started_at = COALESCE(started_at, NOW()), updated_at = NOW() "
            " WHERE id = :i"), {"i": str(work_item_id)})

    uid = await _add_update(session, work_item_id=work_item_id,
                            kind="progress" if percent is not None else "comment",
                            body=body or None, percent=percent, actor=actor,
                            where=where)
    return {"update_id": str(uid), "status": (
        "in_progress" if item["status"] == "open" else item["status"])}


async def set_status(session: AsyncSession, *, work_item_id: UUID, actor,
                     status: str, note: Optional[str] = None,
                     where: Optional[dict] = None) -> dict:
    if status not in STATUSES:
        raise HTTPException(status_code=400, detail="Unknown status.")
    item = await _get(session, work_item_id)
    current = item["status"]
    if status == current:
        return {"status": current, "note": "Already there."}
    if status not in TRANSITIONS.get(current, set()):
        raise HTTPException(
            status_code=409,
            detail=f"A '{current}' item cannot go straight to '{status}'.")

    note = (note or "").strip()
    if status in ("blocked", "cancelled") and len(note) < 5:
        raise HTTPException(
            status_code=400,
            detail=f"Say why it is {status}. That sentence is the only thing "
                   f"that makes this reviewable later.")
    if status == "done" and len(note) < 3:
        raise HTTPException(
            status_code=400,
            detail="Say what was done. 'Done' on its own tells the next "
                   "person nothing.")

    await session.execute(text("""
        UPDATE work_items
           SET status = :s,
               completed_at = CASE WHEN :s = 'done' THEN NOW() ELSE NULL END,
               completion_note = CASE WHEN :s = 'done' THEN :note
                                      ELSE completion_note END,
               closed_by = CASE WHEN :s = 'done' THEN CAST(:aid AS uuid)
                                ELSE closed_by END,
               closed_by_name = CASE WHEN :s = 'done' THEN :aname
                                     ELSE closed_by_name END,
               started_at = CASE WHEN :s = 'in_progress'
                                 THEN COALESCE(started_at, NOW())
                                 ELSE started_at END,
               updated_at = NOW()
         WHERE id = :i
    """), {"s": status, "note": note or None, "aid": _id(actor),
           "aname": _name(actor), "i": str(work_item_id)})

    kind = {"done": "completed", "blocked": "blocked"}.get(
        status, "reopened" if current == "done" else "status")
    await _add_update(session, work_item_id=work_item_id, kind=kind,
                      body=note or f"Marked {status}.", actor=actor,
                      where=where, percent=100 if status == "done" else None)
    return {"status": status, "was": current}


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _row(r) -> dict:
    def iso(v):
        return v.isoformat() if v else None
    overdue = bool(r["due_at"] and r["status"] not in ("done", "cancelled")
                   and r["due_at"] < datetime.now(timezone.utc))
    return {
        "id": str(r["id"]), "ref": r["ref"], "origin": r["origin"],
        "title": r["title"], "details": r["details"],
        "priority": r["priority"], "category": r["category"],
        "status": r["status"],
        "assigned_to": str(r["assigned_to"]) if r["assigned_to"] else None,
        "assigned_to_name": r["assigned_to_name"],
        "assigned_by_name": r["assigned_by_name"],
        "raised_by_name": r["raised_by_name"],
        "due_at": iso(r["due_at"]), "overdue": overdue,
        "created_at": iso(r["created_at"]), "updated_at": iso(r["updated_at"]),
        "completed_at": iso(r["completed_at"]),
        "completion_note": r["completion_note"],
        "closed_by_name": r["closed_by_name"],
        "updates": int(r["update_count"] or 0),
        "attachments": int(r["attachment_count"] or 0),
        "last_update": r["last_update"],
    }


_SELECT = """
    SELECT w.*,
           (SELECT COUNT(*) FROM work_updates u WHERE u.work_item_id = w.id)
               AS update_count,
           (SELECT COUNT(*) FROM work_attachments a WHERE a.work_item_id = w.id)
               AS attachment_count,
           (SELECT u.body FROM work_updates u WHERE u.work_item_id = w.id
             ORDER BY u.seq DESC LIMIT 1) AS last_update
      FROM work_items w
"""


async def mine(session: AsyncSession, *, user_id, include_done: bool = False,
               limit: int = 200) -> dict:
    """What this person has to do. The list they see when they sign in."""
    clause = "" if include_done else " AND w.status NOT IN ('done','cancelled')"
    rows = (await session.execute(text(f"""
        {_SELECT}
         WHERE w.assigned_to = CAST(:u AS uuid){clause}
         ORDER BY
           CASE w.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                           WHEN 'normal' THEN 2 ELSE 3 END,
           w.due_at NULLS LAST, w.created_at
         LIMIT :lim
    """), {"u": str(user_id), "lim": limit})).mappings().all()
    items = [_row(r) for r in rows]
    return {"items": items, "count": len(items),
            "overdue": len([i for i in items if i["overdue"]])}


async def raised_by_me(session: AsyncSession, *, user_id,
                       limit: int = 200) -> dict:
    """What this person asked for, and who is dealing with it."""
    rows = (await session.execute(text(f"""
        {_SELECT}
         WHERE w.raised_by = CAST(:u AS uuid) AND w.origin = 'request'
         ORDER BY w.created_at DESC LIMIT :lim
    """), {"u": str(user_id), "lim": limit})).mappings().all()
    return {"items": [_row(r) for r in rows], "count": len(rows)}


async def board(session: AsyncSession, *, status: Optional[str] = None,
                origin: Optional[str] = None, assigned_to: Optional[str] = None,
                unassigned: bool = False, limit: int = 300) -> dict:
    """Everything, for whoever runs the place."""
    where, params = ["1=1"], {"lim": limit}
    if status:
        where.append("w.status = :st"); params["st"] = status
    else:
        where.append("w.status NOT IN ('done','cancelled')")
    if origin:
        where.append("w.origin = :og"); params["og"] = origin
    if assigned_to:
        where.append("w.assigned_to = CAST(:at AS uuid)")
        params["at"] = assigned_to
    if unassigned:
        where.append("w.assigned_to IS NULL")

    rows = (await session.execute(text(f"""
        {_SELECT} WHERE {' AND '.join(where)}
         ORDER BY
           CASE w.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                           WHEN 'normal' THEN 2 ELSE 3 END,
           w.due_at NULLS LAST, w.created_at DESC
         LIMIT :lim
    """), params)).mappings().all()
    items = [_row(r) for r in rows]
    return {"items": items, "count": len(items),
            "overdue": len([i for i in items if i["overdue"]]),
            "unassigned": len([i for i in items if not i["assigned_to"]])}


async def detail(session: AsyncSession, *, work_item_id: UUID) -> dict:
    item = await _get(session, work_item_id)
    updates = (await session.execute(text("""
        SELECT u.id, u.kind, u.body, u.percent, u.author_name, u.author_role,
               u.created_at, u.lat, u.lng, u.gps_status
          FROM work_updates u WHERE u.work_item_id = :i ORDER BY u.seq
    """), {"i": str(work_item_id)})).mappings().all()
    files = (await session.execute(text("""
        SELECT id, work_update_id, filename, content_type, size_bytes,
               uploaded_by_name, created_at
          FROM work_attachments WHERE work_item_id = :i ORDER BY created_at
    """), {"i": str(work_item_id)})).mappings().all()

    by_update = {}
    for f in files:
        by_update.setdefault(str(f["work_update_id"]) if f["work_update_id"]
                             else "_item", []).append({
            "id": str(f["id"]), "filename": f["filename"],
            "content_type": f["content_type"],
            "size_bytes": int(f["size_bytes"] or 0),
            "uploaded_by": f["uploaded_by_name"],
        })

    return {
        "item": _row({**item, "update_count": len(updates),
                      "attachment_count": len(files), "last_update": None}),
        "updates": [{
            "id": str(u["id"]), "kind": u["kind"], "body": u["body"],
            "percent": u["percent"], "author": u["author_name"],
            "role": u["author_role"],
            "at": u["created_at"].isoformat() if u["created_at"] else None,
            "lat": u["lat"], "lng": u["lng"], "gps_status": u["gps_status"],
            "attachments": by_update.get(str(u["id"]), []),
        } for u in updates],
        "attachments": by_update.get("_item", []),
    }


async def summary(session: AsyncSession, *, user_id) -> dict:
    """The two numbers a dashboard needs: yours, and what is waiting on you."""
    row = (await session.execute(text("""
        SELECT
          (SELECT COUNT(*) FROM work_items
            WHERE assigned_to = CAST(:u AS uuid)
              AND status NOT IN ('done','cancelled'))            AS mine_open,
          (SELECT COUNT(*) FROM work_items
            WHERE assigned_to = CAST(:u AS uuid)
              AND status NOT IN ('done','cancelled')
              AND due_at < NOW())                                AS mine_overdue,
          (SELECT COUNT(*) FROM work_items
            WHERE assigned_to IS NULL AND status = 'open')       AS unassigned,
          (SELECT COUNT(*) FROM work_items
            WHERE origin = 'request' AND raised_by = CAST(:u AS uuid)
              AND status NOT IN ('done','cancelled'))            AS my_requests
    """), {"u": str(user_id)})).mappings().first()
    return {k: int(v or 0) for k, v in row.items()}


# ---------------------------------------------------------------------------
# How people are actually attending to what they are given
# ---------------------------------------------------------------------------
#
# WHAT THIS REPORT WILL NOT DO
# ============================
# It will not rank people on a single number. Two figures decide almost
# everything about how a row reads and neither is the person's doing:
#
#   * A TASK WITH NO DUE DATE CANNOT BE LATE. Counting it as "on time"
#     flatters whoever is handed vague work and punishes whoever is given
#     deadlines. So on-time is a percentage of the work that HAD a deadline,
#     and `no_deadline` is reported next to it as a number the manager is
#     meant to see -- it is a finding about how work is being handed out,
#     not about the person doing it.
#
#   * TIME TO FINISH IS MEASURED FROM WHEN IT WAS ASSIGNED, not from when
#     it was created. Work that sat in the queue for a week is the queue's
#     fault.
#
# SILENT COMPLETIONS ARE THE USEFUL NUMBER. A task moved straight to done
# with nothing said and nothing attached is the pattern worth asking about:
# it may be a quick job honestly done, and it may be a tick with no work
# behind it. Either way it is invisible on a status column and obvious here.

async def performance(session: AsyncSession, *, days: int = 30,
                      assignee: Optional[str] = None) -> dict:
    """Per-person figures on attending to assigned work, over a window."""
    days = max(1, min(int(days or 30), 365))
    since = datetime.now(timezone.utc) - timedelta(days=days)

    where = ["w.assigned_to IS NOT NULL",
             "COALESCE(w.assigned_at, w.created_at) >= :since"]
    params = {"since": since}
    if assignee:
        where.append("w.assigned_to = CAST(:who AS uuid)")
        params["who"] = str(assignee)

    rows = (await session.execute(text(f"""
        WITH win AS (
            SELECT w.*,
                   -- What the person actually said about it. The row the
                   -- system writes on creation does not count as somebody
                   -- reporting progress.
                   (SELECT COUNT(*) FROM work_updates u
                     WHERE u.work_item_id = w.id
                       AND u.kind IN ('comment','progress','blocked',
                                      'completed')) AS said,
                   (SELECT COUNT(*) FROM work_attachments a
                     WHERE a.work_item_id = w.id) AS files
              FROM work_items w
             WHERE {' AND '.join(where)}
        )
        SELECT assigned_to AS user_id,
               MAX(assigned_to_name) AS name,
               COUNT(*) AS assigned,
               COUNT(*) FILTER (WHERE status = 'done')      AS completed,
               COUNT(*) FILTER (WHERE status = 'cancelled')  AS cancelled,
               COUNT(*) FILTER (WHERE status NOT IN ('done','cancelled'))
                   AS still_open,
               COUNT(*) FILTER (WHERE status = 'blocked')    AS blocked_now,
               COUNT(*) FILTER (WHERE status NOT IN ('done','cancelled')
                                  AND due_at < NOW())        AS overdue_now,
               COUNT(*) FILTER (WHERE due_at IS NULL)         AS no_deadline,
               COUNT(*) FILTER (WHERE status = 'done' AND due_at IS NOT NULL)
                   AS judged,
               COUNT(*) FILTER (WHERE status = 'done' AND due_at IS NOT NULL
                                  AND completed_at <= due_at)  AS on_time,
               COUNT(*) FILTER (WHERE status = 'done' AND due_at IS NOT NULL
                                  AND completed_at > due_at)   AS late,
               COUNT(*) FILTER (WHERE status = 'done' AND said = 0)
                   AS silent_completions,
               COUNT(*) FILTER (WHERE status = 'done' AND files > 0)
                   AS with_evidence,
               AVG(EXTRACT(EPOCH FROM
                     (started_at - COALESCE(assigned_at, created_at)))/3600.0)
                   FILTER (WHERE started_at IS NOT NULL)   AS hours_to_start,
               AVG(EXTRACT(EPOCH FROM
                     (completed_at - COALESCE(assigned_at, created_at)))/3600.0)
                   FILTER (WHERE status = 'done')          AS hours_to_finish,
               MAX(EXTRACT(EPOCH FROM
                     (completed_at - COALESCE(assigned_at, created_at)))/3600.0)
                   FILTER (WHERE status = 'done')          AS slowest_hours
          FROM win
         GROUP BY assigned_to
    """), params)).mappings().all()

    # Geo coverage is a property of the person's reporting, not of a task,
    # so it is counted over their updates in the same window.
    geo = {str(r["author_id"]): dict(r) for r in (await session.execute(text("""
        SELECT author_id,
               COUNT(*) AS reports,
               COUNT(*) FILTER (WHERE lat IS NOT NULL)      AS located,
               COUNT(*) FILTER (WHERE gps_status IN ('denied','unsupported'))
                   AS refused,
               COUNT(*) FILTER (WHERE lat IS NOT NULL AND accuracy_m > 500)
                   AS vague,
               AVG(accuracy_m) FILTER (WHERE lat IS NOT NULL)
                   AS avg_accuracy_m
          FROM work_updates
         WHERE created_at >= :since AND author_id IS NOT NULL
         GROUP BY author_id
    """), {"since": since})).mappings().all() if r["author_id"]}

    def pct(n, d):
        return round(100.0 * n / d, 1) if d else None

    def hrs(v):
        return round(float(v), 1) if v is not None else None

    people = []
    for r in rows:
        uid = str(r["user_id"])
        g = geo.get(uid, {})
        reports = int(g.get("reports") or 0)
        people.append({
            "user_id": uid,
            "name": r["name"] or "(unnamed)",
            "assigned": int(r["assigned"]),
            "completed": int(r["completed"]),
            "cancelled": int(r["cancelled"]),
            "still_open": int(r["still_open"]),
            "blocked_now": int(r["blocked_now"]),
            "overdue_now": int(r["overdue_now"]),
            "no_deadline": int(r["no_deadline"]),
            "judged": int(r["judged"]),
            "on_time": int(r["on_time"]),
            "late": int(r["late"]),
            "completion_rate": pct(int(r["completed"]), int(r["assigned"])),
            # Deliberately None, not 0, when nothing they finished had a
            # deadline: there is no answer, and a zero would read as one.
            "on_time_rate": pct(int(r["on_time"]), int(r["judged"])),
            "silent_completions": int(r["silent_completions"]),
            "with_evidence": int(r["with_evidence"]),
            "hours_to_start": hrs(r["hours_to_start"]),
            "hours_to_finish": hrs(r["hours_to_finish"]),
            "slowest_hours": hrs(r["slowest_hours"]),
            "reports": reports,
            "located": int(g.get("located") or 0),
            "refused_location": int(g.get("refused") or 0),
            "vague_location": int(g.get("vague") or 0),
            "located_rate": pct(int(g.get("located") or 0), reports),
            "avg_accuracy_m": (round(float(g["avg_accuracy_m"]))
                               if g.get("avg_accuracy_m") is not None
                               else None),
        })

    # Most overdue first: what needs chasing today, not who is best.
    people.sort(key=lambda p: (-p["overdue_now"], -(p["late"]),
                               -(p["still_open"])))

    totals = {k: sum(p[k] for p in people) for k in (
        "assigned", "completed", "cancelled", "still_open", "blocked_now",
        "overdue_now", "no_deadline", "judged", "on_time", "late",
        "silent_completions", "with_evidence", "reports", "located",
        "refused_location", "vague_location")}
    totals["people"] = len(people)
    totals["completion_rate"] = pct(totals["completed"], totals["assigned"])
    totals["on_time_rate"] = pct(totals["on_time"], totals["judged"])
    totals["located_rate"] = pct(totals["located"], totals["reports"])

    # Work nobody has been given is not anybody's performance, but it is the
    # first thing that explains a bad month, so it is reported beside it.
    waiting = (await session.execute(text("""
        SELECT COUNT(*) AS n,
               MIN(created_at) AS oldest
          FROM work_items
         WHERE assigned_to IS NULL AND status = 'open'
    """))).mappings().first()
    oldest = waiting["oldest"]
    totals["unassigned_waiting"] = int(waiting["n"] or 0)
    totals["oldest_unassigned_days"] = (
        round((datetime.now(timezone.utc) - oldest).total_seconds() / 86400.0, 1)
        if oldest else None)

    return {"days": days, "since": since.isoformat(),
            "people": people, "totals": totals,
            "note": ("On-time is counted only on work that had a due date; "
                     "no_deadline says how much did not. A silent completion "
                     "is work marked done with nothing reported and nothing "
                     "attached.")}


async def where_work_happens(session: AsyncSession, *, days: int = 30,
                             limit: int = 500) -> dict:
    """Every located activity in the window, for a map or an export.

    Reads the three places a stamp is taken: raising or creating an item,
    reporting anything on it, and uploading evidence. One shape out, so a
    map does not have to know the difference.
    """
    days = max(1, min(int(days or 30), 365))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (await session.execute(text("""
        SELECT 'raised' AS activity, w.id AS work_item_id, w.ref, w.title,
               w.raised_by_name AS who, w.created_at AS at,
               w.created_lat AS lat, w.created_lng AS lng,
               w.created_gps_status AS gps_status,
               w.created_accuracy_m AS accuracy_m
          FROM work_items w
         WHERE w.created_lat IS NOT NULL AND w.created_at >= :since
        UNION ALL
        SELECT u.kind, u.work_item_id, w.ref, w.title,
               u.author_name, u.created_at, u.lat, u.lng, u.gps_status,
               u.accuracy_m
          FROM work_updates u JOIN work_items w ON w.id = u.work_item_id
         WHERE u.lat IS NOT NULL AND u.created_at >= :since
        UNION ALL
        SELECT 'attachment', a.work_item_id, w.ref, w.title,
               a.uploaded_by_name, a.created_at, a.lat, a.lng, a.gps_status,
               a.accuracy_m
          FROM work_attachments a JOIN work_items w ON w.id = a.work_item_id
         WHERE a.lat IS NOT NULL AND a.created_at >= :since
         ORDER BY at DESC
         LIMIT :lim
    """), {"since": since, "lim": max(1, min(int(limit or 500), 5000))})
    ).mappings().all()

    # How much is missing matters as much as what is there: a map of six
    # points out of four hundred activities is not a map of the month.
    counted = (await session.execute(text("""
        SELECT
          (SELECT COUNT(*) FROM work_items
            WHERE created_at >= :since)                       AS items,
          (SELECT COUNT(*) FROM work_items
            WHERE created_at >= :since AND created_lat IS NOT NULL)
                                                              AS items_located,
          (SELECT COUNT(*) FROM work_updates
            WHERE created_at >= :since)                       AS updates,
          (SELECT COUNT(*) FROM work_updates
            WHERE created_at >= :since AND lat IS NOT NULL)   AS updates_located,
          (SELECT COUNT(*) FROM work_attachments
            WHERE created_at >= :since)                       AS files,
          (SELECT COUNT(*) FROM work_attachments
            WHERE created_at >= :since AND lat IS NOT NULL)   AS files_located
    """), {"since": since})).mappings().first()

    total = sum(int(counted[k] or 0) for k in ("items", "updates", "files"))
    located = sum(int(counted[k] or 0)
                  for k in ("items_located", "updates_located", "files_located"))

    return {
        "days": days,
        "points": [{
            "activity": r["activity"], "work_item_id": str(r["work_item_id"]),
            "ref": r["ref"], "title": r["title"], "who": r["who"],
            "at": r["at"].isoformat() if r["at"] else None,
            "lat": float(r["lat"]), "lng": float(r["lng"]),
            "gps_status": r["gps_status"],
            "accuracy_m": (round(float(r["accuracy_m"]))
                           if r["accuracy_m"] is not None else None),
        } for r in rows],
        "coverage": {
            "activities": total, "located": located,
            "rate": (round(100.0 * located / total, 1) if total else None),
            **{k: int(counted[k] or 0) for k in counted.keys()},
        },
    }
