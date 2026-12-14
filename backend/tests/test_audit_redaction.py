"""What the audit trail hides, and what it must not hide.

WHY THIS IS TESTED AGAINST A REAL POSTGRES
==========================================
The rule lives in a PL/pgSQL trigger and is a POSIX regular expression
evaluated by Postgres. Re-implementing it in Python to test it would test
the copy, and the two dialects disagree often enough for that to be worth
nothing. So the SQL shipped by the migration is loaded here and run.

WHAT WENT WRONG, AND WHY IT MATTERS MORE THAN IT SOUNDS
=======================================================
The original rule matched column NAMES as substrings:

    (pass|secret|token|pin|hash|salt|key|otp|credential)

"key" fires on `module_key`, "pass" on `pass_mark` and `passed`, "pin" on
`pinned` and on `shipping_cost`. The trail therefore recorded that somebody
had been granted a module but never which one, that a pass mark had moved
but not from what to what, and that a candidate's `passed` flag had changed
but not in which direction.

Those are not cosmetic losses. An exam pass mark quietly lowered, or a test
result flipped, left a row reading `[redacted]` -- the audit trail hid
exactly the change somebody would want it to catch.

The test below pins both halves: the credential columns stay hidden, and
the business columns stop being hidden. Both directions matter. A change
that un-redacted a token to fix `module_key` would be far worse than the
bug it fixed.
"""
from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[1]
MIGRATION = (BACKEND / "alembic" / "versions"
             / "c4023456789e_audit_redaction.py")

# One probe column per question worth asking. The left half are credentials
# and must never reach the trail; the right half are ordinary business
# columns that the old rule swallowed.
SECRET_COLUMNS = [
    "hashed_password", "password_hash", "passcode_hash", "two_factor_secret",
    "clock_pin", "pension_pin", "pin_hash", "token", "token_sha256",
    "candidate_token_lookup", "salt", "sms_api_key", "smtp_password",
    "encrypted_radius_secret",
]
VISIBLE_COLUMNS = [
    "module_key", "pass_mark", "passed", "exam_passed", "pinned",
    "shipping_cost", "idempotency_key", "item_key", "run_key", "storage_key",
    "opportunity_key", "content_hash", "secret_ok", "password_min_length",
    "password_require_special",
]


def _migration_sql() -> str:
    """The upgrade SQL exactly as the migration will run it."""
    spec = importlib.util.spec_from_file_location("audit_redaction", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._FUNCTION % {"decls": module.NEW_DECLS,
                               "test": module.NEW_TEST}


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def trail():
    """A probe table wired to the real trigger, and its recorded changes."""
    engine = create_async_engine(TEST_DB, future=True)
    columns = ", ".join(f"{c} TEXT" for c in SECRET_COLUMNS + VISIBLE_COLUMNS)
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS record_changes (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                seq BIGSERIAL,
                request_id UUID,
                occurred_at TIMESTAMPTZ DEFAULT now(),
                table_name TEXT, record_id TEXT, operation TEXT,
                changed JSONB, user_id UUID, user_name TEXT,
                ip_address TEXT, gps_lat DOUBLE PRECISION,
                gps_lng DOUBLE PRECISION, source TEXT)
        """))
        await conn.execute(text("DROP TABLE IF EXISTS audit_probe CASCADE"))
        await conn.execute(text(
            f"CREATE TABLE audit_probe (id UUID PRIMARY KEY, {columns})"))
        await conn.execute(text(_migration_sql()))
        await conn.execute(text("""
            CREATE TRIGGER trg_audit_probe
            AFTER INSERT OR UPDATE OR DELETE ON audit_probe
            FOR EACH ROW EXECUTE FUNCTION audit_row_change()
        """))

    row_id = uuid.uuid4()
    names = SECRET_COLUMNS + VISIBLE_COLUMNS
    async with engine.begin() as conn:
        await conn.execute(
            text(f"INSERT INTO audit_probe (id, {', '.join(names)}) VALUES "
                 f"(:id, {', '.join(':' + n for n in names)})"),
            {"id": str(row_id), **{n: f"value-of-{n}" for n in names}})
        changed = (await conn.execute(text(
            "SELECT changed FROM record_changes"
            " WHERE table_name = 'audit_probe' AND record_id = :r"),
            {"r": str(row_id)})).scalar_one()

    yield changed

    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS audit_probe CASCADE"))
    await engine.dispose()


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("column", SECRET_COLUMNS)
async def test_a_credential_never_reaches_the_trail(trail, column):
    assert trail[column]["to"] == "[redacted]", (
        f"{column} reached the audit trail in the clear. More people can "
        "read an audit log than can read the table it audits.")


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("column", VISIBLE_COLUMNS)
async def test_an_ordinary_column_is_recorded_as_it_is(trail, column):
    assert trail[column]["to"] == f"value-of-{column}", (
        f"{column} was redacted. It holds no credential, and hiding it "
        "removes the one fact the trail exists to record.")


@pytest.mark.asyncio(loop_scope="module")
async def test_the_two_changes_that_prompted_this(trail):
    """Named explicitly, because these are the ones that were reported."""
    # Which module was granted -- previously "[redacted]" on every grant.
    assert trail["module_key"]["to"] == "value-of-module_key"
    # Whether somebody passed, and the mark they had to beat.
    assert trail["passed"]["to"] == "value-of-passed"
    assert trail["pass_mark"]["to"] == "value-of-pass_mark"


@pytest.mark.asyncio(loop_scope="module")
async def test_password_policy_is_visible_because_changing_it_is_a_security_change(trail):
    """`password_min_length` is not a password.

    Somebody reducing it from twelve to four is making the system weaker,
    and that is a reason to show the change rather than hide it.
    """
    assert trail["password_min_length"]["to"] == "value-of-password_min_length"
    assert trail["password_require_special"]["to"] \
        == "value-of-password_require_special"
    # But an actual stored password is still gone.
    assert trail["hashed_password"]["to"] == "[redacted]"
