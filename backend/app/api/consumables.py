"""Factory consumables: what is in stock, what needs ordering, and the rules.

WHO MAY CHANGE A THRESHOLD
==========================
Changing a reorder level changes what the whole factory is told about
whether it can keep working. It is not a per-user preference, so it is
restricted to the people responsible for the store rather than to anybody
with a login.

Reading is open to any authenticated user: a supervisor who cannot see that
gloves are low is a supervisor who finds out when the box is empty.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_authenticated_user, require_roles
from app.models import User
from app.services import consumables as svc

router = APIRouter(prefix='/api/consumables', tags=['Consumables'])

# The store, the factory floor's supervisor, and admin. A marketer has no
# business moving the line at which production is declared at risk.
MANAGE_ROLES = ("admin", "factory_supervisor", "production_staff")


class ClassifyIn(BaseModel):
    is_consumable: bool = True
    purchase_unit: Optional[str] = Field(None, max_length=32)
    units_per_purchase_unit: Optional[float] = None
    reorder_level: Optional[float] = None
    critical_level: Optional[float] = None
    target_level: Optional[float] = None
    lead_time_days: Optional[int] = None


@router.get('')
async def overview(
    warehouse_id: Optional[UUID] = Query(None),
    status: Optional[str] = Query(None,
                                  description="normal | low_stock | critical "
                                              "| out_of_stock | attention"),
    include_inactive: bool = Query(False),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Every consumable, where it stands, and what to order."""
    return await svc.overview(session, warehouse_id=warehouse_id,
                              status=status, include_inactive=include_inactive)


@router.get('/summary')
async def summary(
    warehouse_id: Optional[UUID] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Counts by status, for the cards at the top of a dashboard.

    Computed from the same `overview` the table below it renders, so the
    cards and the rows can never disagree -- which they would if each ran
    its own query with its own idea of 'available'.
    """
    rows = await svc.overview(session, warehouse_id=warehouse_id)
    counts = {s: 0 for s in svc.STATUSES}
    for item in rows:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    to_order = [i for i in rows if (i.get("suggested_order") or 0) > 0]
    return {
        "total": len(rows),
        "by_status": counts,
        "needs_attention": sum(1 for i in rows if i["needs_attention"]),
        "suggested_orders": len(to_order),
        "items_to_order": [
            {"name": i["name"], "unit": i["unit"],
             "quantity": i["suggested_order"],
             "purchase_unit": i.get("purchase_unit"),
             "purchase_quantity": i.get("suggested_order_purchase_units")}
            for i in to_order],
    }


@router.get('/candidates')
async def candidates(
    search: str = Query('', max_length=100),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """Materials NOT yet marked as consumables, for classifying one.

    Deliberately a search over the existing inventory rather than a create
    form: an item that is not registered yet is a gap in the inventory, and
    a second place to register one is how two registers start disagreeing
    about what exists.
    """
    term = (search or '').strip()
    rows = (await session.execute(
        text("""SELECT id, name, sku, unit, category
                  FROM raw_materials
                 WHERE NOT is_consumable
                   AND (:t = '' OR name ILIKE '%' || :t || '%'
                        OR sku ILIKE '%' || :t || '%')
              ORDER BY name LIMIT 25"""), {"t": term})).mappings().all()
    return [dict(r) | {"id": str(r["id"])} for r in rows]


@router.put('/{raw_material_id}')
async def classify(
    raw_material_id: UUID, payload: ClassifyIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_roles(*MANAGE_ROLES)),
):
    """Mark a material as a consumable, and set how it is counted and reordered."""
    result = await svc.classify(
        session, raw_material_id=raw_material_id,
        is_consumable=payload.is_consumable,
        purchase_unit=payload.purchase_unit,
        units_per_purchase_unit=payload.units_per_purchase_unit,
        reorder_level=payload.reorder_level,
        critical_level=payload.critical_level,
        target_level=payload.target_level,
        lead_time_days=payload.lead_time_days,
        actor=user)
    await session.commit()
    return result


@router.get('/{raw_material_id}/usage')
async def usage(
    raw_material_id: UUID,
    warehouse_id: Optional[UUID] = Query(None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """How much of this goes out on an average day, or why that cannot be said."""
    return await svc.average_daily_use(
        session, raw_material_id=raw_material_id, warehouse_id=warehouse_id)
