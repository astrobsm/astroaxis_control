"""Approvals name a real person, and not the person who asked.

WHAT THESE GUARD AGAINST
========================
`/requests/{id}/approve` had NO user dependency and took the approver as a
string from the request body, defaulting to the literal 'Admin'. Any
authenticated account could approve anything and name whoever it liked.

These tests cover the database half of the fix -- the constraints, which
hold whatever a route does. The route half is a dependency signature, which
FastAPI enforces before the function body runs.
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

SHARED = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255),
    role VARCHAR(64)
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
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS returned_stock (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID NOT NULL, product_id UUID NOT NULL,
    quantity NUMERIC(18,6) NOT NULL,
    return_reason TEXT NOT NULL, return_condition VARCHAR(50) NOT NULL,
    return_date DATE NOT NULL DEFAULT CURRENT_DATE,
    refund_status VARCHAR(50) NOT NULL DEFAULT 'pending',
    refund_amount NUMERIC(18,2), notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS purchase_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    po_number VARCHAR(64) UNIQUE NOT NULL,
    vendor_name VARCHAR(255) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'draft',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(64);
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
        # Owned by this file: the constraints under test live on them.
        c.execute(text("DROP TABLE IF EXISTS purchase_requests CASCADE"))
        c.commit()
        _run(c, SHARED)
        c.commit()
        # Owned by this file: the constraints under test live on them.
        c.execute(text("DROP TABLE IF EXISTS damaged_product_transfers CASCADE"))
        c.execute(text("DROP TABLE IF EXISTS returned_stock CASCADE"))
        c.commit()
        _run(c, SHARED)
        c.commit()
        _apply(c, "d2023456789c_approval_identity.py")
        _apply(c, "e2023456789d_movement_accountability.py")
        c.commit()
    seng.dispose()
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await eng.dispose()


async def _user(db, name, role="admin"):
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name, role) "
        "VALUES (:i, :e, :n, :r)"),
        {"i": str(uid), "e": f"{uid.hex[:8]}@t.local", "n": name, "r": role})
    return uid


async def _request(db, requester_id):
    rid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO purchase_requests
               (id, request_number, requested_by, requested_by_id, status,
                title, total_estimated_cost)
           VALUES (:i, :n, 'Somebody', :rb, 'submitted', 'Drums', 500000)"""),
        {"i": str(rid), "n": f"PR-{uuid.uuid4().hex[:8].upper()}",
         "rb": str(requester_id)})
    return rid


@pytest.mark.asyncio
async def test_nobody_approves_their_own_request(db):
    """Mirrors wallet.py, the only such control that previously existed."""
    requester = await _user(db, "Emeka")
    rid = await _request(db, requester)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            """UPDATE purchase_requests
                  SET status = 'approved', approved_by_id = :a
                WHERE id = :i"""),
            {"a": str(requester), "i": str(rid)})
    assert "ck_purchase_request_two_party" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_somebody_else_can_approve(db):
    requester = await _user(db, "Emeka")
    approver = await _user(db, "Sylvia")
    rid = await _request(db, requester)
    await db.execute(text(
        """UPDATE purchase_requests
              SET status = 'approved', approved_by = 'Sylvia',
                  approved_by_id = :a, approved_at = NOW()
            WHERE id = :i"""),
        {"a": str(approver), "i": str(rid)})
    row = (await db.execute(text(
        "SELECT status, approved_by_id FROM purchase_requests WHERE id = :i"),
        {"i": str(rid)})).first()
    assert row[0] == "approved"
    assert str(row[1]) == str(approver)


@pytest.mark.asyncio
async def test_a_rejection_has_to_say_why(db):
    """A decision nobody can appeal or learn from wastes everyone's time twice."""
    requester = await _user(db, "Emeka")
    approver = await _user(db, "Sylvia")
    rid = await _request(db, requester)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            """UPDATE purchase_requests
                  SET status = 'rejected', approved_by_id = :a
                WHERE id = :i"""),
            {"a": str(approver), "i": str(rid)})
    assert "ck_purchase_request_rejection" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_a_rejection_with_a_reason_is_accepted(db):
    requester = await _user(db, "Emeka")
    approver = await _user(db, "Sylvia")
    rid = await _request(db, requester)
    await db.execute(text(
        """UPDATE purchase_requests
              SET status = 'rejected', approved_by_id = :a,
                  rejection_reason = 'Budget already committed this quarter'
            WHERE id = :i"""),
        {"a": str(approver), "i": str(rid)})
    stored = (await db.execute(text(
        "SELECT rejection_reason FROM purchase_requests WHERE id = :i"),
        {"i": str(rid)})).scalar()
    assert "Budget" in stored


