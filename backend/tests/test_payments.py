"""Taking a payment, by gateway and by a person.

The tests that matter are all about a webhook NOT being believed: a bad
signature, a reference nobody issued, a replay, and a callback claiming more
than Paystack recorded. Those are the four ways money gets invented.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import messaging as msg
from app.services import payments as svc
from app.services import paystack

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

FAKE_KEY = "sk_test_" + "0" * 40

SCHEMA = """
DROP TABLE IF EXISTS manual_payment_approvals CASCADE;
DROP TABLE IF EXISTS paystack_events CASCADE;
DROP TABLE IF EXISTS payment_intents CASCADE;
DROP TABLE IF EXISTS invoices CASCADE;
DROP TABLE IF EXISTS sales_orders CASCADE;
DROP TABLE IF EXISTS app_setting_changes CASCADE;
DROP TABLE IF EXISTS app_settings CASCADE;

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255)
);
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_code VARCHAR(32) UNIQUE NOT NULL,
    name VARCHAR(255) NOT NULL, email VARCHAR(255)
);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_into_id UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_by UUID;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_reason TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_of JSONB;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS merged_at TIMESTAMPTZ;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_by UUID;
CREATE TABLE sales_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID REFERENCES customers(id),
    created_by UUID, total_amount NUMERIC(18,2) DEFAULT 0
);
CREATE TABLE invoices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_number VARCHAR(64) UNIQUE NOT NULL,
    customer_id UUID REFERENCES customers(id),
    sales_order_id UUID REFERENCES sales_orders(id),
    total_amount NUMERIC(18,2) DEFAULT 0,
    paid_amount NUMERIC(18,2) DEFAULT 0,
    status VARCHAR(32) DEFAULT 'pending',
    due_date TIMESTAMPTZ
);
CREATE TABLE app_settings (
    key VARCHAR(80) PRIMARY KEY, value TEXT,
    value_type VARCHAR(12) NOT NULL DEFAULT 'STRING', description TEXT,
    updated_by UUID, updated_by_name VARCHAR(255),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- set_setting records every change, so without this table it fails on the
-- audit row rather than on anything the test is about. No semicolons in SQL
-- comments here: the schema is split on them.
CREATE TABLE app_setting_changes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    key VARCHAR(80) NOT NULL, old_value TEXT, new_value TEXT,
    actor_id UUID, actor_name VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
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
    with Operations.context(MigrationContext.configure(conn)):
        mod.upgrade()


@pytest_asyncio.fixture
async def db(monkeypatch):
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", FAKE_KEY)
    monkeypatch.setenv("PAYSTACK_WEBHOOK_PATH", "a" * 48)
    monkeypatch.setenv("ACCOUNTING_POSTING_ENABLED", "true")
    monkeypatch.delenv("ACCOUNTING_CUTOVER_DATE", raising=False)

    seng = create_engine(TEST_DB.replace("+asyncpg", ""), future=True)
    with seng.connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.strip().split(";"):
            # A fragment holding only an SQL comment is not a statement, and
            # psycopg2 refuses an empty query. Splitting on ';' makes one
            # every time a comment sits between two statements.
            body = " ".join(line for line in stmt.splitlines()
                            if line.strip()
                            and not line.strip().startswith("--"))
            if body.strip():
                c.execute(text(stmt))
        c.commit()
        # Both routes post to the ledger, so the chart of accounts has to
        # exist -- 1200 Bank, 1300 Receivables, 1100 Cash.
        for t in ("gl_journal_lines", "gl_journal_entries", "gl_periods",
                  "gl_accounts"):
            c.execute(text(f"DROP TABLE IF EXISTS {t} CASCADE"))
        c.commit()
        _apply(c, "m2345678901l_general_ledger.py")
        _apply(c, "v1023456789u_payments.py")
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


async def _invoice(db, *, total=100000, paid=0, taken_by=None):
    cid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO customers (id, customer_code, name, email) "
        "VALUES (:i, :c, 'Hospital A', 'orders@hospital.test')"),
        {"i": str(cid), "c": f"CUS{uuid.uuid4().hex[:6].upper()}"})
    oid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO sales_orders (id, order_number, customer_id, created_by) "
        "VALUES (:i, :n, :c, :by)"),
        {"i": str(oid), "n": f"SO{uuid.uuid4().hex[:8].upper()}",
         "c": str(cid), "by": str(taken_by) if taken_by else None})
    iid = uuid.uuid4()
    await db.execute(text("""
        INSERT INTO invoices (id, invoice_number, customer_id, sales_order_id,
                              total_amount, paid_amount, status)
        VALUES (:i, :n, :c, :o, :t, :p, 'pending')
    """), {"i": str(iid), "n": f"INV{uuid.uuid4().hex[:8].upper()}",
           "c": str(cid), "o": str(oid), "t": total, "p": paid})
    return iid


