"""VAT treatment: zero-rated is not exempt, and nothing is guessed.

THE TESTS THAT MATTER
=====================
`test_a_credit_on_exempt_supplies_is_not_reclaimable` -- booking a reclaim the
company cannot collect is how a receivable turns into a write-off.

`test_vat_cannot_be_charged_from_an_unconfirmed_rate` -- an unchecked rate
produces invoices that look right and are wrong, and those go to customers.

`test_an_unclassified_product_is_not_quietly_zero_rated` -- "nobody decided"
and "we decided it is zero" must never share a value.
"""
from __future__ import annotations

import os
import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import vat as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "VATT-"

SHARED = """
CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE, name VARCHAR(255) NOT NULL
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_reason TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_of JSONB;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_by UUID;
CREATE TABLE IF NOT EXISTS sales_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID, status VARCHAR(32) NOT NULL DEFAULT 'pending',
    order_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    total_amount NUMERIC(18,2) DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sales_order_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sales_order_id UUID NOT NULL, product_id UUID,
    quantity NUMERIC(18,6) NOT NULL, unit_price NUMERIC(18,6) NOT NULL,
    line_total NUMERIC(18,2) NOT NULL
);
-- The database is shared and other files drop and recreate these tables in
-- an older shape, which makes the CREATEs above no-ops. Add what these tests
-- actually read, additively.
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS order_date TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS total_amount NUMERIC(18,2) DEFAULT 0;
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS line_total NUMERIC(18,2) DEFAULT 0;
ALTER TABLE products ADD COLUMN IF NOT EXISTS sku VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS customer_code VARCHAR(32);
CREATE TABLE IF NOT EXISTS purchase_invoices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_number VARCHAR(100), vendor_name VARCHAR(255),
    invoice_date DATE, tax_amount NUMERIC(18,2) DEFAULT 0,
    total_amount NUMERIC(18,2) DEFAULT 0, paid_amount NUMERIC(18,2) DEFAULT 0,
    status VARCHAR(30) DEFAULT 'pending'
);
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
        _apply(c, "n2023456789m_vat_treatment.py")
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
        f"""DELETE FROM sales_order_lines WHERE sales_order_id IN
                (SELECT id FROM sales_orders
                  WHERE order_number LIKE '{MARK}%')"""))
    await session.execute(text(
        f"DELETE FROM sales_orders WHERE order_number LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM products WHERE sku LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM customers WHERE customer_code LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM purchase_invoices WHERE invoice_number LIKE '{MARK}%'"))
    # The seeded config is shared, and confirming it in one test would leave
    # it confirmed for the next. Reset it to how the migration leaves it
    # rather than deleting it -- the migration only seeds when none exists.
    await session.execute(text(
        """UPDATE vat_configs SET is_confirmed = FALSE, confirmed_by = NULL,
                  confirmed_at = NULL, standard_rate = 7.500"""))
    await session.commit()


class Actor:
    id = uuid.uuid4()
    full_name = "Company Accountant"
    email = "acct@t.test"
    role = "admin"


async def _product(db, name="HERA-WOUND GEL 40G"):
    pid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, :n)"),
        {"i": str(pid), "s": f"{MARK}{uuid.uuid4().hex[:6]}", "n": name})
    await db.commit()
    return pid


async def _sale(db, product_id, amount):
    # sales_orders.customer_id is NOT NULL on the real table; the shared test
    # database carries the full shape, not the cut-down one declared above.
    cid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO customers (id, customer_code, name) "
        "VALUES (:i, :c, 'A Customer')"),
        {"i": str(cid), "c": f"{MARK}{uuid.uuid4().hex[:6]}"})
    oid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO sales_orders
               (id, order_number, customer_id, status, total_amount)
           VALUES (:i, :n, :c, 'delivered', :t)"""),
        {"i": str(oid), "n": f"{MARK}{uuid.uuid4().hex[:6].upper()}",
         "c": str(cid), "t": amount})
    await db.execute(text(
        """INSERT INTO sales_order_lines
               (sales_order_id, product_id, quantity, unit_price, line_total)
           VALUES (:o, :p, 1, :a, :a)"""),
        {"o": str(oid), "p": str(product_id), "a": amount})
    await db.commit()


async def _confirm_rate(db, rate="7.5"):
    await db.execute(text(
        """UPDATE vat_configs SET standard_rate = :r, is_confirmed = TRUE,
                  confirmed_by = 'Accountant', confirmed_at = NOW()"""),
        {"r": rate})
    await db.commit()


