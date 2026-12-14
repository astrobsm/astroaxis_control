"""The screen and the printed invoice must quote the same figure.

MALAKI PHARMARCY's invoice said a previous balance of 1,055,200. The Payment
Tracking screen said 802,700. Neither was a rounding error and neither was a
stale cache: they were two different queries answering the same question.

The screen summed INVOICES. Invoices are created lazily in this system
(`receivables.ensure_invoice_for_order`), so an unpaid order has no invoice
row until somebody happens to generate one -- and every such order was
invisible to the screen while appearing on the customer's own statement. The
invoice-based query also never subtracted returned goods.

`customer_debt` owns the definition and always has; its docstring says it is
"the only place that answers the question". It was not. These tests make that
true by failing when any reader drifts off it.

THE TEST THAT MATTERS
=====================
`test_an_order_with_no_invoice_is_owed_on_every_screen` -- the exact shape of
what the customer was shown. One order, no invoice row, and every reader has
to see it.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import customer_debt as cd
from app.services import receivables as rcv

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "ONEDEF-"

SHARED = """
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE, name VARCHAR(255) NOT NULL
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_reason TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_of JSONB;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS email VARCHAR(255);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS address TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS credit_limit NUMERIC(18,2) DEFAULT 0;
-- The reminder endpoint loads Customer through the ORM, which selects
-- every mapped column.
ALTER TABLE customers ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();
-- The ORM selects every mapped column, so a fixture that omits one
-- breaks any endpoint that loads the model.
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_by UUID;
CREATE TABLE IF NOT EXISTS sales_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID, status VARCHAR(32) NOT NULL DEFAULT 'pending',
    payment_status VARCHAR(32) NOT NULL DEFAULT 'unpaid',
    order_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    required_date TIMESTAMPTZ,
    total_amount NUMERIC(18,2) DEFAULT 0, notes TEXT, created_by UUID
);
-- Additive only. Many test files share this database and each creates
-- `sales_orders` with the columns it happens to need, so the table that is
-- already there may be missing any of these.
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS required_date TIMESTAMPTZ;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS payment_status VARCHAR(32) NOT NULL DEFAULT 'unpaid';
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS order_date TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'pending';
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS total_amount NUMERIC(18,2) DEFAULT 0;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS customer_id UUID;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS customer_id UUID;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS due_date TIMESTAMPTZ;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS invoice_date TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS total_amount NUMERIC(18,2) DEFAULT 0;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'pending';
ALTER TABLE payments ADD COLUMN IF NOT EXISTS invoice_id UUID;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS payment_method VARCHAR(50) DEFAULT 'cash';
ALTER TABLE payments ADD COLUMN IF NOT EXISTS amount NUMERIC(18,2) DEFAULT 0;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS reference VARCHAR(128);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS payment_date TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS unit VARCHAR(32);
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS product_id UUID;
CREATE TABLE IF NOT EXISTS invoices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID, sales_order_id UUID,
    invoice_date TIMESTAMPTZ DEFAULT NOW(), due_date TIMESTAMPTZ,
    total_amount NUMERIC(18,2) DEFAULT 0,
    paid_amount NUMERIC(18,2) DEFAULT 0,
    status VARCHAR(32) NOT NULL DEFAULT 'pending', notes TEXT
);
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS sales_order_id UUID;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS paid_amount NUMERIC(18,2) DEFAULT 0;
CREATE TABLE IF NOT EXISTS payments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id UUID, amount NUMERIC(18,2) NOT NULL,
    payment_method VARCHAR(50) DEFAULT 'cash',
    payment_date TIMESTAMPTZ DEFAULT NOW(), reference VARCHAR(128), notes TEXT
);
CREATE TABLE IF NOT EXISTS sales_order_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sales_order_id UUID, product_id UUID,
    quantity NUMERIC(18,6) DEFAULT 0, unit_price NUMERIC(18,2) DEFAULT 0,
    line_total NUMERIC(18,2) DEFAULT 0, unit VARCHAR(32)
);
CREATE TABLE IF NOT EXISTS customer_opportunity_actions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    opportunity_key TEXT NOT NULL,
    customer_id UUID,
    opportunity_type TEXT,
    outcome TEXT NOT NULL,
    potential_value NUMERIC(18,2),
    reason_at_action TEXT,
    note TEXT,
    snoozed_until TIMESTAMPTZ,
    actor_id UUID,
    actor_name VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS opportunity_key TEXT;
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS customer_id UUID;
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS opportunity_type TEXT;
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS outcome TEXT;
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS potential_value NUMERIC(18,2);
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS reason_at_action TEXT;
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS note TEXT;
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS snoozed_until TIMESTAMPTZ;
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS actor_id UUID;
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS actor_name VARCHAR(255);
ALTER TABLE customer_opportunity_actions ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();
CREATE TABLE IF NOT EXISTS legacy_debts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    debt_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID NOT NULL REFERENCES customers(id),
    description TEXT NOT NULL,
    original_amount NUMERIC(18,2) NOT NULL,
    paid_amount NUMERIC(18,2) NOT NULL DEFAULT 0,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    debt_date DATE NOT NULL, due_date DATE, notes TEXT, created_by UUID,
    created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS legacy_debt_payments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    legacy_debt_id UUID NOT NULL REFERENCES legacy_debts(id) ON DELETE CASCADE,
    amount NUMERIC(18,2) NOT NULL,
    payment_method VARCHAR(50) NOT NULL DEFAULT 'bank_transfer',
    payment_date TIMESTAMPTZ DEFAULT NOW(), reference VARCHAR(128), notes TEXT
);
"""


CREDIT_VIEW = """
DO $$ BEGIN
  IF to_regclass('public.order_credit_totals') IS NULL THEN
    EXECUTE 'CREATE VIEW order_credit_totals AS
               SELECT so.id AS sales_order_id, 0::numeric AS credited
                 FROM sales_orders so WHERE false';
  END IF;
