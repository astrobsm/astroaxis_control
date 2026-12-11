"""Company calendar, stage 3: one log per event, and action items that can be found.

WHY THIS IS A MIGRATION AT ALL
==============================
Stage 1 created every table stage 3 needs. Two things were missing from them,
and both are the kind of gap that only shows up once people are using the
screen.

ONE SUBMITTED LOG PER EVENT
---------------------------
`calendar_event_logs` had no uniqueness on `event_id`. The table is
append-only -- a trigger refuses DELETE and refuses any UPDATE that touches
anything but the approval columns -- so a second submission could not
overwrite the first. It would sit beside it. The drawer would show the newer
one, the older one would still be there, and "the minutes say 9 attended, the
calendar says 14" would be unanswerable because both are true records of
something somebody typed.

So the constraint goes in the database rather than in a check in the service:
a service check is one `if` away from being skipped by the next caller, and
this one is worth refusing at the point of storage. The draft table already
had `UNIQUE (event_id, logged_by)`, which is the right shape there -- two
people may each keep their own draft -- and exactly the wrong shape for the
submitted record, of which there is one.

ACTION ITEMS BY OWNER
---------------------
Action items are read one way in practice: "what is open and assigned to me,
soonest first". There was no index for it, so every dashboard load was a
sequential scan of the whole table. It is a small table today and will not
stay one -- a year of board meetings and quality reviews is the point of it.

WHAT THIS MIGRATION DOES NOT DO
===============================
It does not add an `overdue_log` writer. The status column already accepts
that value, and nothing writes it, because writing it would need something to
run on a timetable and this application has no scheduler. Whether a log is
overdue is computed from the event's own date whenever a screen asks. A stored
flag would be whatever it was when it was last written, which is worse than
no flag at all.
"""
from alembic import op
import sqlalchemy as sa

revision = 'c2023456789c'
down_revision = 'c1023456789b'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    # One submitted log per event. Created as an index rather than a table
    # constraint so IF NOT EXISTS applies: this must be safe to re-run.
    conn.execute(sa.text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_calendar_log_event
            ON calendar_event_logs (event_id)
    """))

    # "What is open and assigned to me, soonest first."
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_calendar_action_owner_open
            ON calendar_action_items (owner_user_id, due_on)
         WHERE status = 'open'
    """))
    # The same question asked by role, for an item whose owner is a role
    # nobody holds yet -- which is the common case until the Roles screen has
    # been filled in.
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_calendar_action_role_open
            ON calendar_action_items (owner_role, due_on)
         WHERE status = 'open'
    """))
    # And the drawer's own question: what came out of this event.
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_calendar_action_event
            ON calendar_action_items (event_id)
    """))


def downgrade():
    conn = op.get_bind()
    for name in ("ux_calendar_log_event",
                 "ix_calendar_action_owner_open",
                 "ix_calendar_action_role_open",
                 "ix_calendar_action_event"):
        conn.execute(sa.text(f"DROP INDEX IF EXISTS {name}"))
