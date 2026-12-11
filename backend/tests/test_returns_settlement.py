"""A return reduces what the customer owes before it refunds anybody.

THE TESTS THAT MATTER
=====================
`test_unpaid_goods_coming_back_create_no_refund` -- the whole point. The
customer never paid, so there is nothing to pay back; the debt drops instead.

`test_the_debt_screen_agrees_with_the_settlement` -- the original defect was
two modules disagreeing about what a customer owed. If this ever fails, the
sales desk is chasing money for goods sitting in the warehouse.

`test_a_return_is_valued_at_the_price_it_sold_for` -- valuing from today's
price list would restate settlements already made.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import returns_settlement as svc
from app.services import customer_debt

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "RSET-"

SHARED = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255),
    role VARCHAR(64)
);
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE NOT NULL, name VARCHAR(255) NOT NULL,
    email VARCHAR(255), phone VARCHAR(50), address TEXT,
    credit_limit NUMERIC(12,2) DEFAULT 0, is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_reason TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_of JSONB;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_by UUID;
CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL, unit VARCHAR(50)
);
CREATE TABLE IF NOT EXISTS warehouses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(64), name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS sales_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID NOT NULL REFERENCES customers(id),
    warehouse_id UUID,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    payment_status VARCHAR(32) NOT NULL DEFAULT 'unpaid',
    payment_date TIMESTAMPTZ,
    order_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    required_date TIMESTAMPTZ,
    total_amount NUMERIC(18,2) DEFAULT 0,
    notes TEXT, created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS sales_order_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sales_order_id UUID NOT NULL REFERENCES sales_orders(id),
    product_id UUID NOT NULL REFERENCES products(id),
    unit VARCHAR(50), quantity NUMERIC(18,6) NOT NULL,
    unit_price NUMERIC(18,6) NOT NULL, line_total NUMERIC(18,2) NOT NULL,
    unit_cost NUMERIC(18,6), cost_total NUMERIC(18,2), cost_source VARCHAR(32)
);
CREATE TABLE IF NOT EXISTS invoices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID NOT NULL REFERENCES customers(id),
    sales_order_id UUID REFERENCES sales_orders(id),
    invoice_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    due_date TIMESTAMPTZ, total_amount NUMERIC(18,2) DEFAULT 0,
    paid_amount NUMERIC(18,2) DEFAULT 0,
    status VARCHAR(32) DEFAULT 'pending', notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS payments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id UUID NOT NULL REFERENCES invoices(id),
    payment_method VARCHAR(50) NOT NULL, amount NUMERIC(18,2) NOT NULL,
    payment_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reference VARCHAR(255), notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS returned_stock (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID NOT NULL REFERENCES warehouses(id),
    product_id UUID NOT NULL REFERENCES products(id),
    sales_order_id UUID REFERENCES sales_orders(id),
    customer_id UUID REFERENCES customers(id),
    quantity NUMERIC(18,6) NOT NULL,
    return_reason TEXT NOT NULL, return_condition VARCHAR(50) NOT NULL,
    return_date DATE NOT NULL DEFAULT CURRENT_DATE,
    refund_status VARCHAR(50) NOT NULL DEFAULT 'pending',
    refund_amount NUMERIC(18,2), processed_by UUID, notes TEXT,
    created_at TIMESTAMP DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS logistics_deliveries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    delivery_number VARCHAR(64) UNIQUE NOT NULL,
    sales_order_id UUID, delivery_date DATE,
    status VARCHAR(32) DEFAULT 'delivered'
);
-- The database is shared and these tables may already exist in an older
-- shape, in which case the CREATEs above did nothing at all. Add what these
-- tests actually read, additively, rather than dropping tables another file
-- owns rows in.
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS created_by UUID;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS required_date TIMESTAMPTZ;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS total_amount NUMERIC(18,2) DEFAULT 0;
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS unit VARCHAR(50);
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS status VARCHAR(32) DEFAULT 'pending';
ALTER TABLE logistics_deliveries ADD COLUMN IF NOT EXISTS sales_order_id UUID;
ALTER TABLE logistics_deliveries ADD COLUMN IF NOT EXISTS delivery_date DATE;
ALTER TABLE products ADD COLUMN IF NOT EXISTS unit VARCHAR(50);
ALTER TABLE products ADD COLUMN IF NOT EXISTS sku VARCHAR(64);
ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS code VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS customer_code VARCHAR(32);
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
        _apply(c, "j2023456789i_return_settlement.py")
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
    """Only rows these tests made. The database is shared.

    `return_credits` is append-only and its trigger refuses a DELETE, which is
    the whole point of it -- see `test_a_credit_cannot_be_edited_or_deleted`.
    Clearing test rows means turning the guard off for the statement and back
    on immediately, never relaxing it.
    """
    await session.execute(text(
        "ALTER TABLE return_credits DISABLE TRIGGER USER"))
    await session.execute(text(
        f"""DELETE FROM return_credits WHERE return_id IN
                (SELECT r.id FROM returned_stock r JOIN products p
                   ON p.id = r.product_id WHERE p.sku LIKE '{MARK}%')"""))
    await session.execute(text(
        "ALTER TABLE return_credits ENABLE TRIGGER USER"))
    await session.execute(text(
        f"""DELETE FROM returned_stock WHERE product_id IN
                (SELECT id FROM products WHERE sku LIKE '{MARK}%')"""))
    await session.execute(text(
        f"""DELETE FROM payments WHERE invoice_id IN
                (SELECT id FROM invoices WHERE invoice_number LIKE '{MARK}%')"""))
    await session.execute(text(
        f"DELETE FROM invoices WHERE invoice_number LIKE '{MARK}%'"))
    await session.execute(text(
        f"""DELETE FROM sales_order_lines WHERE sales_order_id IN
                (SELECT id FROM sales_orders WHERE order_number LIKE '{MARK}%')"""))
    await session.execute(text(
        f"""DELETE FROM logistics_deliveries WHERE sales_order_id IN
                (SELECT id FROM sales_orders WHERE order_number LIKE '{MARK}%')"""))
    await session.execute(text(
        f"DELETE FROM sales_orders WHERE order_number LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM customers WHERE customer_code LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM products WHERE sku LIKE '{MARK}%'"))
    await session.commit()


class FakeUser:
    def __init__(self, uid, name="Sales Desk"):
        self.id = uid
        self.full_name = name
        self.email = f"{uid}@t.test"
        self.role = "sales_staff"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

async def _actor(db, name="Sales Desk"):
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name, role) "
        "VALUES (:i, :e, :n, 'sales_staff')"),
        {"i": str(uid), "e": f"{uid}@t.test", "n": name})
    await db.commit()
    return FakeUser(uid, name)


async def _world(db):
    tag = uuid.uuid4().hex[:8]
    cid, pid, wid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await db.execute(text(
        "INSERT INTO customers (id, customer_code, name) "
        "VALUES (:i, :c, 'FAITH PHARMACY')"),
        {"i": str(cid), "c": f"{MARK}{tag}"})
    await db.execute(text(
        "INSERT INTO products (id, sku, name, unit) "
        "VALUES (:i, :s, 'COBAN BANDAGE 6INCHES', 'piece')"),
        {"i": str(pid), "s": f"{MARK}{tag}"})
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) "
        "VALUES (:i, :c, 'SALES WAREHOUSE')"),
        {"i": str(wid), "c": f"{MARK}W{tag}"})
    await db.commit()
    return cid, pid, wid


async def _order(db, cid, pid, *, qty, price, paid=0, days_ago=0,
                 created_by=None):
    """An order with one line, optionally part-paid."""
    oid, lid = uuid.uuid4(), uuid.uuid4()
    num = f"{MARK}SO-{uuid.uuid4().hex[:8].upper()}"
    total = qty * price
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    await db.execute(text(
        """INSERT INTO sales_orders
               (id, order_number, customer_id, status, total_amount,
                order_date, created_by)
           VALUES (:i, :n, :c, 'delivered', :t, :d, :u)"""),
        {"i": str(oid), "n": num, "c": str(cid), "t": total, "d": when,
         "u": str(created_by.id) if created_by else None})
    await db.execute(text(
        """INSERT INTO sales_order_lines
               (id, sales_order_id, product_id, quantity, unit_price,
                line_total, unit)
           VALUES (:l, :o, :p, :q, :up, :lt, 'piece')"""),
        {"l": str(lid), "o": str(oid), "p": str(pid), "q": qty,
         "up": price, "lt": total})

    if paid:
        iid = uuid.uuid4()
        inum = f"{MARK}INV-{uuid.uuid4().hex[:8].upper()}"
        await db.execute(text(
            """INSERT INTO invoices
                   (id, invoice_number, customer_id, sales_order_id,
                    total_amount, status)
               VALUES (:i, :n, :c, :o, :t, 'pending')"""),
            {"i": str(iid), "n": inum, "c": str(cid), "o": str(oid),
             "t": total})
        await db.execute(text(
            """INSERT INTO payments (invoice_id, payment_method, amount)
               VALUES (:i, 'bank_transfer', :a)"""),
            {"i": str(iid), "a": paid})
    await db.commit()
    return oid, lid, total


async def _return(db, wid, pid, *, qty, reason="Incomplete stock"):
    rid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO returned_stock
               (id, warehouse_id, product_id, quantity, return_reason,
                return_condition, settlement_status)
           VALUES (:i, :w, :p, :q, :r, 'good', 'needs_review')"""),
        {"i": str(rid), "w": str(wid), "p": str(pid), "q": qty, "r": reason})
    await db.commit()
    return rid


