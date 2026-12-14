"""Who is answering the customer, and whether the agent respects it.

The test that matters most is `test_takeover_mid_generation_wins`: it
simulates a rep taking over AFTER the AI has composed a reply but BEFORE it
sends. If that reply still lands, the customer sees a robot talking over the
person who just stepped in, and every other guarantee here is decoration.

THIS FILE DROPS ONLY THE THREE TABLES IT OWNS
=============================================
`conversations`, `conversation_messages`, `conversation_events`. Everything
else it needs -- users, customers, app_settings, outbound_messages -- is
created IF NOT EXISTS and then extended with ADD COLUMN IF NOT EXISTS, which
is additive and cannot break a suite that owns those tables. Dropping a
shared table here is what broke test_bom_cost, test_portal and the timeline
tests in turn.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import conversations as svc
from app.services import messaging as msg

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

# Only this file's own tables are dropped.
OWNED = """
DROP TABLE IF EXISTS conversation_events CASCADE;
DROP TABLE IF EXISTS conversation_messages CASCADE;
DROP TABLE IF EXISTS conversations CASCADE;
"""

# Shared tables: created only if absent, then widened additively.
SHARED = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255)
);
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE NOT NULL,
    name VARCHAR(255) NOT NULL, email VARCHAR(255)
);
CREATE TABLE IF NOT EXISTS app_settings (
    key VARCHAR(80) PRIMARY KEY, value TEXT,
    value_type VARCHAR(12) NOT NULL DEFAULT 'STRING', description TEXT,
    updated_by UUID, updated_by_name VARCHAR(255),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS app_setting_changes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    key VARCHAR(80) NOT NULL, old_value TEXT, new_value TEXT,
    actor_id UUID, actor_name VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS customer_consent_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_id UUID NOT NULL, consent VARCHAR(16) NOT NULL,
    source VARCHAR(40) NOT NULL, channel VARCHAR(16), evidence TEXT,
    actor_id UUID, actor_name VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS outbound_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    idempotency_key VARCHAR(160) UNIQUE NOT NULL,
    channel VARCHAR(16) NOT NULL, customer_id UUID,
    to_address VARCHAR(160) NOT NULL, category VARCHAR(16) NOT NULL,
    body TEXT NOT NULL, reason TEXT NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'QUEUED',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone VARCHAR(40);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS whatsapp_number VARCHAR(40);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_reason TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_of JSONB;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS marketing_consent
    VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE customers ADD COLUMN IF NOT EXISTS do_not_contact
    BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS consent_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS consent_source VARCHAR(40);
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
        _apply(c, "w1023456789v_conversations.py")
        # The agent is off by default, which is correct but makes every test
        # about replying trivially pass. Turned on here deliberately.
        c.execute(text("UPDATE app_settings SET value = 'true' "
                       " WHERE key IN ('AI_AGENT_ENABLED',"
                       "               'OUTBOUND_MESSAGING_ENABLED')"))
        c.execute(text("""
            INSERT INTO app_settings (key, value, value_type)
            VALUES ('OUTBOUND_MESSAGING_ENABLED', 'true', 'BOOLEAN')
            ON CONFLICT (key) DO UPDATE SET value = 'true'
        """))
        c.commit()
    seng.dispose()
    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await eng.dispose()


class FakeUser:
    def __init__(self, uid, name="Sales Officer"):
        self.id = uid
        self.full_name = name
        self.username = "officer"


async def _user(db, name="Sales Officer"):
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, email, full_name) VALUES (:i, :e, :n)"),
        {"i": str(uid), "e": f"{uid.hex[:8]}@t.local", "n": name})
    return FakeUser(uid, name)


async def _customer(db, name="Jos Clinic", number="2348031234567"):
    cid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO customers (id, customer_code, name, whatsapp_number)
           VALUES (:i, :c, :n, :w)"""),
        {"i": str(cid), "c": uuid.uuid4().hex[:8], "n": name, "w": number})
    return cid