END $$;
"""


def _apply(conn, name):
    """Run one migration against this connection, as the other fixtures do."""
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
        # Created only if absent. Other test files share this database and
        # some create the REAL view; CREATE OR REPLACE would silently swap in
        # this stub and make returns stop reducing debt across the suite.
        # Kept out of SHARED because it contains semicolons of its own.
        c.execute(text(CREDIT_VIEW))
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
        "DELETE FROM payments WHERE invoice_id IN (SELECT i.id FROM invoices i "
        "JOIN sales_orders so ON so.id = i.sales_order_id "
        "WHERE so.order_number LIKE :m)"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM invoices WHERE sales_order_id IN "
        "(SELECT id FROM sales_orders WHERE order_number LIKE :m)"),
        {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM sales_order_lines WHERE sales_order_id IN "
        "(SELECT id FROM sales_orders WHERE order_number LIKE :m)"),
        {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM sales_orders WHERE order_number LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM legacy_debt_payments WHERE legacy_debt_id IN "
        "(SELECT id FROM legacy_debts WHERE debt_number LIKE :m)"),
        {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM legacy_debts WHERE debt_number LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM customers WHERE name LIKE :m"), {"m": MARK + "%"})
    await session.commit()


async def _customer(session, name="MISMATCH PHARMACY"):
    cid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO customers (id, name, customer_code, phone) "
        "VALUES (:i, :n, :c, '+2348000000000')"),
        {"i": str(cid), "n": MARK + name, "c": MARK + cid.hex[:8]})
    await session.commit()
    return cid


async def _order(session, customer_id, total, *, paid=0, with_invoice=True,
                 days_ago=40):
    oid = uuid.uuid4()
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    await session.execute(text(
        "INSERT INTO sales_orders "
        "  (id, order_number, customer_id, status, order_date, required_date,"
        "   total_amount) "
        # One parameter per column, cast. Binding :d to two columns made
        # this statement unpreparable the moment one of them drifted to
        # DATE in another module's DDL -- see conftest's type repair.
        "VALUES (:i, :n, :c, 'confirmed', CAST(:d1 AS timestamptz), "
        "        CAST(:d2 AS timestamptz), :t)"),
        {"i": str(oid), "n": MARK + oid.hex[:10], "c": str(customer_id),
         "d1": when, "d2": when, "t": total})

    if with_invoice:
        iid = uuid.uuid4()
        await session.execute(text(
            "INSERT INTO invoices "
            "  (id, invoice_number, customer_id, sales_order_id, invoice_date,"
            "   due_date, total_amount, paid_amount, status) "
            "VALUES (:i, :n, :c, :o, CAST(:d1 AS timestamptz), "
            "        CAST(:d2 AS timestamptz), :t, :p, :s)"),
            {"i": str(iid), "n": MARK + iid.hex[:10], "c": str(customer_id),
             "o": str(oid), "d1": when, "d2": when, "t": total, "p": paid,
             "s": "partial" if paid else "pending"})
        if paid:
            # payment_method is NOT NULL in the shape other test files
            # leave behind, so it is supplied explicitly.
            await session.execute(text(
                "INSERT INTO payments (invoice_id, amount, payment_method) "
                "VALUES (:i, :a, 'cash')"),
                {"i": str(iid), "a": paid})
    await session.commit()
    return oid


# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_order_with_no_invoice_is_owed_on_every_screen(db):
    """The exact shape of what MALAKI PHARMARCY was shown."""
    cid = await _customer(db)
    await _order(db, cid, Decimal("559500.00"), with_invoice=True)
    await _order(db, cid, Decimal("252500.00"), with_invoice=False)

    expected = Decimal("812000.00")

    # 1. the statement printed on the customer's invoice
    position = await cd.outstanding_for_customer(db, customer_id=cid)
    assert position["total_outstanding"] == expected

    # 2. the debtors list behind the Payment Tracking screen
    listed = [r for r in await cd.outstanding_all_customers(db)
              if r["customer_id"] == str(cid)]
    assert listed, "a customer with an uninvoiced order vanished from the list"
    assert listed[0]["total_balance"] == expected, (
        "the debtors list disagrees with the printed statement -- the "
        "uninvoiced order is missing, which is the original bug")

    # 3. the customer's own timeline
    from app.services.customer_timeline import summary
    timeline = await summary(db, customer_id=cid)
    assert Decimal(str(timeline["outstanding"])) == expected, (
        "the customer timeline disagrees with the printed statement")


@pytest.mark.asyncio
async def test_company_receivables_see_the_uninvoiced_order(db):
    before = await rcv.outstanding_receivables(db)
    cid = await _customer(db, "RECEIVABLES CHECK LTD")
    await _order(db, cid, Decimal("400000.00"), with_invoice=False)

    after = await rcv.outstanding_receivables(db)
    assert after - before == Decimal("400000.00"), (
        "total receivables missed an uninvoiced order, so the balance sheet "
        "understated assets by its value")


@pytest.mark.asyncio
async def test_a_part_paid_order_is_owed_only_for_the_remainder(db):
    cid = await _customer(db, "PART PAID STORES")
    await _order(db, cid, Decimal("368700.00"), paid=Decimal("125500.00"))

    position = await cd.outstanding_for_customer(db, customer_id=cid)
    assert position["total_outstanding"] == Decimal("243200.00")

    listed = [r for r in await cd.outstanding_all_customers(db)
              if r["customer_id"] == str(cid)][0]
    assert listed["total_balance"] == Decimal("243200.00")


@pytest.mark.asyncio
async def test_the_debtors_list_and_the_statement_agree_for_everyone(db):
    """Not one customer, every customer. A mismatch anywhere is the bug."""
    a = await _customer(db, "AGREE ONE")
    b = await _customer(db, "AGREE TWO")
    await _order(db, a, Decimal("100000.00"), with_invoice=False)
    await _order(db, a, Decimal("50000.00"), paid=Decimal("20000.00"))
    await _order(db, b, Decimal("75000.00"), with_invoice=True)
    await db.execute(text(
        "INSERT INTO legacy_debts (debt_number, customer_id, description,"
        "  original_amount, paid_amount, debt_date) "
        "VALUES (:n, :c, 'carried over', 90000, 15000, :d)"),
        {"n": MARK + uuid.uuid4().hex[:10], "c": str(b),
         "d": date.today() - timedelta(days=300)})
    await db.commit()

    listed = {r["customer_id"]: r["total_balance"]
              for r in await cd.outstanding_all_customers(db)}
    for cid in (a, b):
        statement = (await cd.outstanding_for_customer(
            db, customer_id=cid))["total_outstanding"]
        assert listed.get(str(cid)) == statement, (
            "customer %s: the debtors list says %s and the printed statement "
            "says %s" % (cid, listed.get(str(cid)), statement))


@pytest.mark.asyncio
async def test_the_whatsapp_reminder_quotes_the_statement_figure(db):
    """A customer told two different figures by the same supplier."""
    from app.api.payment_tracking import generate_reminder_message
    cid = await _customer(db, "REMINDER CHECK CLINIC")
    await _order(db, cid, Decimal("559500.00"), with_invoice=True)
    await _order(db, cid, Decimal("252500.00"), with_invoice=False)

    result = await generate_reminder_message(cid, session=db)
    statement = (await cd.outstanding_for_customer(
        db, customer_id=cid))["total_outstanding"]

    assert result["total_balance"] == float(statement), (
        "the reminder sent to the customer quotes a different figure from "
        "their own invoice")
    assert "812,000.00" in result["whatsapp_message"]
    assert result["whatsapp_message"] is not None


@pytest.mark.asyncio
async def test_a_customer_owing_only_an_uninvoiced_order_still_gets_a_reminder(db):
    """The guard used to test an invoice query and said 'nothing owed'."""
    from app.api.payment_tracking import generate_reminder_message
    cid = await _customer(db, "UNINVOICED ONLY LTD")
    await _order(db, cid, Decimal("310000.00"), with_invoice=False)

    result = await generate_reminder_message(cid, session=db)
    assert result["whatsapp_message"] is not None, (
        "a customer whose only debt is an uninvoiced order was told there was "
        "no outstanding debt")
    assert result["total_balance"] == 310000.00
