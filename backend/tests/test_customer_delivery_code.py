"""The customer's delivery code: issued at order creation, seen by two
people, and opened by the customer without signing in to anything.

THE TESTS THAT MATTER
=====================
`test_the_marketer_cannot_see_the_customers_code` -- the single rule the
whole chain of custody rests on. A delivery person who can read the code
can mark an order delivered from the car park.

`test_the_customers_own_link_opens_with_no_account` -- the link goes to
somebody standing at their own door who has never signed in to anything. A
login page there is a dead link.

`test_the_same_code_can_be_resent_without_killing_it` -- reissuing mints a
NEW code and silently kills the one already in the customer's phone.
"They did not open it" is not "they are not holding it".

`test_the_code_is_not_stored_in_the_clear` -- a copy of this database must
not be a list of every delivery code in the company.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "CODE-"

# Sealing refuses to run under a placeholder SECRET_KEY, which is exactly
# what the test harness sets. A real one is installed for these tests.
REAL_SECRET = "an-actual-secret-key-for-these-tests-only-0123456789"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64)
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS staff_id UUID;
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS customer_code VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS address TEXT;
CREATE TABLE IF NOT EXISTS sales_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'confirmed',
    total_amount NUMERIC(18,2) DEFAULT 0
);
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS created_by UUID;
"""


