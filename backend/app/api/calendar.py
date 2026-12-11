"""The company calendar: what is scheduled, who leads it, what came of it.

Everything here needs a session. There is no public half of this module --
an outside party named as the lead of an event ("Pest-control contractor")
is a label on a row, not an account, and nothing here can be opened with a
link.

ONE FETCH SERVES FOUR VIEWS
===========================
`GET /year/{year}` returns the whole year: events, holidays, blackouts, the
daily routines, the financial-year boundary and the unassigned roles. The
year, month, week and list views are four readings of those same rows and
are sliced in the browser.

That is deliberate. Four windowed endpoints would each have to agree about
which days are holidays, where the financial year turns and which events
are major, and the first one to disagree would be the one nobody noticed. A
year is 565 events; it is one fetch of about 150 KB, cached for as long as
the screen is open.

WHAT THIS STAGE DOES NOT DO
===========================
Nothing here writes to an event. Moving, cancelling and logging an outcome
arrive in the next stage with the reason, the audit entry and the approval
step they require. The only writes in this file assign a person to a role
and close that assignment, because until somebody holds a role the calendar
reminds nobody -- which is the first thing the module has to be able to fix.
"""
from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from typing import Any, Optional

from fastapi import (APIRouter, Depends, File, HTTPException, Query, Response,
                     UploadFile)
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_authenticated_user, require_module_access
# The upload limits and the accepted content types come from work.py, which
# already governs the folder that is served back to browsers. Two copies of
# that allow-list would drift, and the second one is always the permissive
# one.
from app.api.work import (ALLOWED_TYPES, MAX_UPLOAD_BYTES, _safe_name,
                          _is_under_an_upload_root, _upload_root)
from app.db import get_session
from app.models import User
from app.services import calendar as svc
from app.services import calendar_generate as gen
from app.services import calendar_logs as logs

router = APIRouter(prefix="/api/calendar", tags=["Company calendar"])

# Viewing the company calendar is behind the module grant like everything
# else, but assigning somebody to a role is an admin act: it decides who
# gets reminded for the rest of the year.
may_view = require_module_access("calendar")


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------

class AssignIn(BaseModel):
    user_id: str
    is_primary: bool = False


def _admin_only(user: User) -> None:
    if (user.role or "").lower() != "admin":
        raise HTTPException(
            status_code=403,
            detail="Only an administrator can change who holds a calendar "
                   "role. That choice decides who is reminded of every "
                   "event for the rest of the year.")


# ---------------------------------------------------------------------------
# Reading the calendar
# ---------------------------------------------------------------------------

