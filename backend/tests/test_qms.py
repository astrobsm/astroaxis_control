"""QMS readiness: the gap is the point, and it cannot be wished away.

THE TESTS THAT MATTER
=====================
`test_a_draft_does_not_count_as_in_force` -- a dashboard that reads green on a
draft reads green the day before an audit and fails on the day of it.

`test_not_applicable_needs_a_reason` -- "N/A" is the easiest way to make a gap
disappear without closing it.

`test_one_document_cannot_satisfy_two_requirements` -- otherwise one procedure
closes several gaps it was never written for.
"""
from __future__ import annotations

import os
import uuid
from datetime import date

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import qms as svc
from app.services.qms_catalogue import CATALOGUE

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "QMST-"

SHARED = """
CREATE TABLE IF NOT EXISTS reg_documents (
    id TEXT PRIMARY KEY,
    doc_number TEXT NOT NULL, doc_type TEXT NOT NULL, category TEXT NOT NULL,
    title TEXT NOT NULL, version TEXT NOT NULL DEFAULT '1.0',
    status TEXT NOT NULL DEFAULT 'DRAFT',
    content_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    author TEXT, owner TEXT, effective_date DATE, review_date DATE,
    obsoleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS sop_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sop_code VARCHAR(64) UNIQUE NOT NULL, title VARCHAR(255) NOT NULL,
    sop_number VARCHAR(64) NOT NULL, version VARCHAR(32) NOT NULL,
    effective_date DATE NOT NULL,
    document JSON NOT NULL DEFAULT '{}', form_schema JSON NOT NULL DEFAULT '{}',
    db_table_structure JSON NOT NULL DEFAULT '{}',
    validation_rules JSON NOT NULL DEFAULT '{}',
    is_active BOOLEAN NOT NULL DEFAULT TRUE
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
        for stmt in SHARED.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.commit()
        _apply(c, "o2023456789n_qms_requirements.py")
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
    # The events table refuses deletes by design; the guard comes off for the
    # fixture's own cleanup and goes straight back on.
    await session.execute(text(
        "ALTER TABLE qms_requirement_events DISABLE TRIGGER USER"))
    await session.execute(text("DELETE FROM qms_requirement_events"))
    await session.execute(text(
        "ALTER TABLE qms_requirement_events ENABLE TRIGGER USER"))
    await session.execute(text("DELETE FROM qms_requirements"))
    await session.execute(text(
        f"DELETE FROM reg_documents WHERE doc_number LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM sop_templates WHERE sop_code LIKE '{MARK}%'"))
    await session.commit()


class Actor:
    id = uuid.uuid4()
    full_name = "Quality Manager"
    email = "qa@t.test"
    role = "admin"


async def _document(db, status="DRAFT", review=None):
    did = str(uuid.uuid4())
    await db.execute(text(
        """INSERT INTO reg_documents
               (id, doc_number, doc_type, category, title, status, review_date)
           VALUES (:i, :n, 'SOP', 'QA', 'Pest control', :s, :r)"""),
        {"i": did, "n": f"{MARK}{uuid.uuid4().hex[:6]}", "s": status,
         "r": review})
    await db.commit()
    return did


async def _sop(db, code):
    # `id` carries no default on the real table, so it is supplied rather
    # than assumed. ON CONFLICT because the real SOPs are already seeded in
    # the shared database and this file does not own them.
    await db.execute(text(
        """INSERT INTO sop_templates
               (id, sop_code, title, sop_number, version, effective_date,
                document, form_schema, db_table_structure, validation_rules)
           VALUES (:i, :c, 'An existing SOP', :c, '1.0', CURRENT_DATE,
                   '{}', '{}', '{}', '{}')
           ON CONFLICT (sop_code) DO NOTHING"""),
        {"i": str(uuid.uuid4()), "c": code})
    await db.commit()


# ---------------------------------------------------------------------------
# The required set
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_seeding_puts_the_whole_required_set_in_place(db):
    r = await svc.seed(db)
    await db.commit()
    assert r["added"] == len(CATALOGUE)
    count = (await db.execute(text(
        "SELECT COUNT(*) FROM qms_requirements"))).scalar()
    assert count == len(CATALOGUE)


@pytest.mark.asyncio
async def test_seeding_again_does_not_reset_anybodys_work(db):
    """A redeploy must not wipe an owner somebody assigned."""
    await svc.seed(db)
    await db.commit()
    await svc.assign(db, code="SOP-QA-001", owner="Chidi", actor=Actor())
    await db.commit()

    r = await svc.seed(db)
    await db.commit()
    assert r["added"] == 0
    owner = (await db.execute(text(
        "SELECT owner FROM qms_requirements WHERE code = 'SOP-QA-001'"))).scalar()
    assert owner == "Chidi"


@pytest.mark.asyncio
async def test_everything_starts_open(db):
    await svc.seed(db)
    await db.commit()
    out = await svc.overview(db)
    assert out["totals"]["open"] == len(CATALOGUE)
    assert out["readiness_percent"] == 0.0


# ---------------------------------------------------------------------------
# What counts as satisfied
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_draft_does_not_count_as_in_force(db):
    """Green on a draft is green the day before an audit."""
    await svc.seed(db)
    did = await _document(db, status="DRAFT")
    await svc.link(db, code="SOP-PREM-002", document_id=did, actor=Actor())
    await db.commit()

    out = await svc.overview(db)
    assert out["totals"]["in_progress"] == 1
    assert out["totals"]["satisfied"] == 0


@pytest.mark.asyncio
async def test_an_effective_document_satisfies_the_requirement(db):
    await svc.seed(db)
    did = await _document(db, status="EFFECTIVE")
    await svc.link(db, code="SOP-PREM-002", document_id=did, actor=Actor())
    await db.commit()

    out = await svc.overview(db)
    assert out["totals"]["satisfied"] == 1
    assert out["readiness_percent"] > 0


@pytest.mark.asyncio
async def test_an_existing_sop_satisfies_without_being_copied(db):
    """The eleven already written stay where they are and still count."""
    await svc.seed(db)
    await _sop(db, f"{MARK}CLN-001")
    await svc.link(db, code="SOP-PREM-001", sop_code=f"{MARK}CLN-001",
                   actor=Actor())
    await db.commit()

    out = await svc.overview(db)
    assert out["totals"]["satisfied"] == 1
    prem = next(s for s in out["sections"] if s["section"] == "PREM")
    item = next(i for i in prem["items"] if i["code"] == "SOP-PREM-001")
    assert item["sop_code"] == f"{MARK}CLN-001"
    assert item["sop_title"] == "An existing SOP"


@pytest.mark.asyncio
async def test_one_document_cannot_satisfy_two_requirements(db):
    """Otherwise one procedure closes gaps it was never written for."""
    await svc.seed(db)
    did = await _document(db, status="EFFECTIVE")
    await svc.link(db, code="SOP-PREM-002", document_id=did, actor=Actor())
    await db.commit()

    with pytest.raises(Exception):
        await svc.link(db, code="SOP-PREM-003", document_id=did, actor=Actor())
    await db.rollback()


@pytest.mark.asyncio
async def test_a_requirement_cannot_point_at_both(db):
    await svc.seed(db)
    did = await _document(db)
    await _sop(db, f"{MARK}X-1")
    with pytest.raises(Exception) as err:
        await svc.link(db, code="SOP-PREM-002", document_id=did,
                       sop_code=f"{MARK}X-1", actor=Actor())
    assert "exactly one" in str(err.value)


# ---------------------------------------------------------------------------
# Excusing a requirement
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_not_applicable_needs_a_reason(db):
    """The easiest way to make a gap vanish without closing it."""
    await svc.seed(db)
    with pytest.raises(Exception) as err:
        await svc.set_not_applicable(db, code="SOP-PREM-006", reason="n/a",
                                     actor=Actor())
    assert "in a sentence" in str(err.value)


@pytest.mark.asyncio
async def test_not_applicable_leaves_the_denominator_honest(db):
    """A plant with no HVAC can still reach 100%."""
    await svc.seed(db)
    await svc.set_not_applicable(
        db, code="SOP-PREM-006",
        reason="No HVAC is installed at this site; rooms are naturally "
               "ventilated.", actor=Actor())
    await db.commit()

    out = await svc.overview(db)
    assert out["totals"]["not_applicable"] == 1
    assert out["applicable"] == len(CATALOGUE) - 1


@pytest.mark.asyncio
async def test_something_excused_cannot_also_be_satisfied(db):
    await svc.seed(db)
    await svc.set_not_applicable(
        db, code="SOP-PREM-006",
        reason="No HVAC is installed at this site.", actor=Actor())
    await db.commit()
    did = await _document(db, status="EFFECTIVE")

    with pytest.raises(Exception) as err:
        await svc.link(db, code="SOP-PREM-006", document_id=did, actor=Actor())
    assert "not applicable" in str(err.value)


# ---------------------------------------------------------------------------
# Suggestions, and the trail
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_existing_sops_are_suggested_not_applied(db):
    """A gap closed automatically by a document that nearly fits is still a
    gap, and nobody looked at it."""
    await svc.seed(db)
    await _sop(db, "SOP-CLN-001")
    await db.commit()

    suggestions = await svc.suggest_links(db)
    codes = {s["requirement_code"] for s in suggestions}
    assert "SOP-PREM-001" in codes

    out = await svc.overview(db)
    assert out["totals"]["satisfied"] == 0, "a suggestion was applied by itself"


@pytest.mark.asyncio
async def test_closing_a_gap_leaves_a_trail(db):
    await svc.seed(db)
    did = await _document(db, status="EFFECTIVE")
    await svc.link(db, code="SOP-PREM-002", document_id=did, actor=Actor())
    await db.commit()

    row = (await db.execute(text(
        """SELECT event, actor FROM qms_requirement_events
            WHERE code = 'SOP-PREM-002' ORDER BY created_at DESC LIMIT 1"""
    ))).mappings().first()
    assert row["event"] == "LINKED"
    assert row["actor"] == "Quality Manager"


@pytest.mark.asyncio
async def test_the_trail_cannot_be_rewritten(db):
    await svc.seed(db)
    did = await _document(db, status="EFFECTIVE")
    await svc.link(db, code="SOP-PREM-002", document_id=did, actor=Actor())
    await db.commit()

    with pytest.raises(Exception):
        await db.execute(text(
            "DELETE FROM qms_requirement_events WHERE code = 'SOP-PREM-002'"))
    await db.rollback()


@pytest.mark.asyncio
async def test_an_overdue_review_is_counted(db):
    """A controlled document nobody has reviewed is only nominally controlled."""
    await svc.seed(db)
    did = await _document(db, status="EFFECTIVE", review=date(2020, 1, 1))
    await svc.link(db, code="SOP-PREM-002", document_id=did, actor=Actor())
    await db.commit()

    out = await svc.overview(db)
    assert out["documents_overdue_review"] >= 1


# ---------------------------------------------------------------------------
# Drafted procedures
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drafts_arrive_as_drafts_not_in_force(db):
    """A procedure nobody has checked against the floor is not in force, and
    a board that showed it as such would be lying on the day it matters."""
    await svc.seed(db)
    r = await svc.load_drafts(db, area="QA", actor=Actor())
    await db.commit()
    assert len(r["loaded"]) == 14

    out = await svc.overview(db)
    assert out["totals"]["satisfied"] == 0
    assert out["totals"]["in_progress"] == 14


@pytest.mark.asyncio
async def test_loading_drafts_again_does_not_undo_an_approval(db):
    """Re-running must never push an approved procedure back to draft."""
    await svc.seed(db)
    await svc.load_drafts(db, area="QA", actor=Actor())
    await db.commit()
    await db.execute(text(
        "UPDATE reg_documents SET status = 'EFFECTIVE' "
        "WHERE doc_number = 'SOP-QA-001'"))
    await db.commit()

    again = await svc.load_drafts(db, area="QA", actor=Actor())
    await db.commit()
    assert not again["loaded"]
    assert all("already answered" in s["why"] for s in again["skipped"])

    status = (await db.execute(text(
        "SELECT status FROM reg_documents WHERE doc_number = 'SOP-QA-001'"
    ))).scalar()
    assert status == "EFFECTIVE"


@pytest.mark.asyncio
async def test_a_draft_names_roles_and_not_people(db):
    """Appointing somebody must not mean reissuing every document."""
    from app.services.qms_drafts_qa import DRAFTS
    import json as _j
    blob = _j.dumps(DRAFTS)
    for person in ("Arinze", "Ijeoma", "Udegbunam", "Ezeigedikwa"):
        assert person not in blob, f"{person} is named inside a procedure"
    assert "QA Officer" in blob
    assert "Factory Supervisor" in blob


@pytest.mark.asyncio
async def test_the_hybrid_rule_says_which_copy_prevails(db):
    """A hybrid system that does not say is itself the finding."""
    from app.services.qms_drafts_qa import DRAFTS
    qa002 = next(d for d in DRAFTS if d["code"] == "SOP-QA-002")
    steps = " ".join(qa002["document"]["procedures"])
    assert "SIGNED PAPER PREVAILS" in steps


@pytest.mark.asyncio
async def test_an_area_with_no_drafts_says_so(db):
    await svc.seed(db)
    with pytest.raises(Exception) as err:
        await svc.load_drafts(db, area="PROD", actor=Actor())
    assert "No drafts are prepared" in str(err.value)


# ---------------------------------------------------------------------------
# The validator
# ---------------------------------------------------------------------------
# A validator that only ever passes proves nothing. Each test below breaks a
# document on purpose and confirms the break is caught. These are the errors
# an inspector can raise by reading alone, without knowing anything about
# wound care.

import copy
from app.services.qms_validate import validate, validate_all


def _good():
    from app.services.qms_drafts_qa import DRAFTS
    return copy.deepcopy([DRAFTS[0]])


def _kinds(result):
    return {p["kind"] for p in result["problems"]}


def test_the_drafted_set_is_internally_consistent():
    r = validate_all()
    assert r["ok"], r["problems"]
    assert r["documents"] == 14


def test_a_dangling_cross_reference_is_caught():
    """A procedure pointing at one that does not exist."""
    d = _good()
    d[0]["document"]["procedures"].append("Refer to SOP-QA-999 for details.")
    assert "dangling-reference" in _kinds(validate(d))


def test_a_role_nobody_defined_is_caught():
    d = _good()
    d[0]["document"]["responsibilities"]["Night Shift Controller"] = "Does it."
    assert "unknown-role" in _kinds(validate(d))


def test_a_person_named_in_a_procedure_is_caught():
    """Appointing somebody else must not mean reissuing documents."""
    d = _good()
    d[0]["document"]["purpose"] += " Approved by Udegbunam."
    assert "names-a-person" in _kinds(validate(d))


def test_an_unfinished_passage_is_caught():
    d = _good()
    d[0]["document"]["scope"] += " TBC"
    assert "placeholder" in _kinds(validate(d))


def test_a_missing_section_is_caught():
    d = _good()
    del d[0]["document"]["deviation_handling"]
    assert "missing-section" in _kinds(validate(d))


def test_an_empty_section_is_caught():
    d = _good()
    d[0]["document"]["safety_precautions"] = []
    assert "empty-section" in _kinds(validate(d))


def test_a_document_with_no_approval_route_is_caught():
    d = _good()
    d[0]["document"]["approval_workflow"] = []
    assert "no-approval-route" in _kinds(validate(d))


def test_a_form_nobody_owns_is_caught():
    """Named in a step, declared in no document's records."""
    d = _good()
    d[0]["document"]["procedures"].append("Record it on FORM-QA-777.")
    assert "undeclared-form" in _kinds(validate(d))


