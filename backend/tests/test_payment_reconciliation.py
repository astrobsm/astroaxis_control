"""A receipt follows money. It never stands in for it.

THE TESTS THAT MATTER
=====================
`test_a_receipt_cannot_be_issued_without_a_payment` -- the rule that stops the
thirty becoming thirty-one. A flag saying paid is not money.

`test_a_part_payment_leaves_the_rest_owing` -- the balance has to land on the
customer's statement, or a part payment quietly becomes a write-off.

`test_the_balance_on_a_receipt_is_the_balance_of_that_day` -- a receipt
reprinted next year must say what it said when it was handed over.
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

from app.services import payment_reconciliation as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "PREC-"

SHARED = """
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE, name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS sales_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID, status VARCHAR(32) NOT NULL DEFAULT 'pending',
    payment_status VARCHAR(32) NOT NULL DEFAULT 'unpaid',
    payment_date TIMESTAMPTZ,
    order_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    total_amount NUMERIC(18,2) DEFAULT 0, created_by UUID
);
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS payment_date TIMESTAMPTZ;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS order_date TIMESTAMPTZ DEFAULT NOW();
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


# The columns the debt queries need on `invoices`, applied additively after
# this file's own DDL. These test files share one database and several DROP
# ... CASCADE each other's tables, so without this a file inherits whatever
# shape the previous one happened to leave behind.
DEBT_SCHEMA = """
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS sales_order_id UUID;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS customer_id UUID;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS invoice_date TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS due_date TIMESTAMPTZ;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS total_amount NUMERIC(18,2) DEFAULT 0;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS paid_amount NUMERIC(18,2) DEFAULT 0;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS status VARCHAR(32) DEFAULT 'pending';
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS notes TEXT;
-- invoice_lines is built by whichever file ran last. These are the
-- columns ensure_invoice_for_order writes. No semicolons in this
-- comment: the fixture splits the schema on them, and one inside a
-- comment cuts the statement in half.
CREATE TABLE IF NOT EXISTS invoice_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid()
);
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS invoice_id UUID;
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS product_id UUID;
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS quantity NUMERIC(18,6) DEFAULT 0;
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS unit_price NUMERIC(18,2) DEFAULT 0;
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS line_total NUMERIC(18,2) DEFAULT 0;
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS unit_cost NUMERIC(18,2);
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS cost_total NUMERIC(18,2);
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS cost_source VARCHAR(32);
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS batch_id UUID;
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS batch_number VARCHAR(64);
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS manufactured_on DATE;
ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS expiry_date DATE;
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS unit_cost NUMERIC(18,2);
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS cost_total NUMERIC(18,2);
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS cost_source VARCHAR(32);
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS batch_id UUID;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS required_date TIMESTAMPTZ;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS status VARCHAR(32) DEFAULT 'pending';
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS customer_id UUID;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS order_date TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS total_amount NUMERIC(18,2) DEFAULT 0;
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS unit VARCHAR(32);
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS product_id UUID;
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS quantity NUMERIC(18,6) DEFAULT 0;
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS unit_price NUMERIC(18,2) DEFAULT 0;
ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS line_total NUMERIC(18,2) DEFAULT 0;
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS payment_status VARCHAR(32) DEFAULT 'unpaid';
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS customer_code VARCHAR(32);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS email VARCHAR(255);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS address TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS credit_limit NUMERIC(18,2) DEFAULT 0;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_reason TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_of JSONB;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
-- The ORM selects every mapped column, so a fixture that omits one
-- breaks any endpoint that loads the model.
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();
"""

# `order_credit_totals` is a VIEW in production (migration j2023456789i); the
# debt queries LEFT JOIN it to subtract returned goods. A DROP TABLE ...
# CASCADE on sales_orders takes it with them, so it is recreated here when
# absent -- and never replaced, so a file that needs the real one can define
# it instead.
CREDIT_VIEW = """
DO $$ BEGIN
  IF to_regclass('public.order_credit_totals') IS NULL THEN
    EXECUTE 'CREATE VIEW order_credit_totals AS
               SELECT so.id AS sales_order_id, 0::numeric AS credited
                 FROM sales_orders so WHERE false';
  END IF;
END $$;
"""


