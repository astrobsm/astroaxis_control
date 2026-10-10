"""The order lifecycle: created, approved, then reporting what came out.

THE TESTS THAT MATTER
=====================
`test_damaged_output_never_becomes_stock` -- damage that lands in
stock_levels is damage somebody can sell.

`test_output_cannot_be_recorded_twice` -- the second entry would put the
same cartons on the shelf again.

`test_efficiency_and_loss_answer_different_questions` -- 90 good of 100
planned with no damage is 90% efficient and 0% lost. Collapsing the two
hides where the missing 10 went.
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
CREATE TABLE IF NOT EXISTS damaged_stock (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID NOT NULL, product_id UUID, raw_material_id UUID,
    quantity NUMERIC(18,6) NOT NULL, damage_type VARCHAR(100) NOT NULL,
    damage_reason TEXT, damage_date DATE NOT NULL DEFAULT CURRENT_DATE,
    reported_by UUID, disposal_status VARCHAR(50) NOT NULL DEFAULT 'PENDING',
    disposal_date DATE, notes TEXT,
    created_at TIMESTAMP DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS production_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL,
    product_id UUID NOT NULL REFERENCES products(id),
    quantity_planned NUMERIC(18,6) NOT NULL,
    quantity_produced NUMERIC(18,6),
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT',
    actual_end_date TIMESTAMPTZ,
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
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS min_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS max_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS updated_at
    TIMESTAMPTZ NOT NULL DEFAULT NOW();
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS batch_id UUID;
ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS actual_end_date
    TIMESTAMPTZ;
CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_levels_wh_raw_material
    ON stock_levels (warehouse_id, raw_material_id)
 WHERE raw_material_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_levels_wh_product
    ON stock_levels (warehouse_id, product_id)
 WHERE product_id IS NOT NULL;
"""

OWNED = """
DROP TABLE IF EXISTS production_order_events CASCADE;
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
        # product_batches and its guard trigger come from the batches
        # migration; the order lifecycle depends on both.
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
    def __init__(self, uid):
        self.id = uid
        self.full_name = "Production Manager"
        self.username = "prod"


async def _user(db):
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name) VALUES (:i, :e, :n)"),
        {"i": str(uid), "e": f"{uid.hex[:8]}@t.local", "n": "Production Manager"})
    return FakeUser(uid)


async def _setup(db, *, stock=(500, 100)):
    tag = uuid.uuid4().hex[:8]
    pid, bid, wid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, :n)"),
        {"i": str(pid), "s": f"HWG-{tag}", "n": "Hera Wound Gel"})
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, :n)"),
        {"i": str(wid), "c": f"WH-{tag}", "n": "Factory Warehouse"})
    await db.execute(text(
        "INSERT INTO boms (id, product_id) VALUES (:i, :p)"),
        {"i": str(bid), "p": str(pid)})
    ids = []
    for i, (name, unit, cost, qpu) in enumerate(
            [("Liquid Paraffin", "KG", 3000, 1.5),
             ("Pure Honey", "kg", 7000, 0.15)]):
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
            {"b": str(bid), "r": str(rid), "q": qpu})
        await db.execute(text(
            """INSERT INTO stock_levels
                   (id, warehouse_id, raw_material_id, current_stock)
               VALUES (gen_random_uuid(), :w, :r, :c)"""),
            {"w": str(wid), "r": str(rid), "c": stock[i]})
    return pid, wid, ids


async def _product_stock(db, wid, pid) -> Decimal:
    v = (await db.execute(text(
        "SELECT current_stock FROM stock_levels "
        " WHERE warehouse_id = :w AND product_id = :p"),
        {"w": str(wid), "p": str(pid)})).scalar()
    return Decimal(str(v or 0))


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_creating_an_order_moves_no_stock(db):
    """A DRAFT is paperwork. Nothing leaves the store until it is approved."""
    pid, wid, ids = await _setup(db)
    user = await _user(db)
    before = (await db.execute(text(
        "SELECT current_stock FROM stock_levels WHERE raw_material_id = :r"),
        {"r": str(ids[0])})).scalar()

    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    assert r["status"] == "draft"
    after = (await db.execute(text(
        "SELECT current_stock FROM stock_levels WHERE raw_material_id = :r"),
        {"r": str(ids[0])})).scalar()
    assert after == before, "creating a draft took stock"


@pytest.mark.asyncio
async def test_a_batch_number_is_issued_at_creation(db):
    """It goes on the paperwork the operator carries, so it exists up front."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    assert r["batch_number"]
    assert r["batch_number"].endswith("-01")

    batch = (await db.execute(text(
        """SELECT origin, origin_reference, status FROM product_batches
            WHERE batch_number = :n"""), {"n": r["batch_number"]})).first()
    assert batch[0] == "PRODUCTION"
    assert batch[1] == r["order_number"]
    assert batch[2] == "AVAILABLE"