async def _intent(db, invoice_id, *, reference="BSM-TEST-1", kobo=10000000,
                  status="PENDING"):
    await db.execute(text("""
        INSERT INTO payment_intents
            (reference, invoice_id, amount_kobo, status)
        VALUES (:r, :i, :a, :s)
    """), {"r": reference, "i": str(invoice_id), "a": kobo, "s": status})
    return reference


def _signed(payload: dict):
    raw = json.dumps(payload).encode("utf-8")
    sig = hmac.new(FAKE_KEY.encode("utf-8"), raw, hashlib.sha512).hexdigest()
    return raw, sig


def _charge(reference, kobo=10000000, event_id=None):
    return {"event": "charge.success",
            "data": {"id": event_id or 1, "reference": reference,
                     "amount": kobo, "status": "success"}}


# ---------------------------------------------------------------------------
# Money conversion
# ---------------------------------------------------------------------------

def test_naira_converts_to_kobo_once_and_exactly():
    assert paystack.to_kobo("1000.00") == 100000
    assert paystack.to_kobo(Decimal("1234.56")) == 123456
    assert paystack.to_kobo("0.005") == 1  # rounds half up, once
    assert paystack.to_naira(123456) == Decimal("1234.56")


def test_a_signature_must_match_exactly():
    raw = b'{"event":"charge.success"}'
    good = hmac.new(FAKE_KEY.encode(), raw, hashlib.sha512).hexdigest()
    os.environ["PAYSTACK_SECRET_KEY"] = FAKE_KEY
    assert paystack.verify_signature(raw, good) is True
    assert paystack.verify_signature(raw, good[:-1] + "0") is False
    assert paystack.verify_signature(raw, None) is False
    assert paystack.verify_signature(b'{"tampered":true}', good) is False


# ---------------------------------------------------------------------------
# The webhook refuses
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_bad_signature_changes_nothing(db):
    inv = await _invoice(db)
    await _intent(db, inv)
    payload = _charge("BSM-TEST-1")
    raw = json.dumps(payload).encode()

    result = await svc.apply_webhook(
        db, payload=payload, raw_body=raw, signature="deadbeef")
    assert result["outcome"] == "REFUSED"

    paid = (await db.execute(text(
        "SELECT paid_amount FROM invoices WHERE id = :i"),
        {"i": str(inv)})).scalar()
    assert float(paid) == 0.0


@pytest.mark.asyncio
async def test_a_reference_we_never_issued_is_refused(db):
    """Recorded, never acted on -- the stance telephony takes on an unknown
    session."""
    payload = _charge("SOMEBODY-ELSES-REFERENCE")
    raw, sig = _signed(payload)
    result = await svc.apply_webhook(
        db, payload=payload, raw_body=raw, signature=sig)
    assert result["outcome"] == "REFUSED"
    assert "ever requested" in result["detail"]


@pytest.mark.asyncio
async def test_every_callback_is_recorded_even_when_refused(db):
    payload = _charge("UNKNOWN")
    raw, sig = _signed(payload)
    await svc.apply_webhook(db, payload=payload, raw_body=raw, signature=sig,
                            source_ip="1.2.3.4")
    row = (await db.execute(text(
        "SELECT outcome, signature_valid, source_ip FROM paystack_events"
    ))).mappings().first()
    assert row["outcome"] == "REFUSED"
    assert row["signature_valid"] is True
    assert row["source_ip"] == "1.2.3.4"


@pytest.mark.asyncio
async def test_an_event_we_do_not_act_on_is_ignored_not_refused(db):
    payload = {"event": "charge.failed", "data": {"id": 9, "reference": "X"}}
    raw, sig = _signed(payload)
    result = await svc.apply_webhook(
        db, payload=payload, raw_body=raw, signature=sig)
    assert result["outcome"] == "IGNORED"


