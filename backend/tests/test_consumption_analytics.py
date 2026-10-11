"""Consumption analytics: honest totals, and silence where data is thin.

THE TESTS THAT MATTER
=====================
`test_quantities_never_add_across_units` -- 500 pairs of gloves plus 20
litres of disinfectant is not 520 of anything, and a single "total used"
figure would end up in a report.

`test_a_missing_day_is_not_a_zero_day` -- a day nobody wrote up is not a day
nothing was used, and plotting it as zero invents a dip.

`test_a_comparison_refuses_when_either_side_is_thin` -- a hundred percent
rise from one record to two is arithmetic, not a trend.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import consumption_analytics as svc
from app.services import consumption_reports as render

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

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
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS stock_movements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID, product_id UUID, raw_material_id UUID,
    movement_type VARCHAR(32) NOT NULL, quantity NUMERIC(18,6) NOT NULL,
    unit_cost NUMERIC(18,2), reference TEXT, created_by UUID, batch_id UUID,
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
"""

OWNED = """
DROP TABLE IF EXISTS consumption_events CASCADE;
DROP TABLE IF EXISTS consumption_lines CASCADE;
DROP TABLE IF EXISTS consumption_records CASCADE;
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


async def _setup(db):
    """A store with gloves (pairs, N120) and disinfectant (litres, N900)."""
    tag = uuid.uuid4().hex[:8]
    wid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, 'FACTORY')"),
        {"i": str(wid), "c": f"WH-{tag}"})
    ids = {}
    for key, name, unit, cost in (("gloves", "LATEX GLOVES", "pairs", 120),
                                  ("disinf", "SURFACE DISINFECTANT", "litres", 900)):
        rid = uuid.uuid4()
        ids[key] = rid
        await db.execute(text(
            """INSERT INTO raw_materials
                   (id, sku, name, unit, unit_cost, is_consumable, is_active)
               VALUES (:i, :s, :n, :u, :c, TRUE, TRUE)"""),
            {"i": str(rid), "s": f"RM-{key}-{tag}", "n": name, "u": unit,
             "c": cost})
    return wid, ids


async def _record(db, wid, ids, *, on, status="posted", gloves=0, disinf=0,
                  gloves_damaged=0, counted=None):
    rid = uuid.uuid4()
    number = f"EOD-{uuid.uuid4().hex[:8].upper()}"
    # Decided here rather than in a CASE: binding one parameter both as a
    # column value and inside a comparison leaves asyncpg unable to deduce a
    # single type for it, and it refuses the statement. The same trap is
    # documented in messaging.set_consent.
    posted = status == "posted"
    await db.execute(text(
        """INSERT INTO consumption_records
               (id, record_number, warehouse_id, record_date, status,
                posted_at, posting_reference)
           VALUES (:i, :n, :w, :d, :s, :pat, :pref)"""),
        {"i": str(rid), "n": number, "w": str(wid), "d": on, "s": status,
         "pat": datetime.now(timezone.utc) if posted else None,
         "pref": number if posted else None})
    for key, used, damaged in (("gloves", gloves, gloves_damaged),
                               ("disinf", disinf, 0)):
        await db.execute(text(
            """INSERT INTO consumption_lines
                   (record_id, raw_material_id, opening_balance,
                    quantity_consumed, quantity_damaged, damage_reason,
                    physical_closing, unit)
               VALUES (:r, :m, 1000, :u, :d, :dr, :pc,
                       (SELECT unit FROM raw_materials WHERE id = :m))"""),
            {"r": str(rid), "m": str(ids[key]), "u": used, "d": damaged,
             "dr": "Box soaked" if damaged else None,
             "pc": (counted if key == "gloves" else None)})
    return rid


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_quantities_never_add_across_units(db):
    """500 pairs plus 20 litres is not 520 of anything."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=500, disinf=20)

    out = await svc.summary(db, warehouse_id=wid)
    units = {u["unit"]: u for u in out["by_unit"]}
    assert set(units) == {"pairs", "litres"}
    assert units["pairs"]["consumed"] == pytest.approx(500.0)
    assert units["litres"]["consumed"] == pytest.approx(20.0)
    assert "total_quantity" not in out, \
        "a single quantity total was produced across incompatible units"


