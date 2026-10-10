"""Consumables: the unit they are counted in, and when to reorder.

THE TEST THAT MATTERS
=====================
`test_a_box_never_reaches_the_ledger`. Gloves are bought by the box of fifty
and used by the pair. If a box ever lands in stock_levels as fifty-becomes-
one, every consumption figure after it is wrong by a factor of fifty and
nothing in the system can tell.

The rest is threshold arithmetic, where the interesting cases are the
boundaries -- an item sitting exactly ON its reorder point is the one moment
it most needs flagging.
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import consumables as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

SHARED = """
CREATE TABLE IF NOT EXISTS warehouses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(64), name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_materials (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL,
    unit VARCHAR(50), uom VARCHAR(50), category VARCHAR(100),
    unit_cost NUMERIC(18,2) NOT NULL DEFAULT 0,
    reorder_level NUMERIC(18,6)
);
CREATE TABLE IF NOT EXISTS stock_levels (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID, raw_material_id UUID, product_id UUID,
    current_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    reserved_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    min_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    max_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS stock_movements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID, product_id UUID, raw_material_id UUID,
    movement_type VARCHAR(32) NOT NULL, quantity NUMERIC(18,6) NOT NULL,
    unit_cost NUMERIC(18,2), reference TEXT, notes TEXT,
    created_by UUID, batch_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS app_settings (
    key VARCHAR(80) PRIMARY KEY, value TEXT,
    value_type VARCHAR(12) NOT NULL DEFAULT 'STRING', description TEXT,
    updated_by UUID, updated_by_name VARCHAR(255),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS uom VARCHAR(50);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS category VARCHAR(100);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS reorder_level
    NUMERIC(18,6);
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS reserved_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
"""


def _apply(conn, name):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / name
    spec = importlib.util.spec_from_file_location(
        f"mig_{uuid.uuid4().hex[:6]}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with Operations.context(MigrationContext.configure(conn)):
        mod.upgrade()


def _run(conn, script):
    for stmt in script.strip().split(";"):
        body = " ".join(line for line in stmt.splitlines()
                        if line.strip() and not line.strip().startswith("--"))
        if body.strip():
            conn.execute(text(stmt))


@pytest_asyncio.fixture
async def db():
    seng = create_engine(TEST_DB.replace("+asyncpg", ""), future=True)
    with seng.connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        _run(c, SHARED)
        c.commit()
        _apply(c, "g2023456789f_consumables.py")
        c.commit()
    seng.dispose()
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await eng.dispose()


async def _gloves(db, *, on_hand=500, reserved=0, reorder=100,
                  critical=40, target=600):
    tag = uuid.uuid4().hex[:8]
    wid, rid = uuid.uuid4(), uuid.uuid4()
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, 'FACTORY')"),
        {"i": str(wid), "c": f"WH-{tag}"})
    await db.execute(text(
        """INSERT INTO raw_materials
               (id, sku, name, unit, category, unit_cost, is_consumable,
                purchase_unit, stock_units_per_purchase_unit,
                reorder_level, critical_level, target_level)
           VALUES (:i, :s, 'LATEX GLOVES', 'pairs', 'General', 120, TRUE,
                   'box', 50, :rl, :cl, :tl)"""),
        {"i": str(rid), "s": f"RM-LG-{tag}", "rl": reorder, "cl": critical,
         "tl": target})
    await db.execute(text(
        """INSERT INTO stock_levels
               (id, warehouse_id, raw_material_id, current_stock,
                reserved_stock)
           VALUES (gen_random_uuid(), :w, :r, :c, :res)"""),
        {"w": str(wid), "r": str(rid), "c": on_hand, "res": reserved})
    return wid, rid


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------

def test_a_box_of_gloves_is_fifty_pairs():
    assert svc.to_stock_units(3, 50) == Decimal("150")


def test_pairs_convert_back_to_boxes_for_ordering():
    assert svc.to_purchase_units(150, 50) == Decimal("3")


def test_no_conversion_means_no_pretend_conversion():
    """Returning the quantity unchanged would say one pair is one box."""
    assert svc.to_purchase_units(150, None) is None
    assert svc.to_purchase_units(150, 0) is None


def test_converting_without_a_factor_is_refused():
    with pytest.raises(HTTPException):
        svc.to_stock_units(3, None)


@pytest.mark.asyncio
async def test_a_box_never_reaches_the_ledger(db):
    """The whole point. Stock is held in pairs; a box is an ordering idea.

    If a box ever lands in stock_levels as 50-becomes-1, every consumption
    figure after it is wrong by a factor of fifty.
    """
    wid, rid = await _gloves(db, on_hand=500)
    rows = await svc.overview(db, warehouse_id=wid)
    item = rows[0]
    assert item["unit"] == "pairs"
    assert item["on_hand"] == 500.0
    assert item["purchase_unit"] == "box"
    assert item["units_per_purchase_unit"] == 50.0


@pytest.mark.asyncio
async def test_the_order_suggestion_is_given_in_boxes_too(db):
    """Nobody orders 150 pairs. They order three boxes."""
    wid, rid = await _gloves(db, on_hand=450, target=600)
    item = (await svc.overview(db, warehouse_id=wid))[0]
    assert item["suggested_order"] == pytest.approx(150.0)
    assert item["suggested_order_purchase_units"] == pytest.approx(3.0)


# ---------------------------------------------------------------------------
# Thresholds -- the boundaries are the interesting part
# ---------------------------------------------------------------------------

def test_stock_exactly_on_the_reorder_point_has_reached_it():
    """An exclusive comparison leaves an item sitting on its threshold
    looking healthy, which is the one moment it most needs flagging."""
    assert svc.status_of(100, reorder_level=100, critical_level=40) == "low_stock"


def test_one_above_the_reorder_point_is_normal():
    assert svc.status_of(101, reorder_level=100, critical_level=40) == "normal"


def test_critical_beats_low():
    assert svc.status_of(40, reorder_level=100, critical_level=40) == "critical"


def test_zero_is_out_of_stock_not_critical():
    assert svc.status_of(0, reorder_level=100, critical_level=40) == "out_of_stock"


def test_negative_stock_is_still_out_of_stock():
    assert svc.status_of(-5, reorder_level=100) == "out_of_stock"


def test_an_item_with_no_thresholds_is_normal_until_it_is_gone():
    assert svc.status_of(3) == "normal"
    assert svc.status_of(0) == "out_of_stock"


def test_a_suggestion_is_never_negative():
    """Stock above target does not mean 'order minus twenty'."""
    assert svc.suggested_order(700, target_level=600) == Decimal("0")


def test_no_target_means_no_suggestion():
    """'Order some' is not a quantity, and inventing one teaches people to
    ignore the dashboard."""
    assert svc.suggested_order(50) is None


# ---------------------------------------------------------------------------
# Available is not on hand
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_reserved_stock_is_not_available(db):
    """Same definition custody and production_runs already use."""
    wid, rid = await _gloves(db, on_hand=500, reserved=450, reorder=100)
    item = (await svc.overview(db, warehouse_id=wid))[0]
    assert item["on_hand"] == 500.0
    assert item["available"] == 50.0
    assert item["status"] == "low_stock"


@pytest.mark.asyncio
async def test_an_item_can_be_low_while_the_shelf_looks_full(db):
    wid, rid = await _gloves(db, on_hand=500, reserved=500, reorder=100)
    item = (await svc.overview(db, warehouse_id=wid))[0]
    assert item["available"] == 0.0
    assert item["status"] == "out_of_stock"
    assert item["needs_attention"] is True


# ---------------------------------------------------------------------------
# Averages are refused, not guessed
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_too_little_history_gives_no_average(db):
    """An estimate from three days of data is a guess wearing a number."""
    wid, rid = await _gloves(db)
    for i in range(3):
        await db.execute(text(
            """INSERT INTO stock_movements
                   (warehouse_id, raw_material_id, movement_type, quantity,
                    created_at)
               VALUES (:w, :r, 'PRODUCTION_OUT', 10,
                       NOW() - (:d || ' days')::interval)"""),
            {"w": str(wid), "r": str(rid), "d": str(i)})

    usage = await svc.average_daily_use(db, raw_material_id=rid,
                                        warehouse_id=wid)
    assert usage["average"] is None
    assert "at least" in usage["detail"].lower()
    assert svc.days_remaining(500, usage["average"]) is None


@pytest.mark.asyncio
async def test_enough_history_gives_an_average_over_operating_days(db):
    """The denominator is days the factory moved stock, not calendar days.

    A factory shut on Sunday did not use zero gloves that day; nobody was
    there. Dividing by closed days understates every estimate built on top.
    """
    wid, rid = await _gloves(db)
    for i in range(10):
        await db.execute(text(
            """INSERT INTO stock_movements
                   (warehouse_id, raw_material_id, movement_type, quantity,
                    created_at)
               VALUES (:w, :r, 'PRODUCTION_OUT', 20,
                       NOW() - (:d || ' days')::interval)"""),
            {"w": str(wid), "r": str(rid), "d": str(i)})

    usage = await svc.average_daily_use(db, raw_material_id=rid,
                                        warehouse_id=wid)
    assert usage["average"] == pytest.approx(20.0)
    assert usage["active_days"] == 10
    assert svc.days_remaining(500, usage["average"]) == pytest.approx(25.0)


def test_days_remaining_refuses_to_divide_by_nothing():
    assert svc.days_remaining(500, 0) is None
    assert svc.days_remaining(500, None) is None


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_purchase_unit_without_a_conversion_is_refused(db):
    """It invites somebody to enter boxes where pairs belong."""
    wid, rid = await _gloves(db)
    with pytest.raises(HTTPException) as exc:
        await svc.classify(db, raw_material_id=rid, is_consumable=True,
                           purchase_unit="carton")
    assert "how many" in exc.value.detail.lower()


@pytest.mark.asyncio
async def test_critical_cannot_sit_above_the_reorder_level(db):
    wid, rid = await _gloves(db)
    with pytest.raises(HTTPException) as exc:
        await svc.classify(db, raw_material_id=rid, is_consumable=True,
                           reorder_level=100, critical_level=200)
    assert "Critical cannot be above" in exc.value.detail


@pytest.mark.asyncio
async def test_a_target_below_the_reorder_level_is_refused(db):
    """Replenishing to it would leave the item still flagged."""
    wid, rid = await _gloves(db)
    with pytest.raises(HTTPException) as exc:
        await svc.classify(db, raw_material_id=rid, is_consumable=True,
                           reorder_level=100, target_level=50)
    assert "at or above" in exc.value.detail


@pytest.mark.asyncio
async def test_the_database_refuses_a_broken_conversion(db):
    """The service can be bypassed; the CHECK cannot."""
    wid, rid = await _gloves(db)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            """UPDATE raw_materials
                  SET purchase_unit = 'carton',
                      stock_units_per_purchase_unit = NULL WHERE id = :i"""),
            {"i": str(rid)})
    assert "ck_rm_purchase_conversion" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_only_consumables_appear(db):
    wid, rid = await _gloves(db)
    other = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO raw_materials (id, sku, name, unit, unit_cost)
           VALUES (:i, :s, 'LIQUID PARAFFIN', 'KG', 3000)"""),
        {"i": str(other), "s": f"RM-LP-{uuid.uuid4().hex[:8]}"})
    names = {i["name"] for i in await svc.overview(db, warehouse_id=wid)}
    assert "LATEX GLOVES" in names
    assert "LIQUID PARAFFIN" not in names


@pytest.mark.asyncio
async def test_the_attention_filter_shows_only_what_needs_it(db):
    wid, rid = await _gloves(db, on_hand=500, reorder=100)
    assert await svc.overview(db, warehouse_id=wid, status="attention") == []
    await db.execute(text(
        "UPDATE stock_levels SET current_stock = 80 WHERE raw_material_id = :r"),
        {"r": str(rid)})
    flagged = await svc.overview(db, warehouse_id=wid, status="attention")
    assert len(flagged) == 1
    assert flagged[0]["status"] == "low_stock"