@pytest.mark.asyncio
async def test_a_replayed_event_settles_nothing_twice(db, monkeypatch):
    """Paystack retries. The unique event id is the guarantee."""
    inv = await _invoice(db, total=100000)
    await _intent(db, inv, reference="BSM-REPLAY", kobo=10000000)

    async def fake_verify(reference):
        return {"status": "success", "amount_kobo": 10000000,
                "reference": reference, "gateway_response": "Successful"}
    monkeypatch.setattr(paystack, "verify", fake_verify)

    payload = _charge("BSM-REPLAY", event_id=777)
    raw, sig = _signed(payload)

    first = await svc.apply_webhook(db, payload=payload, raw_body=raw,
                                    signature=sig)
    assert first["outcome"] == "APPLIED"

    second = await svc.apply_webhook(db, payload=payload, raw_body=raw,
                                     signature=sig)
    assert second["outcome"] == "DUPLICATE"

    paid = (await db.execute(text(
        "SELECT paid_amount FROM invoices WHERE id = :i"),
        {"i": str(inv)})).scalar()
    assert float(paid) == 100000.0, "settled once, not twice"


# ---------------------------------------------------------------------------
# The rule: Paystack's figures win
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_callback_claiming_more_than_paystack_holds_settles_the_less(
        db, monkeypatch):
    """The whole reason the transaction is re-queried."""
    inv = await _invoice(db, total=100000)
    await _intent(db, inv, reference="BSM-INFLATED", kobo=10000000)

    async def fake_verify(reference):
        return {"status": "success", "amount_kobo": 5000000,  # Paystack: 50,000
                "reference": reference, "gateway_response": "Successful"}
    monkeypatch.setattr(paystack, "verify", fake_verify)

    payload = _charge("BSM-INFLATED", kobo=99900000)  # callback claims 999,000
    raw, sig = _signed(payload)
    result = await svc.apply_webhook(db, payload=payload, raw_body=raw,
                                     signature=sig)

    assert result["outcome"] == "APPLIED"
    assert result["amount"] == 50000.0
    paid = (await db.execute(text(
        "SELECT paid_amount, status FROM invoices WHERE id = :i"),
        {"i": str(inv)})).mappings().first()
    assert float(paid["paid_amount"]) == 50000.0
    assert paid["status"] == "partial"


@pytest.mark.asyncio
async def test_a_transaction_paystack_calls_failed_settles_nothing(
        db, monkeypatch):
    inv = await _invoice(db, total=100000)
    await _intent(db, inv, reference="BSM-FAILED")

    async def fake_verify(reference):
        return {"status": "failed", "amount_kobo": 0, "reference": reference,
                "gateway_response": "Declined by bank"}
    monkeypatch.setattr(paystack, "verify", fake_verify)

    payload = _charge("BSM-FAILED")
    raw, sig = _signed(payload)
    result = await svc.apply_webhook(db, payload=payload, raw_body=raw,
                                     signature=sig)
    assert result["outcome"] == "IGNORED"
    assert "failed" in result["detail"]

    intent = (await db.execute(text(
        "SELECT status, failure_reason FROM payment_intents"))).mappings().first()
    assert intent["status"] == "FAILED"
    assert intent["failure_reason"] == "Declined by bank"


@pytest.mark.asyncio
async def test_a_verified_payment_settles_the_invoice(db, monkeypatch):
    inv = await _invoice(db, total=100000)
    await _intent(db, inv, reference="BSM-GOOD", kobo=10000000)

    async def fake_verify(reference):
        return {"status": "success", "amount_kobo": 10000000,
                "reference": "paystack-ref-1", "gateway_response": "Successful"}
    monkeypatch.setattr(paystack, "verify", fake_verify)

    payload = _charge("BSM-GOOD")
    raw, sig = _signed(payload)
    result = await svc.apply_webhook(db, payload=payload, raw_body=raw,
                                     signature=sig)

    assert result["outcome"] == "APPLIED"
    row = (await db.execute(text(
        "SELECT status, paid_amount FROM invoices WHERE id = :i"),
        {"i": str(inv)})).mappings().first()
    assert row["status"] == "paid"

    intent = (await db.execute(text(
        "SELECT status, route, gateway_reference FROM payment_intents"
    ))).mappings().first()
    assert intent["status"] == "PAID"
    assert intent["route"] == "PAYSTACK"
    assert intent["gateway_reference"] == "paystack-ref-1"


@pytest.mark.asyncio
async def test_the_database_refuses_paid_with_no_route(db):
    """A payment nobody can trace to a decision."""
    inv = await _invoice(db)
    with pytest.raises(Exception) as e:
        await db.execute(text("""
            INSERT INTO payment_intents
                (reference, invoice_id, amount_kobo, status)
            VALUES ('X', :i, 1000, 'PAID')
        """), {"i": str(inv)})
    assert "ck_intent_paid" in str(e.value)