@pytest.mark.asyncio
async def test_batch_numbers_do_not_collide_on_the_same_day(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    a = await svc.create_order(db, product_id=pid, quantity=10,
                               warehouse_id=wid, actor=user)
    b = await svc.create_order(db, product_id=pid, quantity=10,
                               warehouse_id=wid, actor=user)
    assert a["batch_number"] != b["batch_number"]
    assert b["batch_number"].endswith("-02")


@pytest.mark.asyncio
async def test_the_requirement_sheet_survives_a_bom_correction(db):
    """A sheet printed last week must still say what it said."""
    pid, wid, ids = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)

    await db.execute(text(
        "UPDATE bom_lines SET qty_per_unit = 99 WHERE raw_material_id = :r"),
        {"r": str(ids[0])})

    sheet = await svc.requirements_sheet(
        db, order_id=uuid.UUID(r["production_order_id"]))
    paraffin = next(x for x in sheet["requirements"]
                    if x["raw_material_name"] == "Liquid Paraffin")
    assert paraffin["required_quantity"] == pytest.approx(150.0)
    assert sheet["order_number"] == r["order_number"]
    assert sheet["batch_number"] == r["batch_number"]


# ---------------------------------------------------------------------------
# Approving an existing order
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_approving_a_draft_issues_the_materials(db):
    pid, wid, ids = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    out = await svc.approve_order(
        db, order_id=uuid.UUID(r["production_order_id"]), actor=user)
    assert out["approved_with_shortage"] is False
    left = (await db.execute(text(
        "SELECT current_stock FROM stock_levels WHERE raw_material_id = :r"),
        {"r": str(ids[0])})).scalar()
    assert Decimal(str(left)) == Decimal("350.000000")


@pytest.mark.asyncio
async def test_an_order_cannot_be_approved_twice(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)
    with pytest.raises(HTTPException) as exc:
        await svc.approve_order(db, order_id=oid, actor=user)
    assert "already" in str(exc.value.detail)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_good_output_becomes_product_stock_against_the_batch(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)

    await svc.record_output(db, order_id=oid, quantity_good=96,
                            quantity_damaged=0, actor=user)

    assert await _product_stock(db, wid, pid) == Decimal("96.000000")

    batch_on_movement = (await db.execute(text(
        """SELECT batch_id FROM stock_movements
            WHERE product_id = :p AND movement_type = 'PRODUCTION_IN'"""),
        {"p": str(pid)})).scalar()
    assert batch_on_movement is not None, \
        "finished goods with no batch cannot be recalled"