def test_a_duplicate_code_is_caught():
    d = _good() * 2
    assert "duplicate" in _kinds(validate(d))


def test_a_document_outside_the_catalogue_is_caught():
    """Nothing on the readiness board could ever point at it."""
    d = _good()
    d[0]["code"] = "SOP-QA-888"
    assert "unknown-requirement" in _kinds(validate(d))


def test_a_procedure_too_thin_to_follow_is_caught():
    d = _good()
    d[0]["document"]["procedures"] = ["Do the thing."]
    assert "too-few-steps" in _kinds(validate(d))


def test_every_qa_requirement_now_has_a_draft():
    """The area is complete: fourteen requirements, fourteen documents."""
    from app.services.qms_catalogue import CATALOGUE
    from app.services.qms_drafts_qa import DRAFTS
    from app.services.qms_drafts_qa_b import DRAFTS_B
    required = {c for c, section, *_ in CATALOGUE if section == "QA"}
    drafted = {d["code"] for d in DRAFTS + DRAFTS_B}
    assert required == drafted, required ^ drafted


@pytest.mark.asyncio
async def test_all_fourteen_load_as_drafts(db):
    await svc.seed(db)
    r = await svc.load_drafts(db, area="QA", actor=Actor())
    await db.commit()
    assert len(r["loaded"]) == 14

    out = await svc.overview(db)
    qa = next(s for s in out["sections"] if s["section"] == "QA")
    assert qa["in_progress"] == 14
    assert qa["satisfied"] == 0, "a draft counted as in force"