async def _owed(db, cid):
    """What the sales desk would chase this customer for."""
    statement = await customer_debt.outstanding_for_customer(
        db, customer_id=cid)
    return float(statement["total_outstanding"])


# ---------------------------------------------------------------------------
# Valuation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_return_is_valued_at_the_price_it_sold_for(db):
    """Not at today's price. Revaluing would restate a settled credit."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    oid, lid, _ = await _order(db, cid, pid, qty=100, price=1200)
    rid = await _return(db, wid, pid, qty=10)

    linked = await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    assert linked["return_value"] == 12000.0

    # The price list moves; the return does not.
    await db.execute(text(
        "UPDATE sales_order_lines SET unit_price = 5000 WHERE id = :l"),
        {"l": str(lid)})
    stored = (await db.execute(text(
        "SELECT return_value FROM returned_stock WHERE id = :i"),
        {"i": str(rid)})).scalar()
    assert float(stored) == 12000.0


@pytest.mark.asyncio
async def test_a_return_cannot_be_hung_off_another_product(db):
    """Crediting a sale the goods were never part of."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    other = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, 'WOUND CLEX')"),
        {"i": str(other), "s": f"{MARK}{uuid.uuid4().hex[:8]}"})
    await db.commit()
    _, lid, _ = await _order(db, cid, other, qty=50, price=900)
    rid = await _return(db, wid, pid, qty=5)

    with pytest.raises(Exception) as err:
        await svc.link_to_order_line(
            db, return_id=rid, sales_order_line_id=lid, actor=user)
    assert "different product" in str(err.value)