@pytest_asyncio.fixture
async def db():
    seng = create_engine(TEST_DB.replace("+asyncpg", ""), future=True)
    with seng.connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SHARED.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        for stmt in DEBT_SCHEMA.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.execute(text(CREDIT_VIEW))
        c.commit()
        # ensure_invoice_for_order copies batch details onto the
        # invoice lines, so that migration is a real dependency here.
        _apply(c, "k2023456789j_batch_traceability.py")
        _apply(c, "q2023456789p_receipt_payments.py")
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
        "ALTER TABLE payment_reconciliations DISABLE TRIGGER USER"))
    await session.execute(text(
        f"""DELETE FROM payment_reconciliations WHERE sales_order_id IN
                (SELECT id FROM sales_orders
                  WHERE order_number LIKE '{MARK}%')"""))
    await session.execute(text(
        "ALTER TABLE payment_reconciliations ENABLE TRIGGER USER"))
    # Recording a payment triggers the settlement engine, which references
    # the payment row. Its allocations go first or the delete is refused --
    # and settlements are append-only by design, so the guard comes off for
    # this statement and straight back on.
    await session.execute(text(
        "ALTER TABLE settlements DISABLE TRIGGER USER"))
    await session.execute(text(
        f"""DELETE FROM settlements WHERE payment_id IN
                (SELECT p.id FROM payments p JOIN invoices i
                   ON i.id = p.invoice_id JOIN sales_orders so
                   ON so.id = i.sales_order_id
                 WHERE so.order_number LIKE '{MARK}%')"""))
    await session.execute(text(
        "ALTER TABLE settlements ENABLE TRIGGER USER"))
    await session.execute(text(
        f"""DELETE FROM payments WHERE invoice_id IN
                (SELECT i.id FROM invoices i JOIN sales_orders so
                   ON so.id = i.sales_order_id
                 WHERE so.order_number LIKE '{MARK}%')"""))
    await session.execute(text(
        f"""DELETE FROM invoices WHERE sales_order_id IN
                (SELECT id FROM sales_orders
                  WHERE order_number LIKE '{MARK}%')"""))
    await session.execute(text(
        f"DELETE FROM sales_orders WHERE order_number LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM customers WHERE customer_code LIKE '{MARK}%'"))
    await session.commit()


class Actor:
    id = uuid.uuid4()
    full_name = "Okoye Ijeoma"
    email = "cc@t.test"
    role = "admin"


async def _order(db, *, total=8750, flagged="unpaid", name="Kingsley"):
    cid, oid = uuid.uuid4(), uuid.uuid4()
    await db.execute(text(
        "INSERT INTO customers (id, customer_code, name) VALUES (:i, :c, :n)"),
        {"i": str(cid), "c": f"{MARK}{uuid.uuid4().hex[:6]}", "n": name})
    # The flag date is decided here rather than in a CASE: binding one
    # parameter both as a column value and inside a comparison leaves asyncpg
    # unable to deduce a single type for it, and it refuses the statement.
    # Documented in messaging.set_consent.
    from datetime import datetime, timezone
    flagged_at = None if flagged == "unpaid" else datetime.now(timezone.utc)
    await db.execute(text(
        """INSERT INTO sales_orders
               (id, order_number, customer_id, status, payment_status,
                payment_date, total_amount)
           VALUES (:i, :n, :c, 'completed', :p, :pd, :t)"""),
        {"i": str(oid), "n": f"{MARK}{uuid.uuid4().hex[:8].upper()}",
         "c": str(cid), "p": flagged, "pd": flagged_at, "t": total})
    await db.commit()
    return oid