@pytest.mark.asyncio
async def test_cost_is_the_one_total_that_spans_everything(db):
    """500 x 120 + 20 x 900 = 78,000."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=500, disinf=20)
    out = await svc.summary(db, warehouse_id=wid)
    assert out["total_cost"] == pytest.approx(78000.0)


@pytest.mark.asyncio
async def test_damage_is_costed_alongside_consumption(db):
    """Spoiled stock cost the same money as used stock."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=100,
                  gloves_damaged=10)
    out = await svc.summary(db, warehouse_id=wid)
    assert out["total_cost"] == pytest.approx(110 * 120)


# ---------------------------------------------------------------------------
# Only posted records count
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_draft_is_not_consumption(db):
    """Counting it would double what posting then counts for real."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=500, status="draft")
    out = await svc.summary(db, warehouse_id=wid)
    assert out["total_cost"] == pytest.approx(0.0)
    assert out["posted_records"] == 0


@pytest.mark.asyncio
async def test_an_approved_but_unposted_record_is_not_consumption(db):
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=500, status="approved")
    out = await svc.summary(db, warehouse_id=wid)
    assert out["posted_records"] == 0


# ---------------------------------------------------------------------------
# Thin data
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_single_record_is_flagged_as_thin(db):
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=100)
    out = await svc.summary(db, warehouse_id=wid)
    assert out["thin"] is True
    assert "not yet meaningful" in out["thin_note"]


@pytest.mark.asyncio
async def test_enough_records_stop_being_thin(db):
    wid, ids = await _setup(db)
    for i in range(4):
        await _record(db, wid, ids, on=date.today() - timedelta(days=i),
                      gloves=100)
    out = await svc.summary(db, warehouse_id=wid)
    assert out["thin"] is False
    assert out["thin_note"] is None


@pytest.mark.asyncio
async def test_a_comparison_refuses_when_either_side_is_thin(db):
    """A hundred percent rise from one record to two is arithmetic."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=100)
    out = await svc.compare(db, warehouse_id=wid)
    assert out["comparable"] is False
    assert out["cost_change_pct"] is None
    assert "At least" in out["note"]


@pytest.mark.asyncio
async def test_a_comparison_works_with_enough_on_both_sides(db):
    wid, ids = await _setup(db)
    today = date.today()
    # Current window: last 10 days, 3 records at 100 pairs.
    for i in range(3):
        await _record(db, wid, ids, on=today - timedelta(days=i), gloves=100)
    # Previous window: the 10 days before that, 3 records at 50 pairs.
    for i in range(3):
        await _record(db, wid, ids, on=today - timedelta(days=10 + i),
                      gloves=50)

    out = await svc.compare(db, warehouse_id=wid,
                            start=today - timedelta(days=9), end=today)
    assert out["comparable"] is True
    assert out["cost_change_pct"] == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# Trends
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_missing_day_is_not_a_zero_day(db):
    """Plotting it as zero invents a dip that never happened."""
    wid, ids = await _setup(db)
    today = date.today()
    await _record(db, wid, ids, on=today, gloves=100)
    await _record(db, wid, ids, on=today - timedelta(days=5), gloves=100)

    out = await svc.daily(db, warehouse_id=wid)
    assert len(out["days"]) == 2, \
        "days with no record were filled in as zero"
    assert "not a day nothing was used" in out["note"]


@pytest.mark.asyncio
async def test_a_trend_needs_enough_points_to_be_worth_drawing(db):
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=100)
    out = await svc.daily(db, warehouse_id=wid)
    assert out["plottable"] is False


# ---------------------------------------------------------------------------
# Per item, waste and variance
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_items_are_ranked_by_cost_not_quantity(db):
    """The only ordering that means the same for gloves and disinfectant."""
    wid, ids = await _setup(db)
    # 100 pairs = 12,000. 20 litres = 18,000. Fewer units, more money.
    await _record(db, wid, ids, on=date.today(), gloves=100, disinf=20)
    rows = await svc.by_item(db, warehouse_id=wid)
    assert rows[0]["name"] == "SURFACE DISINFECTANT"
    assert rows[0]["share_of_cost_pct"] == pytest.approx(60.0)


