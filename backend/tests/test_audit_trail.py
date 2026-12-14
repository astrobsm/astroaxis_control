"""Every entry in the app: who did it, where they were, and when.

`audit_logs` had existed since the first schema and held 583 rows, every one
an authentication event, because writing to it was something each endpoint
had to remember. Coverage that depends on being remembered is coverage you do
not have.

THE TESTS THAT MATTER
=====================
`test_a_raw_sql_update_is_recorded` -- the reason this is a database trigger
and not application code. Most of this codebase writes through raw `text()`
SQL, which an ORM hook never sees.

`test_a_credential_never_reaches_the_trail` -- more people can read an audit
log than can read the table it audits.

`test_the_trail_cannot_be_edited` -- a trail somebody can quietly correct is a
story, not evidence.

`test_a_write_with_no_actor_is_marked_direct_database` -- a change made
outside the app must be visible AS that, not blank.
"""
from __future__ import annotations

import json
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

MARK = "AUDIT-"

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE, name VARCHAR(255) NOT NULL
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone VARCHAR(64);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS credit_limit NUMERIC(18,2) DEFAULT 0;
-- The ORM selects every mapped column, so a fixture that omits one
-- breaks any endpoint that loads the model.
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_reason TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_of JSONB;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS audit_demo_secrets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    label TEXT, password_hash TEXT, api_token TEXT, clock_pin TEXT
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
        # The migration attaches a trigger to every table that exists when it
        # runs, so the demo tables above must be created first.
        _apply(c, "s2023456789r_audit_trail.py")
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
    # The trail is append-only by trigger, which is the point -- the guard
    # comes off only to clear this file's own rows, and straight back on.
    for t in ("record_changes", "audit_events"):
        await session.execute(text(f"ALTER TABLE {t} DISABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM record_changes WHERE table_name IN "
        "('customers','audit_demo_secrets')"))
    await session.execute(text("DELETE FROM audit_events WHERE path LIKE :m"),
                          {"m": "/audit-test%"})
    for t in ("record_changes", "audit_events"):
        await session.execute(text(f"ALTER TABLE {t} ENABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM customers WHERE name LIKE :m"), {"m": MARK + "%"})
    await session.execute(text("DELETE FROM audit_demo_secrets"))
    await session.commit()


async def _as(session, *, user_id=None, name="Ijeoma Ezeifedikwa",
              ip="105.112.44.19", lat=6.4512, lng=7.5248):
    """Stamp the session the way get_session() does for a real request."""
    from app.services import audit
    audit.set_context(
        request_id=str(uuid.uuid4()),
        user_id=user_id or str(uuid.uuid4()),
        user_name=name, ip=ip, gps_lat=lat, gps_lng=lng, source="app")
    await audit.apply_context(session)


async def _changes(session, table, record_id=None):
    sql = ("SELECT * FROM record_changes WHERE table_name = :t"
           + (" AND record_id = :r" if record_id else "")
           + " ORDER BY seq")
    params = {"t": table}
    if record_id:
        params["r"] = str(record_id)
    return (await session.execute(text(sql), params)).mappings().all()


# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_insert_is_recorded_with_who_and_where(db):
    await _as(db, name="Arinze Udegbunam")
    cid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO customers (id, name, phone, customer_code) "
        "VALUES (:i, :n, '0803', :c)"),
        {"i": str(cid), "n": MARK + "NEW SHOP",
         "c": MARK + cid.hex[:8]})
    await db.commit()

    rows = await _changes(db, "customers", cid)
    assert len(rows) == 1
    r = rows[0]
    assert r["operation"] == "INSERT"
    assert r["user_name"] == "Arinze Udegbunam"
    assert r["ip_address"] == "105.112.44.19"
    assert float(r["gps_lat"]) == pytest.approx(6.4512)
    assert r["source"] == "app"
    assert r["occurred_at"] is not None
    changed = r["changed"] if isinstance(r["changed"], dict) else json.loads(r["changed"])
    assert changed["name"]["to"] == MARK + "NEW SHOP"
    assert changed["name"]["from"] is None