# ---------------------------------------------------------------------------
# Finding what cannot be explained
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_order_flagged_paid_with_no_money_is_found(db):
    oid = await _order(db, flagged="paid")
    out = await svc.mismatches(db)
    mine = [i for i in out["items"] if i["sales_order_id"] == str(oid)]
    assert mine, "the mismatch was not reported"
    assert mine[0]["flagged"] == "paid"
    assert "no payment recorded" in out["note"]


@pytest.mark.asyncio
async def test_an_unpaid_order_is_not_a_mismatch(db):
    """Owing money is not a contradiction; it is a debt."""
    oid = await _order(db, flagged="unpaid")
    out = await svc.mismatches(db)
    assert not [i for i in out["items"] if i["sales_order_id"] == str(oid)]


@pytest.mark.asyncio
async def test_the_largest_decision_comes_first(db):
    small = await _order(db, total=5000, flagged="paid", name="Small")
    big = await _order(db, total=1602000, flagged="paid", name="Hospital")
    out = await svc.mismatches(db)
    mine = [i for i in out["items"]
            if i["sales_order_id"] in (str(small), str(big))]
    assert mine[0]["sales_order_id"] == str(big)


# ---------------------------------------------------------------------------
# Deciding
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_confirming_payment_stops_the_customer_being_chased(db):
    oid = await _order(db, total=8750, flagged="paid")
    r = await svc.confirm(
        db, sales_order_id=oid, amount=8750, payment_method="bank_transfer",
        paid_on=date.today(), reference="GTB/0099",
        reason="Confirmed against the August bank statement, line 14.",
        actor=Actor())
    await db.commit()
    assert r["balance"] == 0
    assert not [i for i in (await svc.mismatches(db))["items"]
                if i["sales_order_id"] == str(oid)]


@pytest.mark.asyncio
async def test_confirming_needs_to_say_how_you_know(db):
    """A correction nobody can account for is how this started."""
    oid = await _order(db, flagged="paid")
    with pytest.raises(Exception) as err:
        await svc.confirm(db, sales_order_id=oid, amount=8750,
                          payment_method="cash", paid_on=date.today(),
                          reference=None, reason="paid", actor=Actor())
    assert "how you know" in str(err.value)


@pytest.mark.asyncio
async def test_confirming_more_than_the_order_is_refused(db):
    oid = await _order(db, total=8750, flagged="paid")
    with pytest.raises(Exception) as err:
        await svc.confirm(db, sales_order_id=oid, amount=99999,
                          payment_method="cash", paid_on=date.today(),
                          reference=None,
                          reason="Checked the bank statement for August.",
                          actor=Actor())
    assert "more than the order total" in str(err.value)


@pytest.mark.asyncio
async def test_clearing_the_flag_makes_the_debt_real(db):
    oid = await _order(db, total=8750, flagged="paid")
    r = await svc.clear(
        db, sales_order_id=oid,
        reason="No record of this in the bank; marked paid in error.",
        actor=Actor())
    await db.commit()
    assert r["now_owing"] == 8750.0
    assert "says PAID" in r["note"], "nobody is told to contact the customer"

    status = (await db.execute(text(
        "SELECT payment_status FROM sales_orders WHERE id = :i"),
        {"i": str(oid)})).scalar()
    assert status == "unpaid"


@pytest.mark.asyncio
async def test_a_decision_is_recorded_against_a_name(db):
    oid = await _order(db, flagged="paid")
    await svc.clear(db, sales_order_id=oid,
                    reason="No record of this in the bank statement.",
                    actor=Actor())
    await db.commit()
    row = (await db.execute(text(
        """SELECT decision, decided_by, reason FROM payment_reconciliations
            WHERE sales_order_id = :i"""), {"i": str(oid)})).mappings().first()
    assert row["decision"] == "CLEARED"
    assert row["decided_by"] == "Okoye Ijeoma"