# ---------------------------------------------------------------------------
# The rate is not used until somebody signs for it
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_seeded_rate_arrives_unconfirmed(db):
    cfg = await svc.config(db)
    assert cfg["is_confirmed"] is False
    assert "UNVERIFIED" in cfg["name"] or "UNCONFIRMED" in (cfg["warning"] or "")


@pytest.mark.asyncio
async def test_vat_cannot_be_charged_from_an_unconfirmed_rate(db):
    """An unchecked rate makes invoices that look right and are wrong."""
    with pytest.raises(Exception) as err:
        await svc.rate_for(db, treatment="STANDARD")
    assert "unconfirmed" in str(err.value).lower()


@pytest.mark.asyncio
async def test_a_confirmed_rate_is_charged(db):
    await _confirm_rate(db)
    assert await svc.rate_for(db, treatment="STANDARD") == Decimal("7.500")
    assert await svc.vat_on(db, amount=200000, treatment="STANDARD") \
        == Decimal("15000.00")


@pytest.mark.asyncio
async def test_zero_rated_charges_nothing_even_when_confirmed(db):
    await _confirm_rate(db)
    assert await svc.vat_on(db, amount=200000, treatment="ZERO_RATED") \
        == Decimal("0.00")


@pytest.mark.asyncio
async def test_zero_rated_does_not_need_a_confirmed_rate(db):
    """Nothing times anything is nothing; refusing here would block invoicing
    medical products for no reason."""
    assert await svc.vat_on(db, amount=200000, treatment="ZERO_RATED") \
        == Decimal("0.00")


# ---------------------------------------------------------------------------
# Classifying
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_unclassified_product_is_not_quietly_zero_rated(db):
    """"Nobody decided" and "we decided it is zero" must not share a value."""
    await _product(db)
    out = await svc.classifications(db)
    mine = [i for i in out["items"] if i["sku"].startswith(MARK)]
    assert mine[0]["treatment"] is None
    assert out["unclassified"] >= 1
    assert "no VAT treatment recorded" in out["note"]


@pytest.mark.asyncio
async def test_a_classification_must_name_what_it_rests_on(db):
    pid = await _product(db)
    with pytest.raises(Exception) as err:
        await svc.classify(db, product_id=pid, treatment="ZERO_RATED",
                           basis="yes", actor=Actor())
    assert "rests on" in str(err.value)


@pytest.mark.asyncio
async def test_classifying_records_who_and_on_what_authority(db):
    pid = await _product(db)
    r = await svc.classify(
        db, product_id=pid, treatment="ZERO_RATED",
        basis="Nigeria Tax Act 2025 - medical and pharmaceutical products",
        actor=Actor())
    await db.commit()
    assert r["treatment"] == "ZERO_RATED"
    assert "recoverable" in r["means"]
    assert r["classified_by"] == "Company Accountant"


@pytest.mark.asyncio
async def test_an_invented_treatment_is_refused(db):
    pid = await _product(db)
    with pytest.raises(Exception) as err:
        await svc.classify(db, product_id=pid, treatment="NO_VAT_I_THINK",
                           basis="Somebody said so once", actor=Actor())
    assert "must be one of" in str(err.value)


# ---------------------------------------------------------------------------
# Whether a credit is actually money
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_credit_on_zero_rated_supplies_is_reclaimable(db):
    """The whole reason the distinction is worth recording."""
    pid = await _product(db)
    await svc.classify(db, product_id=pid, treatment="ZERO_RATED",
                       basis="Nigeria Tax Act 2025 - medical products",
                       actor=Actor())
    await db.commit()
    await _sale(db, pid, 500000)

    pos = await svc.claim_position(db, start=date.today(), end=date.today())
    assert pos["verdict"] == "RECLAIMABLE"
    assert "claimed back" in pos["detail"]


@pytest.mark.asyncio
async def test_a_credit_on_exempt_supplies_is_not_reclaimable(db):
    """Booking a reclaim the company cannot collect turns a receivable into a
    write-off."""
    pid = await _product(db)
    await svc.classify(db, product_id=pid, treatment="EXEMPT",
                       basis="Exempt schedule", actor=Actor())
    await db.commit()
    await _sale(db, pid, 500000)

    pos = await svc.claim_position(db, start=date.today(), end=date.today())
    assert pos["verdict"] == "NOT_RECLAIMABLE"
    assert "a cost, not a claim" in pos["detail"]


