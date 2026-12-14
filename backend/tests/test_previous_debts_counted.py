"""Debt carried over from before the ERP is still debt.

Some customers owed money that was typed into `legacy_debts` rather than
invoiced through the app. Three readings of "what is owed" left it out
entirely -- company-wide receivables, the customer timeline, and the
who-to-contact queue -- so a customer whose only debt predated the software
read as settled, and nobody was ever told to call them.

THE TESTS THAT MATTER
=====================
`test_total_receivables_includes_previous_debt` -- the figure that reaches the
balance sheet. Leaving previous debt out understated assets by the whole of
the carried-over book.

`test_a_previous_debt_marked_paid_still_counts_if_money_is_on_it` --
`legacy_debts.status` is a stored flag that nothing recomputes when a payment
lands. Asking it rather than the payment rows is how debts went missing.

`test_a_customer_with_only_previous_debt_is_chased` -- the whole point. The
money is owed; which book it sits in is an accident of when the company
started using the app.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import receivables as rcv

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "PREVDEBT-"

# The previous-debt tables are created lazily by their own API module rather
# than by a migration, so the test creates them exactly as the app does.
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
    debt_date DATE NOT NULL,
    due_date DATE,
    notes TEXT,
    created_by UUID,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS legacy_debt_payments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    legacy_debt_id UUID NOT NULL REFERENCES legacy_debts(id) ON DELETE CASCADE,
    amount NUMERIC(18,2) NOT NULL,
    payment_method VARCHAR(50) NOT NULL DEFAULT 'bank_transfer',
    payment_date TIMESTAMPTZ DEFAULT NOW(),
    reference VARCHAR(128), notes TEXT
);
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
        "DELETE FROM legacy_debt_payments WHERE legacy_debt_id IN "
        "(SELECT id FROM legacy_debts WHERE debt_number LIKE :m)"),
        {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM legacy_debts WHERE debt_number LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM customers WHERE name LIKE :m"), {"m": MARK + "%"})
    await session.commit()


async def _customer(session, name="OLD BOOK PHARMACY"):
    cid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO customers (id, name, customer_code) VALUES (:i, :n, :c)"),
        {"i": str(cid), "n": MARK + name, "c": MARK + cid.hex[:8]})
    await session.commit()
    return cid


async def _previous_debt(session, customer_id, amount, paid=0,
                         status="pending", days_ago=400):
    did = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO legacy_debts "
        "  (id, debt_number, customer_id, description, original_amount,"
        "   paid_amount, status, debt_date, due_date) "
        "VALUES (:i, :n, :c, 'Goods supplied before the ERP', :a, :p, :s,"
        "        :d, :d)"),
        # The date is computed here rather than as CURRENT_DATE - :d.
        # A bound integer in that expression has no inferable type, so
        # Postgres rejects it against a DATE column.
        {"i": str(did), "n": MARK + did.hex[:10], "c": str(customer_id),
         "a": amount, "p": paid, "s": status,
         "d": date.today() - timedelta(days=days_ago)})
    if paid:
        await session.execute(text(
            "INSERT INTO legacy_debt_payments (legacy_debt_id, amount) "
            "VALUES (:d, :a)"), {"d": str(did), "a": paid})
    await session.commit()
    return did


# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_total_receivables_includes_previous_debt(db):
    before = await rcv.outstanding_receivables(db)
    cid = await _customer(db)
    await _previous_debt(db, cid, Decimal("250000.00"))

    after = await rcv.outstanding_receivables(db)
    assert after - before == Decimal("250000.00"), (
        "previous debt is missing from total receivables; the balance sheet "
        "understates assets by the whole carried-over book")


@pytest.mark.asyncio
async def test_the_breakdown_says_which_book_the_money_is_in(db):
    before = await rcv.receivables_breakdown(db)
    cid = await _customer(db)
    await _previous_debt(db, cid, Decimal("90000.00"), paid=Decimal("30000.00"))

    parts = await rcv.receivables_breakdown(db)
    assert parts["total"] == parts["invoiced"] + parts["previous"]
    assert parts["previous"] - before["previous"] == Decimal("60000.00"), (
        "a part-paid previous debt must leave its remainder outstanding")
    assert parts["invoiced"] == before["invoiced"], (
        "a previous debt leaked into the invoiced book")


@pytest.mark.asyncio
async def test_a_previous_debt_marked_paid_still_counts_if_money_is_on_it(db):
    """The stored flag is a summary. The payment rows are the record."""
    before = await rcv.legacy_outstanding(db)
    cid = await _customer(db)
    # The flag says settled; only part of the money ever arrived.
    await _previous_debt(db, cid, Decimal("100000.00"),
                         paid=Decimal("40000.00"), status="paid")

    after = await rcv.legacy_outstanding(db)
    assert after - before == Decimal("60000.00"), (
        "a debt flagged 'paid' with money still on it vanished from "
        "receivables -- status was trusted over the payment rows")


@pytest.mark.asyncio
async def test_a_fully_paid_previous_debt_leaves_nothing_outstanding(db):
    before = await rcv.legacy_outstanding(db)
    cid = await _customer(db)
    await _previous_debt(db, cid, Decimal("75000.00"), paid=Decimal("75000.00"),
                         status="pending")

    after = await rcv.legacy_outstanding(db)
    assert after == before, (
        "a settled debt still flagged 'pending' must not be chased")


@pytest.mark.asyncio
async def test_overpayment_does_not_create_a_negative_receivable(db):
    """A customer in credit must not cancel out somebody else's real balance."""
    before = await rcv.legacy_outstanding(db)
    cid = await _customer(db)
    await _previous_debt(db, cid, Decimal("50000.00"), paid=Decimal("80000.00"))

    after = await rcv.legacy_outstanding(db)
    assert after == before, (
        "an overpaid debt went negative and silently reduced the total owed "
        "by other customers")