@pytest.mark.asyncio
async def test_a_decision_cannot_be_rewritten(db):
    oid = await _order(db, flagged="paid")
    await svc.clear(db, sales_order_id=oid,
                    reason="No record of this in the bank statement.",
                    actor=Actor())
    await db.commit()
    with pytest.raises(Exception):
        await db.execute(text(
            "DELETE FROM payment_reconciliations WHERE sales_order_id = :i"),
            {"i": str(oid)})
    await db.rollback()


@pytest.mark.asyncio
async def test_the_database_refuses_a_confirmation_with_no_figure(db):
    """'It was paid' with no amount is what created this mess."""
    oid = await _order(db, flagged="paid")
    with pytest.raises(Exception) as err:
        await db.execute(text(
            """INSERT INTO payment_reconciliations
                   (sales_order_id, decision, reason, decided_by)
               VALUES (:i, 'CONFIRMED', 'somebody said it was paid', 'x')"""),
            {"i": str(oid)})
    await db.rollback()
    assert "CheckViolation" in str(err.value)


# ---------------------------------------------------------------------------
# Taking payment, so a receipt always has money behind it
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_paying_in_full_settles_the_order(db):
    oid = await _order(db, total=8750)
    r = await svc.take_payment(db, sales_order_id=oid,
                               payment_method="cash", actor=Actor())
    await db.commit()
    assert r["amount_received"] == 8750.0
    assert r["balance_outstanding"] == 0
    assert r["is_part_payment"] is False
    assert r["receipt_number"].startswith("RCT-")


@pytest.mark.asyncio
async def test_a_part_payment_leaves_the_rest_owing(db):
    """Otherwise a part payment quietly becomes a write-off."""
    oid = await _order(db, total=8750)
    r = await svc.take_payment(db, sales_order_id=oid, amount=3000,
                               payment_method="cash", actor=Actor())
    await db.commit()
    assert r["amount_received"] == 3000.0
    assert r["balance_outstanding"] == 5750.0
    assert r["is_part_payment"] is True
    assert "remains outstanding" in r["note"]

    state = await svc.outstanding_on(db, sales_order_id=oid)
    assert state["outstanding"] == 5750.0


@pytest.mark.asyncio
async def test_two_part_payments_settle_the_order(db):
    oid = await _order(db, total=8750)
    await svc.take_payment(db, sales_order_id=oid, amount=3000,
                           payment_method="cash", actor=Actor())
    await db.commit()
    second = await svc.take_payment(db, sales_order_id=oid, amount=5750,
                                    payment_method="transfer", actor=Actor())
    await db.commit()
    assert second["balance_outstanding"] == 0
    assert second["is_part_payment"] is False


@pytest.mark.asyncio
async def test_overpaying_is_refused(db):
    oid = await _order(db, total=8750)
    with pytest.raises(Exception) as err:
        await svc.take_payment(db, sales_order_id=oid, amount=9000,
                               payment_method="cash", actor=Actor())
    assert "more than the" in str(err.value)


@pytest.mark.asyncio
async def test_paying_a_settled_order_again_is_refused(db):
    oid = await _order(db, total=8750)
    await svc.take_payment(db, sales_order_id=oid, payment_method="cash",
                           actor=Actor())
    await db.commit()
    with pytest.raises(Exception) as err:
        await svc.take_payment(db, sales_order_id=oid, payment_method="cash",
                               actor=Actor())
    assert "already settled" in str(err.value)


@pytest.mark.asyncio
async def test_a_payment_cannot_arrive_in_the_future(db):
    oid = await _order(db, total=8750)
    with pytest.raises(Exception) as err:
        await svc.take_payment(db, sales_order_id=oid, amount=1000,
                               payment_method="cash",
                               paid_on=date.today() + timedelta(days=3),
                               actor=Actor())
    assert "future" in str(err.value)