@pytest.mark.asyncio
async def test_more_cannot_come_back_than_went_out(db):
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    _, lid, _ = await _order(db, cid, pid, qty=20, price=1000)
    rid = await _return(db, wid, pid, qty=25)

    with pytest.raises(Exception) as err:
        await svc.link_to_order_line(
            db, return_id=rid, sales_order_line_id=lid, actor=user)
    assert "only sold" in str(err.value)


# ---------------------------------------------------------------------------
# The waterfall
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unpaid_goods_coming_back_create_no_refund(db):
    """The whole point of this module.

    The customer never paid for these bandages, so there is nothing to pay
    back. What they owe drops instead.
    """
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    oid, lid, total = await _order(db, cid, pid, qty=100, price=1200)
    assert await _owed(db, cid) == 120000.0

    rid = await _return(db, wid, pid, qty=100)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    result = await svc.settle(db, return_id=rid, actor=user)
    await db.commit()

    assert result["credit_on_account"] == 0.0, "invented a refund"
    assert len(result["allocations"]) == 1
    assert result["allocations"][0]["amount"] == 120000.0
    assert result["allocations"][0]["is_originating_order"] is True
    assert await _owed(db, cid) == 0.0


@pytest.mark.asyncio
async def test_the_debt_screen_agrees_with_the_settlement(db):
    """The original defect: the ledger credited the customer and the sales
    screen went on chasing them for the same goods."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    oid, lid, _ = await _order(db, cid, pid, qty=100, price=1200)
    rid = await _return(db, wid, pid, qty=40)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    await svc.settle(db, return_id=rid, actor=user)
    await db.commit()

    statement = await customer_debt.outstanding_for_customer(db, customer_id=cid)
    order_row = next(i for i in statement["items"] if i["kind"] == "ORDER")
    assert order_row["credited_amount"] == 48000.0
    assert order_row["balance"] == 72000.0
    assert float(statement["total_outstanding"]) == 72000.0


@pytest.mark.asyncio
async def test_a_part_paid_order_splits_between_debt_and_credit(db):
    """Half the money is in the business and half is not."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    # 100 @ 1,200 = 120,000, of which 100,000 has been paid.
    oid, lid, _ = await _order(db, cid, pid, qty=100, price=1200, paid=100000)
    assert await _owed(db, cid) == 20000.0

    rid = await _return(db, wid, pid, qty=100)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    result = await svc.settle(db, return_id=rid, actor=user)
    await db.commit()

    assert result["allocations"][0]["amount"] == 20000.0
    assert result["credit_on_account"] == 100000.0
    assert await _owed(db, cid) == 0.0


