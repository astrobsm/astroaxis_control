"""The end-of-day record: a draft moves nothing, and posting happens once.

THE TESTS THAT MATTER
=====================
`test_posting_twice_deducts_once` -- a double-clicked button on a slow
network is the normal case, not the edge case.

`test_a_draft_moves_no_stock` -- if a saved draft deducted, every supervisor
who started a record and went home would have emptied the store.

`test_a_physical_count_does_not_overwrite_the_ledger` -- setting the balance
to match the shelf destroys the only evidence that something went missing.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import consumption as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

OWNED = """
DROP TABLE IF EXISTS consumption_events CASCADE;
DROP TABLE IF EXISTS consumption_lines CASCADE;
DROP TABLE IF EXISTS consumption_records CASCADE;
"""

SHARED = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255),
    role VARCHAR(64)
);
CREATE TABLE IF NOT EXISTS warehouses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(64), name VARCHAR(255) NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_materials (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL,
    unit VARCHAR(50), uom VARCHAR(50), category VARCHAR(100),
    unit_cost NUMERIC(18,2) NOT NULL DEFAULT 0,
    reorder_level NUMERIC(18,6)
);
CREATE TABLE IF NOT EXISTS stock_levels (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID, raw_material_id UUID, product_id UUID,
    current_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    reserved_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    min_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    max_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS stock_movements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID, product_id UUID, raw_material_id UUID,
    movement_type VARCHAR(32) NOT NULL, quantity NUMERIC(18,6) NOT NULL,
    unit_cost NUMERIC(18,2), reference TEXT, notes TEXT,
    created_by UUID, batch_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS app_settings (
    key VARCHAR(80) PRIMARY KEY, value TEXT,
    value_type VARCHAR(12) NOT NULL DEFAULT 'STRING', description TEXT,
    updated_by UUID, updated_by_name VARCHAR(255),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS uom VARCHAR(50);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS category VARCHAR(100);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS reorder_level NUMERIC(18,6);
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS reserved_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS min_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS max_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS updated_at
    TIMESTAMPTZ NOT NULL DEFAULT NOW();
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS batch_id UUID;
CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_levels_wh_raw_material
    ON stock_levels (warehouse_id, raw_material_id)
 WHERE raw_material_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_levels_wh_product
    ON stock_levels (warehouse_id, product_id)
 WHERE product_id IS NOT NULL;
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
        _run(c, OWNED)
        _run(c, SHARED)
        c.commit()
        _apply(c, "g2023456789f_consumables.py")
        _apply(c, "h2023456789g_consumption_records.py")
        c.commit()
    seng.dispose()
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await eng.dispose()


class FakeUser:
    def __init__(self, uid, name, role="factory_supervisor"):
        self.id = uid
        self.full_name = name
        self.username = name
        self.role = role


async def _user(db, name, role="factory_supervisor"):
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name, role) "
        "VALUES (:i, :e, :n, :r)"),
        {"i": str(uid), "e": f"{uid.hex[:8]}@t.local", "n": name, "r": role})
    return FakeUser(uid, name, role)


async def _factory(db, *, gloves=500, masks=500):
    tag = uuid.uuid4().hex[:8]
    wid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, 'FACTORY')"),
        {"i": str(wid), "c": f"WH-{tag}"})
    ids = {}
    for key, name, unit, qty in (("gloves", "LATEX GLOVES", "pairs", gloves),
                                 ("masks", "FACE MASK", "pcs", masks)):
        rid = uuid.uuid4()
        ids[key] = rid
        await db.execute(text(
            """INSERT INTO raw_materials
                   (id, sku, name, unit, unit_cost, is_consumable, is_active)
               VALUES (:i, :s, :n, :u, 120, TRUE, TRUE)"""),
            {"i": str(rid), "s": f"RM-{key}-{tag}", "n": name, "u": unit})
        await db.execute(text(
            """INSERT INTO stock_levels
                   (id, warehouse_id, raw_material_id, current_stock)
               VALUES (gen_random_uuid(), :w, :r, :c)"""),
            {"w": str(wid), "r": str(rid), "c": qty})
    return wid, ids


async def _level(db, wid, rid) -> Decimal:
    return Decimal(str((await db.execute(text(
        "SELECT current_stock FROM stock_levels "
        " WHERE warehouse_id = :w AND raw_material_id = :r"),
        {"w": str(wid), "r": str(rid)})).scalar()))


async def _filled(db, wid, ids, supervisor, *, used=20, damaged=0,
                  reason=None, on=None):
    """Open a record and enter usage, without submitting it."""
    rec = await svc.open_record(db, warehouse_id=wid, record_date=on,
                                actor=supervisor)
    rid = uuid.UUID(rec["record_id"])
    d = await svc.detail(db, record_id=rid)
    glove_line = next(l for l in d["lines"] if l["name"] == "LATEX GLOVES")
    await svc.save_lines(db, record_id=rid, actor=supervisor, lines=[{
        "line_id": glove_line["line_id"],
        "quantity_consumed": used,
        "quantity_damaged": damaged,
        "damage_reason": reason,
    }])
    return rid


# ---------------------------------------------------------------------------
# A draft is not a deduction
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_opening_a_record_loads_every_consumable(db):
    """Including ones used none of: a day that omits an item cannot be told
    from a day nobody looked at it."""
    wid, ids = await _factory(db)
    supervisor = await _user(db, "Emeka")
    rec = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    assert rec["lines"] == 2
    assert rec["status"] == "draft"


@pytest.mark.asyncio
async def test_a_draft_moves_no_stock(db):
    """Otherwise every supervisor who started a record and went home would
    have emptied the store."""
    wid, ids = await _factory(db, gloves=500)
    supervisor = await _user(db, "Emeka")
    await _filled(db, wid, ids, supervisor, used=20)
    assert await _level(db, wid, ids["gloves"]) == Decimal("500.000000")


@pytest.mark.asyncio
async def test_submitting_still_moves_no_stock(db):
    wid, ids = await _factory(db, gloves=500)
    supervisor = await _user(db, "Emeka")
    rid = await _filled(db, wid, ids, supervisor, used=20)
    await svc.submit(db, record_id=rid, actor=supervisor)
    assert await _level(db, wid, ids["gloves"]) == Decimal("500.000000")


@pytest.mark.asyncio
async def test_approving_still_moves_no_stock(db):
    wid, ids = await _factory(db, gloves=500)
    supervisor = await _user(db, "Emeka")
    manager = await _user(db, "Sylvia", "admin")
    rid = await _filled(db, wid, ids, supervisor, used=20)
    await svc.submit(db, record_id=rid, actor=supervisor)
    await svc.approve(db, record_id=rid, actor=manager)
    assert await _level(db, wid, ids["gloves"]) == Decimal("500.000000")


# ---------------------------------------------------------------------------
# Posting
# ---------------------------------------------------------------------------

async def _posted(db, wid, ids, *, used=20, damaged=0, reason=None):
    supervisor = await _user(db, "Emeka")
    manager = await _user(db, "Sylvia", "admin")
    rid = await _filled(db, wid, ids, supervisor, used=used, damaged=damaged,
                        reason=reason)
    await svc.submit(db, record_id=rid, actor=supervisor)
    await svc.approve(db, record_id=rid, actor=manager)
    out = await svc.post(db, record_id=rid, actor=manager)
    return rid, out, manager


@pytest.mark.asyncio
async def test_posting_deducts_the_consumption(db):
    wid, ids = await _factory(db, gloves=500)
    rid, out, _ = await _posted(db, wid, ids, used=20)
    assert out["posted"] is True
    assert await _level(db, wid, ids["gloves"]) == Decimal("480.000000")


@pytest.mark.asyncio
async def test_posting_twice_deducts_once(db):
    """A double-clicked button on a slow network is the normal case."""
    wid, ids = await _factory(db, gloves=500)
    rid, out, manager = await _posted(db, wid, ids, used=20)
    assert await _level(db, wid, ids["gloves"]) == Decimal("480.000000")

    again = await svc.post(db, record_id=rid, actor=manager)
    assert again["posted"] is False
    assert again["already"] is True
    assert await _level(db, wid, ids["gloves"]) == Decimal("480.000000"), \
        "the second post deducted the same consumption again"


@pytest.mark.asyncio
async def test_damage_posts_separately_from_consumption(db):
    """Using more than you should and spoiling what you have are different
    problems with different answers."""
    wid, ids = await _factory(db, gloves=500)
    rid, out, _ = await _posted(db, wid, ids, used=20, damaged=5,
                                reason="Box soaked in transit")
    assert await _level(db, wid, ids["gloves"]) == Decimal("475.000000")

    kinds = {r[0] for r in (await db.execute(text(
        """SELECT movement_type FROM stock_movements
            WHERE raw_material_id = :r"""),
        {"r": str(ids["gloves"])})).all()}
    assert "PRODUCTION_OUT" in kinds
    assert "DAMAGE" in kinds


@pytest.mark.asyncio
async def test_damage_without_a_reason_is_refused(db):
    wid, ids = await _factory(db)
    supervisor = await _user(db, "Emeka")
    with pytest.raises(HTTPException) as exc:
        await _filled(db, wid, ids, supervisor, used=10, damaged=5)
    assert "reason" in exc.value.detail


@pytest.mark.asyncio
async def test_posting_more_than_the_store_holds_is_refused(db):
    """A negative balance is a sign the records are wrong, not a fact about
    the shelf."""
    wid, ids = await _factory(db, gloves=10)
    supervisor = await _user(db, "Emeka")
    manager = await _user(db, "Sylvia", "admin")
    rid = await _filled(db, wid, ids, supervisor, used=50)
    await svc.submit(db, record_id=rid, actor=supervisor)
    await svc.approve(db, record_id=rid, actor=manager)

    with pytest.raises(HTTPException) as exc:
        await svc.post(db, record_id=rid, actor=manager)
    assert exc.value.detail["shortages"][0]["short_by"] == pytest.approx(40.0)
    assert await _level(db, wid, ids["gloves"]) == Decimal("10.000000")


@pytest.mark.asyncio
async def test_a_record_with_nothing_on_it_is_not_posted(db):
    wid, ids = await _factory(db)
    supervisor = await _user(db, "Emeka")
    manager = await _user(db, "Sylvia", "admin")
    rec = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    rid = uuid.UUID(rec["record_id"])
    await svc.submit(db, record_id=rid, actor=supervisor)
    await svc.approve(db, record_id=rid, actor=manager)
    with pytest.raises(HTTPException) as exc:
        await svc.post(db, record_id=rid, actor=manager)
    assert "nothing to post" in exc.value.detail


# ---------------------------------------------------------------------------
# Who checks whose figures
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_nobody_checks_their_own_record(db):
    """A record checked by its own author is a record nobody checked."""
    wid, ids = await _factory(db)
    supervisor = await _user(db, "Emeka")
    rid = await _filled(db, wid, ids, supervisor, used=20)
    await svc.submit(db, record_id=rid, actor=supervisor)
    with pytest.raises(HTTPException) as exc:
        await svc.approve(db, record_id=rid, actor=supervisor)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_a_returned_record_can_be_corrected(db):
    wid, ids = await _factory(db, gloves=500)
    supervisor = await _user(db, "Emeka")
    manager = await _user(db, "Sylvia", "admin")
    rid = await _filled(db, wid, ids, supervisor, used=20)
    await svc.submit(db, record_id=rid, actor=supervisor)
    await svc.send_back(db, record_id=rid, actor=manager,
                        reason="Gloves figure looks like last week's")

    d = await svc.detail(db, record_id=rid)
    assert d["record"]["status"] == "returned"
    assert d["record"]["can_edit"] is True

    line = next(l for l in d["lines"] if l["name"] == "LATEX GLOVES")
    await svc.save_lines(db, record_id=rid, actor=supervisor, lines=[{
        "line_id": line["line_id"], "quantity_consumed": 12,
        "quantity_damaged": 0}])
    d = await svc.detail(db, record_id=rid)
    line = next(l for l in d["lines"] if l["name"] == "LATEX GLOVES")
    assert line["quantity_consumed"] == pytest.approx(12.0)


@pytest.mark.asyncio
async def test_a_return_needs_a_reason(db):
    wid, ids = await _factory(db)
    supervisor = await _user(db, "Emeka")
    manager = await _user(db, "Sylvia", "admin")
    rid = await _filled(db, wid, ids, supervisor, used=20)
    await svc.submit(db, record_id=rid, actor=supervisor)
    with pytest.raises(HTTPException):
        await svc.send_back(db, record_id=rid, actor=manager, reason="no")


@pytest.mark.asyncio
async def test_a_posted_record_cannot_be_edited(db):
    wid, ids = await _factory(db, gloves=500)
    rid, out, manager = await _posted(db, wid, ids, used=20)
    d = await svc.detail(db, record_id=rid)
    assert d["record"]["can_edit"] is False
    with pytest.raises(HTTPException) as exc:
        await svc.save_lines(db, record_id=rid, actor=manager, lines=[])
    assert "reversal" in exc.value.detail


# ---------------------------------------------------------------------------
# The shelf does not overwrite the ledger
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_physical_count_does_not_overwrite_the_ledger(db):
    """Expected 480, counted 474. Setting the balance to 474 would destroy
    the only evidence that six went missing."""
    wid, ids = await _factory(db, gloves=500)
    supervisor = await _user(db, "Emeka")
    manager = await _user(db, "Sylvia", "admin")

    rec = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    rid = uuid.UUID(rec["record_id"])
    d = await svc.detail(db, record_id=rid)
    line = next(l for l in d["lines"] if l["name"] == "LATEX GLOVES")
    await svc.save_lines(db, record_id=rid, actor=supervisor, lines=[{
        "line_id": line["line_id"], "quantity_consumed": 20,
        "quantity_damaged": 0, "physical_closing": 474,
        "discrepancy_reason": "Counted at close"}])

    d = await svc.detail(db, record_id=rid)
    line = next(l for l in d["lines"] if l["name"] == "LATEX GLOVES")
    assert line["expected_closing"] == pytest.approx(480.0)
    assert line["variance"] == pytest.approx(-6.0)

    await svc.submit(db, record_id=rid, actor=supervisor)
    await svc.approve(db, record_id=rid, actor=manager)
    out = await svc.post(db, record_id=rid, actor=manager)

    assert out["variances"] == 1
    assert await _level(db, wid, ids["gloves"]) == Decimal("480.000000"), \
        "the physical count silently overwrote the ledger"


@pytest.mark.asyncio
async def test_a_count_that_agrees_raises_nothing(db):
    wid, ids = await _factory(db, gloves=500)
    supervisor = await _user(db, "Emeka")
    manager = await _user(db, "Sylvia", "admin")
    rec = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    rid = uuid.UUID(rec["record_id"])
    d = await svc.detail(db, record_id=rid)
    line = next(l for l in d["lines"] if l["name"] == "LATEX GLOVES")
    await svc.save_lines(db, record_id=rid, actor=supervisor, lines=[{
        "line_id": line["line_id"], "quantity_consumed": 20,
        "quantity_damaged": 0, "physical_closing": 480}])
    await svc.submit(db, record_id=rid, actor=supervisor)
    await svc.approve(db, record_id=rid, actor=manager)
    out = await svc.post(db, record_id=rid, actor=manager)
    assert out["variances"] == 0


# ---------------------------------------------------------------------------
# Receipts and reversal
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_delivery_during_the_day_is_shown_but_not_reposted(db):
    """Whoever received it already put it in the ledger."""
    wid, ids = await _factory(db, gloves=500)
    supervisor = await _user(db, "Emeka")

    rec = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    rid = uuid.UUID(rec["record_id"])
    await db.execute(text(
        """INSERT INTO stock_movements
               (warehouse_id, raw_material_id, movement_type, quantity)
           VALUES (:w, :r, 'IN', 100)"""),
        {"w": str(wid), "r": str(ids["gloves"])})
    await db.execute(text(
        """UPDATE stock_levels SET current_stock = 600
            WHERE warehouse_id = :w AND raw_material_id = :r"""),
        {"w": str(wid), "r": str(ids["gloves"])})

    d = await svc.detail(db, record_id=rid)
    line = next(l for l in d["lines"] if l["name"] == "LATEX GLOVES")
    assert line["opening_balance"] == pytest.approx(500.0)
    assert line["receipts"] == pytest.approx(100.0)
    assert line["expected_closing"] == pytest.approx(600.0)


@pytest.mark.asyncio
async def test_reversing_restores_the_stock_and_keeps_both_halves(db):
    """Correcting books by rewriting history is what an audit trail exists
    to prevent."""
    wid, ids = await _factory(db, gloves=500)
    rid, out, manager = await _posted(db, wid, ids, used=20)
    assert await _level(db, wid, ids["gloves"]) == Decimal("480.000000")

    await svc.reverse(db, record_id=rid, actor=manager,
                      reason="Gloves figure was last week's, re-recording")
    assert await _level(db, wid, ids["gloves"]) == Decimal("500.000000")

    moves = (await db.execute(text(
        """SELECT count(*) FROM stock_movements
            WHERE raw_material_id = :r"""),
        {"r": str(ids["gloves"])})).scalar()
    assert moves == 2, "the original movement was deleted instead of mirrored"


@pytest.mark.asyncio
async def test_a_reversal_needs_a_reason(db):
    wid, ids = await _factory(db, gloves=500)
    rid, out, manager = await _posted(db, wid, ids, used=20)
    with pytest.raises(HTTPException):
        await svc.reverse(db, record_id=rid, actor=manager, reason="oops")


@pytest.mark.asyncio
async def test_a_day_can_be_recorded_again_after_a_reversal(db):
    wid, ids = await _factory(db, gloves=500)
    rid, out, manager = await _posted(db, wid, ids, used=20)
    await svc.reverse(db, record_id=rid, actor=manager,
                      reason="Re-recording with the correct figures")

    supervisor = await _user(db, "Emeka2")
    again = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    assert again["reused"] is False


@pytest.mark.asyncio
async def test_two_records_for_one_day_are_refused(db):
    """Two records for one day means the same consumption can be posted
    twice by two people who each think they are the one doing it."""
    wid, ids = await _factory(db)
    supervisor = await _user(db, "Emeka")
    first = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    second = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    assert second["reused"] is True
    assert second["record_id"] == first["record_id"]


@pytest.mark.asyncio
async def test_the_trail_cannot_be_rewritten(db):
    wid, ids = await _factory(db)
    supervisor = await _user(db, "Emeka")
    rec = await svc.open_record(db, warehouse_id=wid, actor=supervisor)
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "DELETE FROM consumption_events WHERE record_id = :r"),
            {"r": rec["record_id"]})
    assert "append-only" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_the_trail_names_each_hand(db):
    wid, ids = await _factory(db, gloves=500)
    rid, out, manager = await _posted(db, wid, ids, used=20)
    d = await svc.detail(db, record_id=rid)
    by = {e["event"]: e["actor_name"] for e in d["events"]}
    assert by["OPENED"] == "Emeka"
    assert by["APPROVED"] == "Sylvia"
    assert by["POSTED"] == "Sylvia"
