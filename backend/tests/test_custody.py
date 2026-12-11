"""Goods move only when one person releases them and another accepts them.

THE TESTS THAT MATTER
=====================
`test_the_dispatcher_cannot_accept_their_own_transfer` -- without this the
whole chain is theatre. Everything else here is bookkeeping.

`test_goods_in_transit_belong_to_neither_store` -- a van that never arrived
must not look like full shelves at either end.

`test_a_shortfall_lands_nowhere` -- the difference is not absorbed by the
sender and not credited to the receiver. Somebody has to explain it.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import custody as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

# Owned by this file.
OWNED = """
DROP TABLE IF EXISTS stock_transfer_events CASCADE;
DROP TABLE IF EXISTS stock_transfer_lines CASCADE;
DROP TABLE IF EXISTS warehouse_transfers CASCADE;
"""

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
CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_materials (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL,
    unit VARCHAR(50), unit_cost NUMERIC(18,2) NOT NULL DEFAULT 0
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
CREATE TABLE IF NOT EXISTS delivery_manifests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manifest_number VARCHAR(64) UNIQUE NOT NULL,
    delivery_date DATE NOT NULL DEFAULT CURRENT_DATE,
    logistics_officer VARCHAR(255) NOT NULL DEFAULT 'unassigned',
    driver_name VARCHAR(255),
    status VARCHAR(30) NOT NULL DEFAULT 'preparing',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS app_settings (
    key VARCHAR(80) PRIMARY KEY, value TEXT,
    value_type VARCHAR(12) NOT NULL DEFAULT 'STRING', description TEXT,
    updated_by UUID, updated_by_name VARCHAR(255),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(64);
ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS code VARCHAR(64);
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS min_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS max_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS updated_at
    TIMESTAMPTZ NOT NULL DEFAULT NOW();
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS batch_id UUID;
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
        # product_batches and the batch guard trigger; the custody migration
        # rewrites that guard to cover TRANSIT_OUT.
        for t in ("batch_status_events", "product_batches"):
            c.execute(text(f"DROP TABLE IF EXISTS {t} CASCADE"))
        c.commit()
        _apply(c, "b7890123456a_product_batches.py")
        _apply(c, "c2023456789b_custody_chain.py")
        _apply(c, "f2023456789e_custody_manifest.py")
        # Adds the per-line batch confirmation columns.
        _apply(c, "k2023456789j_batch_traceability.py")
        c.commit()
    seng.dispose()
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await eng.dispose()


class FakeUser:
    def __init__(self, uid, role, name):
        self.id = uid
        self.role = role
        self.full_name = name
        self.username = name


async def _user(db, role, name):
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name, role) "
        "VALUES (:i, :e, :n, :r)"),
        {"i": str(uid), "e": f"{uid.hex[:8]}@t.local", "n": name, "r": role})
    return FakeUser(uid, role, name)


async def _batch(db, pid, *, status="AVAILABLE", reason=None, number=None):
    """A production batch with the dates one is now required to carry."""
    bid = uuid.uuid4()
    number = number or f"B-{uuid.uuid4().hex[:6].upper()}"
    await db.execute(text(
        """INSERT INTO product_batches
               (id, product_id, batch_number, status, status_reason,
                manufactured_on, expiry_date, origin)
           VALUES (:i, :p, :n, :s, :r,
                   CURRENT_DATE - 10, CURRENT_DATE + 700, 'PRODUCTION')"""),
        {"i": str(bid), "p": str(pid), "n": number, "s": status, "r": reason})
    return bid, number, date.today() + timedelta(days=700)


async def _setup(db, *, stock=500):
    tag = uuid.uuid4().hex[:8]
    factory, sales = uuid.uuid4(), uuid.uuid4()
    rid, pid = uuid.uuid4(), uuid.uuid4()

    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, :n)"),
        {"i": str(factory), "c": f"WH-F-{tag}", "n": "FACTORY WAREHOUSE"})
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, :n)"),
        {"i": str(sales), "c": f"WH-S-{tag}", "n": "SALES WAREHOUSE"})
    await db.execute(text(
        """INSERT INTO raw_materials (id, sku, name, unit, unit_cost)
           VALUES (:i, :s, 'Liquid Paraffin', 'KG', 3000)"""),
        {"i": str(rid), "s": f"RM-{tag}"})
    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, 'Hera Wound Gel')"),
        {"i": str(pid), "s": f"P-{tag}"})
    await db.execute(text(
        """INSERT INTO stock_levels
               (id, warehouse_id, raw_material_id, current_stock)
           VALUES (gen_random_uuid(), :w, :r, :c)"""),
        {"w": str(factory), "r": str(rid), "c": stock})
    await db.execute(text(
        """INSERT INTO stock_levels
               (id, warehouse_id, product_id, current_stock)
           VALUES (gen_random_uuid(), :w, :p, :c)"""),
        {"w": str(factory), "p": str(pid), "c": stock})
    return factory, sales, rid, pid


async def _level(db, wid, *, raw=None, product=None) -> Decimal:
    if raw:
        v = (await db.execute(text(
            "SELECT current_stock FROM stock_levels "
            " WHERE warehouse_id = :w AND raw_material_id = :r"),
            {"w": str(wid), "r": str(raw)})).scalar()
    else:
        v = (await db.execute(text(
            "SELECT current_stock FROM stock_levels "
            " WHERE warehouse_id = :w AND product_id = :p"),
            {"w": str(wid), "p": str(product)})).scalar()
    return Decimal(str(v or 0))


async def _dispatch(db, factory, sales, rid, releaser, qty=100,
                    kind="STORE_TO_SALES"):
    return await svc.dispatch(
        db, kind=kind, from_warehouse_id=factory, to_warehouse_id=sales,
        lines=[{"raw_material_id": rid, "quantity": qty, "unit": "KG"}],
        reason="Replenishing the sales store", actor=releaser,
        carrier_name="Musa", vehicle_details="Hiace ABC-123")


# ---------------------------------------------------------------------------
# The rule
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_dispatcher_cannot_accept_their_own_transfer(db):
    """Without this the whole chain is theatre."""
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    out = await _dispatch(db, factory, sales, rid, supervisor)

    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()

    # He has the sales role too, say. He still cannot sign for his own goods.
    supervisor.role = "sales_staff"
    with pytest.raises(HTTPException) as exc:
        await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                          lines={str(lines[0]): 100}, actor=supervisor)
    assert exc.value.status_code == 403
    assert "cannot also be the one" in exc.value.detail


@pytest.mark.asyncio
async def test_a_different_person_can_accept(db):
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    officer = await _user(db, "sales_staff", "Gloria")
    out = await _dispatch(db, factory, sales, rid, supervisor)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()

    got = await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                            lines={str(lines[0]): 100}, actor=officer)
    assert got["has_discrepancy"] is False
    assert got["received_by"] == "Gloria"


@pytest.mark.asyncio
async def test_the_database_refuses_a_same_person_transfer_too(db):
    """The service can be bypassed; the CHECK constraint cannot."""
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    out = await _dispatch(db, factory, sales, rid, supervisor)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            """UPDATE warehouse_transfers
                  SET received_by = dispatched_by WHERE id = :i"""),
            {"i": out["transfer_id"]})
    assert "ck_transfer_two_party" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# In transit
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_goods_in_transit_belong_to_neither_store(db):
    """A van that never arrived must not look like full shelves."""
    factory, sales, rid, _ = await _setup(db, stock=500)
    supervisor = await _user(db, "factory_supervisor", "Emeka")

    await _dispatch(db, factory, sales, rid, supervisor, qty=100)

    assert await _level(db, factory, raw=rid) == Decimal("400.000000"), \
        "the sender still shows goods that are on a van"
    assert await _level(db, sales, raw=rid) == Decimal("0.000000"), \
        "the receiver was credited before anybody accepted"


@pytest.mark.asyncio
async def test_in_transit_is_reported(db):
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    await _dispatch(db, factory, sales, rid, supervisor, qty=100)

    runs = await svc.in_transit(db)
    assert len(runs) == 1
    assert runs[0]["carrier_name"] == "Musa"
    assert runs[0]["lines"][0]["quantity"] == pytest.approx(100.0)
    assert runs[0]["hours_in_transit"] is not None


@pytest.mark.asyncio
async def test_accepting_lands_the_goods(db):
    factory, sales, rid, _ = await _setup(db, stock=500)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    officer = await _user(db, "sales_staff", "Gloria")
    out = await _dispatch(db, factory, sales, rid, supervisor, qty=100)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()

    await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                      lines={str(lines[0]): 100}, actor=officer)

    assert await _level(db, factory, raw=rid) == Decimal("400.000000")
    assert await _level(db, sales, raw=rid) == Decimal("100.000000")
    assert await svc.in_transit(db) == []


# ---------------------------------------------------------------------------
# Discrepancies
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_shortfall_lands_nowhere(db):
    """100 sent, 94 arrived. The 6 are not quietly given to either store."""
    factory, sales, rid, _ = await _setup(db, stock=500)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    officer = await _user(db, "sales_staff", "Gloria")
    out = await _dispatch(db, factory, sales, rid, supervisor, qty=100)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()

    got = await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                            lines={str(lines[0]): 94}, actor=officer)

    assert got["has_discrepancy"] is True
    assert got["discrepancies"][0]["difference"] == pytest.approx(-6.0)

    assert await _level(db, factory, raw=rid) == Decimal("400.000000"), \
        "the shortfall was handed back to the sender"
    assert await _level(db, sales, raw=rid) == Decimal("94.000000"), \
        "the receiver was credited with goods that never arrived"


@pytest.mark.asyncio
async def test_a_discrepancy_stays_open_until_explained(db):
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    officer = await _user(db, "sales_staff", "Gloria")
    out = await _dispatch(db, factory, sales, rid, supervisor, qty=100)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()
    await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                      lines={str(lines[0]): 94}, actor=officer)

    open_now = await svc.discrepancies(db)
    assert len(open_now) == 1
    assert open_now[0]["lines"][0]["difference"] == pytest.approx(-6.0)

    manager = await _user(db, "admin", "Sylvia")
    await svc.resolve_discrepancy(
        db, transfer_id=uuid.UUID(out["transfer_id"]), actor=manager,
        resolution="Six cartons crushed in transit, written off separately.")
    assert await svc.discrepancies(db) == []


@pytest.mark.asyncio
async def test_a_resolution_has_to_say_something(db):
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    officer = await _user(db, "sales_staff", "Gloria")
    out = await _dispatch(db, factory, sales, rid, supervisor, qty=100)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()
    await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                      lines={str(lines[0]): 94}, actor=officer)

    manager = await _user(db, "admin", "Sylvia")
    with pytest.raises(HTTPException):
        await svc.resolve_discrepancy(
            db, transfer_id=uuid.UUID(out["transfer_id"]), actor=manager,
            resolution="ok")


@pytest.mark.asyncio
async def test_more_can_arrive_than_was_sent(db):
    """An over-delivery is a fact too, and worth the same scrutiny."""
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    officer = await _user(db, "sales_staff", "Gloria")
    out = await _dispatch(db, factory, sales, rid, supervisor, qty=100)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()

    got = await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                            lines={str(lines[0]): 103}, actor=officer)
    assert got["discrepancies"][0]["difference"] == pytest.approx(3.0)
    condition = (await db.execute(text(
        "SELECT line_condition FROM stock_transfer_lines WHERE id = :i"),
        {"i": str(lines[0])})).scalar()
    assert condition == "over"


# ---------------------------------------------------------------------------
# Who may do what
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_marketer_cannot_release_factory_stock(db):
    factory, sales, rid, _ = await _setup(db)
    marketer = await _user(db, "marketer", "Chidi")
    with pytest.raises(HTTPException) as exc:
        await _dispatch(db, factory, sales, rid, marketer)
    assert exc.value.status_code == 403
    assert "factory_supervisor" in exc.value.detail


@pytest.mark.asyncio
async def test_the_refusal_names_who_could_do_it(db):
    """'Permission denied' tells nobody who to go and find."""
    factory, sales, rid, _ = await _setup(db)
    marketer = await _user(db, "marketer", "Chidi")
    with pytest.raises(HTTPException) as exc:
        await _dispatch(db, factory, sales, rid, marketer, kind="GOODS_IN")
    assert "Allowed:" in exc.value.detail


@pytest.mark.asyncio
async def test_production_staff_cannot_accept_into_the_sales_store(db):
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    worker = await _user(db, "production_staff", "Ibrahim")
    out = await _dispatch(db, factory, sales, rid, supervisor)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()
    with pytest.raises(HTTPException) as exc:
        await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                          lines={str(lines[0]): 100}, actor=worker)
    assert exc.value.status_code == 403


# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_raw_materials_can_move_at_all(db):
    """The old table had product_id only, so this was impossible."""
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    out = await _dispatch(db, factory, sales, rid, supervisor)
    stored = (await db.execute(text(
        "SELECT raw_material_id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalar()
    assert str(stored) == str(rid)


@pytest.mark.asyncio
async def test_a_transfer_can_carry_several_items(db):
    """Also impossible before: one product per row, unique transfer number."""
    factory, sales, rid, pid = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    out = await svc.dispatch(
        db, kind="STORE_TO_SALES", from_warehouse_id=factory,
        to_warehouse_id=sales,
        lines=[{"raw_material_id": rid, "quantity": 50, "unit": "KG"},
               {"product_id": pid, "quantity": 20, "unit": "CTN"}],
        reason="Mixed load", actor=supervisor)
    assert out["lines"] == 2


@pytest.mark.asyncio
async def test_a_line_names_one_thing_not_two(db):
    factory, sales, rid, pid = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    with pytest.raises(HTTPException) as exc:
        await svc.dispatch(
            db, kind="STORE_TO_SALES", from_warehouse_id=factory,
            to_warehouse_id=sales,
            lines=[{"raw_material_id": rid, "product_id": pid, "quantity": 5}],
            reason="Confused load", actor=supervisor)
    assert "not both and not neither" in exc.value.detail


@pytest.mark.asyncio
async def test_a_store_cannot_transfer_to_itself(db):
    factory, _, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    with pytest.raises(HTTPException) as exc:
        await svc.dispatch(
            db, kind="WAREHOUSE", from_warehouse_id=factory,
            to_warehouse_id=factory,
            lines=[{"raw_material_id": rid, "quantity": 5}],
            reason="Nowhere", actor=supervisor)
    assert "two different stores" in exc.value.detail


@pytest.mark.asyncio
async def test_a_movement_needs_a_reason(db):
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    with pytest.raises(HTTPException):
        await svc.dispatch(
            db, kind="WAREHOUSE", from_warehouse_id=factory,
            to_warehouse_id=sales,
            lines=[{"raw_material_id": rid, "quantity": 5}],
            reason="", actor=supervisor)


@pytest.mark.asyncio
async def test_a_transfer_cannot_be_accepted_twice(db):
    factory, sales, rid, _ = await _setup(db, stock=500)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    officer = await _user(db, "sales_staff", "Gloria")
    out = await _dispatch(db, factory, sales, rid, supervisor, qty=100)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()

    await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                      lines={str(lines[0]): 100}, actor=officer)
    with pytest.raises(HTTPException) as exc:
        await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                          lines={str(lines[0]): 100}, actor=officer)
    assert "nothing in transit" in exc.value.detail
    assert await _level(db, sales, raw=rid) == Decimal("100.000000")


@pytest.mark.asyncio
async def test_the_custody_log_cannot_be_rewritten(db):
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    out = await _dispatch(db, factory, sales, rid, supervisor)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "DELETE FROM stock_transfer_events WHERE transfer_id = :t"),
            {"t": out["transfer_id"]})
    assert "append-only" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_the_log_records_both_hands(db):
    factory, sales, rid, _ = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    officer = await _user(db, "sales_staff", "Gloria")
    out = await _dispatch(db, factory, sales, rid, supervisor)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()
    await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                      lines={str(lines[0]): 100}, actor=officer)

    d = await svc.detail(db, transfer_id=uuid.UUID(out["transfer_id"]))
    actors = {e["event"]: (e["actor_name"], e["actor_role"])
              for e in d["events"]}
    assert actors["DISPATCHED"] == ("Emeka", "factory_supervisor")
    assert actors["RECEIVED"] == ("Gloria", "sales_staff")


# ---------------------------------------------------------------------------
# The bypass
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_single_party_move_is_recorded_as_such(db):
    """/api/stock-management/transfer used to write NO header row at all.

    Stock moved and nothing recorded that it had: the movement was invisible
    to every transfer list, the receive queue and every report. It now leaves
    a header with dispatched_by and received_by NULL, because nobody released
    these goods and nobody accepted them. Claiming otherwise would be worse
    than the gap it replaces.
    """
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")

    tid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO warehouse_transfers
               (id, transfer_number, from_warehouse_id, to_warehouse_id,
                product_id, quantity, reason, status, transfer_kind,
                created_by)
           VALUES (:i, :n, :f, :t, :p, 10, 'Direct warehouse transfer',
                   'completed', 'WAREHOUSE', :by)"""),
        {"i": str(tid), "n": f"TRF-{uuid.uuid4().hex[:6].upper()}",
         "f": str(factory), "t": str(sales), "p": str(pid),
         "by": str(officer.id)})

    row = (await db.execute(text(
        """SELECT status, dispatched_by, received_by, transfer_kind
             FROM warehouse_transfers WHERE id = :i"""),
        {"i": str(tid)})).first()
    assert row[0] == "completed"
    assert row[1] is None, "a one-step move must not claim a dispatcher"
    assert row[2] is None, "a one-step move must not claim a receiver"
    assert row[3] == "WAREHOUSE"


