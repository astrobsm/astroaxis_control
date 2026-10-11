"""What the factory used, what it cost, and where it went astray.

READ ONLY, AND OPEN TO ANYONE SIGNED IN
=======================================
Nothing here writes. Consumption figures are operational information the
people doing the work need as much as the people reviewing it -- a
supervisor who cannot see that wastage has tripled cannot do anything about
it.
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_authenticated_user
from app.models import User
from app.services import consumption_analytics as svc
from app.services import consumption_reports as render
from sqlalchemy import text

router = APIRouter(prefix='/api/consumption-analytics',
                   tags=['Consumption analytics'])


@router.get('/summary')
async def summary(
    warehouse_id: Optional[UUID] = Query(None),
    start: Optional[date_type] = Query(None),
    end: Optional[date_type] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Totals for the window, grouped by unit and costed.

    There is no grand total of quantity, deliberately: pairs of gloves and
    litres of disinfectant do not add.
    """
    return await svc.summary(session, warehouse_id=warehouse_id,
                             start=start, end=end)


@router.get('/by-item')
async def by_item(
    warehouse_id: Optional[UUID] = Query(None),
    start: Optional[date_type] = Query(None),
    end: Optional[date_type] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Per item, ranked by cost — the only ranking that spans units."""
    return await svc.by_item(session, warehouse_id=warehouse_id,
                             start=start, end=end, limit=limit)


@router.get('/daily')
async def daily(
    warehouse_id: Optional[UUID] = Query(None),
    start: Optional[date_type] = Query(None),
    end: Optional[date_type] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Cost and quantity per day. Only days with a posted record appear."""
    return await svc.daily(session, warehouse_id=warehouse_id,
                           start=start, end=end)


@router.get('/compare')
async def compare(
    warehouse_id: Optional[UUID] = Query(None),
    start: Optional[date_type] = Query(None),
    end: Optional[date_type] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """This window against the one before it, if both hold enough records."""
    return await svc.compare(session, warehouse_id=warehouse_id,
                             start=start, end=end)


@router.get('/wastage')
async def wastage(
    warehouse_id: Optional[UUID] = Query(None),
    start: Optional[date_type] = Query(None),
    end: Optional[date_type] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Items being spoiled rather than used, worst share first."""
    return await svc.wastage(session, warehouse_id=warehouse_id,
                             start=start, end=end)


@router.get('/variances')
async def variances(
    warehouse_id: Optional[UUID] = Query(None),
    start: Optional[date_type] = Query(None),
    end: Optional[date_type] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Where the shelf disagreed with the arithmetic.

    An observation for somebody to look at, not a finding. A repeated
    shortfall on one item is worth a question; it is not evidence of
    anything on its own.
    """
    return await svc.variances(session, warehouse_id=warehouse_id,
                               start=start, end=end)


@router.get('/download')
async def download(
    format: str = Query('pdf', description="pdf | csv"),
    warehouse_id: Optional[UUID] = Query(None),
    start: Optional[date_type] = Query(None),
    end: Optional[date_type] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """The whole report as a file.

    Built from the same functions the screen calls, so an exported report
    and the dashboard it came from cannot disagree -- which they would
    within a month if each did its own sums.
    """
    fmt = (format or 'pdf').lower().strip()
    if fmt not in ('pdf', 'csv'):
        raise HTTPException(status_code=400,
                            detail="format must be pdf or csv.")

    warehouse_name = None
    if warehouse_id:
        warehouse_name = (await session.execute(
            text("SELECT name FROM warehouses WHERE id = :w"),
            {"w": str(warehouse_id)})).scalar()

    data = {
        "warehouse_name": warehouse_name,
        "summary": await svc.summary(session, warehouse_id=warehouse_id,
                                     start=start, end=end),
        "items": await svc.by_item(session, warehouse_id=warehouse_id,
                                   start=start, end=end, limit=200),
        "daily": await svc.daily(session, warehouse_id=warehouse_id,
                                 start=start, end=end),
        "compare": await svc.compare(session, warehouse_id=warehouse_id,
                                     start=start, end=end),
        "variances": await svc.variances(session, warehouse_id=warehouse_id,
                                         start=start, end=end),
    }

    name = render.filename(data, fmt)
    if fmt == 'csv':
        # Excel reads a UTF-8 CSV as the local codepage unless it finds a
        # byte order mark first.
        import codecs
        body = codecs.BOM_UTF8 + render.to_csv(data).encode('utf-8')
        media = 'text/csv; charset=utf-8'
    else:
        body = render.to_pdf(data)
        media = 'application/pdf'

    return Response(
        content=body, media_type=media,
        headers={'Content-Disposition': f'attachment; filename="{name}"'})
