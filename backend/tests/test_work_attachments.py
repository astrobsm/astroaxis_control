"""Evidence hung off an update, and who is allowed to look at it.

THE TESTS THAT MATTER
=====================
`test_a_stranger_cannot_read_somebody_elses_request` -- a staff request may
say anything ("my pay is short"). The queue is not a notice board.

`test_a_photograph_belongs_to_the_update_it_was_filed_with` -- a photograph
detached from the report it backed is no longer evidence of anything.

`test_a_path_outside_the_upload_folder_is_refused` -- the one thing between a
stored path and the server's filesystem.
"""
from __future__ import annotations

import io
import os
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.api import work as api
from app.services import work as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "ATT-"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64)
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS department VARCHAR(120);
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
async def db(tmp_path, monkeypatch):
    # Uploads go to a throwaway folder, not wherever the app would put them.
    monkeypatch.setattr(api, "UPLOAD_ROOT", tmp_path / "work")

    seng = create_engine(TEST_DB.replace("+asyncpg", ""), future=True)
    with seng.connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.commit()
        _apply(c, "w2023456789v_tasks_and_requests.py")
        c.commit()
        _apply(c, "x2023456789w_work_geo_and_performance.py")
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
        "DELETE FROM work_attachments WHERE work_item_id IN "
        "(SELECT id FROM work_items WHERE title LIKE :m)"), {"m": MARK + "%"})
    await session.execute(text("ALTER TABLE work_updates DISABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM work_updates WHERE work_item_id IN "
        "(SELECT id FROM work_items WHERE title LIKE :m)"), {"m": MARK + "%"})
    await session.execute(text("ALTER TABLE work_updates ENABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM work_items WHERE title LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE '%@attach.test'"))
    await session.commit()


class Actor:
    def __init__(self, uid, name, role="staff"):
        self.id = uid
        self.full_name = name
        self.email = name.replace(" ", ".").lower() + "@attach.test"
        self.role = role


async def _user(session, name, role="staff"):
    uid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO users (id, email, full_name, role, is_active) "
        "VALUES (:i, :e, :n, :r, TRUE)"),
        {"i": str(uid), "e": name.replace(" ", ".").lower() + "@attach.test",
         "n": name, "r": role})
    await session.commit()
    return Actor(uid, name, role)


class Req:
    """A request carrying what a located browser sends."""

    def __init__(self, position="6.4512,7.5248,18"):
        self.headers = {"x-geo-position": position} if position else {}
        self.client = None
        self.query_params = {}
        self.cookies = {}


class FakeUpload:
    """What Starlette hands the endpoint, minus the multipart parsing."""

    def __init__(self, filename, content_type, data):
        self.filename = filename
        self.content_type = content_type
        self._f = io.BytesIO(data)

    async def read(self):
        return self._f.read()


# ---------------------------------------------------------------------------
# Who may look
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_stranger_cannot_read_somebody_elses_request(db):
    raiser = await _user(db, "Ijeoma")
    nosy = await _user(db, "Chidi")
    made = await svc.create(db, actor=raiser, origin="request",
                            title=MARK + "My allowance is short")
    await db.commit()

    with pytest.raises(HTTPException) as e:
        await api._may_see(db, made["id"], nosy)
    assert e.value.status_code == 403


@pytest.mark.asyncio
async def test_the_assignee_the_raiser_and_a_manager_may_read_it(db):
    boss = await _user(db, "Boss", "admin")
    raiser = await _user(db, "Ijeoma")
    doer = await _user(db, "Arinze")
    made = await svc.create(db, actor=raiser, origin="request",
                            title=MARK + "Printer jammed")
    await db.commit()
    await svc.assign(db, work_item_id=made["id"], actor=boss,
                     assigned_to=doer.id)
    await db.commit()

    for who in (boss, raiser, doer):
        assert await api._may_see(db, made["id"], who)