@pytest.mark.asyncio
async def test_value_spills_onto_older_debt_before_becoming_a_refund(db):
    """A customer who owes money elsewhere is not handed cash."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    old_oid, _, _ = await _order(db, cid, pid, qty=30, price=1000, days_ago=90)
    oid, lid, _ = await _order(db, cid, pid, qty=100, price=1200, paid=120000)

    rid = await _return(db, wid, pid, qty=100)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    result = await svc.settle(db, return_id=rid, actor=user)
    await db.commit()

    # Its own order is fully paid, so the value goes to the older debt.
    assert result["allocations"][0]["amount"] == 30000.0
    assert result["allocations"][0]["is_originating_order"] is False
    assert result["credit_on_account"] == 90000.0
    assert await _owed(db, cid) == 0.0


@pytest.mark.asyncio
async def test_the_originating_order_is_credited_first(db):
    """Even when an older order is also open, the goods clear their own sale
    first -- otherwise the order the customer is querying never changes."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    await _order(db, cid, pid, qty=30, price=1000, days_ago=90)
    oid, lid, _ = await _order(db, cid, pid, qty=100, price=1200)

    rid = await _return(db, wid, pid, qty=10)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    result = await svc.settle(db, return_id=rid, actor=user)
    await db.commit()

    assert result["allocations"][0]["is_originating_order"] is True
    assert result["allocations"][0]["amount"] == 12000.0


@pytest.mark.asyncio
async def test_settling_twice_is_refused(db):
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    _, lid, _ = await _order(db, cid, pid, qty=100, price=1200)
    rid = await _return(db, wid, pid, qty=10)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    await svc.settle(db, return_id=rid, actor=user)
    await db.commit()

    with pytest.raises(Exception) as err:
        await svc.settle(db, return_id=rid, actor=user)
    assert "already been applied" in str(err.value)


@pytest.mark.asyncio
async def test_an_unlinked_return_cannot_be_settled(db):
    """Which is the state every return on the live system is in."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    rid = await _return(db, wid, pid, qty=10)

    with pytest.raises(Exception) as err:
        await svc.settle(db, return_id=rid, actor=user)
    assert "not linked" in str(err.value)


@pytest.mark.asyncio
async def test_a_credit_cannot_be_edited_or_deleted(db):
    """Money a customer was credited has to stay auditable."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    _, lid, _ = await _order(db, cid, pid, qty=100, price=1200)
    rid = await _return(db, wid, pid, qty=10)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    await svc.settle(db, return_id=rid, actor=user)
    await db.commit()

    with pytest.raises(Exception):
        await db.execute(text(
            "UPDATE return_credits SET amount = 1 WHERE return_id = :r"),
            {"r": str(rid)})
    await db.rollback()

    with pytest.raises(Exception):
        await db.execute(text(
            "DELETE FROM return_credits WHERE return_id = :r"),
            {"r": str(rid)})
    await db.rollback()


