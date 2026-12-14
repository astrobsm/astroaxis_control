"""Staff ID cards against a real database.

THE TESTS THAT MATTER
=====================
`test_verify_never_returns_the_phone_number` -- the card prints a mobile
number. The verify page is opened by anyone holding a photograph of the
card. Showing a card to a guard is a choice made once, to one person; a
scannable number is a choice that cannot be unmade.

`test_two_supervisors_issuing_at_once_do_not_share_a_number` -- a duplicate
staff number is two signatures in a gate book that cannot be told apart
afterwards.

`test_a_replacement_keeps_the_number_and_kills_the_old_qr` -- the whole
point of a lost-card replacement. The number is what everybody else has
already written down; the token is what must stop working.

`test_the_token_is_not_stored_in_the_clear` -- a copy of this database must
not be a set of working QR codes.

`test_the_verify_log_cannot_be_edited` -- it is the record of who checked
which card and what they were told.

Every person here is invented.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from _migrations import apply_migration            # noqa: E402
from app.services import idcards as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "IDC-"
REAL_SECRET = "an-actual-secret-key-for-id-card-tests-only-0123456789"

MINIMAL_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64)
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS staff_id UUID;
CREATE TABLE IF NOT EXISTS staff (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id VARCHAR(32) UNIQUE NOT NULL,
    first_name VARCHAR(100) NOT NULL,
    last_name VARCHAR(100) NOT NULL
);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS phone VARCHAR(32);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS position VARCHAR(100);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
"""

MIGRATION = "b1023456789a_staff_id_cards.py"


