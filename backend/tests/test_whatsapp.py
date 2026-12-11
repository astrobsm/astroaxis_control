"""Parsing Meta's envelope, proving it came from Meta, and not talking to ourselves.

The tests that matter here are the three ways inbound WhatsApp goes wrong
without anybody noticing:

  * a batch carrying two messages, where only the first gets filed
  * the company's own outgoing message echoing back and being filed as the
    customer speaking
  * a `read` receipt overtaken by a late `delivered`, making a message that
    staff watched the customer open appear to go backwards

None of the three raises an error. All three corrupt the transcript quietly.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import conversations as convo
from app.services import whatsapp

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

APP_SECRET = "s" * 32

OWNED = """
DROP TABLE IF EXISTS conversation_events CASCADE;
DROP TABLE IF EXISTS conversation_messages CASCADE;
DROP TABLE IF EXISTS conversations CASCADE;
"""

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
        _apply(c, "x1023456789w_whatsapp.py")
        _apply(c, "y1023456789x_whatsapp_number.py")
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


def envelope(messages=None, statuses=None, contacts=None):
    value = {"messaging_product": "whatsapp"}
    if contacts:
        value["contacts"] = contacts
    if messages:
        value["messages"] = messages
    if statuses:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"field": "messages",
                                               "value": value}]}]}


# ---------------------------------------------------------------------------
# Signatures
# ---------------------------------------------------------------------------

def test_a_body_meta_signed_is_accepted(monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", APP_SECRET)
    body = b'{"hello":"world"}'
    sig = "sha256=" + hmac.new(APP_SECRET.encode(), body,
                               hashlib.sha256).hexdigest()
    assert whatsapp.verify_signature(body, sig) is True


def test_a_tampered_body_is_refused(monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", APP_SECRET)
    body = b'{"hello":"world"}'
    sig = "sha256=" + hmac.new(APP_SECRET.encode(), body,
                               hashlib.sha256).hexdigest()
    assert whatsapp.verify_signature(b'{"hello":"evil"}', sig) is False


def test_no_app_secret_means_nothing_is_verified(monkeypatch):
    """Unverifiable is not verified. Defaulting to True would accept anything."""
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    body = b'{"a":1}'
    assert whatsapp.verify_signature(body, "sha256=" + "0" * 64) is False


def test_a_missing_signature_header_is_refused(monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", APP_SECRET)
    assert whatsapp.verify_signature(b"{}", None) is False


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def test_two_messages_in_one_delivery_are_both_parsed():
    """A batch is normal. Reading only the first silently loses the second."""
    payload = envelope(messages=[
        {"id": "wamid.1", "from": "2348031234567", "type": "text",
         "timestamp": "1", "text": {"body": "First"}},
        {"id": "wamid.2", "from": "2348031234567", "type": "text",
         "timestamp": "2", "text": {"body": "Second"}},
    ])
    out = whatsapp.parse_inbound(payload)
    assert [m["body"] for m in out] == ["First", "Second"]


def test_an_image_with_a_caption_keeps_the_caption():
    payload = envelope(messages=[
        {"id": "wamid.3", "from": "2348031234567", "type": "image",
         "timestamp": "1", "image": {"caption": "Is this the right batch?"}},
    ])
    assert whatsapp.parse_inbound(payload)[0]["body"] == "Is this the right batch?"


def test_an_unsupported_type_is_still_filed():
    """A message nobody wrote a handler for must not vanish."""
    payload = envelope(messages=[
        {"id": "wamid.4", "from": "2348031234567", "type": "location",
         "timestamp": "1", "location": {"latitude": 9.9, "longitude": 8.8}},
    ])
    out = whatsapp.parse_inbound(payload)
    assert len(out) == 1
    assert "location" in out[0]["body"]


def test_a_button_reply_reads_as_what_the_customer_tapped():
    payload = envelope(messages=[
        {"id": "wamid.5", "from": "2348031234567", "type": "interactive",
         "timestamp": "1",
         "interactive": {"button_reply": {"id": "yes", "title": "Yes, order"}}},
    ])
    assert whatsapp.parse_inbound(payload)[0]["body"] == "Yes, order"


def test_a_delivery_with_no_messages_parses_to_nothing():
    """Status-only deliveries come through the same webhook."""
    payload = envelope(statuses=[
        {"id": "wamid.9", "status": "delivered"}])
    assert whatsapp.parse_inbound(payload) == []
    assert whatsapp.parse_statuses(payload)[0]["status"] == "DELIVERED"


def test_the_profile_name_is_carried_through():
    payload = envelope(
        contacts=[{"wa_id": "2348031234567", "profile": {"name": "Dr Gloria"}}],
        messages=[{"id": "wamid.6", "from": "2348031234567", "type": "text",
                   "timestamp": "1", "text": {"body": "Hello"}}])
    assert whatsapp.parse_inbound(payload)[0]["display_name"] == "Dr Gloria"


# ---------------------------------------------------------------------------
# Not talking to ourselves
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_our_own_number_is_not_filed_as_a_customer(db):
    """A rep replying from the office phone echoes back through the webhook.

    Filing that as the customer speaking would put the company's words in
    their mouth, and could have the agent answer its own sales rep.
    """
    result = await convo.record_inbound(
        db, channel="WHATSAPP", peer_address="+2349166158640",
        body="Thanks, we will deliver tomorrow.",
        provider_message_id="wamid.own")
    assert result.get("ignored") == "own_number"
    count = (await db.execute(text(
        "SELECT count(*) FROM conversations"))).scalar()
    assert count == 0, "an echo opened a conversation with ourselves"


@pytest.mark.asyncio
async def test_a_real_customer_is_still_filed(db):
    result = await convo.record_inbound(
        db, channel="WHATSAPP", peer_address="08031234567",
        body="Do you deliver to Jos?", provider_message_id="wamid.real")
    assert result.get("ignored") is None
    assert result["conversation_id"] is not None


@pytest.mark.asyncio
async def test_the_company_number_is_seeded_normalised(db):
    """Stored the way inbound `from` fields arrive, so comparison just works."""
    value = (await db.execute(text(
        "SELECT value FROM app_settings WHERE key = 'COMPANY_WHATSAPP_NUMBER'"
    ))).scalar()
    assert value == "2349166158640"


# ---------------------------------------------------------------------------
# Delivery receipts
# ---------------------------------------------------------------------------

async def _sent_message(db, pmid="wamid.out1"):
    conv = await convo.ensure_open(db, channel="WHATSAPP",
                                   peer_address="08031234567")
    mid = (await db.execute(text(
        """INSERT INTO conversation_messages
               (conversation_id, direction, author_kind, body,
                provider_message_id, delivery_status)
           VALUES (:c, 'OUTBOUND', 'AI', 'Hello', :p, 'SENT')
        RETURNING id"""),
        {"c": str(conv["id"]), "p": pmid})).scalar()
    return mid


@pytest.mark.asyncio
async def test_status_moves_forward(db):
    mid = await _sent_message(db)
    assert await convo.record_delivery(
        db, provider_message_id="wamid.out1", status="DELIVERED") == 1
    status = (await db.execute(text(
        "SELECT delivery_status FROM conversation_messages WHERE id = :i"),
        {"i": str(mid)})).scalar()
    assert status == "DELIVERED"


@pytest.mark.asyncio
async def test_a_late_delivered_does_not_undo_a_read(db):
    """Meta does not guarantee receipt order. Status must never go backwards."""
    mid = await _sent_message(db)
    await convo.record_delivery(db, provider_message_id="wamid.out1",
                                status="READ")
    touched = await convo.record_delivery(
        db, provider_message_id="wamid.out1", status="DELIVERED")
    assert touched == 0
    status = (await db.execute(text(
        "SELECT delivery_status FROM conversation_messages WHERE id = :i"),
        {"i": str(mid)})).scalar()
    assert status == "READ", "a late receipt reversed a message already read"


@pytest.mark.asyncio
async def test_a_failure_is_recorded_with_its_reason(db):
    mid = await _sent_message(db)
    await convo.record_delivery(db, provider_message_id="wamid.out1",
                                status="FAILED",
                                error="Message undeliverable")
    row = (await db.execute(text(
        "SELECT delivery_status, failed_reason FROM conversation_messages "
        " WHERE id = :i"), {"i": str(mid)})).first()
    assert row[0] == "FAILED"
    assert "undeliverable" in row[1]


@pytest.mark.asyncio
async def test_a_receipt_for_an_unknown_message_is_not_an_error(db):
    """Receipts arrive for template sends made from Meta's own console."""
    assert await convo.record_delivery(
        db, provider_message_id="wamid.never-seen", status="DELIVERED") == 0


# ---------------------------------------------------------------------------
# Sending when nothing is connected yet
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sending_without_credentials_says_so_loudly(db, monkeypatch):
    """A rep who believes they answered a customer, and did not, is the worst
    outcome here. It must not look like a success."""
    monkeypatch.delenv("WHATSAPP_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("WHATSAPP_PHONE_NUMBER_ID", raising=False)
    mid = await _sent_message(db, pmid=None)
    await db.execute(text(
        "UPDATE conversation_messages SET delivery_status = NULL "
        " WHERE id = :i"), {"i": str(mid)})

    out = await convo.deliver(db, message_id=mid)
    assert out["sent"] is False
    assert "NOT sent" in out["detail"]

    row = (await db.execute(text(
        "SELECT delivery_status, failed_reason FROM conversation_messages "
        " WHERE id = :i"), {"i": str(mid)})).first()
    assert row[0] == "FAILED"
    assert "not connected" in row[1]