# ---------------------------------------------------------------------------
# The rule the module exists for
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_takeover_mid_generation_wins(db):
    """A takeover landing after composition but before sending must win.

    This is the real sequence: the gate is checked, the model thinks for a
    few seconds, and in that gap a rep steps in. The composed reply must be
    discarded.
    """
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    rep = await _user(db, "Grace")

    # The agent is allowed to speak at the moment it starts thinking.
    assert (await svc.may_ai_reply(db, conv["id"]))["allowed"] is True

    # ... it composes a reply (the gap) ... and the rep takes over.
    await svc.take_over(db, conversation_id=conv["id"], actor=rep,
                        reason="Customer is a long-standing account.")

    # The composed reply now arrives. It must not be sent.
    result = await svc.post_ai_reply(
        db, conversation_id=conv["id"], body="Our price list is attached!")
    assert result["sent"] is False
    assert "Grace" in result["reason"]

    said = (await db.execute(text(
        "SELECT count(*) FROM conversation_messages "
        " WHERE conversation_id = :i AND author_kind = 'AI'"),
        {"i": str(conv["id"])})).scalar()
    assert said == 0, "the AI spoke over a human who had taken over"


@pytest.mark.asyncio
async def test_ai_may_reply_when_it_holds_the_thread(db):
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    result = await svc.post_ai_reply(
        db, conversation_id=conv["id"], body="Good afternoon.",
        model="claude-opus-5")
    assert result["sent"] is True
    row = (await db.execute(text(
        "SELECT author_kind, ai_model FROM conversation_messages "
        " WHERE conversation_id = :i"), {"i": str(conv["id"])})).first()
    assert row[0] == "AI"
    assert row[1] == "claude-opus-5", "which model said it must be recorded"


@pytest.mark.asyncio
async def test_staff_reply_is_itself_a_takeover(db):
    """Typing into an AI-held thread takes it over in the same action."""
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    rep = await _user(db, "Emeka")

    out = await svc.send_as_staff(db, conversation_id=conv["id"],
                                  body="Let me check that for you.", actor=rep)
    assert out["took_over"] is True

    gate = await svc.may_ai_reply(db, conv["id"])
    assert gate["allowed"] is False
    assert gate["handling"] == "HUMAN"

    events = [r[0] for r in (await db.execute(text(
        "SELECT event FROM conversation_events WHERE conversation_id = :i "
        " ORDER BY created_at"), {"i": str(conv["id"])})).all()]
    assert "TAKEOVER" in events


@pytest.mark.asyncio
async def test_handback_is_never_automatic(db):
    """Nothing returns a thread to the AI except somebody doing it."""
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    rep = await _user(db, "Grace")
    await svc.take_over(db, conversation_id=conv["id"], actor=rep)

    # A customer writes again. The thread must still be the rep's.
    await svc.record_inbound(db, channel="WHATSAPP",
                             peer_address="08031234567",
                             body="Any update?",
                             provider_message_id="wamid.1")
    assert (await svc.may_ai_reply(db, conv["id"]))["allowed"] is False

    await svc.hand_back(db, conversation_id=conv["id"], actor=rep,
                        reason="Question answered.")
    assert (await svc.may_ai_reply(db, conv["id"]))["allowed"] is True


# ---------------------------------------------------------------------------
# Inbound
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_redelivered_webhook_is_not_a_second_message(db):
    await _customer(db)
    first = await svc.record_inbound(
        db, channel="WHATSAPP", peer_address="08031234567",
        body="Do you have gauze?", provider_message_id="wamid.AAA")
    again = await svc.record_inbound(
        db, channel="WHATSAPP", peer_address="08031234567",
        body="Do you have gauze?", provider_message_id="wamid.AAA")
    assert first["duplicate"] is False
    assert again["duplicate"] is True
    count = (await db.execute(text(
        "SELECT count(*) FROM conversation_messages "
        " WHERE direction = 'INBOUND'"))).scalar()
    assert count == 1