@pytest.mark.asyncio
async def test_an_update_records_only_what_changed(db):
    await _as(db)
    cid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO customers (id, name, phone, credit_limit, customer_code) "
        "VALUES (:i, :n, '0803', 100000, :c)"),
        {"i": str(cid), "n": MARK + "BEFORE",
         "c": MARK + cid.hex[:8]})
    await db.commit()

    await _as(db, name="Admin")
    await db.execute(text(
        "UPDATE customers SET credit_limit = 500000 WHERE id = :i"),
        {"i": str(cid)})
    await db.commit()

    rows = await _changes(db, "customers", cid)
    update = [r for r in rows if r["operation"] == "UPDATE"]
    assert len(update) == 1
    changed = update[0]["changed"]
    changed = changed if isinstance(changed, dict) else json.loads(changed)
    assert set(changed) == {"credit_limit"}, (
        "an update must record the fields that changed and nothing else, or "
        "one altered column is buried under forty untouched ones")
    # Compared as money, not as text: a NUMERIC rendered into JSONB keeps its
    # value but not its trailing zeros, so "100000.00" comes back "100000.0".
    from decimal import Decimal
    assert Decimal(str(changed["credit_limit"]["from"])) == Decimal("100000.00")
    assert Decimal(str(changed["credit_limit"]["to"])) == Decimal("500000.00")


@pytest.mark.asyncio
async def test_an_update_that_changes_nothing_is_not_a_change(db):
    await _as(db)
    cid = uuid.uuid4()
    await db.execute(text("INSERT INTO customers (id, name, customer_code) VALUES (:i, :n, :c)"),
                     {"i": str(cid), "n": MARK + "SAME",
         "c": MARK + cid.hex[:8]})
    await db.commit()

    await db.execute(text(
        "UPDATE customers SET name = :n WHERE id = :i"),
        {"i": str(cid), "n": MARK + "SAME",
         "c": MARK + cid.hex[:8]})
    await db.commit()

    rows = await _changes(db, "customers", cid)
    assert [r["operation"] for r in rows] == ["INSERT"], (
        "every save button fires an UPDATE; recording the ones that changed "
        "nothing buries the ones that did")


@pytest.mark.asyncio
async def test_a_raw_sql_update_is_recorded(db):
    """The reason this is a trigger and not an ORM hook.

    Most of this codebase writes with raw `text()` SQL, which no application
    -level listener ever sees.
    """
    await _as(db)
    cid = uuid.uuid4()
    await db.execute(text("INSERT INTO customers (id, name, customer_code) VALUES (:i, :n, :c)"),
                     {"i": str(cid), "n": MARK + "RAW",
         "c": MARK + cid.hex[:8]})
    await db.execute(text(
        "UPDATE customers SET phone = '09099999999' WHERE id = :i"),
        {"i": str(cid)})
    await db.commit()

    ops = [r["operation"] for r in await _changes(db, "customers", cid)]
    assert ops == ["INSERT", "UPDATE"]


@pytest.mark.asyncio
async def test_a_delete_keeps_what_was_deleted(db):
    await _as(db)
    cid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO customers (id, name, phone, customer_code) "
        "VALUES (:i, :n, '0701', :c)"),
        {"i": str(cid), "n": MARK + "GONE",
         "c": MARK + cid.hex[:8]})
    await db.commit()
    await db.execute(text("DELETE FROM customers WHERE id = :i"), {"i": str(cid)})
    await db.commit()

    rows = await _changes(db, "customers", cid)
    gone = [r for r in rows if r["operation"] == "DELETE"]
    assert len(gone) == 1
    changed = gone[0]["changed"]
    changed = changed if isinstance(changed, dict) else json.loads(changed)
    assert changed["name"]["from"] == MARK + "GONE", (
        "a deleted row's values must survive it, or the trail says something "
        "was deleted without saying what")
    assert changed["name"]["to"] is None


@pytest.mark.asyncio
async def test_a_credential_never_reaches_the_trail(db):
    await _as(db)
    did = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO audit_demo_secrets "
        "  (id, label, password_hash, api_token, clock_pin) "
        "VALUES (:i, 'a user', 'bcrypt$verysecret', 'tok_live_abc', '4921')"),
        {"i": str(did)})
    await db.commit()

    rows = await _changes(db, "audit_demo_secrets", did)
    changed = rows[0]["changed"]
    changed = changed if isinstance(changed, dict) else json.loads(changed)
    assert changed["label"]["to"] == "a user"
    for field in ("password_hash", "api_token", "clock_pin"):
        assert changed[field]["to"] == "[redacted]", (
            f"{field} reached the audit trail in clear text; more people can "
            "read the trail than the table it audits")
    blob = json.dumps(changed)
    for leaked in ("verysecret", "tok_live_abc", "4921"):
        assert leaked not in blob