@pytest.mark.asyncio
async def test_a_supervisor_counts_as_a_manager(db):
    """The factory supervisor hands out most of the work in this place."""
    sup = await _user(db, "Supervisor", "supervisor")
    raiser = await _user(db, "Ijeoma")
    made = await svc.create(db, actor=raiser, origin="request",
                            title=MARK + "Need gloves")
    await db.commit()
    assert await api._may_see(db, made["id"], sup)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_photograph_belongs_to_the_update_it_was_filed_with(db):
    boss = await _user(db, "Boss", "admin")
    doer = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Photograph the rack",
                            assigned_to=doer.id)
    await db.commit()
    upd = await svc.add_update(db, work_item_id=made["id"], actor=doer,
                               body="Rack labelled, see photo")
    await db.commit()

    await api.attach(uuid.UUID(made["id"]), Req(),
                     file=FakeUpload("rack.jpg", "image/jpeg", b"\xff\xd8abc"),
                     work_update_id=uuid.UUID(upd["update_id"]),
                     session=db, user=doer)

    d = await svc.detail(db, work_item_id=made["id"])
    mine = [u for u in d["updates"] if u["id"] == upd["update_id"]][0]
    assert [a["filename"] for a in mine["attachments"]] == ["rack.jpg"]
    assert d["attachments"] == [], (
        "a photograph filed with a report must not float free of it")


@pytest.mark.asyncio
async def test_a_file_the_browser_would_run_is_refused(db):
    boss = await _user(db, "Boss", "admin")
    made = await svc.create(db, actor=boss, title=MARK + "Anything")
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await api.attach(uuid.UUID(made["id"]), Req(),
                         file=FakeUpload("x.html", "text/html", b"<script>"),
                         work_update_id=None, session=db, user=boss)
    assert e.value.status_code == 415


@pytest.mark.asyncio
async def test_an_empty_file_is_refused(db):
    boss = await _user(db, "Boss", "admin")
    made = await svc.create(db, actor=boss, title=MARK + "Anything")
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await api.attach(uuid.UUID(made["id"]), Req(),
                         file=FakeUpload("empty.jpg", "image/jpeg", b""),
                         work_update_id=None, session=db, user=boss)
    assert e.value.status_code == 400


@pytest.mark.asyncio
async def test_a_file_over_the_limit_says_what_to_do_about_it(db):
    boss = await _user(db, "Boss", "admin")
    made = await svc.create(db, actor=boss, title=MARK + "Anything")
    await db.commit()
    big = b"x" * (api.MAX_UPLOAD_BYTES + 1)
    with pytest.raises(HTTPException) as e:
        await api.attach(uuid.UUID(made["id"]), Req(),
                         file=FakeUpload("huge.jpg", "image/jpeg", big),
                         work_update_id=None, session=db, user=boss)
    assert e.value.status_code == 413
    assert "lower resolution" in str(e.value.detail), (
        "a size limit a person cannot act on is a dead end")


@pytest.mark.asyncio
async def test_what_the_user_typed_never_becomes_a_path(db):
    boss = await _user(db, "Boss", "admin")
    made = await svc.create(db, actor=boss, title=MARK + "Anything")
    await db.commit()
    await api.attach(
        uuid.UUID(made["id"]), Req(),
        file=FakeUpload("../../../etc/passwd.jpg", "image/jpeg", b"\xff\xd8z"),
        work_update_id=None, session=db, user=boss)

    stored = (await db.execute(text(
        "SELECT stored_path, filename FROM work_attachments "
        " WHERE work_item_id = :i"), {"i": made["id"]})).mappings().first()
    assert ".." not in stored["stored_path"]
    assert ".." not in stored["filename"]
    assert api._is_under_an_upload_root(Path(stored["stored_path"]))


def test_a_path_outside_the_upload_folder_is_refused():
    assert api._is_under_an_upload_root(
        api.UPLOAD_ROOT / "abc" / "file.jpg") is True
    assert api._is_under_an_upload_root(Path("/etc/shadow")) is False


@pytest.mark.asyncio
async def test_a_stranger_cannot_download_the_file_either(db):
    """The rule on the file is the rule on the item it belongs to."""
    raiser = await _user(db, "Ijeoma")
    nosy = await _user(db, "Chidi")
    made = await svc.create(db, actor=raiser, origin="request",
                            title=MARK + "Payslip query")
    await db.commit()
    await api.attach(uuid.UUID(made["id"]), Req(),
                     file=FakeUpload("slip.pdf", "application/pdf", b"%PDF-1"),
                     work_update_id=None, session=db, user=raiser)
    aid = (await db.execute(text(
        "SELECT id FROM work_attachments WHERE work_item_id = :i"),
        {"i": made["id"]})).scalar()

    with pytest.raises(HTTPException) as e:
        await api.download(aid, session=db, user=nosy)
    assert e.value.status_code == 403