@pytest.mark.asyncio
async def test_number_in_any_format_is_one_thread(db):
    """08031234567, +2348031234567 and 234 803 123 4567 are one person."""
    await _customer(db)
    a = await svc.ensure_open(db, channel="WHATSAPP",
                              peer_address="08031234567")
    b = await svc.ensure_open(db, channel="WHATSAPP",
                              peer_address="+234 803 123 4567")
    assert str(a["id"]) == str(b["id"])


@pytest.mark.asyncio
async def test_asking_for_a_human_stops_the_agent(db):
    await _customer(db)
    result = await svc.record_inbound(
        db, channel="WHATSAPP", peer_address="08031234567",
        body="This is wrong, I want to speak to a person now",
        provider_message_id="wamid.B")
    assert result["escalated"] is True
    assert result["ai_may_reply"] is False

    conv_id = result["conversation_id"]
    handling = (await db.execute(text(
        "SELECT handling FROM conversations WHERE id = :i"),
        {"i": conv_id})).scalar()
    assert handling == "PAUSED"

    # And the agent cannot talk its way back in.
    out = await svc.post_ai_reply(db, conversation_id=conv_id,
                                  body="I can help with that!")
    assert out["sent"] is False


@pytest.mark.asyncio
async def test_refund_and_complaint_escalate(db):
    for i, body in enumerate(["I want a refund",
                              "the batch you sent is expired",
                              "this is a scam"]):
        number = f"080312345{70 + i}"
        res = await svc.record_inbound(
            db, channel="WHATSAPP", peer_address=number, body=body,
            provider_message_id=f"wamid.esc{i}")
        assert res["escalated"] is True, f"{body!r} should reach a person"


@pytest.mark.asyncio
async def test_ordinary_question_does_not_escalate(db):
    await _customer(db)
    res = await svc.record_inbound(
        db, channel="WHATSAPP", peer_address="08031234567",
        body="Good morning, what is the price of a 10cm bandage?",
        provider_message_id="wamid.C")
    assert res["escalated"] is False
    assert res["ai_may_reply"] is True


@pytest.mark.asyncio
async def test_stop_opts_the_customer_out(db):
    cid = await _customer(db)
    await svc.record_inbound(db, channel="WHATSAPP",
                             peer_address="08031234567", body="STOP",
                             provider_message_id="wamid.D")
    row = (await db.execute(text(
        "SELECT marketing_consent, do_not_contact FROM customers "
        " WHERE id = :i"), {"i": str(cid)})).first()
    assert row[0] == "OPTED_OUT"
    assert row[1] is True


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unknown_number_still_opens_a_thread(db):
    """A stranger messaging the company is not an error."""
    res = await svc.record_inbound(
        db, channel="WHATSAPP", peer_address="08099999999",
        body="Hello, I saw your advert", provider_message_id="wamid.E")
    assert res["customer_id"] is None
    assert res["duplicate"] is False


@pytest.mark.asyncio
async def test_a_number_shared_by_two_customers_is_not_guessed(db):
    """An ambiguous match is left unidentified rather than guessed wrong.

    This is the live duplicate problem: 27 records share 9 numbers. Picking
    one would put the wrong customer's order history in front of staff.
    """
    await _customer(db, "Anyeneh Gloria", "2348031234567")
    await _customer(db, "St Mary's Hospital", "2348031234567")
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    assert conv["customer_id"] is None


@pytest.mark.asyncio
async def test_staff_can_say_who_it_is(db):
    cid = await _customer(db, "Jos Clinic", "2348031234567")
    other = await _customer(db, "Same Number Ltd", "2348031234567")
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    assert conv["customer_id"] is None
    rep = await _user(db)
    out = await svc.identify_as(db, conversation_id=conv["id"],
                                customer_id=cid, actor=rep)
    assert out["customer"] == "Jos Clinic"


# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_only_one_open_thread_per_number(db):
    await _customer(db)
    a = await svc.ensure_open(db, channel="WHATSAPP",
                              peer_address="08031234567")
    rep = await _user(db)
    await svc.close(db, conversation_id=a["id"], actor=rep, reason="Done.")
    b = await svc.ensure_open(db, channel="WHATSAPP",
                              peer_address="08031234567")
    assert str(a["id"]) != str(b["id"]), "a closed thread does not reopen"

    open_now = (await db.execute(text(
        "SELECT count(*) FROM conversations "
        " WHERE peer_address = '2348031234567' AND status = 'OPEN'"))).scalar()
    assert open_now == 1


@pytest.mark.asyncio
async def test_transcript_cannot_be_deleted(db):
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    await svc.post_ai_reply(db, conversation_id=conv["id"], body="Hello.")
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "DELETE FROM conversation_messages WHERE conversation_id = :i"),
            {"i": str(conv["id"])})
    assert "append-only" in str(exc.value)
    await db.rollback()


@pytest.mark.asyncio
async def test_an_inbound_message_cannot_be_attributed_to_staff(db):
    """The constraint that stops a bug reading as the customer's own words."""
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    with pytest.raises(Exception):
        await db.execute(text(
            """INSERT INTO conversation_messages
                   (conversation_id, direction, author_kind, body)
               VALUES (:i, 'INBOUND', 'STAFF', 'I never said this')"""),
            {"i": str(conv["id"])})
    await db.rollback()


@pytest.mark.asyncio
async def test_a_human_held_thread_names_the_human(db):
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    with pytest.raises(Exception):
        await db.execute(text(
            "UPDATE conversations SET handling = 'HUMAN' WHERE id = :i"),
            {"i": str(conv["id"])})
    await db.rollback()


# ---------------------------------------------------------------------------
# The WhatsApp window
# ---------------------------------------------------------------------------

def test_window_is_open_just_inside_24_hours():
    recent = datetime.now(timezone.utc) - timedelta(hours=23)
    state = svc.window_state(recent)
    assert state["open"] is True
    assert state["hours_left"] == 0 or state["hours_left"] >= 0


def test_window_is_shut_after_24_hours():
    old = datetime.now(timezone.utc) - timedelta(hours=25)
    state = svc.window_state(old)
    assert state["open"] is False
    assert "template" in state["detail"]


def test_window_is_shut_for_a_customer_who_never_wrote():
    state = svc.window_state(None)
    assert state["open"] is False


# ---------------------------------------------------------------------------
# The switches
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_agent_off_means_nothing_is_sent(db):
    await msg.set_setting(db, key="AI_AGENT_ENABLED", value="false")
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    out = await svc.post_ai_reply(db, conversation_id=conv["id"],
                                  body="Hello!")
    assert out["sent"] is False
    assert "switched off" in out["reason"]


@pytest.mark.asyncio
async def test_master_switch_overrides_the_agent_switch(db):
    await msg.set_setting(db, key="OUTBOUND_MESSAGING_ENABLED", value="false")
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    out = await svc.post_ai_reply(db, conversation_id=conv["id"],
                                  body="Hello!")
    assert out["sent"] is False


@pytest.mark.asyncio
async def test_inbox_says_who_is_answering(db):
    await _customer(db)
    conv = await svc.ensure_open(db, channel="WHATSAPP",
                                 peer_address="08031234567")
    await svc.record_inbound(db, channel="WHATSAPP",
                             peer_address="08031234567", body="Hello",
                             provider_message_id="wamid.F")
    rows = await svc.threads(db)
    assert rows[0]["who_is_answering"] == "AI agent"

    rep = await _user(db, "Grace")
    await svc.take_over(db, conversation_id=conv["id"], actor=rep)
    rows = await svc.threads(db)
    assert rows[0]["who_is_answering"] == "Grace"
    assert rows[0]["unread_count"] == 0, "taking over marks it read"