@router.get("/years")
async def list_years(
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Which years exist, and whether each is a draft or published."""
    return {"years": await svc.available_years(db),
            "today": svc._today(),
            "timezone": svc.TIMEZONE}


@router.get("/year/{year}")
async def get_year(
    year: int,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    bundle = await svc.year_bundle(db, year=year)
    if not bundle:
        raise HTTPException(
            status_code=404,
            detail=f"No calendar has been loaded for {year}.")
    bundle["today"] = svc._today()
    return bundle


@router.get("/events")
async def list_events(
    start: date = Query(...),
    end: date = Query(...),
    category: Optional[str] = None,
    department: Optional[str] = None,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """A window, for anything that does not want a whole year."""
    if end < start:
        raise HTTPException(status_code=400,
                            detail="The end date is before the start date.")
    if (end - start).days > 800:
        raise HTTPException(
            status_code=400,
            detail="That window is longer than two years. Ask for one year "
                   "at a time.")
    return {"events": await svc.events_between(
        db, start=start, end=end, category=category,
        department=department, status=status)}


@router.get("/events/{event_uuid}")
async def get_event(
    event_uuid: str,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """The detail drawer: the event, what prepares for it, who leads it,
    its log if it has one, and every change ever made to it."""
    try:
        detail = await svc.event_detail(db, event_uuid)
    except Exception:
        # A malformed uuid is a bad request, not a server error.
        raise HTTPException(status_code=400, detail="That is not an event id.")
    if not detail:
        raise HTTPException(status_code=404, detail="No such event.")
    return detail


@router.get("/upcoming")
async def get_upcoming(
    days: int = Query(14, ge=1, le=90),
    limit: int = Query(8, ge=1, le=50),
    department: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """The "Upcoming company events" widget.

    Also reports how many past events have no log, computed from the rows
    rather than stored, because nothing in this application runs on a
    schedule to keep a stored count true.
    """
    return await svc.upcoming_events(db, days=days, limit=limit,
                                     department=department)


@router.get("/routines")
async def get_routines(
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """The nine daily routines, as templates.

    They are not dated rows. Nine things that happen every working day
    would be about 2,340 rows a year and would bury the 565 events that are
    actually scheduled, so the week view shows them as one block.
    """
    return {"routines": await svc.daily_routines(db)}


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

@router.get("/export.csv")
async def export_csv(
    start: date = Query(...),
    end: date = Query(...),
    category: Optional[str] = None,
    department: Optional[str] = None,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """The list view's export, in the same columns as the seed CSV."""
    if end < start:
        raise HTTPException(status_code=400,
                            detail="The end date is before the start date.")
    events = await svc.events_between(
        db, start=start, end=end, category=category,
        department=department, status=status)
    body = svc.events_csv(events)
    name = f"bonnesante_calendar_{start}_{end}.csv"
    return Response(
        content=body.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/calendar.ics")
async def download_ics(
    user: User = Depends(may_view),
):
    """The .ics for somebody's phone.

    Offered as a download and never imported from: an .ics carries no event
    ids, no leads and no output records, so reading the calendar back out of
    one would discard most of what each event means.
    """
    path = svc.ics_path()
    if not path:
        raise HTTPException(
            status_code=404,
            detail="The .ics file is not installed on this server.")
    return FileResponse(
        path, media_type="text/calendar",
        filename="bonnesante_2027.ics")


# ---------------------------------------------------------------------------
# Roles: the only writes in this stage
# ---------------------------------------------------------------------------

@router.get("/roles")
async def list_roles(
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Every role, who holds it, and how many events depend on it.

    Shown to anybody who can see the calendar, not just an administrator:
    "who is the QC Officer" is not a privileged question, and an unassigned
    role is the reason an event reaches nobody.
    """
    return {"roles": await svc.roles_with_members(db),
            "unassigned": await svc.unassigned_roles(db)}


@router.get("/roles/candidates")
async def list_candidates(
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Accounts a role can be given to.

    There are far fewer of these than there are staff: a role is held by a
    LOGIN, because the point of holding it is to be shown the event. Staff
    without an account cannot hold one, and the screen says so rather than
    listing them and failing on save.
    """
    rows = (await db.execute(text("""
        SELECT id, email, full_name, role, is_active
        FROM users
        WHERE is_active
        ORDER BY full_name NULLS LAST, email
    """))).mappings().all()
    return {"users": [{**dict(r), "id": str(r["id"])} for r in rows]}


@router.post("/roles/{role_id}/members")
async def assign_role_member(
    role_id: str,
    payload: AssignIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    _admin_only(user)
    try:
        result = await svc.assign_role(
            db, role_id=role_id, user_id=payload.user_id,
            is_primary=payload.is_primary, actor=user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return result


@router.delete("/roles/members/{member_id}")
async def end_role_member(
    member_id: str,
    reason: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Close an assignment rather than delete it.

    A log written in June must still be able to show who held the role in
    June, so the row stays and gains an end date.
    """
    _admin_only(user)
    try:
        result = await svc.end_role_assignment(
            db, member_id=member_id, reason=reason, actor=user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return result


# ---------------------------------------------------------------------------
# Stage 3: logging an outcome
# ---------------------------------------------------------------------------
# Who may do what, enforced here rather than in the menu:
#
#   log a draft, submit a log   anybody with the module grant
#   approve a log               NOT the person who wrote it, and an
#                               administrator or the Managing Director
#   move or cancel an event     an administrator, or the lead of that event
#   close an action item        its owner, or an administrator
#
# Every refusal says which rule it is, because "403 Forbidden" on a screen
# somebody was told to use is how a feature gets abandoned.


class DraftIn(BaseModel):
    held_on: Optional[str] = None
    actual_start: Optional[str] = None
    actual_end: Optional[str] = None
    outcome: Optional[str] = None
    attendance_count: Optional[int] = None
    attendees: Optional[Any] = None
    summary: Optional[str] = None
    decisions: Optional[str] = None
    action_items: Optional[Any] = None
    kpi_values: Optional[dict] = None


class SubmitIn(DraftIn):
    attachments: Optional[Any] = None


class ApproveIn(BaseModel):
    note: Optional[str] = None


class MoveIn(BaseModel):
    to: str
    reason: str


class ReasonIn(BaseModel):
    reason: str


class CloseItemIn(BaseModel):
    status: str = "done"
    note: Optional[str] = None


def _is_admin(user: User) -> bool:
    role = (getattr(user, "role", "") or "").lower()
    if role == "admin":
        return True
    # The Managing Director is a calendar role held by a login, not a
    # `users.role`, so it is looked up rather than assumed.
    return False


async def _holds_role(db: AsyncSession, user: User, role_name: str) -> bool:
    if not role_name or not getattr(user, "id", None):
        return False
    found = (await db.execute(text("""
        SELECT 1 FROM calendar_roles r
        JOIN calendar_role_members m
             ON m.role_id = r.id AND m.ended_at IS NULL
        WHERE r.name = CAST(:n AS text) AND m.user_id = CAST(:u AS uuid)
    """), {"n": role_name, "u": str(user.id)})).first()
    return found is not None


@router.get("/events/{event_uuid}/log")
async def get_log_state(
    event_uuid: str,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """The form for this event, the caller's own draft, and the log if any."""
    try:
        return await logs.log_state(db, event_uuid, user=user)
    except logs.LogError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=400, detail="That is not an event id.")


@router.put("/events/{event_uuid}/log/draft")
async def put_draft(
    event_uuid: str,
    payload: DraftIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Save the caller's own working copy. One per person per event."""
    try:
        result = await logs.save_draft(db, event_uuid,
                                       payload=payload.model_dump(), user=user)
    except logs.LogError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return result


@router.delete("/events/{event_uuid}/log/draft")
async def delete_draft(
    event_uuid: str,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    result = await logs.discard_draft(db, event_uuid, user=user)
    await db.commit()
    return result


@router.post("/events/{event_uuid}/log")
async def post_log(
    event_uuid: str,
    payload: SubmitIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Submit the log. After this it cannot be edited, only approved."""
    try:
        result = await logs.submit_log(db, event_uuid,
                                       payload=payload.model_dump(), user=user)
    except logs.LogError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This event has already been logged. A submitted log "
                   "cannot be replaced.")
    await db.commit()
    return result


@router.post("/events/{event_uuid}/log/approve")
async def post_approve(
    event_uuid: str,
    payload: ApproveIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Approve a submitted log.

    An administrator, or whoever holds Managing Director. Never the author:
    the same separation this application applies to a payment.
    """
    if not (_is_admin(user)
            or await _holds_role(db, user, "Managing Director")):
        raise HTTPException(
            status_code=403,
            detail="Approving a log is for an administrator or the Managing "
                   "Director. You can submit one for them to approve.")
    try:
        result = await logs.approve_log(db, event_uuid, user=user,
                                        note=payload.note)
    except logs.LogError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return result


# ---------------------------------------------------------------------------
# Moving and cancelling
# ---------------------------------------------------------------------------

async def _may_change_the_date(db: AsyncSession, user: User,
                               event_uuid: str) -> None:
    if _is_admin(user):
        return
    row = (await db.execute(text(
        "SELECT lead_role, lead_user_id FROM calendar_events"
        " WHERE id = CAST(:i AS uuid)"), {"i": event_uuid})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No such event.")
    if (row["lead_user_id"] and getattr(user, "id", None)
            and str(row["lead_user_id"]) == str(user.id)):
        return
    if await _holds_role(db, user, row["lead_role"] or ""):
        return
    raise HTTPException(
        status_code=403,
        detail="Only an administrator or the lead of this event can move or "
               f"cancel it. Its lead is {row['lead_role'] or 'not set'}.")


@router.post("/events/{event_uuid}/move")
async def post_move(
    event_uuid: str,
    payload: MoveIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Move an event. It keeps its id and remembers the date it came from."""
    await _may_change_the_date(db, user, event_uuid)
    try:
        result = await logs.move_event(db, event_uuid, to=payload.to,
                                       reason=payload.reason, user=user)
    except logs.LogError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return result


@router.post("/events/{event_uuid}/cancel")
async def post_cancel(
    event_uuid: str,
    payload: ReasonIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Cancel an event, with a reason, and report who should be told."""
    await _may_change_the_date(db, user, event_uuid)
    try:
        result = await logs.cancel_event(db, event_uuid,
                                         reason=payload.reason, user=user)
    except logs.LogError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return result


# ---------------------------------------------------------------------------
# Action items and the attention list
# ---------------------------------------------------------------------------

@router.get("/action-items")
async def get_action_items(
    mine: bool = Query(False),
    status: str = Query("open"),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    try:
        return await logs.action_items(db, user=user, mine_only=mine,
                                       status=status)
    except logs.LogError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/action-items/{item_id}/close")
async def post_close_item(
    item_id: str,
    payload: CloseItemIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Close an item as done or dropped. Dropping one needs a reason."""
    row = (await db.execute(text(
        "SELECT owner_user_id, owner_role FROM calendar_action_items"
        " WHERE id = CAST(:i AS uuid)"), {"i": item_id})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No such action item.")
    if not _is_admin(user):
        owned = (row["owner_user_id"] and getattr(user, "id", None)
                 and str(row["owner_user_id"]) == str(user.id))
        if not (owned or await _holds_role(db, user, row["owner_role"] or "")):
            raise HTTPException(
                status_code=403,
                detail="Only the owner of an action item or an administrator "
                       "can close it.")
    try:
        result = await logs.close_action_item(
            db, item_id, status=payload.status, note=payload.note, user=user)
    except logs.LogError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return result


@router.get("/attention")
async def get_attention(
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Due, overdue, unlogged and awaiting approval.

    The whole of the reminder system. Computed from the events each time it is
    asked, because this application has no scheduler and a stored figure would
    say whatever was true when something last wrote it.
    """
    return await logs.attention(db, user=user, days=days)


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------
# The upload limits and the accepted content types are IMPORTED from work.py
# rather than written again. That allow-list governs what gets written into a
# folder which is served back to browsers, and two copies of it would drift --
# the second one always being the permissive one.

@router.post("/events/{event_uuid}/log/attachment")
async def post_attachment(
    event_uuid: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Upload a document for a log that has not been submitted yet.

    Returns a token. The token goes in the `attachments` list when the log is
    submitted; a log cannot name a file that was not uploaded this way, so
    nothing a caller types becomes a path.
    """
    event = (await db.execute(text(
        "SELECT event_id FROM calendar_events WHERE id = CAST(:i AS uuid)"
    ), {"i": event_uuid})).mappings().first()
    if not event:
        raise HTTPException(status_code=404, detail="No such event.")

    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"{file.content_type or 'That file type'} is not accepted. "
                   f"Photographs, PDFs, Word, Excel and plain text are.")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="That file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"That file is {len(data) // (1024 * 1024)}MB. The limit "
                   f"is {MAX_UPLOAD_BYTES // (1024 * 1024)}MB.")

    folder = _upload_root() / "calendar" / str(event_uuid)
    folder.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    suffix = Path(_safe_name(file.filename)).suffix[:12]
    (folder / f"{token}{suffix}").write_bytes(data)

    return {"token": f"{token}{suffix}",
            "filename": _safe_name(file.filename),
            "content_type": file.content_type,
            "size": len(data)}


@router.get("/events/{event_uuid}/log/attachment/{token}")
async def get_attachment(
    event_uuid: str,
    token: str,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Serve a stored attachment back.

    The token is matched against the names on disk in that event's own folder
    and nothing is joined from user input beyond a single path component, so
    `../` cannot escape. The result is checked against the upload roots as
    well, using work.py's own test.
    """
    if "/" in token or "\\" in token or ".." in token:
        raise HTTPException(status_code=400, detail="Refusing that name.")

    path = (_upload_root() / "calendar" / str(event_uuid) / token)
    if not _is_under_an_upload_root(path):
        raise HTTPException(status_code=400, detail="Refusing that path.")
    if not path.exists():
        raise HTTPException(
            status_code=410,
            detail="The log names this file but it is gone from disk.")
    return FileResponse(path, filename=token)


# ---------------------------------------------------------------------------
# Stage 5c: generating next year
#
# WHY GENERATING IS NOT A WRITE
# =============================
# `GET /generate/preview` builds a whole year in memory, runs the conflict
# rules over it and returns the verdict without touching the database. It is a
# GET because nothing changes: somebody can look at what FY2029 would be,
# three times, without leaving a draft behind.
#
# Saving it is a separate POST, publishing it another, and publishing
# re-checks the stored rows rather than trusting the draft -- the whole point
# of the review step is that a person edits the year in between.
# ---------------------------------------------------------------------------

class ElectionIn(BaseModel):
    date: date
    name: str


class GenerateIn(BaseModel):
    year: int
    elections: list[ElectionIn] = []
    # Eid dates the Federal Government has declared, keyed the way
    # calendar_holidays names them: eid_el_fitr, eid_el_kabir, id_el_maulud.
    announced: dict[str, list[date]] = {}
    supersede: bool = False


def _generator_admin(user: User) -> None:
    if (user.role or "").lower() != "admin":
        raise HTTPException(
            status_code=403,
            detail="Only an administrator can generate or publish a "
                   "calendar year. A published year is what every "
                   "department plans against.")


def _plausible_year(year: int) -> int:
    """A year far outside the business is a typo, not a request.

    The holiday engine will happily compute 1823 or 9999 and the generator
    will happily place 565 events in it, so the refusal belongs here where
    somebody typed it.
    """
    this_year = date.today().year
    if not this_year - 1 <= year <= this_year + 5:
        raise HTTPException(
            status_code=400,
            detail=f"{year} is outside the range this can generate "
                   f"({this_year - 1} to {this_year + 5}). A calendar is "
                   "generated for the year about to start, not for an "
                   "arbitrary one.")
    return year


async def _build(db: AsyncSession, payload: GenerateIn) -> dict:
    templates = await gen.templates_for_generation(db)
    if not templates:
        raise HTTPException(
            status_code=409,
            detail="There are no template rules in this database, so there "
                   "is nothing to generate from. The rules are derived from "
                   "the 2027 calendar and have to be loaded first.")
    routines = await gen.routines_for_generation(db)
    return gen.generate(
        payload.year, templates=templates, routines=routines,
        elections=[item.model_dump() for item in payload.elections],
        announced={k: list(v) for k, v in payload.announced.items()} or None)


@router.post("/generate/preview")
async def generate_preview(
    payload: GenerateIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """What a year would look like. Writes nothing.

    A POST rather than a GET only because the elections and declared Eid
    dates are a body, not a query string; it is still read-only and leaves no
    draft.
    """
    _generator_admin(user)
    _plausible_year(payload.year)
    result = await _build(db, payload)
    return {
        "summary": gen.summary(result),
        "report": result["report"],
        "conflicts": {
            "publishable": result["conflicts"]["publishable"],
            "by_rule": result["conflicts"]["by_rule"],
            "errors": [_finding_out(f)
                       for f in result["conflicts"]["errors"]],
            "warnings": [_finding_out(f)
                         for f in result["conflicts"]["warnings"]],
        },
        "holidays": [
            {"date": h["date"].isoformat(), "name": h["name"],
             "kind": h["kind"], "confirmed": h["confirmed"]}
            for h in result["plan"]["holidays"]],
        "closures": [
            {"start": c["start"].isoformat(), "end": c["end"].isoformat(),
             "name": c["name"]} for c in result["plan"]["closures"]],
        "sample": [
            {"event_id": e["event_id"], "date": e["on_date"].isoformat(),
             "title": e["title"], "lead": e["lead_role"],
             "is_major": e["is_major"]}
            for e in result["events"][:25]],
    }


def _finding_out(finding: dict) -> dict:
    return {**finding,
            "on_date": (finding["on_date"].isoformat()
                        if finding.get("on_date") else None)}


@router.post("/generate/draft")
async def generate_draft(
    payload: GenerateIn,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Generate a year and save it as a draft. Refuses a published year."""
    _generator_admin(user)
    _plausible_year(payload.year)
    result = await _build(db, payload)
    try:
        counts = await gen.save_draft(db, result, user=user,
                                      supersede=payload.supersede)
    except gen.GenerateError as problem:
        raise HTTPException(status_code=409, detail=str(problem))
    await db.commit()
    return {"saved": counts, "summary": gen.summary(result)}


@router.get("/generate/review/{year}")
async def generate_review(
    year: int,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """The stored year, re-checked as it stands now."""
    checked = await gen.review(db, year=year)
    if checked is None:
        raise HTTPException(
            status_code=404,
            detail=f"There is no {year} calendar in this database.")
    verdict = checked["conflicts"]
    return {
        **{k: v for k, v in checked.items() if k != "conflicts"},
        "published_at": (checked["published_at"].isoformat()
                         if checked["published_at"] else None),
        "majors": verdict["majors"],
        "publishable": checked["publishable"],
        "errors": [_finding_out(f) for f in verdict["errors"]],
        "warnings": [_finding_out(f) for f in verdict["warnings"]],
        "by_rule": verdict["by_rule"],
    }


@router.post("/generate/publish/{year}")
async def generate_publish(
    year: int,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Lock a reviewed year. Refuses while any check is an error."""
    _generator_admin(user)
    try:
        out = await gen.publish(db, year=year, user=user)
    except gen.GenerateError as problem:
        raise HTTPException(status_code=409, detail=str(problem))
    await db.commit()
    return {**out, "warnings": [_finding_out(f) for f in out["warnings"]]}


@router.delete("/generate/draft/{year}")
async def generate_discard(
    year: int,
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """Throw a draft away. A published year is refused."""
    _generator_admin(user)
    try:
        out = await gen.discard_draft(db, year=year, user=user)
    except gen.GenerateError as problem:
        raise HTTPException(status_code=409, detail=str(problem))
    await db.commit()
    return out


@router.post("/generate/export")
async def generate_export(
    payload: GenerateIn,
    fmt: str = Query("json", pattern="^(json|csv|ics)$"),
    db: AsyncSession = Depends(get_session),
    user: User = Depends(may_view),
):
    """The three downloads, built from a freshly generated year.

    Generated rather than read from the draft so the file matches what the
    rules say today -- and so a year can be exported, corrected in a
    spreadsheet and imported without ever being saved as a draft.
    """
    _generator_admin(user)
    _plausible_year(payload.year)
    result = await _build(db, payload)
    year = payload.year

    if fmt == "ics":
        body = gen.events_ics(result["events"], year=year,
                              holiday_rows=result["plan"]["holidays"])
        return Response(
            content=body.encode("utf-8"),
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition":
                     f'attachment; filename="bonnesante_{year}.ics"'})

    if fmt == "csv":
        body = svc.events_csv(result["events"])
        return Response(
            content=body.encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition":
                     f'attachment; filename="bonnesante_{year}_events.csv"'})

    import json as _json
    body = _json.dumps(gen.year_json(result), indent=1, ensure_ascii=False)
    return Response(
        content=body.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition":
                 f'attachment; filename="bonnesante_{year}_calendar.json"'})