@pytest.mark.asyncio
async def test_damaged_output_never_becomes_stock(db):
    """Damage that lands in stock_levels is damage somebody can sell."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)

    await svc.record_output(db, order_id=oid, quantity_good=90,
                            quantity_damaged=6,
                            damage_reason="Tubes split during sealing",
                            actor=user)

    assert await _product_stock(db, wid, pid) == Decimal("90.000000"), \
        "damaged units were added to sellable stock"

    row = (await db.execute(text(
        """SELECT quantity, damage_type, damage_reason FROM damaged_stock
            WHERE product_id = :p"""), {"p": str(pid)})).first()
    assert Decimal(str(row[0])) == Decimal("6.000000")
    assert row[1] == "PRODUCTION_LOSS"
    assert "split" in row[2]


@pytest.mark.asyncio
async def test_damage_without_a_reason_is_refused(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)
    with pytest.raises(HTTPException) as exc:
        await svc.record_output(db, order_id=oid, quantity_good=90,
                                quantity_damaged=6, actor=user)
    assert "reason" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_output_cannot_be_recorded_twice(db):
    """The second entry would put the same cartons on the shelf again."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)
    await svc.record_output(db, order_id=oid, quantity_good=96, actor=user)

    with pytest.raises(HTTPException) as exc:
        await svc.record_output(db, order_id=oid, quantity_good=96, actor=user)
    assert "already been recorded" in str(exc.value.detail)
    assert await _product_stock(db, wid, pid) == Decimal("96.000000")


# ---------------------------------------------------------------------------
# Efficiency and loss
# ---------------------------------------------------------------------------

def test_efficiency_and_loss_answer_different_questions():
    """90 good of 100 planned with no damage: 90% efficient, 0% lost.

    Collapsing the two would hide where the missing 10 went.
    """
    clean = svc.performance(100, 90, 0)
    assert clean["yield_efficiency_pct"] == pytest.approx(90.0)
    assert clean["loss_percentage_pct"] == pytest.approx(0.0)
    assert clean["shortfall"] == pytest.approx(10.0)

    spoiled = svc.performance(100, 90, 10)
    assert spoiled["yield_efficiency_pct"] == pytest.approx(90.0)
    assert spoiled["loss_percentage_pct"] == pytest.approx(10.0)
    assert spoiled["shortfall"] == pytest.approx(0.0)


def test_performance_of_a_run_that_made_nothing():
    """No division by zero, and no pretending 0/0 is 100%."""
    p = svc.performance(100, 0, 0)
    assert p["yield_efficiency_pct"] == pytest.approx(0.0)
    assert p["loss_percentage_pct"] is None


def test_overproduction_reads_above_100_percent():
    p = svc.performance(100, 104, 0)
    assert p["yield_efficiency_pct"] == pytest.approx(104.0)
    assert p["shortfall"] == pytest.approx(-4.0)