@pytest.mark.asyncio
async def test_the_event_log_cannot_be_deleted(db):
    payload = _charge("UNKNOWN")
    raw, sig = _signed(payload)
    await svc.apply_webhook(db, payload=payload, raw_body=raw, signature=sig)
    with pytest.raises(Exception) as e:
        await db.execute(text("DELETE FROM paystack_events"))
    assert "append-only" in str(e.value).lower()


# ---------------------------------------------------------------------------
# Payment links
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_link_is_issued_while_paystack_is_switched_off(db):
    inv = await _invoice(db)
    with pytest.raises(HTTPException) as e:
        await svc.create_payment_link(db, invoice_id=inv)
    assert e.value.status_code == 400
    assert "switched off" in str(e.value.detail)


@pytest.mark.asyncio
async def test_a_settled_invoice_gets_no_link(db):
    await msg.set_setting(db, key="PAYSTACK_ENABLED", value="true")
    inv = await _invoice(db, total=100000, paid=100000)
    with pytest.raises(HTTPException) as e:
        await svc.create_payment_link(db, invoice_id=inv)
    assert "already settled" in str(e.value.detail)


@pytest.mark.asyncio
async def test_an_open_link_is_reused_rather_than_duplicated(db, monkeypatch):
    """Two links for one invoice is how it gets paid twice."""
    await msg.set_setting(db, key="PAYSTACK_ENABLED", value="true")
    inv = await _invoice(db, total=100000)

    async def fake_init(**kwargs):
        return {"authorization_url": "https://checkout.paystack.com/abc",
                "access_code": "abc", "reference": kwargs["reference"]}
    monkeypatch.setattr(paystack, "initialise", fake_init)

    first = await svc.create_payment_link(db, invoice_id=inv)
    second = await svc.create_payment_link(db, invoice_id=inv)
    assert first["reused"] is False
    assert second["reused"] is True
    assert second["reference"] == first["reference"]

    n = (await db.execute(text(
        "SELECT COUNT(*) FROM payment_intents"))).scalar()
    assert n == 1


@pytest.mark.asyncio
async def test_a_link_needs_an_email_for_the_receipt(db, monkeypatch):
    await msg.set_setting(db, key="PAYSTACK_ENABLED", value="true")
    inv = await _invoice(db)
    await db.execute(text("UPDATE customers SET email = NULL"))
    with pytest.raises(HTTPException) as e:
        await svc.create_payment_link(db, invoice_id=inv)
    assert "email" in str(e.value.detail)


# ---------------------------------------------------------------------------
# The staff-verified route
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_manual_approval_settles_and_names_the_approver(db):
    user = await _user(db, "Finance Officer")
    inv = await _invoice(db, total=100000)

    result = await svc.approve_manual_payment(
        db, invoice_id=inv, amount=Decimal("100000"),
        bank_account="Zenith 1012345678", bank_reference="FT26100212345",
        value_date=date.today(), actor=user)

    assert result["approved_by"] == "Finance Officer"
    row = (await db.execute(text(
        "SELECT status, paid_amount FROM invoices WHERE id = :i"),
        {"i": str(inv)})).mappings().first()
    assert row["status"] == "paid"


@pytest.mark.asyncio
async def test_the_person_who_took_the_order_cannot_confirm_the_payment(db):
    """The simplest version of the fraud the invoice cash notice exists for."""
    seller = await _user(db, "Sales Rep")
    inv = await _invoice(db, total=100000, taken_by=seller.id)

    with pytest.raises(HTTPException) as e:
        await svc.approve_manual_payment(
            db, invoice_id=inv, amount=Decimal("100000"),
            bank_account="Zenith 1012345678", bank_reference="FT1",
            value_date=date.today(), actor=seller)
    assert e.value.status_code == 403
    assert "took this order" in str(e.value.detail)


@pytest.mark.asyncio
async def test_a_colleague_may_confirm_it(db):
    seller = await _user(db, "Sales Rep")
    finance = await _user(db, "Finance Officer")
    inv = await _invoice(db, total=100000, taken_by=seller.id)

    result = await svc.approve_manual_payment(
        db, invoice_id=inv, amount=Decimal("100000"),
        bank_account="Zenith 1012345678", bank_reference="FT1",
        value_date=date.today(), actor=finance)
    assert result["approved_by"] == "Finance Officer"


