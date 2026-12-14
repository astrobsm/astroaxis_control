"""Looking for a duplicate at the moment of entry, not a year later.

108 customer records held 18 duplicates of each other -- the same shop typed
twice, a name with its words reversed, one phone number under four spellings.
Every one was created without anybody being told that a very similar record
already existed, because nothing looked. By the time anyone noticed, each
duplicate carried orders, and combining them was a merge: permanent, and
somebody's afternoon.

THE TESTS THAT MATTER
=====================
`test_a_second_record_on_the_same_phone_is_refused_without_a_reason` -- the
rule. 409, not 400: the request is well formed and the caller may legitimately
proceed.

`test_a_reason_lets_it_through_and_is_kept` -- it ASKS, it does not block. Two
records on one phone are often a hospital and the nurse who orders for it. A
hard block teaches people to mistype a digit, which produces the same
duplicate with worse data.

`test_a_merged_record_is_never_offered_as_a_match` -- offering one would
invite somebody to "use the existing" and quietly undo a merge.
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services.customer_merge import look_alikes

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "DUPENTRY-"

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE, name VARCHAR(255) NOT NULL
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS email VARCHAR(255);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS address TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS credit_limit NUMERIC(18,2) DEFAULT 0;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS sales_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL, customer_id UUID,
    status VARCHAR(32) DEFAULT 'pending',
    order_date TIMESTAMPTZ DEFAULT NOW(),
    total_amount NUMERIC(18,2) DEFAULT 0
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
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.commit()
        _apply(c, "t2023456789s_duplicate_ack.py")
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
        "DELETE FROM sales_orders WHERE order_number LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM customers WHERE name LIKE :m"), {"m": MARK + "%"})
    await session.commit()


async def _customer(session, name, *, phone=None, email=None, orders=0):
    cid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO customers (id, name, customer_code, phone, email) "
        "VALUES (:i, :n, :c, :p, :e)"),
        {"i": str(cid), "n": MARK + name, "c": MARK + cid.hex[:8],
         "p": phone, "e": email})
    for _ in range(orders):
        await session.execute(text(
            "INSERT INTO sales_orders (order_number, customer_id, status, "
            "total_amount) VALUES (:o, :c, 'confirmed', 50000)"),
            {"o": MARK + uuid.uuid4().hex[:10], "c": str(cid)})
    await session.commit()
    return cid


class _User:
    id = uuid.uuid4()


async def _create(session, **fields):
    """Through the real endpoint, so the guard being tested is the real one."""
    from app.api.sales import create_customer
    from app.schemas import CustomerCreate
    payload = {"name": MARK + fields.pop("name"), **fields}
    return await create_customer(
        customer_data=CustomerCreate(**payload), session=session,
        current_user=_User())


# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_same_phone_is_found(db):
    await _customer(db, "ZENITH MEDICAL LABORATORY", phone="08039559835")
    found = await look_alikes(db, name="Zent Pharmacy", phone="+234 803 955 9835")
    assert len(found) == 1
    assert found[0]["reasons"] == ["same phone number"], (
        "the last ten digits are what matches a Nigerian number however it "
        "was typed")


@pytest.mark.asyncio
async def test_the_same_name_reversed_is_found(db):
    await _customer(db, "ANYENEH GLORIA", phone="08056122957")
    found = await look_alikes(db, name=MARK + "Gloria Anyeneh", phone="0901111111")
    assert len(found) == 1
    assert "same name" in found[0]["reasons"]


@pytest.mark.asyncio
async def test_a_different_customer_matches_nothing(db):
    await _customer(db, "ONE PHARMACY", phone="08011111111")
    assert await look_alikes(db, name="Totally Other Ltd",
                             phone="08022222222") == []


@pytest.mark.asyncio
async def test_the_record_with_the_history_is_offered_first(db):
    await _customer(db, "QUIET COPY", phone="08033333333")
    await _customer(db, "BUSY COPY", phone="08033333333", orders=4)
    found = await look_alikes(db, name="New One", phone="08033333333")
    assert len(found) == 2
    assert found[0]["orders"] == 4, (
        "if one of these is the real customer it is usually the one already "
        "carrying the orders")


@pytest.mark.asyncio
async def test_a_merged_record_is_never_offered_as_a_match(db):
    keeper = await _customer(db, "SURVIVOR LTD", phone="08044444444")
    gone = await _customer(db, "ABSORBED LTD", phone="08044444444")
    await db.execute(text(
        "UPDATE customers SET merged_into_id = :k, merged_at = NOW() "
        "WHERE id = :g"), {"k": str(keeper), "g": str(gone)})
    await db.commit()

    found = await look_alikes(db, name="Another", phone="08044444444")
    assert [f["customer_id"] for f in found] == [str(keeper)], (
        "offering a merged record invites somebody to 'use the existing' and "
        "quietly undo a merge")


@pytest.mark.asyncio
async def test_a_second_record_on_the_same_phone_is_refused_without_a_reason(db):
    await _customer(db, "FIRST ENTRY LTD", phone="08055555555")
    with pytest.raises(HTTPException) as caught:
        await _create(db, name="Second Entry Ltd", phone="08055555555")
    assert caught.value.status_code == 409, (
        "409, not 400: the request is well formed and the caller may "
        "legitimately proceed once a person has looked")
    assert caught.value.detail["matches"], "the screen needs what was found"


@pytest.mark.asyncio
async def test_a_reason_lets_it_through_and_is_kept(db):
    await _customer(db, "SHARED LINE HOSPITAL", phone="08066666666")
    await _create(db, name="NURSE ON THE SAME LINE", phone="08066666666",
                  duplicate_ack_reason="the nurse orders for the hospital")
    await db.commit()

    row = (await db.execute(text(
        "SELECT duplicate_ack_by, duplicate_ack_reason, duplicate_ack_of "
        "  FROM customers WHERE name = :n"),
        {"n": MARK + "NURSE ON THE SAME LINE"})).mappings().first()
    assert row is not None, "a reason must let a genuinely new customer through"
    assert row["duplicate_ack_by"] is not None, "who said so must be recorded"
    assert row["duplicate_ack_reason"] == "the nurse orders for the hospital"
    assert row["duplicate_ack_of"], (
        "what they were SHOWN must be kept, or 'they approved it' cannot be "
        "reconstructed later")


@pytest.mark.asyncio
async def test_a_customer_matching_nothing_needs_no_reason(db):
    await _create(db, name="GENUINELY NEW CLINIC", phone="08077777777")
    await db.commit()
    row = (await db.execute(text(
        "SELECT duplicate_ack_by, duplicate_ack_reason FROM customers "
        " WHERE name = :n"), {"n": MARK + "GENUINELY NEW CLINIC"})).mappings().first()
    assert row is not None
    assert row["duplicate_ack_by"] is None, (
        "most customers match nothing and must not carry an empty "
        "justification")


@pytest.mark.asyncio
async def test_the_database_refuses_an_acknowledgement_with_no_reason(db):
    """Belt and braces: the rule is a constraint, not only a code path."""
    cid = uuid.uuid4()
    with pytest.raises(Exception) as caught:
        await db.execute(text(
            "INSERT INTO customers (id, name, customer_code, duplicate_ack_by) "
            "VALUES (:i, :n, :c, :b)"),
            {"i": str(cid), "n": MARK + "NO REASON LTD",
             "c": MARK + cid.hex[:8], "b": str(uuid.uuid4())})
        await db.commit()
    assert "ck_customers_duplicate_ack" in str(caught.value)
    await db.rollback()
