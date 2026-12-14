"""From order to the customer's hands, with a name on every step.

The old proof of delivery was `signature_collected BOOLEAN` -- a tick box set
by the person delivering. The one who benefits from an order being marked
delivered was the only one asked whether it was.

THE TESTS THAT MATTER
=====================
`test_one_person_cannot_hand_over_to_themselves` -- the whole reason the
handover takes two codes.

`test_delivery_needs_the_customers_own_code` -- the marketer cannot confirm a
delivery with anything he already has.

`test_the_pin_locks_after_five_wrong_tries` -- four digits is 10,000
guesses, which is nothing without a limit.

`test_the_code_is_never_stored` -- a support person reading the table must
not be able to deliver somebody else's order.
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

from app.services import fulfilment as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "DISPATCH-"

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE, name VARCHAR(255) NOT NULL
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS address TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
CREATE TABLE IF NOT EXISTS sales_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL, customer_id UUID,
    status VARCHAR(32) DEFAULT 'confirmed',
    order_date TIMESTAMPTZ DEFAULT NOW(),
    total_amount NUMERIC(18,2) DEFAULT 0, notes TEXT
);
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS notes TEXT;
CREATE TABLE IF NOT EXISTS sales_order_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sales_order_id UUID, product_id UUID,
    quantity NUMERIC(18,6) DEFAULT 0, unit VARCHAR(32),
    unit_price NUMERIC(18,2) DEFAULT 0, line_total NUMERIC(18,2) DEFAULT 0
);
CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64), name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS staff (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    first_name VARCHAR(120), last_name VARCHAR(120),
    position VARCHAR(120), is_active BOOLEAN DEFAULT TRUE,
    clock_pin VARCHAR(4) UNIQUE
);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS clock_pin VARCHAR(4);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS employee_id VARCHAR(64);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS position VARCHAR(120);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64),
    staff_id UUID
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS staff_id UUID;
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
        _apply(c, "v2023456789u_dispatch_chain.py")
        c.commit()
        _apply(c, "y2023456789x_transaction_pin.py")
        c.commit()
        _apply(c, "z2023456789y_customer_code_at_order.py")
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
    # fulfilment_events is append-only by trigger, which is the point. The
    # guard comes off only to clear this file's rows, and straight back on.
    await session.execute(text(
        "ALTER TABLE fulfilment_events DISABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM fulfilment_events WHERE sales_order_id IN "
        "(SELECT id FROM sales_orders WHERE order_number LIKE :m)"),
        {"m": MARK + "%"})
    await session.execute(text(
        "ALTER TABLE fulfilment_events ENABLE TRIGGER USER"))
    for t, col in (("delivery_codes", "sales_order_id"),
                   ("order_fulfilments", "sales_order_id"),
                   ("sales_order_lines", "sales_order_id")):
        await session.execute(text(
            f"DELETE FROM {t} WHERE {col} IN "
            "(SELECT id FROM sales_orders WHERE order_number LIKE :m)"),
            {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM sales_orders WHERE order_number LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM customers WHERE name LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE '%@dispatch.test'"))
    await session.execute(text(
        "DELETE FROM staff WHERE first_name LIKE :m"), {"m": MARK + "%"})
    await session.commit()


class Actor:
    def __init__(self, name="Supervisor", role="admin"):
        self.id = uuid.uuid4()
        self.full_name = name
        self.email = "x@example.test"
        self.role = role


WHERE = {"lat": 6.4512, "lng": 7.5248, "accuracy_m": 18.0,
         "gps_status": "ok", "ip": "105.112.44.19"}

# The staff code identifies; this authorises. Every test person gets the
# same one -- what is being tested here is the dispatch chain, and the PIN
# itself has its own file.
SECRET_PIN = "483915"


def _pin_hash(pin):
    import bcrypt
    return bcrypt.hashpw(pin.encode(), bcrypt.gensalt(rounds=4)).decode()


async def _staff(session, name, pin):
    sid, uid = uuid.uuid4(), uuid.uuid4()
    # employee_id is NOT NULL in the shape other test files leave behind.
    await session.execute(text(
        "INSERT INTO staff (id, employee_id, first_name, last_name, "
        "                   clock_pin, is_active) "
        "VALUES (:i, :e, :f, 'Tester', :p, TRUE)"),
        {"i": str(sid), "e": MARK + pin, "f": MARK + name, "p": pin})
    await session.execute(text(
        "INSERT INTO users (id, email, full_name, role, staff_id) "
        "VALUES (:u, :e, :n, 'sales_staff', :s)"),
        {"u": str(uid), "e": f"{pin}@dispatch.test", "n": MARK + name,
         "s": str(sid)})
    await session.execute(text(
        "INSERT INTO staff_transaction_pins (staff_id, pin_hash) "
        "VALUES (:s, :h) ON CONFLICT (staff_id) DO UPDATE "
        "   SET pin_hash = EXCLUDED.pin_hash"),
        {"s": str(sid), "h": _pin_hash(SECRET_PIN)})
    await session.commit()
    return sid, uid


async def _order(session, total=50000):
    cid, oid = uuid.uuid4(), uuid.uuid4()
    await session.execute(text(
        "INSERT INTO customers (id, name, customer_code, phone, address) "
        "VALUES (:i, :n, :c, '08030000000', 'Ogbete Market Enugu')"),
        {"i": str(cid), "n": MARK + "CLINIC", "c": MARK + cid.hex[:8]})
    await session.execute(text(
        "INSERT INTO sales_orders (id, order_number, customer_id, status, "
        "total_amount) VALUES (:o, :n, :c, 'confirmed', :t)"),
        {"o": str(oid), "n": MARK + oid.hex[:10], "c": str(cid), "t": total})
    await session.commit()
    return oid


async def _to_handed_over(session, oid, pin_a="7001", pin_b="7002"):
    await _staff(session, "STORE", pin_a)
    await _staff(session, "MARKETER", pin_b)
    await svc.assemble(session, sales_order_id=oid, actor=Actor(),
                       parcel_count=2, where=WHERE)
    await svc.handover(session, sales_order_id=oid, releaser_code=pin_a,
                       receiver_code=pin_b, releaser_pin=SECRET_PIN,
                       receiver_pin=SECRET_PIN, actor=Actor(), where=WHERE)
    await session.commit()


# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_confirmed_order_appears_for_the_factory(db):
    oid = await _order(db)
    out = await svc.awaiting_assembly(db)
    assert str(oid) in [i["sales_order_id"] for i in out["items"]]


@pytest.mark.asyncio
async def test_a_packed_order_leaves_the_queue(db):
    oid = await _order(db)
    await svc.assemble(db, sales_order_id=oid, actor=Actor(),
                       parcel_count=3, where=WHERE)
    await db.commit()
    out = await svc.awaiting_assembly(db)
    assert str(oid) not in [i["sales_order_id"] for i in out["items"]], (
        "a packed order still showing as to-pack gets packed twice")


@pytest.mark.asyncio
async def test_the_steps_cannot_be_skipped(db):
    """No handover before packing, no delivery before handover."""
    oid = await _order(db)
    await _staff(db, "STORE", "7101")
    await _staff(db, "MARKETER", "7102")
    with pytest.raises(HTTPException) as e:
        await svc.handover(db, sales_order_id=oid, releaser_code="7101",
                           receiver_code="7102", releaser_pin=SECRET_PIN,
                           receiver_pin=SECRET_PIN, actor=Actor(),
                           where=WHERE)
    assert e.value.status_code == 409
    assert "awaiting_assembly" in str(e.value.detail)


@pytest.mark.asyncio
async def test_one_person_cannot_hand_over_to_themselves(db):
    """The whole reason a handover takes two codes."""
    oid = await _order(db)
    await _staff(db, "LONE", "7201")
    await svc.assemble(db, sales_order_id=oid, actor=Actor(),
                       parcel_count=1, where=WHERE)
    with pytest.raises(HTTPException) as e:
        await svc.handover(db, sales_order_id=oid, releaser_code="7201",
                           receiver_code="7201", releaser_pin=SECRET_PIN,
                           receiver_pin=SECRET_PIN, actor=Actor(),
                           where=WHERE)
    assert "same person" in str(e.value.detail)


@pytest.mark.asyncio
async def test_an_unknown_code_says_nothing_about_which_one(db):
    """Naming the wrong code turns the screen into a PIN oracle."""
    oid = await _order(db)
    await _staff(db, "STORE", "7301")
    await svc.assemble(db, sales_order_id=oid, actor=Actor(),
                       parcel_count=1, where=WHERE)
    with pytest.raises(HTTPException) as e:
        await svc.handover(db, sales_order_id=oid, releaser_code="7301",
                           receiver_code="0000", releaser_pin=SECRET_PIN,
                           receiver_pin=SECRET_PIN, actor=Actor(),
                           where=WHERE)
    d = str(e.value.detail).lower()
    assert "one of those codes" in d
    assert "receiver" not in d and "second" not in d


@pytest.mark.asyncio
async def test_a_handover_records_both_names_and_the_place(db):
    oid = await _order(db)
    await _to_handed_over(db, oid)
    row = (await db.execute(text(
        "SELECT stage, released_by_name, received_by_name, handover_lat, "
        "       handover_lng FROM order_fulfilments WHERE sales_order_id = :o"),
        {"o": str(oid)})).mappings().first()
    assert row["stage"] == "handed_over"
    assert "STORE" in row["released_by_name"]
    assert "MARKETER" in row["received_by_name"]
    assert float(row["handover_lat"]) == pytest.approx(6.4512), (
        "where the goods changed hands is the point of recording it")


@pytest.mark.asyncio
async def test_delivery_needs_the_customers_own_code(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "7401", "7402")
    await svc.issue_code(db, sales_order_id=oid, actor=Actor())
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await svc.confirm_delivery(db, sales_order_id=oid, actor=Actor(),
                                   pin="0000", where=WHERE)
    assert "not right" in str(e.value.detail)

    row = (await db.execute(text(
        "SELECT stage FROM order_fulfilments WHERE sales_order_id = :o"),
        {"o": str(oid)})).scalar()
    assert row == "handed_over", "a wrong code must not advance the order"


@pytest.mark.asyncio
async def test_the_right_pin_confirms_and_records_where(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "7501", "7502")
    issued = await svc.issue_code(db, sales_order_id=oid, actor=Actor())
    await db.commit()

    r = await svc.confirm_delivery(
        db, sales_order_id=oid, actor=Actor("Marketer", "sales_staff"),
        pin=issued["pin"], recipient_name="Matron", where=WHERE)
    await db.commit()
    assert r["proof_method"] == "pin"

    row = (await db.execute(text(
        "SELECT stage, proof_method, recipient_name, delivery_lat, "
        "       delivered_by_name FROM order_fulfilments "
        " WHERE sales_order_id = :o"), {"o": str(oid)})).mappings().first()
    assert row["stage"] == "delivered"
    assert row["recipient_name"] == "Matron"
    assert float(row["delivery_lat"]) == pytest.approx(6.4512)


@pytest.mark.asyncio
async def test_the_qr_token_also_confirms(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "7601", "7602")
    issued = await svc.issue_code(db, sales_order_id=oid, actor=Actor())
    await db.commit()
    r = await svc.confirm_delivery(db, sales_order_id=oid, actor=Actor(),
                                   token=issued["token"], where=WHERE)
    assert r["proof_method"] == "qr"


@pytest.mark.asyncio
async def test_a_code_works_once(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "7701", "7702")
    issued = await svc.issue_code(db, sales_order_id=oid, actor=Actor())
    await db.commit()
    await svc.confirm_delivery(db, sales_order_id=oid, actor=Actor(),
                               pin=issued["pin"], where=WHERE)
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await svc.confirm_delivery(db, sales_order_id=oid, actor=Actor(),
                                   pin=issued["pin"], where=WHERE)
    assert e.value.status_code == 409


@pytest.mark.asyncio
async def test_the_pin_locks_after_five_wrong_tries(db):
    """Four digits is 10,000 guesses -- nothing without a limit."""
    oid = await _order(db)
    await _to_handed_over(db, oid, "7801", "7802")
    issued = await svc.issue_code(db, sales_order_id=oid, actor=Actor())
    await db.commit()
    wrong = "0000" if issued["pin"] != "0000" else "1111"

    for _ in range(svc.MAX_ATTEMPTS):
        with pytest.raises(HTTPException):
            await svc.confirm_delivery(db, sales_order_id=oid, actor=Actor(),
                                       pin=wrong, where=WHERE)
        await db.commit()

    # Even the RIGHT code is refused once locked.
    with pytest.raises(HTTPException) as e:
        await svc.confirm_delivery(db, sales_order_id=oid, actor=Actor(),
                                   pin=issued["pin"], where=WHERE)
    assert e.value.status_code == 423


@pytest.mark.asyncio
async def test_the_code_is_never_stored(db):
    """Reading the table must not let anyone deliver somebody's order."""
    oid = await _order(db)
    await _to_handed_over(db, oid, "7901", "7902")
    issued = await svc.issue_code(db, sales_order_id=oid, actor=Actor())
    await db.commit()

    row = (await db.execute(text(
        "SELECT * FROM delivery_codes WHERE sales_order_id = :o"),
        {"o": str(oid)})).mappings().first()

    # THE PIN IS FOUR DIGITS, AND THIS USED TO BE A SUBSTRING SEARCH over
    # every column of the row joined together -- UUIDs included. A
    # 36-character hex UUID gives four consecutive digits about a third of
    # the time, and the row carries several, so the test failed at random
    # and read as an ordering bug: it passed alone, failed in a suite, and
    # sent me bisecting modules that had nothing to do with it.
    #
    # The property worth asserting is narrower and exact: no column HOLDS
    # the PIN or the token, and no column that stores text has either
    # written into it. The sealed columns are ciphertext by design -- the
    # equality check still covers them, so a sealing function that quietly
    # returned its input would be caught.
    sealed = {"pin_sealed", "token_sealed", "pin_hash", "token_hash",
              "token_lookup"}
    for name, value in row.items():
        if value is None:
            continue
        shown = str(value)
        assert shown != issued["pin"], f"{name} is the PIN itself"
        assert shown != issued["token"], f"{name} is the QR token itself"
        # The token is 32 characters, so a substring match on it is a real
        # finding rather than a coincidence, whatever the column.
        assert issued["token"] not in shown, (
            f"the QR token is in {name} in clear")
        if name not in sealed and not isinstance(value, uuid.UUID):
            assert issued["pin"] not in shown, (
                f"the PIN is in {name} in clear")

    # Nor on the trail.
    trail = (await db.execute(text(
        "SELECT detail::text FROM fulfilment_events WHERE sales_order_id = :o"),
        {"o": str(oid)})).scalars().all()
    assert all(issued["pin"] not in t for t in trail)


