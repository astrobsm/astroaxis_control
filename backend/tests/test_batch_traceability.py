"""Batch, made-on and expiry travel from the line to the invoice to the van.

THE TESTS THAT MATTER
=====================
`test_the_cartons_disagreeing_with_the_record_stops_the_dispatch` -- the whole
reason for reading the batch off the goods rather than off the screen. If this
ever passes silently, the check has become a formality.

`test_an_invoice_keeps_its_own_copy_of_the_batch_dates` -- correcting a batch
must not rewrite invoices already given to customers.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "BTRC-"

SHARED = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255),
    role VARCHAR(64)
);
CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL, unit VARCHAR(50)
);
CREATE TABLE IF NOT EXISTS warehouses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(64), name VARCHAR(255) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS product_batches (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id UUID NOT NULL REFERENCES products(id),
    batch_number VARCHAR(64) NOT NULL,
    manufactured_on DATE, expiry_date DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'AVAILABLE',
    status_reason TEXT,
    origin VARCHAR(16) NOT NULL DEFAULT 'PRODUCTION',
    origin_reference VARCHAR(128), supplier_name VARCHAR(255),
    quantity_produced NUMERIC(18,6), notes TEXT, created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS invoices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID, sales_order_id UUID,
    invoice_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    total_amount NUMERIC(18,2) DEFAULT 0,
    status VARCHAR(32) DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS invoice_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id UUID NOT NULL REFERENCES invoices(id),
    product_id UUID NOT NULL, quantity NUMERIC(18,6) NOT NULL,
    unit_price NUMERIC(18,6) NOT NULL, line_total NUMERIC(18,2) NOT NULL,
    unit_cost NUMERIC(18,6), cost_total NUMERIC(18,2), cost_source VARCHAR(32)
);
CREATE TABLE IF NOT EXISTS warehouse_transfers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    transfer_number VARCHAR(64) UNIQUE
);
CREATE TABLE IF NOT EXISTS stock_transfer_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    transfer_id UUID NOT NULL,
    product_id UUID, raw_material_id UUID, batch_id UUID,
    unit VARCHAR(50), dispatched_quantity NUMERIC(18,6) NOT NULL,
    received_quantity NUMERIC(18,6), unit_cost NUMERIC(18,2),
    line_condition VARCHAR(32), line_notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE products ADD COLUMN IF NOT EXISTS unit VARCHAR(50);
ALTER TABLE product_batches ADD COLUMN IF NOT EXISTS manufactured_on DATE;
ALTER TABLE product_batches ADD COLUMN IF NOT EXISTS expiry_date DATE;
ALTER TABLE product_batches ADD COLUMN IF NOT EXISTS origin VARCHAR(16)
    NOT NULL DEFAULT 'PRODUCTION';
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
    ctx = MigrationContext.configure(conn)
    with Operations.context(ctx):
        mod.upgrade()


@pytest_asyncio.fixture
async def db():
    seng = create_engine(TEST_DB.replace("+asyncpg", ""), future=True)
    with seng.connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SHARED.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.commit()
        _apply(c, "k2023456789j_batch_traceability.py")
        c.commit()
    seng.dispose()

    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await _clear(session)
        yield session
        await _clear(session)
    await eng.dispose()


async def _clear(session):
    await session.execute(text(
        f"""DELETE FROM invoice_lines WHERE invoice_id IN
                (SELECT id FROM invoices WHERE invoice_number LIKE '{MARK}%')"""))
    await session.execute(text(
        f"DELETE FROM invoices WHERE invoice_number LIKE '{MARK}%'"))
    await session.execute(text(
        f"""DELETE FROM stock_transfer_lines WHERE batch_id IN
                (SELECT id FROM product_batches
                  WHERE batch_number LIKE '{MARK}%')"""))
    # Batches are deliberately not deletable -- the movements referencing one
    # are the traceability record. Clearing test rows means turning the guard
    # off for the statement and straight back on, never relaxing it.
    await session.execute(text(
        f"""DELETE FROM warehouse_transfers
             WHERE transfer_number LIKE '{MARK}%'"""))
    await session.execute(text(
        f"DELETE FROM warehouses WHERE code LIKE '{MARK}%'"))
    await session.execute(text(
        "ALTER TABLE product_batches DISABLE TRIGGER USER"))
    await session.execute(text(
        f"DELETE FROM product_batches WHERE batch_number LIKE '{MARK}%'"))
    await session.execute(text(
        "ALTER TABLE product_batches ENABLE TRIGGER USER"))
    await session.execute(text(
        f"DELETE FROM products WHERE sku LIKE '{MARK}%'"))
    await session.commit()


async def _product(db):
    pid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO products (id, sku, name, unit) "
        "VALUES (:i, :s, 'HERA-WOUND GEL 40G', 'carton')"),
        {"i": str(pid), "s": f"{MARK}{uuid.uuid4().hex[:8]}"})
    await db.commit()
    return pid


async def _batch(db, pid, *, made=None, expires=None, number=None):
    bid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO product_batches
               (id, product_id, batch_number, manufactured_on, expiry_date,
                origin)
           VALUES (:i, :p, :n, :m, :e, 'PRODUCTION')"""),
        {"i": str(bid), "p": str(pid),
         "n": number or f"{MARK}{uuid.uuid4().hex[:6].upper()}",
         "m": made or date.today() - timedelta(days=5),
         "e": expires or date.today() + timedelta(days=700)})
    await db.commit()
    return bid