@pytest.mark.asyncio
async def test_a_one_step_move_does_not_appear_as_in_transit(db):
    """It arrived the instant it left, so it is nobody's outstanding work."""
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    await db.execute(text(
        """INSERT INTO warehouse_transfers
               (id, transfer_number, from_warehouse_id, to_warehouse_id,
                product_id, quantity, reason, status, transfer_kind,
                created_by)
           VALUES (gen_random_uuid(), :n, :f, :t, :p, 10, 'Direct',
                   'completed', 'WAREHOUSE', :by)"""),
        {"n": f"TRF-{uuid.uuid4().hex[:6].upper()}", "f": str(factory),
         "t": str(sales), "p": str(pid), "by": str(officer.id)})
    assert await svc.in_transit(db) == []


@pytest.mark.asyncio
async def test_a_recalled_batch_cannot_leave_through_custody(db):
    """The database already blocks OUT, TRANSFER_OUT and PRODUCTION_OUT for a
    recalled batch. TRANSIT_OUT had to join them, or this would be a way
    around a control the database enforces."""
    factory, sales, _, pid = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")

    # A production batch has to say when it was made and when it expires.
    batch_id, _, _ = await _batch(
        db, pid, status="RECALLED", reason="Contamination suspected")

    with pytest.raises(Exception) as exc:
        await svc.dispatch(
            db, kind="STORE_TO_SALES", from_warehouse_id=factory,
            to_warehouse_id=sales,
            lines=[{"product_id": pid, "quantity": 5,
                    "batch_id": batch_id}],
            reason="Should never leave", actor=supervisor)
    assert "RECALLED" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# Loading a van: custody without a stock movement