@pytest.mark.asyncio
async def test_the_balance_on_a_receipt_is_the_balance_of_that_day(db):
    """A receipt reprinted next year says what it said when handed over."""
    oid = await _order(db, total=8750)
    await svc.take_payment(db, sales_order_id=oid, amount=3000,
                           payment_method="cash", actor=Actor())
    await db.commit()
    await svc.take_payment(db, sales_order_id=oid, amount=5750,
                           payment_method="cash", actor=Actor())
    await db.commit()

    receipts = await svc.receipts_for(db, sales_order_id=oid)
    by_amount = {r["amount"]: r for r in receipts}
    assert by_amount[3000.0]["balance_after"] == 5750.0
    assert by_amount[5750.0]["balance_after"] == 0.0


@pytest.mark.asyncio
async def test_a_receipt_records_who_took_the_money(db):
    oid = await _order(db, total=8750)
    await svc.take_payment(db, sales_order_id=oid, payment_method="cash",
                           actor=Actor())
    await db.commit()
    receipts = await svc.receipts_for(db, sales_order_id=oid)
    assert receipts[0]["recorded_by"] == "Okoye Ijeoma"


@pytest.mark.asyncio
async def test_the_flag_disagreeing_with_the_payments_is_reported(db):
    """Exactly the fault this module exists to stop, so it is shown rather
    than hidden."""
    oid = await _order(db, total=8750, flagged="paid")
    state = await svc.outstanding_on(db, sales_order_id=oid)
    assert state["flag_disagrees"] is True
    assert state["outstanding"] == 8750.0


# ---------------------------------------------------------------------------
# The cause: an order that could declare itself paid
# ---------------------------------------------------------------------------
# The sales order form carried a payment status. Choosing 'paid' created the
# order already flagged, stamped payment_date, wrote no invoice and no Payment
# row, and the screen then downloaded a receipt. Thirty orders were made that
# way. These two tests are the reason there will not be a thirty-first.

import ast as _ast
from pathlib import Path as _Path

_SALES = _Path(__file__).resolve().parents[1] / "app" / "api" / "sales.py"


def _function(name):
    tree = _ast.parse(_SALES.read_text(encoding="utf-8"))
    for node in _ast.walk(tree):
        if (isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef))
                and node.name == name):
            return node
    raise AssertionError(f"{name} has been renamed or removed")


def test_creating_an_order_cannot_declare_it_paid():
    """The exact hole that produced the thirty."""
    src = _ast.unparse(_function("create_sales_order"))
    assert "'paid', 'partial'" in src or '"paid", "partial"' in src, \
        "create_sales_order no longer refuses a declared payment status"
    assert "payment_status='unpaid'" in src.replace(" ", ""), \
        "an order is no longer forced to start unpaid"


def test_updating_an_order_cannot_declare_it_paid():
    """The same hole on the update path: a blanket setattr over whatever the
    caller sent, with payment_status among the allowed fields."""
    src = _ast.unparse(_function("update_sales_order"))
    assert "payment_status" in src, \
        "update_sales_order no longer mentions payment_status at all"
    assert "pop" in src or "HTTPException" in src, \
        "update_sales_order sets payment_status without refusing it"


def test_the_receipt_is_issued_from_payments_not_the_flag():
    """A flag saying paid is not money."""
    src = _ast.unparse(_function("generate_receipt"))
    assert "payments" in src, \
        "generate_receipt no longer reads the payment rows"
    assert "balance_outstanding" in src.lower() or "receipt_balance" in src, \
        "generate_receipt no longer computes the outstanding balance"


