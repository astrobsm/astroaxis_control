"""A secret the person chooses, on top of the staff code they already have.

WHY THE STAFF CODE IS NOT ENOUGH ON ITS OWN
===========================================
`staff.clock_pin` is four digits, unique across all staff, and typed into
the attendance screen in front of whoever is standing there. It identifies
a person perfectly well. It does not AUTHORISE anything, because anybody
who has watched somebody clock in knows it.

So the handover keeps asking for the staff code -- that is the person
saying who they are -- and now also asks for a six-digit PIN that only
they know. One is identity, the other is consent, and a screen that
releases goods needs both.

WHAT IS STORED
==============
The hash, never the PIN. bcrypt at the same work factor as the account
passwords: a six-digit PIN is only a million possibilities, so a fast hash
would fall to anybody who ever got a copy of this table. bcrypt makes each
guess cost about a quarter of a second, and the lockout below makes online
guessing pointless long before that matters.

KEYED ON THE STAFF MEMBER, NOT THE LOGIN
========================================
Not every member of staff has a user account -- `users.staff_id` is
nullable and the handover screen already works for people who have never
logged in. Keying the PIN to the login would quietly take the handover
away from them. It is keyed to the staff row, which every person in a
handover has; a user account sets the PIN for the staff row it is linked
to.
"""
from alembic import op
import sqlalchemy as sa

revision = 'y2023456789x'
down_revision = 'x2023456789w'
branch_labels = None
depends_on = None


PINS = """
CREATE TABLE IF NOT EXISTS staff_transaction_pins (
    staff_id        UUID PRIMARY KEY REFERENCES staff(id) ON DELETE CASCADE,
    pin_hash        TEXT NOT NULL,

    -- Who put it there. A PIN the person chose and a PIN an admin set for
    -- them are different things, and only one of them is a secret.
    set_by          UUID,
    set_by_name     TEXT,
    set_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- True when an admin set it: the person is made to change it the first
    -- time they use it, because somebody else knows this one.
    must_change     BOOLEAN NOT NULL DEFAULT FALSE,

    last_used_at    TIMESTAMPTZ,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TIMESTAMPTZ
)
"""

# Every use, every refusal, every reset -- with where and when, like the
# rest of the dispatch chain. A PIN that authorises goods leaving the
# building has to leave a trail that is worth reading afterwards.
EVENTS = """
CREATE TABLE IF NOT EXISTS transaction_pin_events (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    seq         BIGSERIAL,
    staff_id    UUID,
    staff_name  TEXT,

    -- set | changed | reset | verified | refused | locked | unlocked
    event       TEXT NOT NULL,
    -- what it was being used for: 'handover', 'delivery-override', ...
    purpose     TEXT,
    detail      JSONB,

    actor_id    UUID,
    actor_name  TEXT,

    lat         DOUBLE PRECISION,
    lng         DOUBLE PRECISION,
    gps_status  TEXT,
    accuracy_m  DOUBLE PRECISION,
    ip          TEXT,

    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
)
"""

INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_pin_events_staff "
    "ON transaction_pin_events (staff_id, seq DESC)",
    "CREATE INDEX IF NOT EXISTS ix_pin_events_refused "
    "ON transaction_pin_events (created_at DESC) WHERE event = 'refused'",
]

APPEND_ONLY = """
CREATE OR REPLACE FUNCTION transaction_pin_events_append_only()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION
        'transaction_pin_events is append-only. % was refused.', TG_OP;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade():
    conn = op.get_bind()
    conn.execute(sa.text(PINS))
    conn.execute(sa.text(EVENTS))
    for ddl in INDEXES:
        conn.execute(sa.text(ddl))
    conn.execute(sa.text(APPEND_ONLY))
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_pin_events_append_only "
        "ON transaction_pin_events"))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_pin_events_append_only
        BEFORE UPDATE OR DELETE ON transaction_pin_events
        FOR EACH ROW EXECUTE FUNCTION transaction_pin_events_append_only()
    """))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_pin_events_append_only "
        "ON transaction_pin_events"))
    conn.execute(sa.text(
        "DROP FUNCTION IF EXISTS transaction_pin_events_append_only()"))
    conn.execute(sa.text("DROP TABLE IF EXISTS transaction_pin_events"))
    conn.execute(sa.text("DROP TABLE IF EXISTS staff_transaction_pins"))
