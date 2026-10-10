"""Downloading what a production run needs.

The test that matters is `test_csv_and_pdf_agree_with_the_screen`: all three
renderings must come from one calculation. If a download endpoint ever redoes
the arithmetic, the store picks against a sheet that no longer matches what
the system reserved, and nobody finds out until a stock count.

THIS FILE DROPS ONLY THE TABLES IT OWNS
=======================================
None, in fact -- it creates what it needs IF NOT EXISTS and widens additively.
Dropping `raw_materials` here is exactly what broke test_bom_cost once before.
"""
from __future__ import annotations

import csv
import io
import os
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import bom_requirements as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

SHARED = """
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
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL,
    unit VARCHAR(50), unit_cost NUMERIC(18,2) NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS boms (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id UUID NOT NULL REFERENCES products(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS bom_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    bom_id UUID NOT NULL REFERENCES boms(id),
    raw_material_id UUID NOT NULL REFERENCES raw_materials(id),
    qty_per_unit NUMERIC(18,6) NOT NULL
);
CREATE TABLE IF NOT EXISTS stock_levels (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id UUID, raw_material_id UUID, product_id UUID,
    current_stock NUMERIC(18,6) NOT NULL DEFAULT 0,
    reserved_stock NUMERIC(18,6) NOT NULL DEFAULT 0
);
ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS code VARCHAR(64);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS unit VARCHAR(50);
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS unit_cost
    NUMERIC(18,2) NOT NULL DEFAULT 0;
ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS reserved_stock
    NUMERIC(18,6) NOT NULL DEFAULT 0;
"""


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
        _run(c, SHARED)
        c.commit()
    seng.dispose()
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await eng.dispose()


async def _gel(db, *, stock=None, warehouse=True):
    """A product with three materials, roughly the Hera shape."""
    tag = uuid.uuid4().hex[:8]
    pid, bid = uuid.uuid4(), uuid.uuid4()
    wid = uuid.uuid4() if warehouse else None

    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, :n)"),
        {"i": str(pid), "s": f"SKU-{tag}", "n": "Hera Wound Gel"})
    await db.execute(text(
        "INSERT INTO boms (id, product_id) VALUES (:i, :p)"),
        {"i": str(bid), "p": str(pid)})
    if wid:
        # `code` is NOT NULL in the version another suite owns, so it is
        # always supplied rather than relying on whose CREATE ran first.
        await db.execute(text(
            "INSERT INTO warehouses (id, code, name) VALUES (:i, :c, :n)"),
            {"i": str(wid), "c": f"WH-{tag}", "n": "Main Store"})

    mats = [("Liquid Paraffin", "KG", 3000, 1.593090),
            ("Pure Honey", "kg", 7000, 0.150000),
            ("Iron Oxide Brown", "kg", 35000, 0.001000)]
    ids = []
    for i, (name, unit, cost, qty) in enumerate(mats):
        rid = uuid.uuid4()
        ids.append(rid)
        await db.execute(text(
            """INSERT INTO raw_materials (id, sku, name, unit, unit_cost)
               VALUES (:i, :s, :n, :u, :c)"""),
            {"i": str(rid), "s": f"RM-{tag}-{i}", "n": name, "u": unit,
             "c": cost})
        # `bom_lines.id` carries no default in production, and the suite
        # that owns this table mirrors that, so the id is supplied here
        # exactly as the real API supplies it.
        await db.execute(text(
            """INSERT INTO bom_lines (id, bom_id, raw_material_id, qty_per_unit)
               VALUES (gen_random_uuid(), :b, :r, :q)"""),
            {"b": str(bid), "r": str(rid), "q": qty})
        if wid and stock is not None:
            await db.execute(text(
                """INSERT INTO stock_levels
                       (id, warehouse_id, raw_material_id, current_stock,
                        reserved_stock)
                   VALUES (gen_random_uuid(), :w, :r, :c, :res)"""),
                {"w": str(wid), "r": str(rid), "c": stock[i][0],
                 "res": stock[i][1]})
    return str(pid), (str(wid) if wid else None), ids


# ---------------------------------------------------------------------------
# The rule
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_csv_and_pdf_agree_with_the_screen(db):
    """All three renderings come from one calculation, so they cannot differ."""
    pid, wid, _ = await _gel(db, stock=[(500, 0), (100, 0), (10, 0)])
    data = await svc.calculate(db, product_id=pid, quantity=100,
                               warehouse_id=wid)

    text_csv = svc.to_csv(data)
    rows = list(csv.reader(io.StringIO(text_csv)))

    # Every required quantity on screen appears in the CSV, to the digit.
    for r in data["requirements"]:
        assert any(str(r["required_quantity"]) in cell
                   for row in rows for cell in row), \
            f"{r['raw_material_name']} differs between screen and CSV"

    # Rendered without compression so the assertions below read the actual
    # laid-out text. A size check alone passes on a blank sheet, and a blank
    # sheet is exactly the failure worth catching: the operator gets paper
    # with no quantities on it and writes nothing down.
    import reportlab.rl_config as rl
    was = rl.pageCompression
    rl.pageCompression = 0
    try:
        pdf = svc.to_pdf(data)
    finally:
        rl.pageCompression = was

    assert pdf.startswith(b"%PDF"), "not a PDF"
    laid_out = pdf.decode("latin-1", "replace")
    assert "Hera Wound Gel" in laid_out
    assert "ACTUAL ADDED" in laid_out, "the write-in column is missing"
    assert "Issued by" in laid_out, "the signature block is missing"
    for r in data["requirements"]:
        assert f"{r['required_quantity']:,.3f}" in laid_out,             f"{r['raw_material_name']} has no quantity on the printed sheet"