def test_no_path_in_sales_assigns_a_paid_flag():
    """Catches the next one, wherever it is written."""
    tree = _ast.parse(_SALES.read_text(encoding="utf-8"))
    offenders = []
    for node in _ast.walk(tree):
        if not isinstance(node, _ast.Assign):
            continue
        if not (isinstance(node.value, _ast.Constant)
                and node.value.value in ("paid", "partial")):
            continue
        for target in node.targets:
            name = (target.attr if isinstance(target, _ast.Attribute)
                    else getattr(target, "id", ""))
            if name == "payment_status":
                offenders.append(f"line {node.lineno}")
    assert offenders == [], (
        "payment_status is assigned 'paid'/'partial' directly at "
        + ", ".join(offenders)
        + " -- it must be derived from the payments recorded")


@pytest.mark.asyncio
async def test_a_part_payment_tags_the_order_as_part_paid(db):
    """The sales list reads `payment_status`, so it has to say so.

    Recording the money without tagging the order left the Payment column
    reading "unpaid" on an order that had been part paid, which is the kind
    of disagreement that gets a customer chased for money they handed over.

    The flag is DERIVED here -- recomputed from the payments that exist --
    never assigned independently. A payment_status set on its own is what
    left thirty orders flagged paid with nothing behind them.
    """
    oid = await _order(db, total=10000)

    flag = (await db.execute(text(
        "SELECT payment_status FROM sales_orders WHERE id = :o"),
        {"o": str(oid)})).scalar()
    assert flag == 'unpaid'

    r = await svc.take_payment(db, sales_order_id=oid, amount=4000,
                               payment_method="cash", actor=Actor())
    await db.commit()
    assert r["order_payment_status"] == 'partial'

    row = (await db.execute(text(
        "SELECT payment_status, payment_date FROM sales_orders WHERE id = :o"),
        {"o": str(oid)})).mappings().first()
    assert row["payment_status"] == 'partial'
    assert row["payment_date"] is None, (
        "a part-paid order has not been paid on any date yet")


@pytest.mark.asyncio
async def test_settling_the_balance_tags_the_order_paid(db):
    oid = await _order(db, total=10000)
    await svc.take_payment(db, sales_order_id=oid, amount=4000,
                           payment_method="cash", actor=Actor())
    await db.commit()
    r = await svc.take_payment(db, sales_order_id=oid, amount=None,
                               payment_method="cash", actor=Actor())
    await db.commit()

    assert r["is_part_payment"] is False
    assert r["order_payment_status"] == 'paid'
    row = (await db.execute(text(
        "SELECT payment_status, payment_date FROM sales_orders WHERE id = :o"),
        {"o": str(oid)})).mappings().first()
    assert row["payment_status"] == 'paid'
    assert row["payment_date"] is not None, (
        "the date it was settled is what a receipt and the books both need")


@pytest.mark.asyncio
async def test_the_balance_is_still_chased_after_a_part_payment(db):
    """Recording money must not stop the rest being collected."""
    from app.services.customer_debt import outstanding_for_customer

    oid = await _order(db, total=10000)
    cid = (await db.execute(text(
        "SELECT customer_id FROM sales_orders WHERE id = :o"),
        {"o": str(oid)})).scalar()

    await svc.take_payment(db, sales_order_id=oid, amount=4000,
                           payment_method="cash", actor=Actor())
    await db.commit()

    position = await outstanding_for_customer(db, customer_id=cid)
    mine = [i for i in position["items"] if i["reference"]
            and str(oid) == i["id"]]
    assert mine, "a part-paid order must stay on the customer's statement"
    assert float(mine[0]["balance"]) == 6000.0
    assert float(mine[0]["paid_amount"]) == 4000.0, (
        "the statement has to show what was paid, or the customer queries it")


