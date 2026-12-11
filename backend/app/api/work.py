"""Tasks, requests, progress and the evidence behind it.

WHO MAY DO WHAT
===============
Anybody signed in may raise a request, see their own work and report on it.
Assigning somebody else's time is a management act, so creating a task for
another person and reassigning work need the module grant.

Nobody but the person assigned, the person who raised it, or a manager can
read an item -- a request can say something a member of staff would not post
on a noticeboard.
"""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional
from uuid import UUID

from fastapi import (APIRouter, Depends, File, Form, HTTPException, Request,
                     UploadFile)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import (require_admin, require_authenticated_user,
                          require_module_access)
from app.models import User
from app.services import work as svc
from app.services.audit import client_ip, device_position

router = APIRouter(prefix="/api/work", tags=["Tasks and requests"])

may_manage = require_module_access("taskDesk")

# Where uploads live. /app is the bind-mounted backend directory on the
# server, so what is written here survives the container being replaced --
# which a deploy does. The relative fallback is for a machine where /app is
# not writable (a developer laptop); the same pair is used by announcements
# and payment evidence.
UPLOAD_ROOT = Path(os.getenv("WORK_UPLOAD_DIR", "/app/uploads/work"))
UPLOAD_FALLBACK = Path("uploads/work")


def _upload_root() -> Path:
    """The folder to write into, created if it is not there yet."""
    try:
        UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
        return UPLOAD_ROOT.resolve()
    except (PermissionError, OSError):
        target = UPLOAD_FALLBACK.resolve()
        target.mkdir(parents=True, exist_ok=True)
        return target


def _is_under_an_upload_root(path: Path) -> bool:
    """A stored path may predate a change of root, so both are allowed."""
    try:
        here = str(path.resolve())
    except OSError:
        return False
    for root in (UPLOAD_ROOT, UPLOAD_FALLBACK):
        try:
            if here.startswith(str(root.resolve())):
                return True
        except OSError:
            continue
    return False

MAX_UPLOAD_BYTES = 15 * 1024 * 1024