@pytest.mark.asyncio
async def test_quantities_scale_with_the_run(db):
    pid, wid, _ = await _gel(db)
    one = await svc.calculate(db, product_id=pid, quantity=1)
    hundred = await svc.calculate(db, product_id=pid, quantity=100)
    for a, b in zip(sorted(one["requirements"], key=lambda r: r["raw_material_name"]),
                    sorted(hundred["requirements"], key=lambda r: r["raw_material_name"])):
        assert round(a["required_quantity"] * 100, 6) == \
               round(b["required_quantity"], 6)


@pytest.mark.asyncio
async def test_paraffin_for_100_cartons_is_159_309(db):
    """The real figure from the Hera formulation, end to end."""
    pid, _, _ = await _gel(db)
    data = await svc.calculate(db, product_id=pid, quantity=100)
    paraffin = next(r for r in data["requirements"]
                    if r["raw_material_name"] == "Liquid Paraffin")
    assert round(paraffin["required_quantity"], 3) == 159.309


# ---------------------------------------------------------------------------
# Stock
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_reserved_stock_is_not_available_stock(db):
    """Stock promised elsewhere is not stock this run can have.

    Showing gross is how two runs are both told they may proceed.
    """
    pid, wid, _ = await _gel(db, stock=[(200, 190), (100, 0), (10, 0)])
    data = await svc.calculate(db, product_id=pid, quantity=100,
                               warehouse_id=wid)
    paraffin = next(r for r in data["requirements"]
                    if r["raw_material_name"] == "Liquid Paraffin")
    assert paraffin["available_stock"] == 10.0
    assert data["can_produce"] is False


@pytest.mark.asyncio
async def test_a_shortage_is_named_and_quantified(db):
    pid, wid, _ = await _gel(db, stock=[(10, 0), (100, 0), (10, 0)])
    data = await svc.calculate(db, product_id=pid, quantity=100,
                               warehouse_id=wid)
    assert data["can_produce"] is False
    short = next(s for s in data["shortages"]
                 if s["raw_material_name"] == "Liquid Paraffin")
    assert round(short["shortage"], 3) == round(159.309 - 10, 3)
    assert "SHORTAGES" in svc.to_csv(data)


@pytest.mark.asyncio
async def test_enough_stock_means_can_produce(db):
    pid, wid, _ = await _gel(db, stock=[(500, 0), (100, 0), (10, 0)])
    data = await svc.calculate(db, product_id=pid, quantity=100,
                               warehouse_id=wid)
    assert data["can_produce"] is True
    assert data["shortages"] == []


@pytest.mark.asyncio
async def test_no_warehouse_means_no_stock_claim(db):
    """Without a store named, the sheet must not imply stock was checked."""
    pid, _, _ = await _gel(db)
    data = await svc.calculate(db, product_id=pid, quantity=100)
    assert all(r["available_stock"] is None for r in data["requirements"])
    assert all(r["sufficient_stock"] is None for r in data["requirements"])
    head = svc.to_csv(data).splitlines()[8]
    assert "Available" not in head, \
        "a stock column appeared when no store was named"


# ---------------------------------------------------------------------------
# The renderings
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_csv_states_what_was_being_made(db):
    """A column of numbers with no context cannot be checked later."""
    pid, wid, _ = await _gel(db, stock=[(500, 0), (100, 0), (10, 0)])
    data = await svc.calculate(db, product_id=pid, quantity=100,
                               warehouse_id=wid)
    out = svc.to_csv(data)
    assert "Hera Wound Gel" in out
    assert "Main Store" in out
    assert "CAN PRODUCE" in out


@pytest.mark.asyncio
async def test_heaviest_line_comes_first(db):
    """Whoever picks from this wants the drums before the pinches."""
    pid, _, _ = await _gel(db)
    data = await svc.calculate(db, product_id=pid, quantity=100)
    quantities = [r["required_quantity"] for r in data["requirements"]]
    assert quantities == sorted(quantities, reverse=True)


@pytest.mark.asyncio
async def test_filename_says_what_it_is(db):
    pid, _, _ = await _gel(db)
    data = await svc.calculate(db, product_id=pid, quantity=100)
    name = svc.filename(data, "csv")
    assert name.startswith("requirements-Hera-Wound-Gel-100-units-")
    assert name.endswith(".csv")


@pytest.mark.asyncio
async def test_pdf_renders_when_stock_was_never_checked(db):
    """The no-warehouse path has different columns and must still build."""
    pid, _, _ = await _gel(db)
    data = await svc.calculate(db, product_id=pid, quantity=7)
    assert svc.to_pdf(data).startswith(b"%PDF")


@pytest.mark.asyncio
async def test_a_product_with_no_bom_is_refused_clearly(db):
    tag = uuid.uuid4().hex[:8]
    pid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, :n)"),
        {"i": str(pid), "s": f"SKU-{tag}", "n": "No Recipe"})
    with pytest.raises(HTTPException) as exc:
        await svc.calculate(db, product_id=str(pid), quantity=10)
    assert exc.value.status_code == 404
    assert "No BOM" in exc.value.detail
