"""Replenishment requests: a promise to buy, not a change to stock.

THE TESTS THAT MATTER
=====================
`test_a_request_is_not_stock` -- an approved request that counted as stock
would make a store look full while the shelves were empty.

`test_a_second_request_for_the_same_item_is_refused` -- raising another does
not make goods arrive sooner, it makes twice as many arrive.

`test_suggestions_deduct_what_is_already_on_order` -- the same mistake, one
step earlier.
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

from app.services import replenishment as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

SHARED = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255),
    role VARCHAR(64)
);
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
    unit_cost NUMERIC(18,2), reference TEXT, created_by UUID, batch_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS app_settings (
    key VARCHAR(80) PRIMARY KEY, value TEXT,
    value_type VARCHAR(12) NOT NULL DEFAULT 'STRING', description TEXT,
    updated_by UUID, updated_by_name VARCHAR(255),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS purchase_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    request_number VARCHAR(64) UNIQUE NOT NULL,
    requested_by VARCHAR(255), department VARCHAR(255),
    category VARCHAR(64), priority VARCHAR(32),
    status VARCHAR(32) NOT NULL DEFAULT 'submitted',
    title VARCHAR(255), description TEXT, justification TEXT,
    total_estimated_cost NUMERIC(18,2),
    approved_by VARCHAR(255), approved_at TIMESTAMPTZ,
    rejection_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS purchase_request_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    request_id UUID NOT NULL REFERENCES purchase_requests(id),
    item_type VARCHAR(32) NOT NULL, item_name VARCHAR(255) NOT NULL,
    item_id UUID, specification TEXT,
    quantity NUMERIC(18,6) NOT NULL, unit VARCHAR(50),
    estimated_unit_cost NUMERIC(18,2), estimated_total NUMERIC(18,2),
    actual_unit_cost NUMERIC(18,2), actual_total NUMERIC(18,2),
    notes TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS uom VARCHAR(50);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS category VARCHAR(100);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS reorder_level NUMERIC(18,6);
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
        # Owned here: the constraints under test live on them.
        c.execute(text("DROP TABLE IF EXISTS purchase_request_items CASCADE"))
        c.execute(text("DROP TABLE IF EXISTS purchase_requests CASCADE"))
        c.commit()
        _run(c, SHARED)
        c.commit()
        _apply(c, "g2023456789f_consumables.py")
        _apply(c, "d2023456789c_approval_identity.py")
        _apply(c, "i2023456789h_replenishment.py")
        c.commit()
    seng.dispose()
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await eng.dispose()


class FakeUser:
    def __init__(self, uid, name):
        self.id = uid
        self.full_name = name
        self.username = name
        self.role = "factory_supervisor"


async def _user(db, name="Emeka"):
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name, role) "
        "VALUES (:i, :e, :n, 'factory_supervisor')"),
        {"i": str(uid), "e": f"{uid.hex[:8]}@t.local", "n": name})
    return FakeUser(uid, name)


async def _gloves(db, *, on_hand=80, reorder=100, target=500,
                  consumable=True):
    tag = uuid.uuid4().hex[:8]
    wid, rid = uuid.uuid4(), uuid.uuid4()
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, 'FACTORY')"),
        {"i": str(wid), "c": f"WH-{tag}"})
    await db.execute(text(
        """INSERT INTO raw_materials
               (id, sku, name, unit, unit_cost, is_consumable, is_active,
                purchase_unit, stock_units_per_purchase_unit,
                reorder_level, critical_level, target_level)
           VALUES (:i, :s, 'LATEX GLOVES', 'pairs', 120, :c, TRUE,
                   'box', 50, :rl, 40, :tl)"""),
        {"i": str(rid), "s": f"RM-LG-{tag}", "c": consumable,
         "rl": reorder, "tl": target})
    await db.execute(text(
        """INSERT INTO stock_levels
               (id, warehouse_id, raw_material_id, current_stock)
           VALUES (gen_random_uuid(), :w, :r, :c)"""),
        {"w": str(wid), "r": str(rid), "c": on_hand})
    return wid, rid


# ---------------------------------------------------------------------------
# A request is not stock
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_request_is_not_stock(db):
    """An approved request counted as stock makes a store look full while
    the shelves are empty."""
    wid, rid = await _gloves(db, on_hand=80)
    user = await _user(db)
    await svc.create_request(db, warehouse_id=wid, actor=user,
                             lines=[{"raw_material_id": rid, "quantity": 420}])

    level = (await db.execute(text(
        "SELECT current_stock FROM stock_levels WHERE raw_material_id = :r"),
        {"r": str(rid)})).scalar()
    assert Decimal(str(level)) == Decimal("80.000000")

    moves = (await db.execute(text(
        "SELECT count(*) FROM stock_movements WHERE raw_material_id = :r"),
        {"r": str(rid)})).scalar()
    assert moves == 0, "raising a request wrote a stock movement"


@pytest.mark.asyncio
async def test_a_request_starts_submitted_not_approved(db):
    """Asking for something is not being granted it."""
    wid, rid = await _gloves(db)
    user = await _user(db)
    out = await svc.create_request(
        db, warehouse_id=wid, actor=user,
        lines=[{"raw_material_id": rid, "quantity": 420}])
    assert out["status"] == "submitted"
    assert "waiting for approval" in out["detail"]


@pytest.mark.asyncio
async def test_the_requester_identity_is_real(db):
    """Not a free-text name from the request body."""
    wid, rid = await _gloves(db)
    user = await _user(db, "Emeka")
    out = await svc.create_request(
        db, warehouse_id=wid, actor=user,
        lines=[{"raw_material_id": rid, "quantity": 420}])
    row = (await db.execute(text(
        """SELECT requested_by, requested_by_id, source, warehouse_id
             FROM purchase_requests WHERE id = :i"""),
        {"i": out["request_id"]})).first()
    assert row[0] == "Emeka"
    assert str(row[1]) == str(user.id)
    assert row[2] == "consumables"
    assert str(row[3]) == str(wid)


# ---------------------------------------------------------------------------
# Not ordering the same thing twice
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_second_request_for_the_same_item_is_refused(db):
    """Raising another does not make them arrive sooner."""
    wid, rid = await _gloves(db)
    user = await _user(db)
    await svc.create_request(db, warehouse_id=wid, actor=user,
                             lines=[{"raw_material_id": rid, "quantity": 420}])
    with pytest.raises(HTTPException) as exc:
        await svc.create_request(
            db, warehouse_id=wid, actor=user,
            lines=[{"raw_material_id": rid, "quantity": 420}])
    assert exc.value.detail["error"] == "Already on order"
    assert exc.value.detail["on_order"] == pytest.approx(420.0)


@pytest.mark.asyncio
async def test_a_duplicate_can_be_raised_deliberately(db):
    """Occasionally the first order really has been forgotten."""
    wid, rid = await _gloves(db)
    user = await _user(db)
    await svc.create_request(db, warehouse_id=wid, actor=user,
                             lines=[{"raw_material_id": rid, "quantity": 420}])
    out = await svc.create_request(
        db, warehouse_id=wid, actor=user, allow_duplicate=True,
        lines=[{"raw_material_id": rid, "quantity": 100}])
    assert out["lines"] == 1


@pytest.mark.asyncio
async def test_a_rejected_request_is_not_on_order(db):
    """It is not coming, so it should not stop a new one."""
    wid, rid = await _gloves(db)
    user = await _user(db)
    first = await svc.create_request(
        db, warehouse_id=wid, actor=user,
        lines=[{"raw_material_id": rid, "quantity": 420}])
    await db.execute(text(
        """UPDATE purchase_requests SET status = 'rejected',
                  rejection_reason = 'Budget committed elsewhere'
            WHERE id = :i"""), {"i": first["request_id"]})

    assert await svc.on_order(db, warehouse_id=wid) == {}
    out = await svc.create_request(
        db, warehouse_id=wid, actor=user,
        lines=[{"raw_material_id": rid, "quantity": 420}])
    assert out["lines"] == 1


@pytest.mark.asyncio
async def test_suggestions_deduct_what_is_already_on_order(db):
    """Suggesting 420 when 420 are coming is how a store ends up with 840."""
    wid, rid = await _gloves(db, on_hand=80, target=500)
    user = await _user(db)

    before = await svc.suggestions(db, warehouse_id=wid)
    assert before[0]["still_to_order"] == pytest.approx(420.0)
    assert before[0]["still_to_order_purchase_units"] == pytest.approx(8.4)

    await svc.create_request(db, warehouse_id=wid, actor=user,
                             lines=[{"raw_material_id": rid, "quantity": 420}])

    after = await svc.suggestions(db, warehouse_id=wid)
    assert after[0]["on_order"] == pytest.approx(420.0)
    assert after[0]["still_to_order"] == pytest.approx(0.0)
    assert after[0]["covered"] is True


@pytest.mark.asyncio
async def test_a_partial_order_leaves_the_rest_suggested(db):
    wid, rid = await _gloves(db, on_hand=80, target=500)
    user = await _user(db)
    await svc.create_request(db, warehouse_id=wid, actor=user,
                             lines=[{"raw_material_id": rid, "quantity": 200}])
    after = await svc.suggestions(db, warehouse_id=wid)
    assert after[0]["still_to_order"] == pytest.approx(220.0)
    assert after[0]["covered"] is False


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_something_not_tracked_cannot_be_requested(db):
    """It has no thresholds, so there is nothing to judge the request
    against."""
    wid, rid = await _gloves(db, consumable=False)
    user = await _user(db)
    with pytest.raises(HTTPException) as exc:
        await svc.create_request(
            db, warehouse_id=wid, actor=user,
            lines=[{"raw_material_id": rid, "quantity": 100}])
    assert "not tracked as a factory consumable" in exc.value.detail


@pytest.mark.asyncio
async def test_an_empty_request_is_refused(db):
    wid, rid = await _gloves(db)
    user = await _user(db)
    with pytest.raises(HTTPException):
        await svc.create_request(db, warehouse_id=wid, actor=user, lines=[])


@pytest.mark.asyncio
async def test_a_zero_quantity_is_refused(db):
    wid, rid = await _gloves(db)
    user = await _user(db)
    with pytest.raises(HTTPException):
        await svc.create_request(
            db, warehouse_id=wid, actor=user,
            lines=[{"raw_material_id": rid, "quantity": 0}])


@pytest.mark.asyncio
async def test_the_database_refuses_an_unknown_source(db):
    wid, rid = await _gloves(db)
    user = await _user(db)
    out = await svc.create_request(
        db, warehouse_id=wid, actor=user,
        lines=[{"raw_material_id": rid, "quantity": 420}])
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE purchase_requests SET source = 'invented' WHERE id = :i"),
            {"i": out["request_id"]})
    assert "ck_purchase_request_source" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_request_carries_the_cost_and_the_boxes(db):
    wid, rid = await _gloves(db)
    user = await _user(db)
    out = await svc.create_request(
        db, warehouse_id=wid, actor=user,
        lines=[{"raw_material_id": rid, "quantity": 400}])
    assert out["total_estimated_cost"] == pytest.approx(48000.0)

    d = await svc.detail(db, request_id=uuid.UUID(out["request_id"]))
    assert d["lines"][0]["purchase_quantity"] == pytest.approx(8.0)
    assert d["request"]["is_open"] is True


@pytest.mark.asyncio
async def test_only_consumable_requests_are_listed(db):
    wid, rid = await _gloves(db)
    user = await _user(db)
    await svc.create_request(db, warehouse_id=wid, actor=user,
                             lines=[{"raw_material_id": rid, "quantity": 420}])
    await db.execute(text(
        """INSERT INTO purchase_requests
               (request_number, requested_by, status, source, title)
           VALUES (:n, 'Somebody', 'submitted', 'manual', 'A new forklift')"""),
        {"n": f"PR-{uuid.uuid4().hex[:8].upper()}"})

    titles = {r["request_number"] for r in await svc.listing(db)}
    assert len(titles) == 1