@pytest.mark.asyncio
async def test_unclassified_turnover_makes_the_answer_uncertain(db):
    """Better to say nobody knows than to assume in the company's favour."""
    classified = await _product(db, "HERA-WOUND GEL")
    unknown = await _product(db, "SOMETHING ELSE")
    await svc.classify(db, product_id=classified, treatment="ZERO_RATED",
                       basis="Nigeria Tax Act 2025 - medical products",
                       actor=Actor())
    await db.commit()
    await _sale(db, classified, 400000)
    await _sale(db, unknown, 100000)

    pos = await svc.claim_position(db, start=date.today(), end=date.today())
    assert pos["verdict"] == "UNCERTAIN"
    assert "cannot be stated" in pos["detail"]


@pytest.mark.asyncio
async def test_a_mixed_period_says_input_vat_must_be_apportioned(db):
    zero = await _product(db, "WOUND GEL")
    exempt = await _product(db, "EXEMPT THING")
    await svc.classify(db, product_id=zero, treatment="ZERO_RATED",
                       basis="Nigeria Tax Act 2025 - medical products",
                       actor=Actor())
    await svc.classify(db, product_id=exempt, treatment="EXEMPT",
                       basis="Exempt schedule", actor=Actor())
    await db.commit()
    await _sale(db, zero, 300000)
    await _sale(db, exempt, 200000)

    pos = await svc.claim_position(db, start=date.today(), end=date.today())
    assert pos["verdict"] == "PARTIAL"
    assert "apportioned" in pos["detail"]


@pytest.mark.asyncio
async def test_no_sales_is_not_a_claim(db):
    pos = await svc.claim_position(db, start=date(2001, 1, 1),
                                   end=date(2001, 1, 31))
    assert pos["verdict"] == "NO_SALES"


# ---------------------------------------------------------------------------
# Input VAT needs a document behind it
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_input_vat_without_an_invoice_number_is_refused(db):
    """The first thing an audit removes."""
    with pytest.raises(Exception) as err:
        await db.execute(text(
            """INSERT INTO purchase_invoices
                   (vendor_name, invoice_date, total_amount, tax_amount)
               VALUES ('A supplier', CURRENT_DATE, 100000, 7500)"""))
    await db.rollback()
    assert "CheckViolation" in str(err.value)


@pytest.mark.asyncio
async def test_a_purchase_with_no_vat_needs_no_document(db):
    """Not every purchase carries VAT, and this rule is about claims."""
    await db.execute(text(
        """INSERT INTO purchase_invoices
               (vendor_name, total_amount, tax_amount)
           VALUES ('A supplier', 100000, 0)"""))
    await db.commit()


# ---------------------------------------------------------------------------
# What the customer's copy says
# ---------------------------------------------------------------------------
# An invoice printing "VAT 0%" because somebody typed a zero says nothing
# about why. The why is the whole claim: zero-rated lets the company recover
# input VAT, exempt does not.

@pytest.mark.asyncio
async def test_a_zero_rated_invoice_states_its_basis(db):
    pid = await _product(db)
    await svc.classify(
        db, product_id=pid, treatment="ZERO_RATED",
        basis="Nigeria Tax Act 2025 - medical and pharmaceutical products",
        actor=Actor())
    await db.commit()

    out = await svc.classifications(db)
    mine = next(i for i in out["items"] if i["product_id"] == str(pid))
    assert mine["basis"].startswith("Nigeria Tax Act 2025")
    assert "recoverable" in mine["means"]


@pytest.mark.asyncio
async def test_exempt_and_zero_rated_do_not_read_the_same(db):
    """They put the same figure on the invoice and mean opposite things for
    what the company can reclaim."""
    zero = await _product(db, "WOUND GEL")
    exempt = await _product(db, "SOMETHING EXEMPT")
    await svc.classify(db, product_id=zero, treatment="ZERO_RATED",
                       basis="Nigeria Tax Act 2025 - medical products",
                       actor=Actor())
    await svc.classify(db, product_id=exempt, treatment="EXEMPT",
                       basis="Exempt schedule", actor=Actor())
    await db.commit()

    out = await svc.classifications(db)
    z = next(i for i in out["items"] if i["product_id"] == str(zero))
    e = next(i for i in out["items"] if i["product_id"] == str(exempt))
    assert "IS recoverable" in z["means"]
    assert "NOT recoverable" in e["means"]
    assert z["means"] != e["means"]