@pytest.mark.asyncio
async def test_performance_is_computed_on_read_not_stored(db):
    """Correcting a damage figure must correct the percentages with it."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)
    await svc.record_output(db, order_id=oid, quantity_good=90,
                            quantity_damaged=10,
                            damage_reason="Sealing fault", actor=user)

    rows = await svc.list_orders(db, status="COMPLETED")
    mine = next(x for x in rows if x["id"] == str(oid))
    assert mine["performance"]["loss_percentage_pct"] == pytest.approx(10.0)

    # Somebody corrects the damage figure directly.
    await db.execute(text(
        "UPDATE production_orders SET quantity_damaged = 4 WHERE id = :i"),
        {"i": str(oid)})
    rows = await svc.list_orders(db, status="COMPLETED")
    mine = next(x for x in rows if x["id"] == str(oid))
    assert mine["performance"]["loss_percentage_pct"] == pytest.approx(
        4 / 94 * 100), "a stored percentage would still read 10%"


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_orders_are_listed_with_what_can_be_done_next(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    draft = await svc.create_order(db, product_id=pid, quantity=10,
                                   warehouse_id=wid, actor=user)
    approved = await svc.create_order(db, product_id=pid, quantity=20,
                                      warehouse_id=wid, actor=user)
    await svc.approve_order(
        db, order_id=uuid.UUID(approved["production_order_id"]), actor=user)

    rows = {x["order_number"]: x for x in await svc.list_orders(db)}
    assert rows[draft["order_number"]]["can_approve"] is True
    assert rows[draft["order_number"]]["can_record_output"] is False
    assert rows[approved["order_number"]]["can_approve"] is False
    assert rows[approved["order_number"]]["can_record_output"] is True


@pytest.mark.asyncio
async def test_the_list_can_be_filtered_by_status(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    await svc.create_order(db, product_id=pid, quantity=10,
                           warehouse_id=wid, actor=user)
    drafts = await svc.list_orders(db, status="DRAFT")
    assert drafts and all(x["status"] == "draft" for x in drafts)


# ---------------------------------------------------------------------------
# Status case -- a regression this module caused once already
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_old_module_can_still_write_its_own_statuses(db):
    """The production module writes lower case and compares on it literally.

    An earlier migration upper-cased the column and added a CHECK that only
    allowed upper case, which refused every new order the older module tried
    to create. The new module does not get to rename the vocabulary of the
    one it joined.
    """
    pid, wid, _ = await _setup(db)
    for status in ("planned", "in_progress", "completed", "cancelled"):
        await db.execute(text(
            """INSERT INTO production_orders
                   (id, order_number, product_id, quantity_planned, status)
               VALUES (gen_random_uuid(), :n, :p, 10, :s)"""),
            {"n": f"LEGACY-{status}-{uuid.uuid4().hex[:6]}", "p": str(pid),
             "s": status})


@pytest.mark.asyncio
async def test_status_is_stored_lower_case_whatever_is_sent(db):
    """A trigger normalises on write, so one spelling reaches the column."""
    pid, wid, _ = await _setup(db)
    number = f"CASE-{uuid.uuid4().hex[:6]}"
    await db.execute(text(
        """INSERT INTO production_orders
               (id, order_number, product_id, quantity_planned, status)
           VALUES (gen_random_uuid(), :n, :p, 10, 'IN_PROGRESS')"""),
        {"n": number, "p": str(pid)})
    stored = (await db.execute(text(
        "SELECT status FROM production_orders WHERE order_number = :n"),
        {"n": number})).scalar()
    assert stored == "in_progress", "an upper-case status reached the column"


@pytest.mark.asyncio
async def test_a_nonsense_status_is_still_refused(db):
    pid, wid, _ = await _setup(db)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            """INSERT INTO production_orders
                   (id, order_number, product_id, quantity_planned, status)
               VALUES (gen_random_uuid(), :n, :p, 10, 'nonsense')"""),
            {"n": f"BAD-{uuid.uuid4().hex[:6]}", "p": str(pid)})
    assert "ck_production_status" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_orders_the_new_flow_creates_are_lower_case_too(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=10,
                               warehouse_id=wid, actor=user)
    stored = (await db.execute(text(
        "SELECT status FROM production_orders WHERE id = :i"),
        {"i": r["production_order_id"]})).scalar()
    assert stored == "draft"

    await svc.approve_order(db, order_id=uuid.UUID(r["production_order_id"]),
                            actor=user)
    stored = (await db.execute(text(
        "SELECT status FROM production_orders WHERE id = :i"),
        {"i": r["production_order_id"]})).scalar()
    assert stored == "approved"


@pytest.mark.asyncio
async def test_output_can_be_recorded_on_an_order_the_old_module_made(db):
    """Orders from the older module sit at 'planned' and are never approved
    through this service. Refusing them would mean every order made the old
    way could never report what it produced."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    number = f"PO-{uuid.uuid4().hex[:8].upper()}"
    oid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO production_orders
               (id, order_number, product_id, quantity_planned, status,
                warehouse_id, output_warehouse_id)
           VALUES (:i, :n, :p, 100, 'planned', :w, :w)"""),
        {"i": str(oid), "n": number, "p": str(pid), "w": str(wid)})

    out = await svc.record_output(db, order_id=oid, quantity_good=95,
                                  quantity_damaged=5,
                                  damage_reason="Sealing fault", actor=user)
    assert await _product_stock(db, wid, pid) == Decimal("95.000000")
    assert out["performance"]["yield_efficiency_pct"] == pytest.approx(95.0)
    # Nothing was ever issued against it, so the books do not balance and the
    # result says so rather than leaving it to a stock count.
    assert out["materials_untouched"] is True
    assert "NOT been reduced" in out["warning"]


@pytest.mark.asyncio
async def test_a_run_that_issued_materials_carries_no_warning(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)
    out = await svc.record_output(db, order_id=oid, quantity_good=98,
                                  actor=user)
    assert out["materials_untouched"] is False
    assert out["warning"] is None


@pytest.mark.asyncio
async def test_a_draft_still_has_to_be_approved_first(db):
    """'draft' is this module's own state and has an Approve button beside it."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    with pytest.raises(HTTPException) as exc:
        await svc.record_output(
            db, order_id=uuid.UUID(r["production_order_id"]),
            quantity_good=96, actor=user)
    assert "draft" in str(exc.value.detail)