@pytest.mark.asyncio
async def test_a_record_whose_file_is_gone_says_so(db):
    """Better than a 500, and it tells whoever is looking what happened."""
    boss = await _user(db, "Boss", "admin")
    made = await svc.create(db, actor=boss, title=MARK + "Anything")
    await db.commit()
    await api.attach(uuid.UUID(made["id"]), Req(),
                     file=FakeUpload("note.txt", "text/plain", b"hello"),
                     work_update_id=None, session=db, user=boss)
    row = (await db.execute(text(
        "SELECT id, stored_path FROM work_attachments WHERE work_item_id = :i"),
        {"i": made["id"]})).mappings().first()
    Path(row["stored_path"]).unlink()

    with pytest.raises(HTTPException) as e:
        await api.download(row["id"], session=db, user=boss)
    assert e.value.status_code == 410


@pytest.mark.asyncio
async def test_the_same_photograph_twice_is_stored_twice_under_its_own_name(db):
    """Two files called IMG_0001.jpg must not overwrite each other."""
    boss = await _user(db, "Boss", "admin")
    made = await svc.create(db, actor=boss, title=MARK + "Anything")
    await db.commit()
    for body in (b"\xff\xd8one", b"\xff\xd8two"):
        await api.attach(uuid.UUID(made["id"]), Req(),
                         file=FakeUpload("IMG_0001.jpg", "image/jpeg", body),
                         work_update_id=None, session=db, user=boss)
    paths = (await db.execute(text(
        "SELECT stored_path FROM work_attachments WHERE work_item_id = :i"),
        {"i": made["id"]})).scalars().all()
    assert len(paths) == 2 and len(set(paths)) == 2
    assert {Path(p).read_bytes() for p in paths} == {b"\xff\xd8one",
                                                    b"\xff\xd8two"}


# ---------------------------------------------------------------------------
# What the badge is allowed to say
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_bench_hand_is_not_shown_the_unassigned_queue(db):
    """The count on the menu must be a number this person can act on."""
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    await svc.create(db, actor=hand, origin="request",
                     title=MARK + "Somebody else's request")
    await svc.create(db, actor=boss, title=MARK + "Mine", assigned_to=hand.id)
    await db.commit()

    theirs = await api.summary(session=db, user=hand)
    assert theirs["mine_open"] == 1
    assert "unassigned" not in theirs, (
        "how big the manager's queue is, is not the bench's business")

    mgr = await api.summary(session=db, user=boss)
    assert mgr["unassigned"] >= 1


# ---------------------------------------------------------------------------
# Handing work to somebody else is a management act
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_bench_hand_cannot_hand_work_to_a_colleague(db):
    """Anybody may ask for something. Telling somebody else to do it is a
    different thing, and the message says what to do instead."""
    hand = await _user(db, "Arinze")
    other = await _user(db, "Chidi")

    class Body:
        title = MARK + "Do my work for me"
        details = None
        origin = "task"
        assigned_to = other.id
        priority = "normal"
        category = None
        due_at = None

    class Req:
        headers = {}
        client = None
        query_params = {}
        cookies = {}

    with pytest.raises(HTTPException) as e:
        await api.create(Body(), Req(), session=db, user=hand)
    assert e.value.status_code == 403
    assert "raise a request" in str(e.value.detail)

    # Granted the module, the same call goes through.
    await db.execute(text(
        "INSERT INTO user_module_access (id, user_id, module_key, is_granted)"
        " VALUES (gen_random_uuid(), :u, 'taskDesk', TRUE)"),
        {"u": str(hand.id)})
    await db.commit()
    made = await api.create(Body(), Req(), session=db, user=hand)
    assert made["assigned_to"] == "Chidi"
    await db.execute(text(
        "DELETE FROM user_module_access WHERE user_id = :u"),
        {"u": str(hand.id)})
    await db.commit()