# ---------------------------------------------------------------------------
# The trail
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_trail_names_who_raised_the_order_and_who_took_the_return(db):
    user = await _actor(db, name="Chidi Okafor")
    clerk = await _actor(db, name="Ngozi Eze")
    cid, pid, wid = await _world(db)
    oid, lid, _ = await _order(db, cid, pid, qty=100, price=1200,
                               created_by=user)
    rid = await _return(db, wid, pid, qty=10)
    await db.execute(text(
        """UPDATE returned_stock
              SET recorded_by_user_id = :u, recorded_by_name = :n
            WHERE id = :i"""),
        {"u": str(clerk.id), "n": clerk.full_name, "i": str(rid)})
    await db.commit()
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=clerk)
    await db.commit()

    trail = await svc.trail(db, return_id=rid)
    assert trail["order_created_by"] == "Chidi Okafor"
    assert trail["recorded_by"] == "Ngozi Eze"
    assert trail["customer_name"] == "FAITH PHARMACY"

    steps = {s["step"]: s for s in trail["steps"]}
    assert "Order raised" in steps
    assert steps["Order raised"]["who"] == "Chidi Okafor"
    assert steps["Returned"]["who"] == "Ngozi Eze"


@pytest.mark.asyncio
async def test_a_step_nobody_recorded_says_so(db):
    """A blank reads as "nothing happened", which is a different claim."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    oid, lid, _ = await _order(db, cid, pid, qty=100, price=1200)
    rid = await _return(db, wid, pid, qty=10)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    await db.commit()

    trail = await svc.trail(db, return_id=rid)
    assert trail["order_created_by"] == "Not recorded"
    assert trail["recorded_by"] == "Not recorded"


@pytest.mark.asyncio
async def test_the_trail_shows_whether_the_customer_received_the_goods(db):
    """A return against goods that never arrived is a different conversation."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    oid, lid, _ = await _order(db, cid, pid, qty=100, price=1200)
    await db.execute(text(
        """INSERT INTO logistics_deliveries
               (delivery_number, sales_order_id, delivery_date, status)
           VALUES (:n, :o, CURRENT_DATE, 'delivered')"""),
        {"n": f"{MARK}DN-{uuid.uuid4().hex[:6]}", "o": str(oid)})
    await db.commit()
    rid = await _return(db, wid, pid, qty=10)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    await db.commit()

    trail = await svc.trail(db, return_id=rid)
    assert any(s["step"] == "Received by customer" for s in trail["steps"])


@pytest.mark.asyncio
async def test_an_unlinked_return_says_why_its_trail_is_empty(db):
    cid, pid, wid = await _world(db)
    rid = await _return(db, wid, pid, qty=10)

    trail = await svc.trail(db, return_id=rid)
    assert trail["note"] is not None
    assert "not linked" in trail["note"]
    assert [s["step"] for s in trail["steps"]] == ["Returned"]


@pytest.mark.asyncio
async def test_the_preview_changes_nothing(db):
    """Somebody has to be able to see the effect before agreeing to it."""
    user = await _actor(db)
    cid, pid, wid = await _world(db)
    _, lid, _ = await _order(db, cid, pid, qty=100, price=1200)
    rid = await _return(db, wid, pid, qty=10)
    await svc.link_to_order_line(
        db, return_id=rid, sales_order_line_id=lid, actor=user)
    await db.commit()

    before = await _owed(db, cid)
    plan = await svc.preview(db, return_id=rid)
    assert plan["allocations"][0]["amount"] == 12000.0
    assert await _owed(db, cid) == before, "a preview moved money"