@pytest.mark.asyncio
async def test_a_reissue_kills_the_old_code(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "8001", "8002")
    first = await svc.issue_code(db, sales_order_id=oid, actor=Actor())
    await db.commit()
    second = await svc.issue_code(db, sales_order_id=oid, actor=Actor(),
                                  reissue=True)
    await db.commit()
    assert second["pin"] != first["pin"] or second["token"] != first["token"]

    with pytest.raises(HTTPException):
        await svc.confirm_delivery(db, sales_order_id=oid, actor=Actor(),
                                   token=first["token"], where=WHERE)


@pytest.mark.asyncio
async def test_an_override_is_marked_forever(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "8101", "8102")
    with pytest.raises(HTTPException):
        await svc.override_delivery(db, sales_order_id=oid, actor=Actor(),
                                    reason="lost", where=WHERE)
    r = await svc.override_delivery(
        db, sales_order_id=oid, actor=Actor(),
        reason="Customer lost the phone carrying the code; identity "
               "confirmed by the matron on duty", where=WHERE)
    await db.commit()
    assert r["proof_method"] == "override"

    report = await svc.overrides(db)
    assert str(oid) in [i["sales_order_id"] for i in report["items"]], (
        "an override that does not appear in the report is a quiet override")


@pytest.mark.asyncio
async def test_the_trail_cannot_be_rewritten(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "8201", "8202")
    with pytest.raises(Exception) as e:
        await db.execute(text(
            "UPDATE fulfilment_events SET actor_name = 'somebody else' "
            " WHERE sales_order_id = :o"), {"o": str(oid)})
        await db.commit()
    assert "append-only" in str(e.value).lower()
    await db.rollback()


@pytest.mark.asyncio
async def test_the_trail_reads_in_order(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "8301", "8302")
    issued = await svc.issue_code(db, sales_order_id=oid, actor=Actor())
    await svc.confirm_delivery(db, sales_order_id=oid, actor=Actor(),
                               pin=issued["pin"], where=WHERE)
    await db.commit()
    events = [e["event"] for e in (await svc.trail(db, sales_order_id=oid))["items"]]
    assert events == ["ASSEMBLED", "HANDED_OVER", "CODE_ISSUED", "DELIVERED"], (
        "the chain must read in the order it happened: %s" % events)


@pytest.mark.asyncio
async def test_a_failed_delivery_leaves_the_goods_signed_out(db):
    oid = await _order(db)
    await _to_handed_over(db, oid, "8401", "8402")
    r = await svc.mark_failed(db, sales_order_id=oid, actor=Actor(),
                              reason="Customer travelled", where=WHERE)
    await db.commit()
    assert r["stage"] == "failed"
    assert "MARKETER" in r["note"], (
        "a failed delivery must still name who is holding the goods")