# ---------------------------------------------------------------------------
# Every run leaves with a batch
# ---------------------------------------------------------------------------

async def _legacy_order(db, pid, wid, qty=100):
    """An order shaped the way the older production module makes them."""
    oid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO production_orders
               (id, order_number, product_id, quantity_planned, status,
                warehouse_id, output_warehouse_id)
           VALUES (:i, :n, :p, :q, 'planned', :w, :w)"""),
        {"i": str(oid), "n": f"PO-{uuid.uuid4().hex[:8].upper()}",
         "p": str(pid), "q": qty, "w": str(wid)})
    return oid


@pytest.mark.asyncio
async def test_an_order_with_no_batch_gets_one_at_output(db):
    """Finished goods with no batch cannot be recalled."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    oid = await _legacy_order(db, pid, wid)

    out = await svc.record_output(db, order_id=oid, quantity_good=95,
                                  actor=user)
    assert out["batch_number"], "no batch was issued"

    stored = (await db.execute(text(
        "SELECT batch_id, batch_number FROM production_orders WHERE id = :i"),
        {"i": str(oid)})).first()
    assert stored[0] is not None
    assert stored[1] == out["batch_number"]

    on_movement = (await db.execute(text(
        """SELECT batch_id FROM stock_movements
            WHERE product_id = :p AND movement_type = 'PRODUCTION_IN'"""),
        {"p": str(pid)})).scalar()
    assert str(on_movement) == str(stored[0])