# ---------------------------------------------------------------------------

async def _manifest(db):
    mid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO delivery_manifests
               (id, manifest_number, logistics_officer, driver_name)
           VALUES (:i, :n, 'Gloria', 'Musa')"""),
        {"i": str(mid), "n": f"MF-{uuid.uuid4().hex[:8].upper()}"})
    return mid


@pytest.mark.asyncio
async def test_loading_a_van_does_not_deduct_stock_again(db):
    """The invoice already took these cartons out of stock_levels.

    Deducting again at loading would remove the same goods twice, quietly,
    in a way that is almost impossible to unpick afterwards because both
    deductions look legitimate.
    """
    factory, sales, _, pid = await _setup(db, stock=500)
    officer = await _user(db, "sales_staff", "Gloria")
    mid = await _manifest(db)

    before = await _level(db, sales, product=pid)

    bid, bno, bexp = await _batch(db, pid)
    out = await svc.dispatch(
        db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
        to_warehouse_id=factory,
        lines=[{"product_id": pid, "quantity": 20, "unit": "CTN",
                "batch_id": bid, "confirmed_batch_number": bno,
                "confirmed_expiry_date": bexp}],
        reason="Loading for the Jos run", actor=officer,
        carrier_name="Musa", manifest_id=mid)

    assert out["moves_stock"] is False
    assert "nothing is deducted again" in out["detail"]
    assert await _level(db, sales, product=pid) == before, \
        "the van load deducted stock the invoice had already taken"


@pytest.mark.asyncio
async def test_the_driver_still_has_to_sign_for_them(db):
    """The point of the record: two names, which the manifest never had."""
    factory, sales, _, pid = await _setup(db, stock=500)
    officer = await _user(db, "sales_staff", "Gloria")
    driver = await _user(db, "warehouse_logistics", "Musa")
    mid = await _manifest(db)

    bid, bno, bexp = await _batch(db, pid)
    out = await svc.dispatch(
        db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
        to_warehouse_id=factory,
        lines=[{"product_id": pid, "quantity": 20, "batch_id": bid,
                "confirmed_batch_number": bno,
                "confirmed_expiry_date": bexp}],
        reason="Loading for the Jos run", actor=officer, manifest_id=mid)
    lines = (await db.execute(text(
        "SELECT id FROM stock_transfer_lines WHERE transfer_id = :t"),
        {"t": out["transfer_id"]})).scalars().all()

    before = await _level(db, factory, product=pid)
    got = await svc.receive(db, transfer_id=uuid.UUID(out["transfer_id"]),
                            lines={str(lines[0]): 20}, actor=driver)
    assert got["received_by"] == "Musa"
    assert await _level(db, factory, product=pid) == before, \
        "accepting a van load added stock that never left"


@pytest.mark.asyncio
async def test_a_van_load_without_a_manifest_is_refused(db):
    """Otherwise the same cartons are tracked in two places that disagree."""
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    with pytest.raises(HTTPException) as exc:
        await svc.dispatch(
            db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
            to_warehouse_id=factory,
            lines=[{"product_id": pid, "quantity": 20}],
            reason="Loading", actor=officer)
    assert "manifest" in exc.value.detail


@pytest.mark.asyncio
async def test_a_manifest_that_does_not_exist_is_refused(db):
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    with pytest.raises(HTTPException) as exc:
        await svc.dispatch(
            db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
            to_warehouse_id=factory,
            lines=[{"product_id": pid, "quantity": 20}],
            reason="Loading", actor=officer, manifest_id=uuid.uuid4())
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_the_database_refuses_a_van_load_that_claims_to_move_stock(db):
    """The service can be bypassed; the CHECK cannot."""
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    mid = await _manifest(db)
    bid, bno, bexp = await _batch(db, pid)
    out = await svc.dispatch(
        db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
        to_warehouse_id=factory,
        lines=[{"product_id": pid, "quantity": 20, "batch_id": bid,
                "confirmed_batch_number": bno,
                "confirmed_expiry_date": bexp}],
        reason="Loading", actor=officer, manifest_id=mid)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE warehouse_transfers SET moves_stock = TRUE WHERE id = :i"),
            {"i": out["transfer_id"]})
    assert "ck_transfer_vehicle_no_stock" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_every_other_hand_off_still_moves_stock(db):
    """Only the van load is exempt, and only because the invoice went first."""
    factory, sales, rid, _ = await _setup(db, stock=500)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    out = await _dispatch(db, factory, sales, rid, supervisor, qty=100)
    assert out["moves_stock"] is True
    assert await _level(db, factory, raw=rid) == Decimal("400.000000")


# ---------------------------------------------------------------------------
# Read off the carton, not off the screen
# ---------------------------------------------------------------------------
# This is the last moment anybody from this company holds the goods. After it,
# the next person to look at the batch number is the customer.

@pytest.mark.asyncio
async def test_a_van_load_must_name_its_batch(db):
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    mid = await _manifest(db)

    with pytest.raises(HTTPException) as exc:
        await svc.dispatch(
            db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
            to_warehouse_id=factory,
            lines=[{"product_id": pid, "quantity": 20}],
            reason="Loading", actor=officer, manifest_id=mid)
    assert "batch" in exc.value.detail.lower()


@pytest.mark.asyncio
async def test_the_batch_has_to_be_read_off_the_cartons(db):
    """Naming the batch is not the same as having looked at it."""
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    mid = await _manifest(db)
    bid, _, _ = await _batch(db, pid)

    with pytest.raises(HTTPException) as exc:
        await svc.dispatch(
            db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
            to_warehouse_id=factory,
            lines=[{"product_id": pid, "quantity": 20, "batch_id": bid}],
            reason="Loading", actor=officer, manifest_id=mid)
    assert "off the cartons" in exc.value.detail


@pytest.mark.asyncio
async def test_the_cartons_disagreeing_with_the_record_stops_the_dispatch(db):
    """The whole reason for reading the batch off the goods.

    If this ever passes silently, the confirmation has become a formality and
    the wrong batch can leave on a van.
    """
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    mid = await _manifest(db)
    bid, _, bexp = await _batch(db, pid, number="B-REALONE")

    with pytest.raises(HTTPException) as exc:
        await svc.dispatch(
            db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
            to_warehouse_id=factory,
            lines=[{"product_id": pid, "quantity": 20, "batch_id": bid,
                    "confirmed_batch_number": "B-SOMETHINGELSE",
                    "confirmed_expiry_date": bexp}],
            reason="Loading", actor=officer, manifest_id=mid)
    assert "do not dispatch" in exc.value.detail.lower()
    await db.rollback()


@pytest.mark.asyncio
async def test_an_expiry_that_does_not_match_stops_the_dispatch(db):
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    mid = await _manifest(db)
    bid, bno, _ = await _batch(db, pid)

    with pytest.raises(HTTPException) as exc:
        await svc.dispatch(
            db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
            to_warehouse_id=factory,
            lines=[{"product_id": pid, "quantity": 20, "batch_id": bid,
                    "confirmed_batch_number": bno,
                    "confirmed_expiry_date": date.today() + timedelta(days=1)}],
            reason="Loading", actor=officer, manifest_id=mid)
    assert "do not dispatch" in exc.value.detail.lower()
    await db.rollback()


@pytest.mark.asyncio
async def test_who_checked_the_cartons_is_kept(db):
    factory, sales, _, pid = await _setup(db)
    officer = await _user(db, "sales_staff", "Gloria")
    mid = await _manifest(db)
    bid, bno, bexp = await _batch(db, pid)

    out = await svc.dispatch(
        db, kind="SALES_TO_VEHICLE", from_warehouse_id=sales,
        to_warehouse_id=factory,
        lines=[{"product_id": pid, "quantity": 20, "batch_id": bid,
                "confirmed_batch_number": bno,
                "confirmed_expiry_date": bexp}],
        reason="Loading for the Jos run", actor=officer, manifest_id=mid)

    row = (await db.execute(text(
        """SELECT batch_confirmed_name, confirmed_batch_number,
                  batch_confirmed_at
             FROM stock_transfer_lines WHERE transfer_id = :t"""),
        {"t": out["transfer_id"]})).mappings().first()
    assert row["batch_confirmed_name"] == "Gloria"
    assert row["confirmed_batch_number"] == bno
    assert row["batch_confirmed_at"] is not None


@pytest.mark.asyncio
async def test_an_internal_move_does_not_demand_the_check(db):
    """The goods stay in the company's hands and are checked again on arrival.
    Demanding it everywhere would make it a box-ticking exercise."""
    factory, sales, _, pid = await _setup(db)
    supervisor = await _user(db, "factory_supervisor", "Emeka")
    out = await svc.dispatch(
        db, kind="STORE_TO_SALES", from_warehouse_id=factory,
        to_warehouse_id=sales,
        lines=[{"product_id": pid, "quantity": 5}],
        reason="Replenishing the sales floor", actor=supervisor)
    assert out["transfer_id"]
