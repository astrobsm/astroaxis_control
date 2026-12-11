"""Reading the audit trail.

Admin only. The trail records what every member of staff did and, where their
device allowed it, where they were standing when they did it. That is exactly
the kind of thing that should not be browsable by everyone it describes.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_admin
from app.models import User

router = APIRouter(prefix='/api/audit', tags=['Audit trail'])


@router.get('/changes')
async def list_changes(
    session: AsyncSession = Depends(get_session),
    _user: User = Depends(require_admin),
    table: Optional[str] = Query(None),
    record_id: Optional[str] = Query(None),
    user_id: Optional[str] = Query(None),
    operation: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    days: int = Query(7, ge=1, le=365),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Row-level changes: what became what, who did it, from where.

    Paged and bounded by `days` on purpose. This table grows with every write
    in the company, and a screen that tries to render all of it is a screen
    nobody opens twice.
    """
    where = ["rc.occurred_at > NOW() - make_interval(days => :days)"]
    params = {"days": days, "limit": limit, "offset": offset}

    if table:
        where.append("rc.table_name = :table")
        params["table"] = table
    if record_id:
        where.append("rc.record_id = :record_id")
        params["record_id"] = record_id
    if user_id:
        where.append("rc.user_id = CAST(:user_id AS uuid)")
        params["user_id"] = user_id
    if operation:
        where.append("rc.operation = :operation")
        params["operation"] = operation.upper()
    if search:
        where.append("(rc.user_name ILIKE :q OR rc.table_name ILIKE :q "
                     "OR rc.changed::text ILIKE :q)")
        params["q"] = f"%{search}%"

    clause = " AND ".join(where)

    rows = (await session.execute(text(f"""
        SELECT rc.id, rc.seq, rc.occurred_at, rc.table_name, rc.record_id,
               rc.operation, rc.changed, rc.user_id, rc.user_name,
               rc.ip_address, rc.gps_lat, rc.gps_lng, rc.source,
               rc.request_id,
               ae.method, ae.path, ae.module, ae.status_code,
               ae.gps_accuracy_m, ae.gps_status, ae.user_agent
          FROM record_changes rc
          LEFT JOIN audit_events ae ON ae.request_id = rc.request_id
         WHERE {clause}
         ORDER BY rc.seq DESC
         LIMIT :limit OFFSET :offset
    """), params)).mappings().all()

    total = (await session.execute(text(f"""
        SELECT COUNT(*) FROM record_changes rc WHERE {clause}
    """), {k: v for k, v in params.items()
           if k not in ('limit', 'offset')})).scalar()

    return {
        "items": [dict(r) for r in rows],
        "total": total,
        "shown": len(rows),
        "days": days,
    }


@router.get('/events')
async def list_events(
    session: AsyncSession = Depends(get_session),
    _user: User = Depends(require_admin),
    user_id: Optional[str] = Query(None),
    module: Optional[str] = Query(None),
    days: int = Query(7, ge=1, le=365),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Request-level actions, including the ones that changed nothing.

    An attempt that was refused leaves no row change but is often the thing
    worth seeing: five 403s in a minute is a person trying doors.
    """
    where = ["occurred_at > NOW() - make_interval(days => :days)"]
    params = {"days": days, "limit": limit, "offset": offset}
    if user_id:
        where.append("user_id = CAST(:user_id AS uuid)")
        params["user_id"] = user_id
    if module:
        where.append("module = :module")
        params["module"] = module
    clause = " AND ".join(where)

    rows = (await session.execute(text(f"""
        SELECT id, seq, occurred_at, user_id, user_name, user_role,
               method, path, route, module, status_code, duration_ms,
               ip_address, user_agent, gps_lat, gps_lng, gps_accuracy_m,
               gps_status, request_id,
               (SELECT COUNT(*) FROM record_changes rc
                 WHERE rc.request_id = audit_events.request_id) AS change_count
          FROM audit_events
         WHERE {clause}
         ORDER BY seq DESC
         LIMIT :limit OFFSET :offset
    """), params)).mappings().all()

    return {"items": [dict(r) for r in rows], "shown": len(rows), "days": days}


@router.get('/record/{table}/{record_id}')
async def record_history(
    table: str,
    record_id: str,
    session: AsyncSession = Depends(get_session),
    _user: User = Depends(require_admin),
):
    """Everything that ever happened to one record, oldest first."""
    rows = (await session.execute(text("""
        SELECT rc.*, ae.method, ae.path, ae.gps_status, ae.gps_accuracy_m
          FROM record_changes rc
          LEFT JOIN audit_events ae ON ae.request_id = rc.request_id
         WHERE rc.table_name = :t AND rc.record_id = :r
         ORDER BY rc.seq
    """), {"t": table, "r": record_id})).mappings().all()
    return {"items": [dict(r) for r in rows], "count": len(rows)}


@router.get('/coverage')
async def coverage(
    session: AsyncSession = Depends(get_session),
    _user: User = Depends(require_admin),
):
    """Which tables are audited, and which are deliberately not.

    Read from the database rather than from a list in the code, so it cannot
    drift from what is actually running. A coverage report that is a document
    tells you what somebody believed a year ago.
    """
    audited = (await session.execute(text("""
        SELECT c.relname AS table_name
          FROM pg_trigger t
          JOIN pg_class c ON c.oid = t.tgrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND t.tgname LIKE 'trg_audit_%'
           AND NOT t.tgisinternal
         ORDER BY c.relname
    """))).scalars().all()

    everything = (await session.execute(text("""
        SELECT c.relname FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relkind = 'r'
           AND c.relname <> 'alembic_version'
         ORDER BY c.relname
    """))).scalars().all()

    counts = (await session.execute(text("""
        SELECT
          (SELECT COUNT(*) FROM record_changes)                        AS changes,
          (SELECT COUNT(*) FROM audit_events)                          AS events,
          (SELECT COUNT(*) FROM record_changes
            WHERE source = 'direct-database')                          AS outside_app,
          (SELECT MIN(occurred_at) FROM record_changes)                AS since
    """))).mappings().first()

    return {
        "audited": audited,
        "not_audited": [t for t in everything if t not in set(audited)],
        "audited_count": len(audited),
        "total_tables": len(everything),
        "totals": dict(counts),
        "note": (
            "Read live from pg_trigger, so it cannot drift from what is "
            "running. Tables that are not audited are either the audit trail "
            "itself, or append-only records that are already their own log."),
    }
