"""Clinical product information for the field.

THE TESTS THAT MATTER
=====================
`test_the_dry_wound_warning_survives_every_route` -- in the source document
the sentence that matters most about WoundCare Gauze sits mid-paragraph
between two benefit claims. If it can be missed anywhere in this system, a
representative will miss it, and a patient gets a honey dressing on a dry
wound.

`test_unapproved_content_says_so` -- these are product claims. Content nobody
has checked against the registration must never look settled.

`test_a_search_that_finds_nothing_says_so` -- returning the nearest answer to
somebody standing in a clinic is how a claim gets made that nobody can stand
behind.
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import clinical as svc
from app.services.clinical_content import DOSSIERS, RESOURCES

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "CLIN-"

SHARED = """
CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku VARCHAR(64) UNIQUE, name VARCHAR(255) NOT NULL
);
ALTER TABLE products ADD COLUMN IF NOT EXISTS sku VARCHAR(64);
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
        _apply(c, "p2023456789o_clinical_dossiers.py")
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
    await session.execute(text("DELETE FROM clinical_dossier_products"))
    await session.execute(text("DELETE FROM clinical_faqs"))
    await session.execute(text("DELETE FROM clinical_dossiers"))
    await session.execute(text("DELETE FROM clinical_resources"))
    await session.execute(text(
        f"DELETE FROM products WHERE sku LIKE '{MARK}%'"))
    await session.commit()


class Actor:
    id = uuid.uuid4()
    full_name = "Managing Director"
    email = "md@t.test"
    role = "admin"


async def _products(db):
    """The catalogue names these dossiers have to match against."""
    for name in ("WOUND CLEX 500MLS", "HERA-WOUND GEL 40G",
                 "HERA-WOUND GEL 100G", "HERA WOUND GEL",
                 "WOUNDCARE HONEY GAUZE -BIG",
                 "WOUNDCARE HONEY GAUZE -SMALL"):
        await db.execute(text(
            "INSERT INTO products (id, sku, name) VALUES (:i, :s, :n)"),
            {"i": str(uuid.uuid4()),
             "s": f"{MARK}{uuid.uuid4().hex[:8]}", "n": name})
    await db.commit()


# ---------------------------------------------------------------------------
# The warning that matters
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_dry_wound_warning_survives_every_route(db):
    """A honey dressing on a dry wound is the harm this prevents."""
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    # On the detail.
    full = await svc.dossier(db, code="WC-GAUZE")
    contra = " ".join(full["contraindications"]).upper()
    assert "DO NOT USE ON DRY WOUNDS" in contra
    assert "HERA WOUND GEL FIRST" in contra

    # And on the list, so it is visible without opening anything.
    listed = await svc.dossiers(db)
    gauze = next(d for d in listed if d["code"] == "WC-GAUZE")
    assert any("DRY WOUNDS" in c.upper() for c in gauze["contraindications"])


@pytest.mark.asyncio
async def test_contraindications_are_never_folded_into_prose(db):
    """They are a field of their own precisely so they can be rendered
    unmissably. Merged into the overview they become skimmable."""
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    for code in ("WCX-ANT", "HERA-GEL", "WC-GAUZE"):
        d = await svc.dossier(db, code=code)
        assert isinstance(d["contraindications"], list)
        assert d["contraindications"], f"{code} has no contraindications"
        assert isinstance(d["precautions"], list)


@pytest.mark.asyncio
async def test_every_dossier_names_an_allergy_contraindication(db):
    """All three contain iodine; an iodine allergy must appear on each."""
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    for code in ("WCX-ANT", "HERA-GEL", "WC-GAUZE"):
        d = await svc.dossier(db, code=code)
        blob = " ".join(d["contraindications"]).lower()
        assert "allerg" in blob, f"{code} does not mention allergy"


# ---------------------------------------------------------------------------
# Claims are claims
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_content_arrives_unapproved(db):
    await _products(db)
    r = await svc.seed(db, actor=Actor())
    await db.commit()
    assert "DRAFT" in r["note"] or "draft" in r["note"].lower()

    d = await svc.dossier(db, code="WCX-ANT")
    assert d["status"] == "DRAFT"


@pytest.mark.asyncio
async def test_unapproved_content_says_so(db):
    """Content nobody has checked must never look settled."""
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    d = await svc.dossier(db, code="WCX-ANT")
    assert d["not_approved_warning"] is not None
    assert "Do not present it" in d["not_approved_warning"]