# What a phone or a desk produces. Anything else is refused by name rather
# than stored and hoped about -- this folder is served back to browsers.
ALLOWED_TYPES = {
    "image/jpeg", "image/png", "image/webp", "image/heic", "image/heif",
    "application/pdf", "text/plain", "text/csv",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _where(request: Request) -> dict:
    """Where this happened, with how wide the fix was.

    The accuracy is kept because a coordinate without one is not a
    location: a phone indoors reports a position several kilometres wide
    just as confidently as one standing in the yard reports five metres.
    Stored bare, the first reads as fact, and somebody will eventually
    argue about where a person was on the strength of it.
    """
    pos = device_position(request)
    return {"lat": pos.get("gps_lat"), "lng": pos.get("gps_lng"),
            "gps_status": pos.get("gps_status"),
            "accuracy_m": pos.get("gps_accuracy_m"),
            "ip": client_ip(request)}


def _is_manager(user) -> bool:
    return (getattr(user, "role", "") or "").lower() in (
        "admin", "manager", "supervisor")


async def _may_see(session: AsyncSession, item_id, user) -> dict:
    """The assignee, the person who raised it, or a manager. Nobody else."""
    row = (await session.execute(text(
        "SELECT assigned_to, raised_by FROM work_items WHERE id = :i"),
        {"i": str(item_id)})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="That item does not exist.")
    if _is_manager(user):
        return dict(row)
    uid = str(user.id)
    if str(row["assigned_to"] or "") == uid or str(row["raised_by"] or "") == uid:
        return dict(row)
    raise HTTPException(
        status_code=403,
        detail="This is not assigned to you and you did not raise it.")


# ---------------------------------------------------------------------------

class CreateIn(BaseModel):
    title: str = Field(..., min_length=3, max_length=255)
    details: Optional[str] = Field(None, max_length=4000)
    origin: str = Field("task")
    assigned_to: Optional[UUID] = None
    priority: str = Field("normal")
    category: Optional[str] = Field(None, max_length=80)
    due_at: Optional[datetime] = None


class AssignIn(BaseModel):
    assigned_to: UUID
    note: Optional[str] = Field(None, max_length=500)


class UpdateIn(BaseModel):
    body: Optional[str] = Field(None, max_length=4000)
    percent: Optional[int] = Field(None, ge=0, le=100)


class StatusIn(BaseModel):
    status: str
    note: Optional[str] = Field(None, max_length=1000)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

@router.get("/mine")
async def mine(include_done: bool = False,
               session: AsyncSession = Depends(get_session),
               user: User = Depends(require_authenticated_user)):
    """What I have to do."""
    return await svc.mine(session, user_id=user.id, include_done=include_done)


@router.get("/my-requests")
async def my_requests(session: AsyncSession = Depends(get_session),
                      user: User = Depends(require_authenticated_user)):
    """What I asked for, and who is dealing with it."""
    return await svc.raised_by_me(session, user_id=user.id)


@router.get("/summary")
async def summary(session: AsyncSession = Depends(get_session),
                  user: User = Depends(require_authenticated_user)):
    """The counters a dashboard shows."""
    out = await svc.summary(session, user_id=user.id)
    # How many requests nobody has been assigned yet is the manager's
    # number. A bench hand reading "9 waiting" would be looking at somebody
    # else's workload, and would have no way to act on it.
    if not _is_manager(user):
        out.pop("unassigned", None)
    return out


@router.get("/board")
async def board(status: Optional[str] = None, origin: Optional[str] = None,
                assigned_to: Optional[str] = None, unassigned: bool = False,
                session: AsyncSession = Depends(get_session),
                _u: User = Depends(may_manage)):
    """Everything, for whoever runs the place."""
    return await svc.board(session, status=status, origin=origin,
                           assigned_to=assigned_to, unassigned=unassigned)


@router.get("/assignable")
async def assignable(session: AsyncSession = Depends(get_session),
                     _u: User = Depends(may_manage)):
    """Who a task can be given to. Active accounts only."""
    rows = (await session.execute(text("""
        SELECT id, COALESCE(full_name, email) AS name, role, department
          FROM users WHERE is_active IS NOT FALSE
         ORDER BY COALESCE(full_name, email)
    """))).mappings().all()
    return {"items": [{"id": str(r["id"]), "name": r["name"],
                       "role": r["role"], "department": r["department"]}
                      for r in rows]}


@router.get("/performance")
async def performance(days: int = 30, assignee: Optional[str] = None,
                      session: AsyncSession = Depends(get_session),
                      _u: User = Depends(may_manage)):
    """How people are attending to the work they are given.

    Manager-only, because it is a report about other people. A person's
    own figures are at /performance/me and need no grant.
    """
    return await svc.performance(session, days=days, assignee=assignee)


@router.get("/performance/me")
async def my_performance(days: int = 30,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(require_authenticated_user)):
    """My own figures. Nobody should have to ask to see their own record."""
    out = await svc.performance(session, days=days, assignee=str(user.id))
    return {**out, "me": (out["people"][0] if out["people"] else None)}


@router.get("/locations")
async def locations(days: int = 30, limit: int = 500,
                    session: AsyncSession = Depends(get_session),
                    _u: User = Depends(may_manage)):
    """Every located activity in the window, and how much is not located."""
    return await svc.where_work_happens(session, days=days, limit=limit)


# Declared before "/{work_item_id}": a path that reads "attachment"
# must not be parsed as an item id.

@router.get("/attachment/{attachment_id}")
async def download(attachment_id: UUID,
                   session: AsyncSession = Depends(get_session),
                   user: User = Depends(require_authenticated_user)):
    row = (await session.execute(text(
        "SELECT work_item_id, filename, stored_path, content_type "
        "  FROM work_attachments WHERE id = :i"),
        {"i": str(attachment_id)})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No such file.")
    # The same rule as reading the item: an attachment is as private as the
    # request it belongs to.
    await _may_see(session, row["work_item_id"], user)

    path = Path(row["stored_path"])
    # The path came from this application, but a check costs nothing and the
    # day it stops being true is the day it matters.
    if not _is_under_an_upload_root(path):
        raise HTTPException(status_code=400, detail="Refusing that path.")
    if not path.exists():
        raise HTTPException(
            status_code=410,
            detail="The record is here but the file is gone from disk.")
    return FileResponse(path, media_type=row["content_type"] or
                        "application/octet-stream", filename=row["filename"])


@router.get("/{work_item_id}")
async def detail(work_item_id: UUID,
                 session: AsyncSession = Depends(get_session),
                 user: User = Depends(require_authenticated_user)):
    await _may_see(session, work_item_id, user)
    return await svc.detail(session, work_item_id=work_item_id)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

@router.post("")
async def create(body: CreateIn, request: Request,
                 session: AsyncSession = Depends(get_session),
                 user: User = Depends(require_authenticated_user)):
    """Raise a request, or (with the grant) create and assign a task.

    Anybody may raise a request about their own work. Handing work to
    somebody ELSE is a management act and needs the module.
    """
    if body.origin == "task" or body.assigned_to is not None:
        if not _is_manager(user):
            granted = (await session.execute(text("""
                SELECT is_granted FROM user_module_access
                 WHERE user_id = :u AND module_key = 'taskDesk'
            """), {"u": str(user.id)})).scalar()
            if not granted:
                raise HTTPException(
                    status_code=403,
                    detail="You can raise a request, but assigning a task to "
                           "somebody needs the Tasks module. Leave it "
                           "unassigned and it goes to the admin's queue.")
    result = await svc.create(
        session, actor=user, title=body.title, details=body.details,
        origin=body.origin, assigned_to=body.assigned_to,
        priority=body.priority, category=body.category, due_at=body.due_at,
        where=_where(request))
    await session.commit()
    return result


@router.post("/{work_item_id}/assign")
async def assign(work_item_id: UUID, body: AssignIn, request: Request,
                 session: AsyncSession = Depends(get_session),
                 user: User = Depends(may_manage)):
    result = await svc.assign(session, work_item_id=work_item_id, actor=user,
                              assigned_to=body.assigned_to, note=body.note,
                              where=_where(request))
    await session.commit()
    return result


@router.post("/{work_item_id}/update")
async def add_update(work_item_id: UUID, body: UpdateIn, request: Request,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(require_authenticated_user)):
    await _may_see(session, work_item_id, user)
    result = await svc.add_update(session, work_item_id=work_item_id,
                                  actor=user, body=body.body or "",
                                  percent=body.percent, where=_where(request))
    await session.commit()
    return result


@router.post("/{work_item_id}/status")
async def set_status(work_item_id: UUID, body: StatusIn, request: Request,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(require_authenticated_user)):
    await _may_see(session, work_item_id, user)
    result = await svc.set_status(session, work_item_id=work_item_id,
                                  actor=user, status=body.status,
                                  note=body.note, where=_where(request))
    await session.commit()
    return result


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------

def _safe_name(name: str) -> str:
    """Keep the name readable, make it harmless.

    The stored path is a generated uuid, so this is only what the person
    sees on download -- but it still travels in a header, and a newline or a
    slash in a filename has been a vulnerability in every web server ever
    written.
    """
    base = os.path.basename(name or "file")
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base)
    return base[:120] or "file"


@router.post("/{work_item_id}/attach")
async def attach(work_item_id: UUID,
                 request: Request,
                 file: UploadFile = File(...),
                 work_update_id: Optional[UUID] = Form(None),
                 session: AsyncSession = Depends(get_session),
                 user: User = Depends(require_authenticated_user)):
    """A photograph or document, hung off the update it belongs to."""
    await _may_see(session, work_item_id, user)

    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"{file.content_type or 'That file type'} is not accepted. "
                   f"Photographs, PDFs, Word, Excel and plain text are.")

    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"That file is {len(data) // (1024 * 1024)}MB. The limit "
                   f"is {MAX_UPLOAD_BYTES // (1024 * 1024)}MB — photograph it "
                   f"at a lower resolution.")
    if not data:
        raise HTTPException(status_code=400, detail="That file is empty.")

    # One folder per item keeps a directory listing usable, and the name on
    # disk is a uuid so nothing a user types becomes a path.
    _w = _where(request)
    folder = _upload_root() / str(work_item_id)
    folder.mkdir(parents=True, exist_ok=True)
    stored = folder / f"{uuid.uuid4().hex}{Path(_safe_name(file.filename)).suffix[:12]}"
    stored.write_bytes(data)

    row = (await session.execute(text("""
        INSERT INTO work_attachments
            (work_item_id, work_update_id, filename, stored_path,
             content_type, size_bytes, sha256, uploaded_by, uploaded_by_name,
             lat, lng, gps_status, accuracy_m)
        VALUES (:w, :u, :fn, :sp, :ct, :sz, :sha, :by, :byn,
                :lat, :lng, :gs, :acc)
        RETURNING id
    """), {"w": str(work_item_id),
           "u": str(work_update_id) if work_update_id else None,
           "fn": _safe_name(file.filename), "sp": str(stored),
           "ct": file.content_type, "sz": len(data),
           "sha": hashlib.sha256(data).hexdigest(),
           "by": str(user.id), "byn": user.full_name or user.email,
           # A photograph taken at the bench and one uploaded from a
           # bedroom are different evidence, and this is the only place
           # that difference is recorded.
           **{"lat": _w.get("lat"), "lng": _w.get("lng"),
              "gs": _w.get("gps_status"),
              "acc": _w.get("accuracy_m")}})).scalar()
    await session.commit()
    return {"id": str(row), "filename": _safe_name(file.filename),
            "size_bytes": len(data)}
