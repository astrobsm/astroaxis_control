"""Approving short, issuing later, and recording what was really used.

THE TEST THAT MATTERS
=====================
`test_topping_up_deducts_only_the_shortfall` and
`test_actuals_deduct_only_the_difference`. Three places in this module could
each move the FULL quantity instead of the difference, and each would quietly
empty a store. Nothing raises; the stock just goes.

Everything else here is about a shortage no longer stopping the paperwork.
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

from app.services import production_runs as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

# Owned by this file alone.
OWNED = """
DROP TABLE IF EXISTS production_order_events CASCADE;
"""

SHARED = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255)
);
CREATE TABLE IF NOT EXISTS warehouses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(64), name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_materials (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL,
    unit VARCHAR(50), unit_cost NUMERIC(18,2) NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS boms (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id UUID NOT NULL REFERENCES products(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS bom_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    bom_id UUID NOT NULL REFERENCES boms(id),
    raw_material_id UUID NOT NULL REFERENCES raw_materials(id),
    qty_per_unit NUMERIC(18,6) NOT NULL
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
CREATE TABLE IF NOT EXISTS production_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL,
    product_id UUID NOT NULL REFERENCES products(id),
    quantity_planned NUMERIC(18,6) NOT NULL,
    quantity_produced NUMERIC(18,6),
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT',
    notes TEXT, created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS production_order_materials (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    production_order_id UUID NOT NULL REFERENCES production_orders(id),
    raw_material_id UUID NOT NULL REFERENCES raw_materials(id),
    quantity_required NUMERIC(18,6) NOT NULL,
    quantity_consumed NUMERIC(18,6),
    warehouse_id UUID
);
CREATE TABLE IF NOT EXISTS app_settings (
    key VARCHAR(80) PRIMARY KEY, value TEXT,
    value_type VARCHAR(12) NOT NULL DEFAULT 'STRING', description TEXT,
    updated_by UUID, updated_by_name VARCHAR(255),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS code VARCHAR(64);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS unit VARCHAR(50);
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS reserved_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
-- apply_stock_movement creates a missing stock_levels row itself and names
-- these columns. Another suite owns this table and builds it without them,
-- so they are added additively rather than by dropping somebody else's table.
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS min_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS max_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS updated_at
    TIMESTAMPTZ NOT NULL DEFAULT NOW();
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS batch_id UUID;
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS unit_cost NUMERIC(18,2);
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS created_by UUID;
-- apply_stock_movement creates a missing level row with ON CONFLICT, which
-- needs these partial unique indexes to target. Without them Postgres
-- refuses the statement outright: "no unique or exclusion constraint
-- matching the ON CONFLICT specification". Copied from production.
CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_levels_wh_raw_material
    ON stock_levels (warehouse_id, raw_material_id)
 WHERE raw_material_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_levels_wh_product
    ON stock_levels (warehouse_id, product_id)
 WHERE product_id IS NOT NULL;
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
        _run(c, OWNED)
        _run(c, SHARED)
        c.commit()
        # approve() now opens an order first, and opening one issues a
        # batch, so the batch tables have to exist here as well.
        for t in ("batch_status_events", "product_batches"):
            c.execute(text(f"DROP TABLE IF EXISTS {t} CASCADE"))
        c.commit()
        _apply(c, "b7890123456a_product_batches.py")
        _apply(c, "z1023456789y_production_actuals.py")
        _apply(c, "a2023456789z_production_output.py")
        _apply(c, "b2023456789a_status_case.py")
        c.commit()
    seng.dispose()
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await eng.dispose()


class FakeUser:
    def __init__(self, uid, name="Production Manager"):
        self.id = uid
        self.full_name = name
        self.username = "prod"


async def _user(db):
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name) VALUES (:i, :e, :n)"),
        {"i": str(uid), "e": f"{uid.hex[:8]}@t.local", "n": "Production Manager"})
    return FakeUser(uid)


async def _setup(db, *, stock):
    """One product, two materials, a store holding `stock`."""
    tag = uuid.uuid4().hex[:8]
    pid, bid, wid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, :n)"),
        {"i": str(pid), "s": f"SKU-{tag}", "n": "Hera Wound Gel"})
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, :n)"),
        {"i": str(wid), "c": f"WH-{tag}", "n": "Main Store"})
    await db.execute(text(
        "INSERT INTO boms (id, product_id) VALUES (:i, :p)"),
        {"i": str(bid), "p": str(pid)})

    mats = [("Liquid Paraffin", "KG", 3000, Decimal("1.5")),
            ("Pure Honey", "kg", 7000, Decimal("0.15"))]
    ids = []
    for i, (name, unit, cost, qpu) in enumerate(mats):
        rid = uuid.uuid4()
        ids.append(rid)
        await db.execute(text(
            """INSERT INTO raw_materials (id, sku, name, unit, unit_cost)
               VALUES (:i, :s, :n, :u, :c)"""),
            {"i": str(rid), "s": f"RM-{tag}-{i}", "n": name, "u": unit,
             "c": cost})
        await db.execute(text(
            """INSERT INTO bom_lines (id, bom_id, raw_material_id, qty_per_unit)
               VALUES (gen_random_uuid(), :b, :r, :q)"""),
            {"b": str(bid), "r": str(rid), "q": float(qpu)})
        await db.execute(text(
            """INSERT INTO stock_levels
                   (id, warehouse_id, raw_material_id, current_stock,
                    reserved_stock)
               VALUES (gen_random_uuid(), :w, :r, :c, 0)"""),
            {"w": str(wid), "r": str(rid), "c": stock[i]})
    return pid, wid, ids


async def _stock(db, wid, rid) -> Decimal:
    return Decimal(str((await db.execute(text(
        "SELECT current_stock FROM stock_levels "
        " WHERE warehouse_id = :w AND raw_material_id = :r"),
        {"w": str(wid), "r": str(rid)})).scalar()))


# ---------------------------------------------------------------------------
# Approving with enough stock
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_full_run_issues_everything(db):
    pid, wid, ids = await _setup(db, stock=[200, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)
    assert r["approved_with_shortage"] is False
    assert r["shortages"] == []
    assert await _stock(db, wid, ids[0]) == Decimal("50.000000")   # 200 - 150
    assert await _stock(db, wid, ids[1]) == Decimal("35.000000")   # 50 - 15

    deducted_at = (await db.execute(text(
        "SELECT materials_deducted_at FROM production_orders WHERE id = :i"),
        {"i": r["production_order_id"]})).scalar()
    assert deducted_at is not None


# ---------------------------------------------------------------------------
# Approving short
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_short_run_is_refused_without_a_reason(db):
    """Refusing is not the point -- asking why is."""
    pid, wid, _ = await _setup(db, stock=[10, 50])
    user = await _user(db)
    with pytest.raises(HTTPException) as exc:
        await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)
    assert exc.value.status_code == 400
    assert exc.value.detail["needs_reason"] is True
    assert exc.value.detail["shortages"][0]["shortage"] == pytest.approx(140.0)


@pytest.mark.asyncio
async def test_a_short_run_is_approved_with_a_reason(db):
    """What the store has is issued; the rest is owed, not lost."""
    pid, wid, ids = await _setup(db, stock=[10, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100, warehouse_id=wid,
                          actor=user, reason="Paraffin drum arrives Thursday")
    assert r["approved_with_shortage"] is True

    # Everything available went out...
    assert await _stock(db, wid, ids[0]) == Decimal("0.000000")
    assert await _stock(db, wid, ids[1]) == Decimal("35.000000")

    # ...and the rest is recorded as owed.
    owed = (await db.execute(text(
        """SELECT quantity_required - deducted_quantity
             FROM production_order_materials
            WHERE production_order_id = :o AND raw_material_id = :r"""),
        {"o": r["production_order_id"], "r": str(ids[0])})).scalar()
    assert Decimal(str(owed)) == Decimal("140.000000")

    deducted_at = (await db.execute(text(
        "SELECT materials_deducted_at FROM production_orders WHERE id = :i"),
        {"i": r["production_order_id"]})).scalar()
    assert deducted_at is None, "a short run must not look fully issued"


@pytest.mark.asyncio
async def test_a_short_reason_must_be_meaningful(db):
    pid, wid, _ = await _setup(db, stock=[10, 50])
    user = await _user(db)
    with pytest.raises(HTTPException):
        await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user, reason="ok")


@pytest.mark.asyncio
async def test_the_reason_is_kept_against_the_run(db):
    pid, wid, _ = await _setup(db, stock=[10, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100, warehouse_id=wid,
                          actor=user, reason="Paraffin drum arrives Thursday")
    row = (await db.execute(text(
        """SELECT approval_reason, approved_by_name, approved_with_shortage
             FROM production_orders WHERE id = :i"""),
        {"i": r["production_order_id"]})).first()
    assert row[0] == "Paraffin drum arrives Thursday"
    assert row[1] == "Production Manager"
    assert row[2] is True


# ---------------------------------------------------------------------------
# Issuing the rest -- the arithmetic that matters
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_topping_up_deducts_only_the_shortfall(db):
    """The whole point. Re-deducting the requirement would empty the store."""
    pid, wid, ids = await _setup(db, stock=[10, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100, warehouse_id=wid,
                          actor=user, reason="Paraffin drum arrives Thursday")
    assert await _stock(db, wid, ids[0]) == Decimal("0.000000")

    # The drum arrives: 200kg, against 140kg owed.
    await db.execute(text(
        """UPDATE stock_levels SET current_stock = 200
            WHERE warehouse_id = :w AND raw_material_id = :r"""),
        {"w": str(wid), "r": str(ids[0])})

    out = await svc.top_up(db, order_id=r["production_order_id"], actor=user)
    assert out["fully_issued"] is True

    # 200 - 140 = 60. Deducting the full 150 would have left 50.
    assert await _stock(db, wid, ids[0]) == Decimal("60.000000"), \
        "top-up moved the requirement instead of the shortfall"


@pytest.mark.asyncio
async def test_topping_up_takes_what_arrived_and_still_owes_the_rest(db):
    pid, wid, ids = await _setup(db, stock=[10, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100, warehouse_id=wid,
                          actor=user, reason="Partial delivery expected")

    await db.execute(text(
        """UPDATE stock_levels SET current_stock = 40
            WHERE warehouse_id = :w AND raw_material_id = :r"""),
        {"w": str(wid), "r": str(ids[0])})

    out = await svc.top_up(db, order_id=r["production_order_id"], actor=user)
    assert out["fully_issued"] is False
    assert await _stock(db, wid, ids[0]) == Decimal("0.000000")
    assert out["still_owed"][0]["quantity"] == pytest.approx(100.0)


@pytest.mark.asyncio
async def test_topping_up_twice_does_nothing_the_second_time(db):
    pid, wid, ids = await _setup(db, stock=[200, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)
    before = await _stock(db, wid, ids[0])
    out = await svc.top_up(db, order_id=r["production_order_id"], actor=user)
    assert out["issued"] == []
    assert await _stock(db, wid, ids[0]) == before


@pytest.mark.asyncio
async def test_outstanding_lists_only_what_is_owed(db):
    pid, wid, ids = await _setup(db, stock=[10, 50])
    user = await _user(db)
    await svc.approve(db, product_id=pid, quantity=100, warehouse_id=wid,
                      actor=user, reason="Paraffin drum arrives Thursday")
    rows = await svc.outstanding(db)
    assert len(rows) == 1
    assert rows[0]["approval_reason"] == "Paraffin drum arrives Thursday"
    owed = {o["material"]: o for o in rows[0]["owed"]}
    assert "Liquid Paraffin" in owed
    assert "Pure Honey" not in owed, "a fully issued material is not owed"
    assert rows[0]["fully_issuable"] is False


# ---------------------------------------------------------------------------
# Actuals -- the other place a double deduction could hide
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_actuals_deduct_only_the_difference(db):
    """162 used against 150 issued moves 12, not 162."""
    pid, wid, ids = await _setup(db, stock=[200, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)
    assert await _stock(db, wid, ids[0]) == Decimal("50.000000")

    out = await svc.record_actuals(
        db, order_id=r["production_order_id"],
        actuals={str(ids[0]): 162}, actor=user)

    assert await _stock(db, wid, ids[0]) == Decimal("38.000000"), \
        "recording actuals deducted the actual in full"
    v = out["variances"][0]
    assert v["planned"] == pytest.approx(150.0)
    assert v["actual"] == pytest.approx(162.0)
    assert v["variance"] == pytest.approx(12.0)


@pytest.mark.asyncio
async def test_using_less_returns_the_remainder(db):
    """A run that keeps the difference is how a store grows a surplus."""
    pid, wid, ids = await _setup(db, stock=[200, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)

    await svc.record_actuals(db, order_id=r["production_order_id"],
                             actuals={str(ids[0]): 145}, actor=user)
    assert await _stock(db, wid, ids[0]) == Decimal("55.000000")


@pytest.mark.asyncio
async def test_recording_actuals_twice_is_not_a_double_deduction(db):
    pid, wid, ids = await _setup(db, stock=[200, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)
    await svc.record_actuals(db, order_id=r["production_order_id"],
                             actuals={str(ids[0]): 162}, actor=user)
    await svc.record_actuals(db, order_id=r["production_order_id"],
                             actuals={str(ids[0]): 162}, actor=user)
    assert await _stock(db, wid, ids[0]) == Decimal("38.000000"), \
        "the second entry deducted again"


@pytest.mark.asyncio
async def test_actuals_after_a_short_approval_settle_the_balance(db):
    """The two mechanisms must compose: short issue, then actual usage."""
    pid, wid, ids = await _setup(db, stock=[10, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100, warehouse_id=wid,
                          actor=user, reason="Paraffin drum arrives Thursday")
    # 10 issued, 140 owed. The drum lands.
    await db.execute(text(
        """UPDATE stock_levels SET current_stock = 200
            WHERE warehouse_id = :w AND raw_material_id = :r"""),
        {"w": str(wid), "r": str(ids[0])})
    await svc.top_up(db, order_id=r["production_order_id"], actor=user)
    assert await _stock(db, wid, ids[0]) == Decimal("60.000000")

    # The batch actually took 155, against 150 issued.
    await svc.record_actuals(db, order_id=r["production_order_id"],
                             actuals={str(ids[0]): 155}, actor=user)
    assert await _stock(db, wid, ids[0]) == Decimal("55.000000")


@pytest.mark.asyncio
async def test_a_material_not_on_the_run_is_refused(db):
    pid, wid, _ = await _setup(db, stock=[200, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)
    with pytest.raises(HTTPException) as exc:
        await svc.record_actuals(db, order_id=r["production_order_id"],
                                 actuals={str(uuid.uuid4()): 5}, actor=user)
    assert "not on this run" in exc.value.detail


@pytest.mark.asyncio
async def test_a_negative_actual_is_refused(db):
    pid, wid, ids = await _setup(db, stock=[200, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)
    with pytest.raises(HTTPException):
        await svc.record_actuals(db, order_id=r["production_order_id"],
                                 actuals={str(ids[0]): -5}, actor=user)


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_bom_is_snapshotted_at_approval(db):
    """A recipe corrected next month must not rewrite last month's run."""
    pid, wid, ids = await _setup(db, stock=[200, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)

    await db.execute(text(
        "UPDATE bom_lines SET qty_per_unit = 99 WHERE raw_material_id = :r"),
        {"r": str(ids[0])})
    await db.execute(text("UPDATE raw_materials SET unit_cost = 1 WHERE id = :r"),
                     {"r": str(ids[0])})

    d = await svc.detail(db, order_id=r["production_order_id"])
    line = next(m for m in d["materials"] if m["material"] == "Liquid Paraffin")
    assert float(line["qty_per_unit"]) == pytest.approx(1.5)
    assert float(line["unit_cost"]) == pytest.approx(3000.0)


@pytest.mark.asyncio
async def test_the_event_trail_cannot_be_deleted(db):
    pid, wid, _ = await _setup(db, stock=[10, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100, warehouse_id=wid,
                          actor=user, reason="Paraffin drum arrives Thursday")
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "DELETE FROM production_order_events WHERE production_order_id = :o"),
            {"o": r["production_order_id"]})
    assert "append-only" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_approving_short_is_recorded_as_its_own_event(db):
    pid, wid, _ = await _setup(db, stock=[10, 50])
    user = await _user(db)
    r = await svc.approve(db, product_id=pid, quantity=100, warehouse_id=wid,
                          actor=user, reason="Paraffin drum arrives Thursday")
    events = [e[0] for e in (await db.execute(text(
        "SELECT event FROM production_order_events "
        " WHERE production_order_id = :o ORDER BY created_at"),
        {"o": r["production_order_id"]})).all()]
    assert "APPROVED_SHORT" in events
    assert "APPROVED" not in events, \
        "a short approval must not read as an ordinary one"


@pytest.mark.asyncio
async def test_reserved_stock_is_not_available_to_a_run(db):
    pid, wid, ids = await _setup(db, stock=[200, 50])
    await db.execute(text(
        """UPDATE stock_levels SET reserved_stock = 195
            WHERE warehouse_id = :w AND raw_material_id = :r"""),
        {"w": str(wid), "r": str(ids[0])})
    user = await _user(db)
    with pytest.raises(HTTPException) as exc:
        await svc.approve(db, product_id=pid, quantity=100,
                          warehouse_id=wid, actor=user)
    assert exc.value.detail["shortages"][0]["available"] == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_a_product_without_a_bom_cannot_be_approved(db):
    tag = uuid.uuid4().hex[:8]
    pid, wid = uuid.uuid4(), uuid.uuid4()
    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, :n)"),
        {"i": str(pid), "s": f"SKU-{tag}", "n": "No Recipe"})
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, :n)"),
        {"i": str(wid), "c": f"WH-{tag}", "n": "Main Store"})
    user = await _user(db)
    with pytest.raises(HTTPException) as exc:
        await svc.approve(db, product_id=pid, quantity=10,
                          warehouse_id=wid, actor=user)
    assert exc.value.status_code == 404