@pytest.mark.asyncio
async def test_an_approval_identity_is_a_real_user(db):
    """A free-text name could be anybody. A foreign key cannot."""
    requester = await _user(db, "Emeka")
    rid = await _request(db, requester)
    with pytest.raises(Exception):
        await db.execute(text(
            """UPDATE purchase_requests
                  SET status = 'approved', approved_by_id = :a
                WHERE id = :i"""),
            {"a": str(uuid.uuid4()), "i": str(rid)})
    await db.rollback()


@pytest.mark.asyncio
async def test_old_rows_without_an_identity_are_left_alone(db):
    """The constraints are NOT VALID: rows written before anybody's identity
    was captured cannot be judged against a rule they predate."""
    rid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO purchase_requests
               (id, request_number, requested_by, approved_by, status, title)
           VALUES (:i, :n, 'Somebody', 'Admin', 'approved', 'Legacy')"""),
        {"i": str(rid), "n": f"PR-{uuid.uuid4().hex[:8].upper()}"})
    stored = (await db.execute(text(
        "SELECT approved_by FROM purchase_requests WHERE id = :i"),
        {"i": str(rid)})).scalar()
    assert stored == "Admin"


@pytest.mark.asyncio
async def test_a_goods_receipt_can_name_who_took_delivery(db):
    """purchase_orders captured no receiver at all."""
    receiver = await _user(db, "Gloria")
    po = uuid.uuid4()
    # vendor_name is NOT NULL in the version another suite owns, so it is
    # always supplied rather than relying on whose CREATE ran first.
    await db.execute(text(
        """INSERT INTO purchase_orders (id, po_number, status, vendor_name)
           VALUES (:i, :n, 'ordered', 'Acme Chemicals')"""),
        {"i": str(po), "n": f"PO-{uuid.uuid4().hex[:8].upper()}"})
    await db.execute(text(
        """UPDATE purchase_orders
              SET status = 'received', received_by_id = :r,
                  received_by_name = 'Gloria'
            WHERE id = :i"""),
        {"r": str(receiver), "i": str(po)})
    row = (await db.execute(text(
        "SELECT received_by_id, received_by_name FROM purchase_orders "
        " WHERE id = :i"), {"i": str(po)})).first()
    assert str(row[0]) == str(receiver)
    assert row[1] == "Gloria"


# ---------------------------------------------------------------------------
# Damaged transfers: the shape was there, the control was not
# ---------------------------------------------------------------------------

async def _warehouses(db):
    tag = uuid.uuid4().hex[:8]
    a, b = uuid.uuid4(), uuid.uuid4()
    for wid, name in ((a, "FACTORY"), (b, "DAMAGED STORE")):
        await db.execute(text(
            "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, :n)"),
            {"i": str(wid), "c": f"WH-{tag}-{name[:3]}", "n": name})
    return a, b


async def _damaged(db, creator, frm, to):
    tid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO damaged_product_transfers
               (id, transfer_number, from_warehouse_id, to_warehouse_id,
                quantity, damage_type, status, created_by)
           VALUES (:i, :n, :f, :t, 5, 'crushed', 'pending', :by)"""),
        {"i": str(tid), "n": f"DT-{uuid.uuid4().hex[:8].upper()}",
         "f": str(frm), "t": str(to), "by": str(creator)})
    return tid


@pytest.mark.asyncio
async def test_nobody_receives_the_damaged_goods_they_sent(db):
    """This table had received_by all along. Nothing ever checked it."""
    creator = await _user(db, "Emeka")
    frm, to = await _warehouses(db)
    tid = await _damaged(db, creator, frm, to)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            """UPDATE damaged_product_transfers
                  SET status = 'received', received_by = :u WHERE id = :i"""),
            {"u": str(creator), "i": str(tid)})
    assert "ck_damaged_transfer_two_party" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_somebody_else_can_receive_them(db):
    creator = await _user(db, "Emeka")
    receiver = await _user(db, "Gloria")
    frm, to = await _warehouses(db)
    tid = await _damaged(db, creator, frm, to)
    await db.execute(text(
        """UPDATE damaged_product_transfers
              SET status = 'received', received_by = :u,
                  received_by_name = 'Gloria', received_at = NOW()
            WHERE id = :i"""),
        {"u": str(receiver), "i": str(tid)})
    stored = (await db.execute(text(
        "SELECT received_by_name FROM damaged_product_transfers WHERE id = :i"),
        {"i": str(tid)})).scalar()
    assert stored == "Gloria"