@pytest.mark.asyncio
async def test_marking_an_order_paid_creates_a_real_payment_row(db):
    """The whole point. "Mark Paid" used to set a flag and create nothing.

    Thirty orders worth 2.65m carry that flag today with not one naira
    recorded against them, because a button said paid and no money was ever
    written down. This asserts the opposite end to end: after the Mark Paid
    path runs, there is an INVOICE, there is a PAYMENT row for the full
    amount, and the order's own flag is derived from them.
    """
    oid = await _order(db, total=45000)

    before = (await db.execute(text(
        """SELECT COUNT(*) FROM payments p
             JOIN invoices i ON i.id = p.invoice_id
            WHERE i.sales_order_id = :o"""), {"o": str(oid)})).scalar()
    assert before == 0

    r = await svc.take_payment(db, sales_order_id=oid, amount=None,
                               payment_method="cash", actor=Actor())
    await db.commit()

    row = (await db.execute(text(
        """SELECT p.amount, p.payment_method, p.receipt_number,
                  p.balance_after, p.recorded_by, i.sales_order_id
             FROM payments p
             JOIN invoices i ON i.id = p.invoice_id
            WHERE i.sales_order_id = :o"""), {"o": str(oid)})).mappings().all()

    assert len(row) == 1, "marking an order paid must create exactly one payment"
    assert float(row[0]["amount"]) == 45000.0, "for the full amount owed"
    assert row[0]["receipt_number"], "a receipt number, so it can be reprinted"
    assert float(row[0]["balance_after"]) == 0.0
    assert row[0]["recorded_by"], "and the name of whoever took the money"
    assert r["order_payment_status"] == 'paid'

    # The flag now AGREES with the money, which is what makes this order
    # absent from the reconciliation list rather than on it.
    flagged = await svc.mismatches(db)
    assert str(oid) not in [str(m["sales_order_id"]) for m in flagged["items"]], (
        "an order settled through this path must not land on the "
        "reconciliation list -- it is the path that stops it happening")


@pytest.mark.asyncio
async def test_every_recorded_payment_names_who_took_it(db):
    """Widening who may record money does not widen who may do it unnamed.

    An admin can now grant Payment Reconciliation to a member of staff and
    have them able to USE it. The cost of that is exactly nothing in
    traceability: every payment still carries the recorder's name AND their
    id. The name is what the record said at the time; the id is the identity,
    and survives a rename. Two people can share a name.
    """
    class Named:
        id = uuid.uuid4()
        full_name = "Okoye Ijeoma Chiwendu"
        email = "ijeomaezeifedikwa@gmail.com"
        role = "customer_care"

    who = Named()
    oid = await _order(db, total=30000)
    await svc.take_payment(db, sales_order_id=oid, amount=12000,
                           payment_method="cash", actor=who)
    await db.commit()

    row = (await db.execute(text(
        """SELECT p.recorded_by, p.recorded_by_id, p.receipt_number,
                  p.balance_after
             FROM payments p JOIN invoices i ON i.id = p.invoice_id
            WHERE i.sales_order_id = :o"""), {"o": str(oid)})).mappings().first()

    assert row["recorded_by"] == "Okoye Ijeoma Chiwendu", (
        "the name the record carried at the time")
    assert str(row["recorded_by_id"]) == str(who.id), (
        "and the identity, because a name is not one")
    assert row["receipt_number"], "every recording produces a receipt number"
    assert float(row["balance_after"]) == 18000.0


@pytest.mark.asyncio
async def test_a_cleared_flag_names_who_cleared_it(db):
    class Named:
        id = uuid.uuid4()
        full_name = "Okoye Ijeoma Chiwendu"
        role = "customer_care"

    who = Named()
    oid = await _order(db, total=50000, flagged='paid')
    await svc.clear(db, sales_order_id=oid,
                    reason="no payment was ever received for this order",
                    actor=who)
    await db.commit()

    row = (await db.execute(text(
        """SELECT decided_by, decided_by_id, decision, reason
             FROM payment_reconciliations WHERE sales_order_id = :o"""),
        {"o": str(oid)})).mappings().first()
    assert row["decision"] == 'CLEARED'
    assert row["decided_by"] == "Okoye Ijeoma Chiwendu"
    assert str(row["decided_by_id"]) == str(who.id), (
        "a decision that rewrites what a customer owes must name a person, "
        "unambiguously")