@pytest.mark.asyncio
async def test_a_write_with_no_actor_is_marked_direct_database(db):
    """A change made outside the app must be visible AS that."""
    from app.services import audit
    audit.clear_context()
    cid = uuid.uuid4()
    await db.execute(text("INSERT INTO customers (id, name, customer_code) VALUES (:i, :n, :c)"),
                     {"i": str(cid), "n": MARK + "SCRIPT",
         "c": MARK + cid.hex[:8]})
    await db.commit()

    rows = await _changes(db, "customers", cid)
    assert rows[0]["user_id"] is None
    assert rows[0]["source"] == "direct-database", (
        "a write nobody can be named for must say so, not sit blank and look "
        "like the trail missed it")


@pytest.mark.asyncio
async def test_the_trail_cannot_be_edited(db):
    await _as(db)
    cid = uuid.uuid4()
    await db.execute(text("INSERT INTO customers (id, name, customer_code) VALUES (:i, :n, :c)"),
                     {"i": str(cid), "n": MARK + "KEEP",
         "c": MARK + cid.hex[:8]})
    await db.commit()

    for sql in ("UPDATE record_changes SET user_name = 'somebody else' "
                "WHERE table_name = 'customers'",
                "DELETE FROM record_changes WHERE table_name = 'customers'"):
        with pytest.raises(Exception) as caught:
            await db.execute(text(sql))
            await db.commit()
        assert "append-only" in str(caught.value).lower()
        await db.rollback()


@pytest.mark.asyncio
async def test_two_changes_in_one_request_share_its_id(db):
    """So "what did that one action actually do" is a single question."""
    from app.services import audit
    rid = str(uuid.uuid4())
    audit.set_context(request_id=rid, user_id=str(uuid.uuid4()),
                      user_name="Admin", ip="10.0.0.1", source="app")
    await audit.apply_context(db)

    a, b = uuid.uuid4(), uuid.uuid4()
    await db.execute(text("INSERT INTO customers (id, name, customer_code) VALUES (:i, :n, :c)"),
                     {"i": str(a), "n": MARK + "ONE", "c": MARK + a.hex[:8]})
    await db.execute(text("INSERT INTO customers (id, name, customer_code) VALUES (:i, :n, :c)"),
                     {"i": str(b), "n": MARK + "TWO", "c": MARK + b.hex[:8]})
    await db.commit()

    rows = (await db.execute(text(
        "SELECT request_id FROM record_changes WHERE table_name = 'customers'"
    ))).scalars().all()
    assert len(rows) == 2
    assert {str(r) for r in rows} == {rid}


@pytest.mark.asyncio
async def test_coordinates_off_the_planet_are_not_recorded(db):
    """A broken device's number is worse than no number."""
    from app.services.audit import device_position

    class Req:
        def __init__(self, headers):
            self.headers = headers

    assert device_position(Req({"x-geo-position": "6.45,7.52,18"}))["gps_lat"] \
        == pytest.approx(6.45)
    bad = device_position(Req({"x-geo-position": "915.0,7.52,18"}))
    assert bad["gps_lat"] is None
    assert bad["gps_status"] == "out-of-range"
    denied = device_position(Req({"x-geo-status": "denied"}))
    assert denied["gps_lat"] is None
    assert denied["gps_status"] == "denied", (
        "a refusal must be recorded as a refusal; a blank where somebody said "
        "no looks identical to a blank where nobody asked")


@pytest.mark.asyncio
async def test_the_proxy_is_not_the_client(db):
    from app.services.audit import client_ip

    class Req:
        def __init__(self, headers):
            self.headers = headers
            self.client = type("C", (), {"host": "172.18.0.1"})()

    assert client_ip(Req({"x-forwarded-for": "105.112.44.19, 10.0.0.5"})) \
        == "105.112.44.19", (
        "behind nginx every action in the company would otherwise appear to "
        "come from one machine")
    assert client_ip(Req({})) == "172.18.0.1"