@pytest.mark.asyncio
async def test_a_dispatcher_can_now_be_recorded(db):
    """/dispatch took an authorization header, never read it, and had no
    column to put an actor in even if it had."""
    creator = await _user(db, "Emeka")
    frm, to = await _warehouses(db)
    tid = await _damaged(db, creator, frm, to)
    await db.execute(text(
        """UPDATE damaged_product_transfers
              SET status = 'dispatched', dispatched_at = NOW(),
                  dispatched_by = :u, dispatched_by_name = 'Emeka'
            WHERE id = :i"""),
        {"u": str(creator), "i": str(tid)})
    row = (await db.execute(text(
        """SELECT dispatched_by, dispatched_by_name
             FROM damaged_product_transfers WHERE id = :i"""),
        {"i": str(tid)})).first()
    assert str(row[0]) == str(creator)
    assert row[1] == "Emeka"


@pytest.mark.asyncio
async def test_a_nonsense_transfer_status_is_refused(db):
    creator = await _user(db, "Emeka")
    frm, to = await _warehouses(db)
    tid = await _damaged(db, creator, frm, to)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE damaged_product_transfers SET status = 'vanished' "
            " WHERE id = :i"), {"i": str(tid)})
    assert "ck_damaged_transfer_status" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# Refunds: money leaving the company
# ---------------------------------------------------------------------------

async def _return(db, recorder):
    tag = uuid.uuid4().hex[:8]
    wid, pid, rid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, 'SALES')"),
        {"i": str(wid), "c": f"WH-{tag}"})
    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, 'Hera Gel')"),
        {"i": str(pid), "s": f"P-{tag}"})
    await db.execute(text(
        """INSERT INTO returned_stock
               (id, warehouse_id, product_id, quantity, return_reason,
                return_condition, refund_status, recorded_by_user_id)
           VALUES (:i, :w, :p, 2, 'Damaged in transit', 'damaged',
                   'pending', :by)"""),
        {"i": str(rid), "w": str(wid), "p": str(pid), "by": str(recorder)})
    return rid


@pytest.mark.asyncio
async def test_nobody_approves_the_refund_they_recorded(db):
    """A refund is money leaving the company."""
    recorder = await _user(db, "Gloria")
    rid = await _return(db, recorder)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            """UPDATE returned_stock
                  SET refund_status = 'approved', refund_approved_by = :u
                WHERE id = :i"""),
            {"u": str(recorder), "i": str(rid)})
    assert "ck_refund_two_party" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_a_refund_decision_names_somebody(db):
    """'approved' used to be a string anybody could set, with no approver."""
    recorder = await _user(db, "Gloria")
    rid = await _return(db, recorder)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE returned_stock SET refund_status = 'approved' "
            " WHERE id = :i"), {"i": str(rid)})
    assert "ck_refund_decided" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_a_refund_status_has_to_be_a_real_status(db):
    recorder = await _user(db, "Gloria")
    rid = await _return(db, recorder)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE returned_stock SET refund_status = 'whatever' "
            " WHERE id = :i"), {"i": str(rid)})
    assert "ck_refund_status" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_somebody_else_can_approve_the_refund(db):
    recorder = await _user(db, "Gloria")
    approver = await _user(db, "Sylvia")
    rid = await _return(db, recorder)
    await db.execute(text(
        """UPDATE returned_stock
              SET refund_status = 'approved', refund_approved_by = :u,
                  refund_approved_by_name = 'Sylvia',
                  refund_approved_at = NOW()
            WHERE id = :i"""),
        {"u": str(approver), "i": str(rid)})
    row = (await db.execute(text(
        """SELECT refund_status, refund_approved_by_name
             FROM returned_stock WHERE id = :i"""), {"i": str(rid)})).first()
    assert row[0] == "approved"
    assert row[1] == "Sylvia"