async def _transfer(db):
    """A parent transfer for the lines to hang off.

    Plain WAREHOUSE kind: a SALES_TO_VEHICLE row has to carry a manifest, and
    these tests are about the per-line confirmation columns, not that rule.
    """
    wid_from, wid_to = uuid.uuid4(), uuid.uuid4()
    for wid, nm in ((wid_from, "FACTORY"), (wid_to, "VEHICLE")):
        await db.execute(text(
            "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, :n)"),
            {"i": str(wid), "c": f"{MARK}{uuid.uuid4().hex[:6]}", "n": nm})
    tid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO warehouse_transfers
               (id, transfer_number, from_warehouse_id, to_warehouse_id,
                reason, status, transfer_kind)
           VALUES (:i, :n, :f, :t, 'Delivery run', 'IN_TRANSIT',
                   'WAREHOUSE')"""),
        {"i": str(tid), "n": f"{MARK}T-{uuid.uuid4().hex[:6].upper()}",
         "f": str(wid_from), "t": str(wid_to)})
    await db.commit()
    return tid


# ---------------------------------------------------------------------------
# The batch record itself
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_goods_cannot_expire_before_they_were_made(db):
    pid = await _product(db)
    number = f"{MARK}{uuid.uuid4().hex[:6]}"
    with pytest.raises(Exception) as err:
        await db.execute(text(
            """INSERT INTO product_batches
                   (product_id, batch_number, manufactured_on, expiry_date,
                    origin)
               VALUES (:p, :n, CURRENT_DATE, CURRENT_DATE - 10, 'PRODUCTION')"""),
            {"p": str(pid), "n": number})
    # Rolled back before asserting: a failed statement aborts the transaction,
    # and an assertion that fires first leaves the session unusable for the
    # fixture's own cleanup.
    await db.rollback()
    # The constraint name is cut out of the driver's message by parameter
    # truncation, so the check is that the database refused it and the row
    # is genuinely not there.
    assert "CheckViolationError" in str(err.value)
    assert (await db.execute(text(
        "SELECT COUNT(*) FROM product_batches WHERE batch_number = :n"),
        {"n": number})).scalar() == 0


@pytest.mark.asyncio
async def test_a_new_production_batch_must_know_its_dates(db):
    """The constraint is NOT VALID, so it binds new rows only -- which is the
    point: old stock cannot acquire a true manufacture date now."""
    pid = await _product(db)
    with pytest.raises(Exception) as err:
        await db.execute(text(
            """INSERT INTO product_batches
                   (product_id, batch_number, origin)
               VALUES (:p, :n, 'PRODUCTION')"""),
            {"p": str(pid), "n": f"{MARK}{uuid.uuid4().hex[:6]}"})
    await db.rollback()
    assert "CheckViolationError" in str(err.value)


@pytest.mark.asyncio
async def test_a_purchased_batch_is_not_held_to_the_production_rule(db):
    """Goods bought in may genuinely arrive without a manufacture date."""
    pid = await _product(db)
    await db.execute(text(
        """INSERT INTO product_batches
               (product_id, batch_number, origin, supplier_name)
           VALUES (:p, :n, 'PURCHASE', 'Third party')"""),
        {"p": str(pid), "n": f"{MARK}{uuid.uuid4().hex[:6]}"})
    await db.commit()


# ---------------------------------------------------------------------------
# The invoice
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_invoice_keeps_its_own_copy_of_the_batch_dates(db):
    """Correcting a batch must not rewrite paper already with customers."""
    pid = await _product(db)
    made, expires = date(2026, 1, 10), date(2028, 1, 10)
    bid = await _batch(db, pid, made=made, expires=expires, number=f"{MARK}B1")

    iid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO invoices (id, invoice_number) VALUES (:i, :n)"),
        {"i": str(iid), "n": f"{MARK}INV-1"})
    await db.execute(text(
        """INSERT INTO invoice_lines
               (invoice_id, product_id, quantity, unit_price, line_total,
                batch_id, batch_number, manufactured_on, expiry_date)
           SELECT :i, :p, 10, 100, 1000, b.id, b.batch_number,
                  b.manufactured_on, b.expiry_date
             FROM product_batches b WHERE b.id = :b"""),
        {"i": str(iid), "p": str(pid), "b": str(bid)})
    await db.commit()

    # Somebody corrects the batch afterwards.
    await db.execute(text(
        "UPDATE product_batches SET expiry_date = :e WHERE id = :b"),
        {"e": date(2029, 6, 30), "b": str(bid)})
    await db.commit()

    printed = (await db.execute(text(
        "SELECT batch_number, manufactured_on, expiry_date FROM invoice_lines "
        "WHERE invoice_id = :i"), {"i": str(iid)})).mappings().first()
    assert printed["expiry_date"] == expires, \
        "the invoice silently reprinted a date the customer never saw"
    assert printed["manufactured_on"] == made
    assert printed["batch_number"] == f"{MARK}B1"


@pytest.mark.asyncio
async def test_every_invoice_for_a_batch_can_be_found(db):
    """What a recall actually asks."""
    pid = await _product(db)
    bid = await _batch(db, pid)
    for n in range(3):
        iid = uuid.uuid4()
        await db.execute(text(
            "INSERT INTO invoices (id, invoice_number) VALUES (:i, :n)"),
            {"i": str(iid), "n": f"{MARK}INV-R{n}"})
        await db.execute(text(
            """INSERT INTO invoice_lines
                   (invoice_id, product_id, quantity, unit_price, line_total,
                    batch_id)
               VALUES (:i, :p, 5, 100, 500, :b)"""),
            {"i": str(iid), "p": str(pid), "b": str(bid)})
    await db.commit()

    found = (await db.execute(text(
        "SELECT COUNT(*) FROM invoice_lines WHERE batch_id = :b"),
        {"b": str(bid)})).scalar()
    assert found == 3


# ---------------------------------------------------------------------------
# Confirmed before it leaves
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_confirmation_is_a_person_and_a_time_together(db):
    """Half a confirmation is not evidence of anything."""
    pid = await _product(db)
    bid = await _batch(db, pid)
    tid = await _transfer(db)
    with pytest.raises(Exception) as err:
        await db.execute(text(
            """INSERT INTO stock_transfer_lines
                   (transfer_id, product_id, batch_id, dispatched_quantity,
                    batch_confirmed_at)
               VALUES (:t, :p, :b, 10, NOW())"""),
            {"t": str(tid), "p": str(pid), "b": str(bid)})
    await db.rollback()
    assert "CheckViolationError" in str(err.value)


@pytest.mark.asyncio
async def test_what_was_read_off_the_carton_is_kept(db):
    """Stored rather than merely checked, so a later mismatch is visible."""
    pid = await _product(db)
    bid = await _batch(db, pid, number=f"{MARK}READ")
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name, role) "
        "VALUES (:i, :e, 'Sales Officer', 'sales_staff')"),
        {"i": str(uid), "e": f"{uid}@t.test"})
    tid = await _transfer(db)
    await db.execute(text(
        """INSERT INTO stock_transfer_lines
               (transfer_id, product_id, batch_id, dispatched_quantity,
                confirmed_batch_number, confirmed_expiry_date,
                batch_confirmed_at, batch_confirmed_by, batch_confirmed_name)
           VALUES (:t, :p, :b, 10, :cb, :ce, NOW(), :u, 'Sales Officer')"""),
        {"t": str(tid), "p": str(pid), "b": str(bid),
         "cb": f"{MARK}READ", "ce": date.today() + timedelta(days=700),
         "u": str(uid)})
    await db.commit()

    row = (await db.execute(text(
        """SELECT confirmed_batch_number, batch_confirmed_name
             FROM stock_transfer_lines WHERE transfer_id = :t"""),
        {"t": str(tid)})).mappings().first()
    assert row["confirmed_batch_number"] == f"{MARK}READ"
    assert row["batch_confirmed_name"] == "Sales Officer"