@pytest_asyncio.fixture
async def db(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", REAL_SECRET)

    # Everything, including the migration, runs over the ASYNC engine via
    # run_sync. Building a second, synchronous engine here needed psycopg or
    # psycopg2 installed as well as asyncpg -- a dependency the application
    # does not have, so the whole file errored out on a clean machine with
    # "No module named 'psycopg'" and no DB test ever ran.
    eng = create_async_engine(TEST_DB, future=True)
    async with eng.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
        # Twice, deliberately. A migration that is not safe to re-run is a
        # migration that fails the second time somebody deploys.
        await conn.run_sync(lambda c: apply_migration(c, MIGRATION))
        await conn.run_sync(lambda c: apply_migration(c, MIGRATION))

    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await _clear(session)
        yield session
        await _clear(session)
    await eng.dispose()


async def _clear(session):
    # The verify log is append-only, enforced by a trigger that refuses
    # UPDATE as well as DELETE. staff_id_card_verify_log.card_id is
    # ON DELETE SET NULL, so deleting a card that has ever been scanned
    # makes Postgres try to UPDATE the log, and the trigger refuses -- the
    # card delete below then fails with "append-only: UPDATE is not allowed".
    # So the log rows go first, and they are matched on exactly the same
    # criterion the cards are (employee_id), not on staff_no: a card issued
    # under the default prefix has no -TST- in its number, its log row
    # survived the old cleanup, and every test after the first one errored.
    await session.execute(text(
        "ALTER TABLE staff_id_card_verify_log DISABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM staff_id_card_verify_log WHERE card_id IN "
        "(SELECT c.id FROM staff_id_cards c JOIN staff s ON s.id = c.staff_id"
        "  WHERE s.employee_id LIKE :m)"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM staff_id_card_verify_log WHERE result = 'not_found'"))
    await session.execute(text(
        "ALTER TABLE staff_id_card_verify_log ENABLE TRIGGER USER"))
    for t in ("staff_id_cards", "staff_ids", "staff_photos"):
        await session.execute(text(
            f"DELETE FROM {t} WHERE staff_id IN "
            f"(SELECT id FROM staff WHERE employee_id LIKE :m)"),
            {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM staff_id_sequences WHERE prefix = 'TST'"))
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE '%@idc.test'"))
    await session.execute(text(
        "DELETE FROM staff WHERE employee_id LIKE :m"), {"m": MARK + "%"})
    await session.commit()


class Actor:
    def __init__(self, uid, name):
        self.id = uid
        self.full_name = name
        self.username = name
        self.role = "admin"


async def _admin(session, name="Ada Admin"):
    uid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO users (id, email, full_name, role, is_active) "
        "VALUES (:i, :e, :n, 'admin', TRUE)"),
        {"i": str(uid), "e": f"{uuid.uuid4().hex[:8]}@idc.test", "n": name})
    await session.commit()
    return Actor(uid, name)


async def _person(session, first="Amaka", last="Test", position="Operator",
                  phone="+234 800 000 0001", photo=True):
    sid = uuid.uuid4()
    await session.execute(text("""
        INSERT INTO staff (id, employee_id, first_name, last_name, phone,
                           position, is_active)
        VALUES (:i, :e, :f, :l, :p, :po, TRUE)
    """), {"i": str(sid), "e": MARK + uuid.uuid4().hex[:8], "f": first,
           "l": last, "p": phone, "po": position})
    if photo:
        await session.execute(text("""
            INSERT INTO staff_photos (staff_id, mime, bytes, data, thumb,
                                      thumb_bytes)
            VALUES (:s, 'image/jpeg', :b, :d, :d, :b)
        """), {"s": str(sid), "b": len(MINIMAL_JPEG), "d": MINIMAL_JPEG})
    await session.commit()
    return sid


async def _use_test_prefix(session):
    """Number under TST so the test's rows are findable and removable."""
    await session.execute(text(
        "UPDATE staff_id_card_settings SET prefix = 'TST' WHERE id = 1"))
    await session.commit()


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_numbers_run_in_order_and_are_never_reused(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    issued = []
    for i in range(3):
        sid = await _person(db, first=f"Person{i}")
        out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
        issued.append(out["staff_no"])
    assert issued == ["TST-PRD-0001", "TST-PRD-0002", "TST-PRD-0003"]

    # Delete the middle card and issue again: the number must not come back.
    await db.execute(text(
        "DELETE FROM staff_id_cards WHERE staff_no = 'TST-PRD-0002'"))
    await db.commit()
    sid = await _person(db, first="Later")
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    assert out["staff_no"] == "TST-PRD-0004"


@pytest.mark.asyncio
async def test_two_supervisors_issuing_at_once_do_not_share_a_number():
    """The counter is taken FOR UPDATE, so the second caller waits."""
    import asyncio
    os.environ["SECRET_KEY"] = REAL_SECRET
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async with maker() as setup:
        await _use_test_prefix(setup)
        admin = await _admin(setup)
        a = await _person(setup, first="RaceA")
        b = await _person(setup, first="RaceB")

    async def issue(staff_id):
        async with maker() as s:
            return await svc.issue_card(s, staff_id=staff_id, user=admin,
                                        grp="LOG")

    first, second = await asyncio.gather(issue(a), issue(b))
    assert first["staff_no"] != second["staff_no"]

    async with maker() as s:
        await _clear(s)
    await eng.dispose()


@pytest.mark.asyncio
async def test_an_unknown_group_is_refused(db):
    admin = await _admin(db)
    sid = await _person(db)
    with pytest.raises(ValueError, match="not one of the staff groups"):
        await svc.allocate_staff_no(db, staff_id=sid, grp="ZZZ", user=admin)


# ---------------------------------------------------------------------------
# Issuing
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_person_with_no_photograph_cannot_be_carded(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db, photo=False)
    with pytest.raises(ValueError, match="photo"):
        await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    # And nothing was allocated on the way to failing.
    n = (await db.execute(text(
        "SELECT count(*) FROM staff_ids WHERE staff_id = :s"),
        {"s": str(sid)})).scalar()
    assert n == 0


@pytest.mark.asyncio
async def test_the_printed_values_are_a_snapshot(db):
    """Promoting somebody does not rewrite the card already in their pocket."""
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db, position="Store Keeper")
    await svc.issue_card(db, staff_id=sid, user=admin, grp="STR")
    await db.execute(text(
        "UPDATE staff SET position = 'Head of Stores' WHERE id = :s"),
        {"s": str(sid)})
    await db.commit()
    card = (await svc.list_cards(db, staff_id=sid))[0]
    assert card["role_label"] == "Store Keeper"


@pytest.mark.asyncio
async def test_a_replacement_keeps_the_number_and_kills_the_old_qr(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    first = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    old_token = first["verify_url"].rsplit("/", 1)[-1]

    second = await svc.reissue_card(db, staff_id=sid, user=admin,
                                    reason="lost on site")
    new_token = second["verify_url"].rsplit("/", 1)[-1]

    assert second["staff_no"] == first["staff_no"]
    assert new_token != old_token

    old = await svc.verify(db, token=old_token, ip="10.0.0.1")
    assert old["valid"] is False and old["reason"] == "revoked"
    new = await svc.verify(db, token=new_token, ip="10.0.0.1")
    assert new["valid"] is True


@pytest.mark.asyncio
async def test_a_replacement_needs_a_reason(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    with pytest.raises(ValueError, match="why"):
        await svc.reissue_card(db, staff_id=sid, user=admin, reason="  ")


@pytest.mark.asyncio
async def test_only_one_card_per_person_is_live(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    await svc.reissue_card(db, staff_id=sid, user=admin, reason="damaged")
    live = (await db.execute(text(
        "SELECT count(*) FROM staff_id_cards"
        " WHERE staff_id = :s AND revoked_at IS NULL"),
        {"s": str(sid)})).scalar()
    assert live == 1


# ---------------------------------------------------------------------------
# Verifying
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_verify_never_returns_the_phone_number(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db, phone="+234 902 872 4839")
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    token = out["verify_url"].rsplit("/", 1)[-1]

    answer = await svc.verify(db, token=token, ip="10.0.0.2")
    flat = " ".join(str(v) for v in answer.values())
    assert "902" not in flat and "4839" not in flat
    assert "contact" not in answer and "phone" not in answer
    # It IS on the card, which is the point of the test.
    on_card = (await db.execute(text(
        "SELECT contact FROM staff_id_cards WHERE staff_id = :s"),
        {"s": str(sid)})).scalar()
    assert "4839" in on_card


@pytest.mark.asyncio
async def test_an_unknown_token_is_not_found(db):
    answer = await svc.verify(db, token="nothing-like-a-real-token",
                              ip="10.0.0.3")
    assert answer["found"] is False and answer["valid"] is False


@pytest.mark.asyncio
async def test_a_revoked_card_reads_not_valid(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    token = out["verify_url"].rsplit("/", 1)[-1]
    await svc.revoke_card(db, card_id=out["card_id"], user=admin,
                          reason="left the company")
    answer = await svc.verify(db, token=token, ip="10.0.0.4")
    assert answer["valid"] is False and answer["reason"] == "revoked"


@pytest.mark.asyncio
async def test_revoking_needs_a_reason(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    with pytest.raises(ValueError, match="why"):
        await svc.revoke_card(db, card_id=out["card_id"], user=admin,
                              reason="")


@pytest.mark.asyncio
async def test_an_expired_card_reads_not_valid(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    token = out["verify_url"].rsplit("/", 1)[-1]
    await db.execute(text(
        "UPDATE staff_id_cards SET expires_on = :d WHERE id = :i"),
        {"d": date.today() - timedelta(days=1), "i": out["card_id"]})
    await db.commit()
    answer = await svc.verify(db, token=token, ip="10.0.0.5")
    assert answer["valid"] is False and answer["reason"] == "expired"


@pytest.mark.asyncio
async def test_the_token_is_not_stored_in_the_clear(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    token = out["verify_url"].rsplit("/", 1)[-1]
    stored = (await db.execute(text(
        "SELECT token_hash FROM staff_id_cards WHERE id = :i"),
        {"i": out["card_id"]})).scalar()
    assert stored != token
    assert stored == svc.token_hash(token)


@pytest.mark.asyncio
async def test_every_check_is_logged_including_the_misses(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    token = out["verify_url"].rsplit("/", 1)[-1]
    await svc.verify(db, token=token, ip="10.0.0.6", user_agent="phone")
    await svc.verify(db, token="rubbish", ip="10.0.0.6")
    rows = await svc.verify_history(db, card_id=out["card_id"])
    assert [r["result"] for r in rows] == ["valid"]
    misses = (await db.execute(text(
        "SELECT count(*) FROM staff_id_card_verify_log"
        " WHERE result = 'not_found' AND ip = '10.0.0.6'"))).scalar()
    assert misses == 1


@pytest.mark.asyncio
async def test_scanning_in_a_tight_loop_is_throttled(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    token = out["verify_url"].rsplit("/", 1)[-1]
    for _ in range(svc.VERIFY_RATE_LIMIT):
        await svc.verify(db, token=token, ip="10.9.9.9")
    with pytest.raises(PermissionError):
        await svc.verify(db, token=token, ip="10.9.9.9")
    await db.execute(text(
        "ALTER TABLE staff_id_card_verify_log DISABLE TRIGGER USER"))
    await db.execute(text(
        "DELETE FROM staff_id_card_verify_log WHERE ip = '10.9.9.9'"))
    await db.execute(text(
        "ALTER TABLE staff_id_card_verify_log ENABLE TRIGGER USER"))
    await db.commit()


@pytest.mark.asyncio
async def test_the_verify_log_cannot_be_edited(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    token = out["verify_url"].rsplit("/", 1)[-1]
    await svc.verify(db, token=token, ip="10.0.0.7")
    with pytest.raises(Exception, match="append-only"):
        await db.execute(text(
            "UPDATE staff_id_card_verify_log SET result = 'valid'"
            " WHERE ip = '10.0.0.7'"))
    await db.rollback()


# ---------------------------------------------------------------------------
# Photographs and the card's frozen copy
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_card_keeps_the_face_it_was_printed_with(db):
    """Changing a profile photo must not change what a guard compares."""
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    token = out["verify_url"].rsplit("/", 1)[-1]
    printed = await svc.verify_photo(db, token=token)

    newer = b"\xff\xd8\xff\xe1" + b"\x11" * 64 + b"\xff\xd9"
    await db.execute(text(
        "UPDATE staff_photos SET data = :d, thumb = :d WHERE staff_id = :s"),
        {"d": newer, "s": str(sid)})
    await db.commit()

    assert await svc.verify_photo(db, token=token) == printed
    assert await svc.get_photo(db, staff_id=sid) == newer


@pytest.mark.asyncio
async def test_a_photograph_replaces_rather_than_accumulates(db):
    import base64
    sid = await _person(db, photo=False)
    url = "data:image/jpeg;base64," + base64.b64encode(
        MINIMAL_JPEG).decode()
    await svc.save_photo(db, staff_id=sid, data_url=url)
    await svc.save_photo(db, staff_id=sid, data_url=url)
    n = (await db.execute(text(
        "SELECT count(*) FROM staff_photos WHERE staff_id = :s"),
        {"s": str(sid)})).scalar()
    assert n == 1


# ---------------------------------------------------------------------------
# Reprinting
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_reprint_produces_the_same_qr(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    again = await svc.card_token(db, card_id=out["card_id"])
    assert svc.verify_url(again) == out["verify_url"]


@pytest.mark.asyncio
async def test_a_card_issued_under_a_different_secret_refuses_to_reprint(
        db, monkeypatch):
    """Better a clear refusal than a card whose QR answers 'not found'."""
    await _use_test_prefix(db)
    admin = await _admin(db)
    sid = await _person(db)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    monkeypatch.setenv("SECRET_KEY", "a-completely-different-secret-value")
    with pytest.raises(RuntimeError, match="signing secret"):
        await svc.card_token(db, card_id=out["card_id"])


# ---------------------------------------------------------------------------
# The roster
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_roster_says_what_is_missing(db):
    await _use_test_prefix(db)
    admin = await _admin(db)
    carded = await _person(db, first="Carded")
    await svc.issue_card(db, staff_id=carded, user=admin, grp="PRD")
    no_photo = await _person(db, first="Nophoto", photo=False)

    rows = {str(r["id"]): r for r in await svc.roster(db)}
    assert rows[str(carded)]["card_status"] == "valid"
    assert rows[str(carded)]["has_photo"] is True
    assert rows[str(no_photo)]["card_status"] == "none"
    assert rows[str(no_photo)]["has_photo"] is False


# ---------------------------------------------------------------------------
# The contact number on the card
#
# The card printed "Contact: -" for a real supervisor because his staff
# record had no phone when the card was issued -- and nine of fourteen
# staff were in the same position. The number was copied onto the card at
# issue time, so adding it afterwards changed nothing.
#
# The only way to pick it up was to reissue, which derives a NEW QR token
# and revokes the live card: every printed copy already in a wallet starts
# answering "not valid" at the gate. Nobody should break a working ID card
# to correct a phone number, so the card prints the live one.
# ---------------------------------------------------------------------------

async def _printed_contact(session, card_id):
    """What the PDF path would put on the card, without rendering a PDF."""
    from app.api.idcards import _card_for_render
    card = await _card_for_render(session, card_id)
    return card["contact"]


@pytest.mark.asyncio
async def test_a_phone_added_after_the_card_was_issued_still_prints(db):
    admin = await _admin(db)
    await _use_test_prefix(db)
    sid = await _person(db, phone=None)

    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    card_id = out["card_id"]
    # Issued with nothing, exactly as the live card was.
    assert await _printed_contact(db, card_id) is None
    stored = (await db.execute(text(
        "SELECT contact FROM staff_id_cards WHERE id = :i"),
        {"i": str(card_id)})).scalar()
    assert stored is None

    token_before = (await db.execute(text(
        "SELECT token_hash FROM staff_id_cards WHERE id = :i"),
        {"i": str(card_id)})).scalar()

    await db.execute(text("UPDATE staff SET phone = :p WHERE id = :i"),
                     {"p": "08031234567", "i": str(sid)})
    await db.commit()

    # Printing now carries the number, with no reissue.
    assert await _printed_contact(db, card_id) == "08031234567"

    # And the card is the same card: same row, same QR, still live.
    after = (await db.execute(text(
        "SELECT token_hash, revoked_at FROM staff_id_cards WHERE id = :i"),
        {"i": str(card_id)})).mappings().first()
    assert after["token_hash"] == token_before
    assert after["revoked_at"] is None
    cards = (await db.execute(text(
        "SELECT count(*) FROM staff_id_cards WHERE staff_id = :s"),
        {"s": str(sid)})).scalar()
    assert cards == 1, "correcting a phone must not mint a second card"


@pytest.mark.asyncio
async def test_a_changed_phone_prints_without_reissuing(db):
    admin = await _admin(db)
    await _use_test_prefix(db)
    sid = await _person(db, phone="08011111111")
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")

    assert await _printed_contact(db, out["card_id"]) == "08011111111"
    await db.execute(text("UPDATE staff SET phone = :p WHERE id = :i"),
                     {"p": "08099999999", "i": str(sid)})
    await db.commit()
    assert await _printed_contact(db, out["card_id"]) == "08099999999"


@pytest.mark.asyncio
async def test_a_blank_phone_falls_back_to_what_the_card_was_issued_with(db):
    """A card for somebody since removed must print what it always did."""
    admin = await _admin(db)
    await _use_test_prefix(db)
    sid = await _person(db, phone="08011111111")
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")

    # The staff record is blanked -- somebody clears the field, or the
    # person leaves. The card in the wallet does not change its mind.
    await db.execute(text("UPDATE staff SET phone = '' WHERE id = :i"),
                     {"i": str(sid)})
    await db.commit()
    assert await _printed_contact(db, out["card_id"]) == "08011111111"


@pytest.mark.asyncio
async def test_whitespace_is_not_a_phone_number(db):
    admin = await _admin(db)
    await _use_test_prefix(db)
    sid = await _person(db, phone=None)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")

    await db.execute(text("UPDATE staff SET phone = '   ' WHERE id = :i"),
                     {"i": str(sid)})
    await db.commit()
    # Otherwise the card prints three spaces and the screen reports a
    # contact that is not there.
    assert await _printed_contact(db, out["card_id"]) is None

    rows = await svc.list_cards(db, staff_id=sid)
    assert rows[0]["has_contact"] is False


@pytest.mark.asyncio
async def test_the_list_says_which_cards_would_print_without_a_number(db):
    """Said before printing, because a card is plastic and handed over."""
    admin = await _admin(db)
    await _use_test_prefix(db)
    has = await _person(db, first="Ngozi", phone="08022222222")
    hasnt = await _person(db, first="Emeka", phone=None)
    await svc.issue_card(db, staff_id=has, user=admin, grp="PRD")
    await svc.issue_card(db, staff_id=hasnt, user=admin, grp="PRD")

    rows = {r["full_name"]: r for r in await svc.list_cards(db)}
    good = rows["Ngozi Test"]
    assert good["has_contact"] is True
    assert good["contact"] == "08022222222"
    assert "contact_note" not in good

    bad = rows["Emeka Test"]
    assert bad["has_contact"] is False
    assert bad["contact"] is None
    # The note must say the fix, and must say NOT to reissue -- reissuing
    # is the obvious move and it is the wrong one.
    assert "Add their phone" in bad["contact_note"]
    assert "does not need reissuing" in bad["contact_note"]


# ---------------------------------------------------------------------------
# Putting a phone number in, from the card screen
#
# Nine of fourteen staff had none, so most cards printed a dash. The field
# lives on the staff record, but the screen that reports it missing had no
# way to set it -- and sending somebody to another module to fix a field
# this screen complains about is how a complaint gets ignored.
# ---------------------------------------------------------------------------

def test_a_number_typed_any_reasonable_way_is_accepted():
    """People paste numbers from their contacts; refusing a space is rude."""
    for typed in ("08031234567", "0803 123 4567", "+2348031234567",
                  "+234 803 123 4567", "234 803 123 4567",
                  "(0803) 123-4567", "  08031234567  ",
                  "8031234567"):
        assert svc.normalise_staff_phone(typed) == "08031234567", typed


def test_a_number_that_cannot_be_dialled_is_refused_with_a_reason():
    """"Invalid phone number" tells somebody staring at 11 digits nothing."""
    for typed in ("0803123", "080312345678", "abc", "", "   "):
        with pytest.raises(ValueError) as exc:
            svc.normalise_staff_phone(typed)
        assert str(exc.value).strip()

    with pytest.raises(ValueError) as exc:
        svc.normalise_staff_phone("+234 803 123 45")
    # Says which part is wrong and by how much.
    assert "10 digits after the 234" in str(exc.value)

    with pytest.raises(ValueError) as exc:
        svc.normalise_staff_phone("+1 415 555 0100")
    assert "outside Nigeria" in str(exc.value)


@pytest.mark.asyncio
async def test_setting_the_phone_puts_it_on_the_card_without_reissuing(db):
    admin = await _admin(db)
    await _use_test_prefix(db)
    sid = await _person(db, phone=None)
    out = await svc.issue_card(db, staff_id=sid, user=admin, grp="PRD")
    card_id = out["card_id"]
    before = (await db.execute(text(
        "SELECT token_hash FROM staff_id_cards WHERE id = :i"),
        {"i": str(card_id)})).scalar()

    res = await svc.set_staff_phone(db, staff_id=sid, phone="0803 123 4567",
                                    user=admin)
    assert res["phone"] == "08031234567"
    assert res["changed"] is True
    assert res["previous"] is None
    # The note must say the card still works -- "update and reprint" reads
    # like it might need a new card, and reissuing is the wrong move.
    assert "not been reissued" in res["note"]

    assert await _printed_contact(db, card_id) == "08031234567"
    after = (await db.execute(text(
        "SELECT token_hash, revoked_at FROM staff_id_cards WHERE id = :i"),
        {"i": str(card_id)})).mappings().first()
    assert after["token_hash"] == before
    assert after["revoked_at"] is None

    rows = await svc.list_cards(db, staff_id=sid)
    assert rows[0]["has_contact"] is True
    assert rows[0]["contact"] == "08031234567"


@pytest.mark.asyncio
async def test_two_people_sharing_a_number_is_flagged_not_refused(db):
    """Two people genuinely can share a phone. A typo is likelier."""
    admin = await _admin(db)
    first = await _person(db, first="Ngozi", phone="08031234567")
    second = await _person(db, first="Emeka", phone=None)

    res = await svc.set_staff_phone(db, staff_id=second,
                                    phone="08031234567", user=admin)
    assert res["ok"] is True
    assert res["shared_with"] == "Ngozi Test"
    assert "already has this number" in res["note"]
    # Saved, not blocked.
    stored = (await db.execute(text("SELECT phone FROM staff WHERE id = :i"),
                               {"i": str(second)})).scalar()
    assert stored == "08031234567"
    assert first  # the other record is untouched


@pytest.mark.asyncio
async def test_setting_a_phone_touches_nothing_else_on_the_staff_record(db):
    """Reachable with the idCards grant, so it must not be a staff editor."""
    admin = await _admin(db)
    sid = await _person(db, first="Chidi", last="Nwosu",
                        position="Operator", phone=None)
    before = (await db.execute(text(
        "SELECT employee_id, first_name, last_name, position, is_active"
        "  FROM staff WHERE id = :i"), {"i": str(sid)})).mappings().first()

    await svc.set_staff_phone(db, staff_id=sid, phone="08099999999",
                              user=admin)

    after = (await db.execute(text(
        "SELECT employee_id, first_name, last_name, position, is_active"
        "  FROM staff WHERE id = :i"), {"i": str(sid)})).mappings().first()
    assert dict(after) == dict(before)


@pytest.mark.asyncio
async def test_a_phone_cannot_be_set_for_somebody_who_does_not_exist(db):
    admin = await _admin(db)
    with pytest.raises(LookupError):
        await svc.set_staff_phone(db, staff_id=uuid.uuid4(),
                                  phone="08031234567", user=admin)


@pytest.mark.asyncio
async def test_a_clash_is_found_across_the_formats_records_actually_hold(db):
    """The bug this test exists for.

    The first version compared the stored digits against the new number
    with its leading zero stripped -- so "08031234567" never matched
    "08031234567", and the warning never fired. Records hold a mix of
    "0803...", "+234 803 ..." and "234803..." for the same line, which is
    exactly when somebody needs to be told.
    """
    admin = await _admin(db)
    for stored in ("08031234567", "+234 803 123 4567", "234 803 123 4567",
                   "0803-123-4567"):
        holder = await _person(db, first="Ngozi", phone=stored)
        newcomer = await _person(db, first="Emeka", phone=None)
        res = await svc.set_staff_phone(db, staff_id=newcomer,
                                        phone="08031234567", user=admin)
        assert res["shared_with"] == "Ngozi Test", stored
        await db.execute(text("DELETE FROM staff WHERE id IN (:a, :b)"),
                         {"a": str(holder), "b": str(newcomer)})
        await db.commit()


@pytest.mark.asyncio
async def test_a_short_stored_value_is_not_treated_as_a_match(db):
    """A record holding junk must not produce a false clash.

    right('4567', 10) is '4567', which cannot equal a ten-digit string, so
    the comparison alone is enough -- an explicit length guard was written
    here first, found to be unreachable by mutating it, and removed rather
    than left as a condition that looks load-bearing and is not.
    """
    admin = await _admin(db)
    await _person(db, first="Ngozi", phone="4567")
    newcomer = await _person(db, first="Emeka", phone=None)
    res = await svc.set_staff_phone(db, staff_id=newcomer,
                                    phone="08031234567", user=admin)
    assert res["shared_with"] is None