def _apply(conn, name):
    import importlib.util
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
async def db(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", REAL_SECRET)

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
    await session.execute(text(
        "ALTER TABLE fulfilment_events DISABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM fulfilment_events WHERE sales_order_id IN "
        "(SELECT id FROM sales_orders WHERE order_number LIKE :m)"),
        {"m": MARK + "%"})
    await session.execute(text(
        "ALTER TABLE fulfilment_events ENABLE TRIGGER USER"))
    for t in ("delivery_codes", "order_fulfilments"):
        await session.execute(text(
            f"DELETE FROM {t} WHERE sales_order_id IN "
            f"(SELECT id FROM sales_orders WHERE order_number LIKE :m)"),
            {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM sales_orders WHERE order_number LIKE :m"),
        {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM customers WHERE name LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE '%@code.test'"))
    await session.commit()


class Actor:
    def __init__(self, uid, name, role="sales_staff"):
        self.id = uid
        self.full_name = name
        self.email = name.replace(" ", ".").lower() + "@code.test"
        self.role = role


async def _user(session, name, role="sales_staff"):
    uid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO users (id, email, full_name, role, is_active) "
        "VALUES (:i, :e, :n, :r, TRUE)"),
        {"i": str(uid), "e": name.replace(" ", ".").lower() + "@code.test",
         "n": name, "r": role})
    await session.commit()
    return Actor(uid, name, role)


async def _order(session, creator=None):
    cid, oid = uuid.uuid4(), uuid.uuid4()
    await session.execute(text(
        "INSERT INTO customers (id, name, customer_code, phone) "
        "VALUES (:i, :n, :c, '08030000000')"),
        {"i": str(cid), "n": MARK + "MALAKI PHARMACY",
         "c": MARK + cid.hex[:8]})
    await session.execute(text(
        "INSERT INTO sales_orders (id, order_number, customer_id, status, "
        "total_amount, created_by) "
        "VALUES (:o, :n, :c, 'confirmed', 50000, :by)"),
        {"o": str(oid), "n": MARK + oid.hex[:10], "c": str(cid),
         "by": str(creator.id) if creator else None})
    await session.commit()
    return oid


# ---------------------------------------------------------------------------
# Who may see it
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_marketer_cannot_see_the_customers_code(db):
    """The one rule the whole chain rests on."""
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    marketer = await _user(db, "Mr Eya", role="marketer")
    oid = await _order(db, creator=seller)
    await svc.issue_code(db, sales_order_id=oid, actor=seller,
                         at_creation=True)
    await db.commit()

    with pytest.raises(HTTPException) as e:
        await svc.reveal_code(db, sales_order_id=oid, viewer=marketer)
    assert e.value.status_code == 403
    assert "delivering" in str(e.value.detail)


@pytest.mark.asyncio
async def test_the_admin_and_the_order_creator_can_see_it(db):
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    boss = await _user(db, "Boss", role="admin")
    oid = await _order(db, creator=seller)
    issued = await svc.issue_code(db, sales_order_id=oid, actor=seller,
                                  at_creation=True)
    await db.commit()

    for viewer in (seller, boss):
        out = await svc.reveal_code(db, sales_order_id=oid, viewer=viewer)
        await db.commit()
        assert out["pin"] == issued["pin"], (
            "resending must show the SAME code the customer is holding")
        assert out["token"] == issued["token"]


@pytest.mark.asyncio
async def test_another_sales_person_cannot_see_somebody_elses_order(db):
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    other = await _user(db, "Chidi")
    oid = await _order(db, creator=seller)
    await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await svc.reveal_code(db, sales_order_id=oid, viewer=other)
    assert e.value.status_code == 403


@pytest.mark.asyncio
async def test_looking_at_a_code_is_recorded(db):
    """Somebody will one day need to know who read a delivery code before
    an order went missing."""
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.commit()
    await svc.reveal_code(db, sales_order_id=oid, viewer=seller,
                          where={"lat": 6.45, "lng": 7.52,
                                 "gps_status": "ok", "accuracy_m": 15})
    await db.commit()

    row = (await db.execute(text(
        "SELECT event, actor_name, lat FROM fulfilment_events "
        " WHERE sales_order_id = :o AND event = 'CODE_VIEWED'"),
        {"o": str(oid)})).mappings().first()
    assert row and row["actor_name"] == "Ijeoma"
    assert row["lat"] == 6.45

    count = (await db.execute(text(
        "SELECT viewed_count FROM delivery_codes WHERE sales_order_id = :o"),
        {"o": str(oid)})).scalar()
    assert count == 1


@pytest.mark.asyncio
async def test_a_refused_look_is_recorded_too(db):
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    marketer = await _user(db, "Mr Eya", role="marketer")
    oid = await _order(db, creator=seller)
    await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.commit()
    with pytest.raises(HTTPException):
        await svc.reveal_code(db, sales_order_id=oid, viewer=marketer)
    await db.commit()
    ev = (await db.execute(text(
        "SELECT actor_name FROM fulfilment_events "
        " WHERE sales_order_id = :o AND event = 'CODE_VIEW_REFUSED'"),
        {"o": str(oid)})).scalar()
    assert ev == "Mr Eya", (
        "somebody trying to read a code they may not read is the event "
        "most worth having")


@pytest.mark.asyncio
async def test_the_same_code_can_be_resent_without_killing_it(db):
    """Reissuing mints a NEW code and the one in the customer's phone
    stops working. Resending must not do that."""
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    issued = await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.commit()

    for _ in range(3):
        again = await svc.reveal_code(db, sales_order_id=oid, viewer=seller)
        await db.commit()
        assert again["pin"] == issued["pin"]

    # The customer's own link still resolves to the same order.
    page = await svc.code_for_customer(db, token=issued["token"])
    assert page["pin"] == issued["pin"]


# ---------------------------------------------------------------------------
# The customer's own link
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_customers_own_link_opens_with_no_account(db):
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    issued = await svc.issue_code(db, sales_order_id=oid, actor=seller,
                                  at_creation=True)
    await db.commit()

    page = await svc.code_for_customer(db, token=issued["token"])
    assert page["pin"] == issued["pin"]
    assert page["customer"] == MARK + "MALAKI PHARMACY"
    assert page["used"] is False and page["expired"] is False
    assert page["order_number"].startswith(MARK)


@pytest.mark.asyncio
async def test_a_token_that_matches_nothing_says_so_plainly(db):
    from app.services import fulfilment as svc
    with pytest.raises(HTTPException) as e:
        await svc.code_for_customer(db, token="not-a-real-token")
    assert e.value.status_code == 404
    assert "not valid" in str(e.value.detail)


@pytest.mark.asyncio
async def test_a_used_code_tells_the_customer_it_was_used(db):
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    issued = await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.execute(text(
        "UPDATE delivery_codes SET used_at = NOW() WHERE sales_order_id = :o"),
        {"o": str(oid)})
    await db.commit()
    page = await svc.code_for_customer(db, token=issued["token"])
    assert page["used"] is True and page["used_at"]


@pytest.mark.asyncio
async def test_reissuing_replaces_what_the_link_resolves_to(db):
    """The hazard worth being explicit about: the old link dies."""
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    first = await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.commit()
    second = await svc.issue_code(db, sales_order_id=oid, actor=seller,
                                  reissue=True)
    await db.commit()

    assert second["pin"] != first["pin"] or second["token"] != first["token"]
    with pytest.raises(HTTPException):
        await svc.code_for_customer(db, token=first["token"])
    assert await svc.code_for_customer(db, token=second["token"])


# ---------------------------------------------------------------------------
# What is written down
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_code_is_not_stored_in_the_clear(db):
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    issued = await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.commit()

    row = (await db.execute(text(
        "SELECT pin_hash, token_hash, pin_sealed, token_sealed, token_lookup "
        "  FROM delivery_codes WHERE sales_order_id = :o"),
        {"o": str(oid)})).mappings().first()
    # Per column, and the four-digit PIN by equality rather than by
    # substring: four digits turn up inside a bcrypt hash or a base64 blob
    # often enough to fail this test for no reason, which would teach
    # whoever hits it to re-run rather than to look. The 32-character token
    # is long enough that finding it anywhere is a real finding.
    for name, value in row.items():
        shown = "" if value is None else str(value)
        assert shown != issued["pin"], f"{name} is the PIN itself"
        assert shown != issued["token"], f"{name} is the token itself"
        assert issued["token"] not in shown, (
            f"{name} holds the token in clear -- a copy of this table "
            f"would be a list of every delivery code")


@pytest.mark.asyncio
async def test_the_sealed_copy_is_useless_without_the_key(db):
    from app.services import fulfilment as svc
    from app.services import sealed
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    issued = await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.commit()
    blob = (await db.execute(text(
        "SELECT pin_sealed FROM delivery_codes WHERE sales_order_id = :o"),
        {"o": str(oid)})).scalar()

    assert sealed.unseal(blob, purpose="delivery-pin") == issued["pin"]
    # Opened under the wrong purpose, or a different key, it yields nothing.
    assert sealed.unseal(blob, purpose="delivery-token") is None
    os.environ["SECRET_KEY"] = "a-completely-different-key-0123456789abcd"
    try:
        assert sealed.unseal(blob, purpose="delivery-pin") is None
    finally:
        os.environ["SECRET_KEY"] = REAL_SECRET


@pytest.mark.asyncio
async def test_the_lookup_finds_the_row_without_revealing_the_token(db):
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    issued = await svc.issue_code(db, sales_order_id=oid, actor=seller)
    await db.commit()
    stored = (await db.execute(text(
        "SELECT token_lookup FROM delivery_codes WHERE sales_order_id = :o"),
        {"o": str(oid)})).scalar()
    assert stored == svc.token_lookup(issued["token"])
    assert issued["token"] not in stored
    assert svc.token_lookup("something else") != stored


@pytest.mark.asyncio
async def test_issuing_at_creation_is_marked_as_such(db):
    """So it is visible later which orders got a code late."""
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    early = await _order(db, creator=seller)
    late = await _order(db, creator=seller)
    await svc.issue_code(db, sales_order_id=early, actor=seller,
                         at_creation=True)
    await svc.issue_code(db, sales_order_id=late, actor=seller)
    await db.commit()

    rows = dict((str(r["sales_order_id"]), r["issued_at_creation"])
                for r in (await db.execute(text(
                    "SELECT sales_order_id, issued_at_creation "
                    "  FROM delivery_codes WHERE sales_order_id IN "
                    "       (:a, :b)"),
                    {"a": str(early), "b": str(late)})).mappings().all())
    assert rows[str(early)] is True
    assert rows[str(late)] is False


@pytest.mark.asyncio
async def test_a_code_issued_without_a_key_still_works_but_cannot_be_shown(db):
    """Sealing refuses rather than silently storing a secret in the clear.
    The code must still authorise a delivery when that happens."""
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)

    os.environ["SECRET_KEY"] = "short"
    try:
        issued = await svc.issue_code(db, sales_order_id=oid, actor=seller)
        await db.commit()
    finally:
        os.environ["SECRET_KEY"] = REAL_SECRET

    assert issued["pin"], "the code is still minted and still returned once"
    sealed_copy = (await db.execute(text(
        "SELECT pin_sealed FROM delivery_codes WHERE sales_order_id = :o"),
        {"o": str(oid)})).scalar()
    assert sealed_copy is None

    with pytest.raises(HTTPException) as e:
        await svc.reveal_code(db, sales_order_id=oid, viewer=seller)
    assert e.value.status_code == 409
    assert "cannot be read back" in str(e.value.detail)


@pytest.mark.asyncio
async def test_a_link_sent_before_the_lookup_existed_still_opens(db):
    """Those links are already in customers' phones. Telling somebody their
    own message is invalid, when the code in it still works, is the worst
    of both."""
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    oid = await _order(db, creator=seller)
    issued = await svc.issue_code(db, sales_order_id=oid, actor=seller)
    # Exactly what an older row looks like: hashed, no fingerprint, and no
    # sealed copy either.
    await db.execute(text(
        "UPDATE delivery_codes SET token_lookup = NULL, pin_sealed = NULL, "
        "       token_sealed = NULL WHERE sales_order_id = :o"),
        {"o": str(oid)})
    await db.commit()

    page = await svc.code_for_customer(db, token=issued["token"])
    assert page["order_number"].startswith(MARK)
    assert page["pin"] is None, (
        "the four digits cannot be recovered -- the page shows the QR, "
        "and the customer still has the digits in the message")

    # Fingerprinted on the way out, so the slow path runs once per link.
    assert (await db.execute(text(
        "SELECT token_lookup FROM delivery_codes WHERE sales_order_id = :o"),
        {"o": str(oid)})).scalar() == svc.token_lookup(issued["token"])


@pytest.mark.asyncio
async def test_the_slow_path_does_not_match_the_wrong_order(db):
    from app.services import fulfilment as svc
    seller = await _user(db, "Ijeoma")
    a, b = await _order(db, creator=seller), await _order(db, creator=seller)
    ia = await svc.issue_code(db, sales_order_id=a, actor=seller)
    await svc.issue_code(db, sales_order_id=b, actor=seller)
    await db.execute(text(
        "UPDATE delivery_codes SET token_lookup = NULL "
        " WHERE sales_order_id IN (:a, :b)"), {"a": str(a), "b": str(b)})
    await db.commit()

    page = await svc.code_for_customer(db, token=ia["token"])
    got = (await db.execute(text(
        "SELECT order_number FROM sales_orders WHERE id = :o"),
        {"o": str(a)})).scalar()
    assert page["order_number"] == got