@pytest.mark.asyncio
async def test_approval_is_recorded_against_a_person(db):
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    with pytest.raises(Exception) as err:
        await svc.approve(db, code="WCX-ANT", approved_by="x")
    assert "name them" in str(err.value)

    await svc.approve(db, code="WCX-ANT", approved_by="Dr A Okafor")
    await db.commit()
    d = await svc.dossier(db, code="WCX-ANT")
    assert d["status"] == "APPROVED"
    assert d["approved_by"] == "Dr A Okafor"
    assert d["not_approved_warning"] is None


@pytest.mark.asyncio
async def test_the_database_refuses_an_unsigned_approval(db):
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()
    with pytest.raises(Exception) as err:
        await db.execute(text(
            "UPDATE clinical_dossiers SET status = 'APPROVED' "
            "WHERE code = 'WCX-ANT'"))
    await db.rollback()
    assert "CheckViolation" in str(err.value)


@pytest.mark.asyncio
async def test_reseeding_does_not_undo_an_approval(db):
    await _products(db)
    await svc.seed(db, actor=Actor())
    await svc.approve(db, code="WCX-ANT", approved_by="Dr A Okafor")
    await db.commit()

    await svc.seed(db, actor=Actor())
    await db.commit()
    d = await svc.dossier(db, code="WCX-ANT")
    assert d["status"] == "APPROVED"


# ---------------------------------------------------------------------------
# Finding an answer in a clinic
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_search_finds_the_dry_wound_answer(db):
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    r = await svc.search(db, q="dry wound")
    await db.commit()
    assert r["count"] > 0
    joined = " ".join(x["answer"] for x in r["results"]).lower()
    assert "hera" in joined


@pytest.mark.asyncio
async def test_a_search_that_finds_nothing_says_so(db):
    """Improvising about a medical device is how an indefensible claim
    gets made."""
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    r = await svc.search(db, q="zzzqqq")
    await db.commit()
    assert r["count"] == 0
    assert "Do not improvise" in r["note"]


@pytest.mark.asyncio
async def test_searching_records_what_was_asked(db):
    """The questions the field is actually asked are the guide to what the
    next version should answer."""
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    await svc.search(db, q="iodine allergy")
    await db.commit()
    total = (await db.execute(text(
        "SELECT SUM(asked_count) FROM clinical_faqs"))).scalar()
    assert total and total > 0


@pytest.mark.asyncio
async def test_a_one_letter_search_is_refused(db):
    with pytest.raises(Exception) as err:
        await svc.search(db, q="a")
    assert "two characters" in str(err.value)


# ---------------------------------------------------------------------------
# Reaching it from the catalogue
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_dossier_covers_every_size_of_its_product(db):
    """Hera Gel comes in 40g and 100g; the clinical facts do not differ."""
    await _products(db)
    r = await svc.seed(db, actor=Actor())
    await db.commit()
    assert len(r["products_matched"]["HERA-GEL"]) >= 3


@pytest.mark.asyncio
async def test_a_product_in_the_catalogue_reaches_its_dossier(db):
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    pid = (await db.execute(text(
        "SELECT id FROM products WHERE name = 'WOUNDCARE HONEY GAUZE -BIG'"
    ))).scalar()
    d = await svc.for_product(db, product_id=pid)
    assert d["code"] == "WC-GAUZE"


@pytest.mark.asyncio
async def test_a_product_with_no_dossier_says_so(db):
    await _products(db)
    await svc.seed(db, actor=Actor())
    pid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO products (id, sku, name) VALUES (:i, :s, 'SKIN STAPPLES')"),
        {"i": str(pid), "s": f"{MARK}{uuid.uuid4().hex[:8]}"})
    await db.commit()

    with pytest.raises(Exception) as err:
        await svc.for_product(db, product_id=pid)
    assert "No clinical information" in str(err.value)


# ---------------------------------------------------------------------------
# The seminar
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_seminar_loads_with_its_sections(db):
    await _products(db)
    await svc.seed(db, actor=Actor())
    await db.commit()

    res = await svc.resources(db)
    sem = next(r for r in res if r["code"] == "SEM-WOUNDCARE")
    assert len(sem["sections"]) == len(RESOURCES[0]["sections"])
    headings = [s["heading"] for s in sem["sections"]]
    assert any("twelve steps" in h for h in headings)
    assert sem["references"]


def test_the_content_carries_its_source():
    """Somebody will ask where a claim came from."""
    for d in DOSSIERS:
        assert d["source_document"]
        assert d["overview"]
        assert d["faqs"]
    for r in RESOURCES:
        assert r["source_document"]


def test_no_dossier_promises_more_than_the_source():
    """The seminar is explicit that evidence for many chronic wound types is
    low certainty. That caveat must not be quietly dropped."""
    sem = RESOURCES[0]
    blob = " ".join(
        p for s in sem["sections"] for p in s["points"]).lower()
    assert "low certainty" in blob
    assert "treatment of the cause remain" in blob