@pytest.mark.asyncio
async def test_a_customer_with_only_previous_debt_is_chased(db):
    from app.services import opportunities as opp
    cid = await _customer(db, "ONLY OLD DEBT CLINIC")
    await _previous_debt(db, cid, Decimal("310000.00"), days_ago=500)

    # Through the PUBLIC queue, not the private helper -- a working query
    # that nobody calls is the same as no query at all.
    q = await opp.queue(db, limit=500, types=["PREVIOUS_DEBT"])
    mine = [f for f in q["items"] if f["customer_id"] == str(cid)]
    assert mine, (
        "a customer whose only debt predates the ERP never reached the "
        "who-to-contact list, so nobody was ever told to call them")
    assert mine[0]["potential_value"] == 310000.00
    assert mine[0]["type"] == "PREVIOUS_DEBT"
    assert mine[0]["days_overdue"] >= 500


@pytest.mark.asyncio
async def test_a_settled_previous_debt_is_not_chased(db):
    from app.services import opportunities as opp
    cid = await _customer(db, "SETTLED LONG AGO STORES")
    await _previous_debt(db, cid, Decimal("40000.00"), paid=Decimal("40000.00"))

    q = await opp.queue(db, limit=500, types=["PREVIOUS_DEBT"])
    assert not [f for f in q["items"] if f["customer_id"] == str(cid)], (
        "a customer who has paid in full was put on the chase list")


@pytest.mark.asyncio
async def test_the_customer_timeline_counts_both_books(db):
    from app.services.customer_timeline import summary
    cid = await _customer(db, "TIMELINE TEST PHARMACY")
    await _previous_debt(db, cid, Decimal("120000.00"), paid=Decimal("20000.00"))

    s = await summary(db, customer_id=cid)
    assert s["outstanding_previous"] == 100000.00, (
        "the customer timeline ignored previous debt, so a statement said "
        "the customer owed nothing")
    assert s["outstanding"] == s["outstanding_invoiced"] + s["outstanding_previous"]