@pytest.mark.asyncio
async def test_separation_of_duties_can_be_switched_off_deliberately(db):
    await msg.set_setting(db, key="MANUAL_PAYMENT_SEPARATION_OF_DUTIES",
                          value="false")
    seller = await _user(db, "Sales Rep")
    inv = await _invoice(db, total=100000, taken_by=seller.id)
    result = await svc.approve_manual_payment(
        db, invoice_id=inv, amount=Decimal("100000"),
        bank_account="Zenith 1012345678", bank_reference="FT1",
        value_date=date.today(), actor=seller)
    assert result["amount"] == 100000.0


@pytest.mark.asyncio
async def test_an_approval_must_name_the_bank_account_and_reference(db):
    user = await _user(db)
    inv = await _invoice(db)
    for account, reference in (("", "FT1"), ("Zenith", "")):
        with pytest.raises(HTTPException) as e:
            await svc.approve_manual_payment(
                db, invoice_id=inv, amount=Decimal("1000"),
                bank_account=account, bank_reference=reference,
                value_date=date.today(), actor=user)
        assert e.value.status_code == 400


@pytest.mark.asyncio
async def test_more_than_is_owed_is_refused(db):
    user = await _user(db)
    inv = await _invoice(db, total=50000)
    with pytest.raises(HTTPException) as e:
        await svc.approve_manual_payment(
            db, invoice_id=inv, amount=Decimal("80000"),
            bank_account="Zenith 1012345678", bank_reference="FT1",
            value_date=date.today(), actor=user)
    assert "more than" in str(e.value.detail)


@pytest.mark.asyncio
async def test_an_approval_with_no_named_person_is_refused(db):
    inv = await _invoice(db)
    with pytest.raises(HTTPException) as e:
        await svc.approve_manual_payment(
            db, invoice_id=inv, amount=Decimal("1000"),
            bank_account="Zenith", bank_reference="FT1",
            value_date=date.today(), actor=None)
    assert e.value.status_code == 400


# ---------------------------------------------------------------------------
# The control that actually works
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_approval_appears_on_the_unreconciled_report(db):
    user = await _user(db, "Finance Officer")
    inv = await _invoice(db, total=100000)
    await svc.approve_manual_payment(
        db, invoice_id=inv, amount=Decimal("100000"),
        bank_account="Zenith 1012345678", bank_reference="FT26100212345",
        value_date=date.today(), actor=user)

    report = await svc.unreconciled(db)
    assert report["count"] == 1
    assert report["total"] == 100000.0
    assert report["approvals"][0]["approved_by"] == "Finance Officer"
    assert report["approvals"][0]["bank_reference"] == "FT26100212345"


@pytest.mark.asyncio
async def test_reconciling_clears_it_from_the_report(db):
    user = await _user(db)
    admin = await _user(db, "Admin One")
    inv = await _invoice(db, total=100000)
    result = await svc.approve_manual_payment(
        db, invoice_id=inv, amount=Decimal("100000"),
        bank_account="Zenith", bank_reference="FT1",
        value_date=date.today(), actor=user)

    await svc.mark_reconciled(
        db, approval_id=uuid.UUID(result["approval_id"]), actor=admin)
    assert (await svc.unreconciled(db))["count"] == 0


@pytest.mark.asyncio
async def test_reconciling_twice_is_refused(db):
    user = await _user(db)
    inv = await _invoice(db, total=100000)
    result = await svc.approve_manual_payment(
        db, invoice_id=inv, amount=Decimal("100000"),
        bank_account="Zenith", bank_reference="FT1",
        value_date=date.today(), actor=user)
    aid = uuid.UUID(result["approval_id"])
    await svc.mark_reconciled(db, approval_id=aid, actor=user)
    with pytest.raises(HTTPException) as e:
        await svc.mark_reconciled(db, approval_id=aid, actor=user)
    assert e.value.status_code == 400


@pytest.mark.asyncio
async def test_an_approval_cannot_be_deleted(db):
    user = await _user(db)
    inv = await _invoice(db, total=100000)
    await svc.approve_manual_payment(
        db, invoice_id=inv, amount=Decimal("100000"),
        bank_account="Zenith", bank_reference="FT1",
        value_date=date.today(), actor=user)
    with pytest.raises(Exception) as e:
        await db.execute(text("DELETE FROM manual_payment_approvals"))
    assert "append-only" in str(e.value).lower()