@pytest.mark.asyncio
async def test_waste_is_a_share_not_a_quantity(db):
    """Ten out of ten thousand is nothing; ten out of twenty is a problem."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=90, gloves_damaged=10)
    rows = await svc.wastage(db, warehouse_id=wid)
    assert rows[0]["name"] == "LATEX GLOVES"
    assert rows[0]["waste_pct"] == pytest.approx(10.0)


@pytest.mark.asyncio
async def test_an_item_with_no_damage_is_not_in_the_waste_list(db):
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=100, disinf=20)
    assert await svc.wastage(db, warehouse_id=wid) == []


@pytest.mark.asyncio
async def test_a_variance_is_reported_with_its_recurrence(db):
    """A one-off is noise. The same item repeatedly is a question."""
    wid, ids = await _setup(db)
    today = date.today()
    # Expected closing is 1000 - 100 = 900 each time; counted 894.
    await _record(db, wid, ids, on=today, gloves=100, counted=894)
    await _record(db, wid, ids, on=today - timedelta(days=1), gloves=100,
                  counted=894)

    rows = await svc.variances(db, warehouse_id=wid)
    assert len(rows) == 2
    assert all(r["variance"] == pytest.approx(-6.0) for r in rows)
    assert all(r["repeated"] is True for r in rows)
    assert all(r["occurrences_in_window"] == 2 for r in rows)


@pytest.mark.asyncio
async def test_a_count_that_agrees_is_not_a_variance(db):
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=100, counted=900)
    assert await svc.variances(db, warehouse_id=wid) == []


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

async def _report(db, wid):
    """Everything the download endpoint assembles."""
    return {
        "warehouse_name": "FACTORY",
        "summary": await svc.summary(db, warehouse_id=wid),
        "items": await svc.by_item(db, warehouse_id=wid),
        "daily": await svc.daily(db, warehouse_id=wid),
        "compare": await svc.compare(db, warehouse_id=wid),
        "variances": await svc.variances(db, warehouse_id=wid),
    }


def _laid_out(data):
    """Render uncompressed so the assertions read the actual text.

    A size check passes on a blank page, which is exactly the failure worth
    catching: somebody files a report with no figures on it.
    """
    import reportlab.rl_config as rl
    was = rl.pageCompression
    rl.pageCompression = 0
    try:
        pdf = render.to_pdf(data)
    finally:
        rl.pageCompression = was
    return pdf, pdf.decode("latin-1", "replace")


@pytest.mark.asyncio
async def test_the_csv_keeps_units_apart(db):
    """The printed total is the most likely place for a misleading figure to
    end up, because it outlives the screen."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=500, disinf=20)

    out = render.to_csv(await _report(db, wid))
    assert "USED, BY UNIT" in out
    assert "do not add across units" in out
    rows = [r for r in out.splitlines() if r.startswith(("pairs,", "litres,"))]
    assert len(rows) == 2, "units were combined into one row"


@pytest.mark.asyncio
async def test_the_csv_carries_the_cost_and_the_items(db):
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=500, disinf=20)
    out = render.to_csv(await _report(db, wid))
    assert "78000" in out.replace(".0", "")
    assert "LATEX GLOVES" in out
    assert "SURFACE DISINFECTANT" in out


@pytest.mark.asyncio
async def test_the_pdf_has_the_figures_on_it(db):
    """Not just that it is a PDF of plausible size."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=500, disinf=20)

    pdf, laid_out = _laid_out(await _report(db, wid))
    assert pdf.startswith(b"%PDF")
    assert "Factory Consumption Report" in laid_out
    assert "LATEX GLOVES" in laid_out
    assert "pairs" in laid_out and "litres" in laid_out
    assert "78,000.00" in laid_out
    assert "Prepared by" in laid_out, "nowhere to sign it"


@pytest.mark.asyncio
async def test_a_thin_report_says_so_on_its_face(db):
    """The screen's caveat does not travel with a printout."""
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=100)

    data = await _report(db, wid)
    _, laid_out = _laid_out(data)
    assert "Limited data" in laid_out
    assert "NOTE" in render.to_csv(data)


@pytest.mark.asyncio
async def test_an_empty_window_still_renders(db):
    """A report with nothing in it is a valid answer, not a crash."""
    wid, ids = await _setup(db)
    data = await _report(db, wid)
    pdf, laid_out = _laid_out(data)
    assert pdf.startswith(b"%PDF")
    assert "Nothing posted in this window" in laid_out


@pytest.mark.asyncio
async def test_variances_reach_both_formats(db):
    wid, ids = await _setup(db)
    await _record(db, wid, ids, on=date.today(), gloves=100, counted=894)

    data = await _report(db, wid)
    out = render.to_csv(data)
    assert "COUNTED DIFFERENTLY" in out
    assert "not a finding" in out

    _, laid_out = _laid_out(data)
    assert "worth a question" in laid_out


@pytest.mark.asyncio
async def test_the_filename_says_what_period_it_covers(db):
    wid, ids = await _setup(db)
    data = await _report(db, wid)
    name = render.filename(data, "csv")
    assert name.startswith("consumption-")
    assert name.endswith(".csv")
    assert data["summary"]["from"] in name