@pytest.mark.asyncio
async def test_an_operators_own_batch_number_is_kept(db):
    """If the number is already printed on the cartons, that is the number."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    oid = await _legacy_order(db, pid, wid)

    out = await svc.record_output(db, order_id=oid, quantity_good=95,
                                  batch_number="HAND-WRITTEN-001", actor=user)
    assert out["batch_number"] == "HAND-WRITTEN-001"
    stored = (await db.execute(text(
        "SELECT batch_number FROM production_orders WHERE id = :i"),
        {"i": str(oid)})).scalar()
    assert stored == "HAND-WRITTEN-001"


@pytest.mark.asyncio
async def test_an_existing_batch_is_not_replaced(db):
    """A run opened the new way already has its number on the paperwork."""
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)

    out = await svc.record_output(db, order_id=oid, quantity_good=95,
                                  batch_number="IGNORE-ME", actor=user)
    assert out["batch_number"] == r["batch_number"]


@pytest.mark.asyncio
async def test_the_issued_batch_records_what_it_produced(db):
    pid, wid, _ = await _setup(db)
    user = await _user(db)
    oid = await _legacy_order(db, pid, wid)
    out = await svc.record_output(db, order_id=oid, quantity_good=95,
                                  actor=user)
    made = (await db.execute(text(
        """SELECT quantity_produced, origin, origin_reference
             FROM product_batches WHERE batch_number = :n"""),
        {"n": out["batch_number"]})).first()
    assert Decimal(str(made[0])) == Decimal("95.000000")
    assert made[1] == "PRODUCTION"


@pytest.mark.asyncio
async def test_actual_material_usage_can_be_recorded_on_a_legacy_order(db):
    """The form for this was previously unreachable: it lived on a screen
    that only listed runs still owed materials, so a fully issued run -- or
    an order from the older module -- could never report what it used."""
    pid, wid, ids = await _setup(db)
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)

    out = await svc.record_actuals(db, order_id=oid,
                                   actuals={str(ids[0]): 162}, actor=user)
    v = out["variances"][0]
    assert v["planned"] == pytest.approx(150.0)
    assert v["actual"] == pytest.approx(162.0)
    assert v["variance"] == pytest.approx(12.0)


# ---------------------------------------------------------------------------
# Recording usage IS the approval, when nothing was issued first
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_recording_usage_first_deducts_and_approves(db):
    """The way a small plant actually works: run the batch, then write it up.

    No separate approval step is needed, because `actual - already issued` is
    the whole quantity when nothing has been issued.
    """
    pid, wid, ids = await _setup(db, stock=(500, 100))
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])

    before = (await db.execute(text(
        "SELECT current_stock FROM stock_levels WHERE raw_material_id = :r"),
        {"r": str(ids[0])})).scalar()

    out = await svc.record_actuals(db, order_id=oid,
                                   actuals={str(ids[0]): 162}, actor=user)
    assert out["approved_now"] is True
    assert "deducted" in out["detail"]

    after = (await db.execute(text(
        "SELECT current_stock FROM stock_levels WHERE raw_material_id = :r"),
        {"r": str(ids[0])})).scalar()
    assert Decimal(str(before)) - Decimal(str(after)) == Decimal("162.000000")

    row = (await db.execute(text(
        """SELECT status, approved_at, approved_by_name
             FROM production_orders WHERE id = :i"""),
        {"i": str(oid)})).first()
    assert row[0] == "approved", "the run is not finished until output is known"
    assert row[1] is not None
    assert row[2] == "Production Manager"


@pytest.mark.asyncio
async def test_output_can_still_be_recorded_after_usage(db):
    """record_actuals used to set status='completed', which locked output out.

    Recording what went IN does not mean the cartons have been counted.
    """
    pid, wid, ids = await _setup(db, stock=(500, 100))
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])

    await svc.record_actuals(db, order_id=oid, actuals={str(ids[0]): 155},
                             actor=user)
    out = await svc.record_output(db, order_id=oid, quantity_good=97,
                                  quantity_damaged=3,
                                  damage_reason="Sealing fault", actor=user)
    assert out["performance"]["yield_efficiency_pct"] == pytest.approx(97.0)
    assert await _product_stock(db, wid, pid) == Decimal("97.000000")

    status = (await db.execute(text(
        "SELECT status FROM production_orders WHERE id = :i"),
        {"i": str(oid)})).scalar()
    assert status == "completed"


@pytest.mark.asyncio
async def test_approving_first_then_usage_does_not_double_deduct(db):
    """The other route still behaves: issue the recipe, reconcile after."""
    pid, wid, ids = await _setup(db, stock=(500, 100))
    user = await _user(db)
    r = await svc.create_order(db, product_id=pid, quantity=100,
                               warehouse_id=wid, actor=user)
    oid = uuid.UUID(r["production_order_id"])
    await svc.approve_order(db, order_id=oid, actor=user)

    out = await svc.record_actuals(db, order_id=oid,
                                   actuals={str(ids[0]): 162}, actor=user)
    assert out["approved_now"] is False

    left = (await db.execute(text(
        "SELECT current_stock FROM stock_levels WHERE raw_material_id = :r"),
        {"r": str(ids[0])})).scalar()
    # 500 - 150 issued - 12 difference = 338, not 500 - 150 - 162.
    assert Decimal(str(left)) == Decimal("338.000000")
