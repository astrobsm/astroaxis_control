"""Duties given out, and requests sent up.

TWO DIRECTIONS, ONE TABLE
=========================
A task flows DOWN: the admin creates it and assigns somebody.
A request flows UP: a member of staff raises it and the admin picks it up,
does it, or assigns it to somebody else.

They are the same object at different moments -- an assigned request IS a
task -- so forcing them into two tables would mean copying a request into a
task and then keeping two records of one piece of work in step. `origin`
says which way it started; everything else is shared.

WHY A SEPARATE UPDATE TABLE
===========================
A task's story is not its current state. "Who did what, when, and what did
they say about it" is a sequence, and squeezing it into `notes` on the task
loses every entry but the last. Updates are append-only: an excuse written
on Monday cannot be edited on Friday once the work is late.

ATTACHMENTS BELONG TO AN UPDATE, NOT TO A TASK
==============================================
A photograph is evidence OF something somebody said. Hanging files off the
task loses which report they belonged to, which is most of what makes a
photo worth keeping.

Revision ID: w2023456789v
Revises: v2023456789u
"""
from alembic import op
import sqlalchemy as sa

revision = 'w2023456789v'
down_revision = 'v2023456789u'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS work_items (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ref           TEXT UNIQUE,

            -- 'task'    assigned downward by a manager
            -- 'request' raised upward by a member of staff
            origin        TEXT NOT NULL DEFAULT 'task',

            title         TEXT NOT NULL,
            details       TEXT,
            -- low | normal | high | urgent
            priority      TEXT NOT NULL DEFAULT 'normal',
            category      TEXT,

            -- open | in_progress | blocked | done | cancelled
            status        TEXT NOT NULL DEFAULT 'open',

            -- A request starts with nobody assigned. That is the whole point
            -- of the admin's queue: unassigned work is the work that needs a
            -- decision.
            assigned_to   UUID,
            assigned_to_name TEXT,
            assigned_by   UUID,
            assigned_by_name TEXT,
            assigned_at   TIMESTAMPTZ,

            raised_by     UUID,
            raised_by_name TEXT,

            due_at        TIMESTAMPTZ,
            started_at    TIMESTAMPTZ,
            completed_at  TIMESTAMPTZ,
            completion_note TEXT,
            closed_by     UUID,
            closed_by_name TEXT,

            created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_work_origin CHECK (origin IN ('task','request')),
            CONSTRAINT ck_work_status CHECK (status IN
                ('open','in_progress','blocked','done','cancelled')),
            CONSTRAINT ck_work_priority CHECK (priority IN
                ('low','normal','high','urgent')),
            -- Finished work says when it finished. Without this a task can
            -- read 'done' with no date and nobody can measure anything.
            CONSTRAINT ck_work_done_has_a_date CHECK (
                status <> 'done' OR completed_at IS NOT NULL)
        )
    """))
    for ddl in (
        "CREATE INDEX IF NOT EXISTS ix_work_assigned "
        "ON work_items (assigned_to, status, due_at)",
        "CREATE INDEX IF NOT EXISTS ix_work_status "
        "ON work_items (status, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS ix_work_raised "
        "ON work_items (raised_by, created_at DESC)",
        # The admin's queue: requests nobody has been given yet.
        "CREATE INDEX IF NOT EXISTS ix_work_unassigned ON work_items "
        "(created_at DESC) WHERE assigned_to IS NULL AND status = 'open'",
    ):
        conn.execute(sa.text(ddl))

    # ---- the story, append-only -----------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS work_updates (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            seq         BIGSERIAL,
            work_item_id UUID NOT NULL REFERENCES work_items(id)
                         ON DELETE CASCADE,
            -- comment | progress | blocked | reassigned | completed
            -- | reopened | status
            kind        TEXT NOT NULL DEFAULT 'comment',
            body        TEXT,
            percent     INTEGER,

            author_id   UUID,
            author_name TEXT,
            author_role TEXT,

            -- Where the person was when they reported it. A "done" filed
            -- from the other side of town is worth seeing.
            lat         DOUBLE PRECISION,
            lng         DOUBLE PRECISION,
            gps_status  TEXT,

            created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            CONSTRAINT ck_update_percent CHECK (
                percent IS NULL OR (percent >= 0 AND percent <= 100))
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_wupdates_item "
        "ON work_updates (work_item_id, seq)"))

    # ---- evidence --------------------------------------------------------
    # Stored on disk, not in the database: a photograph from a phone is a
    # couple of megabytes, and a few hundred of them in a table turns every
    # backup and every restore into an ordeal.
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS work_attachments (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            work_item_id  UUID NOT NULL REFERENCES work_items(id)
                          ON DELETE CASCADE,
            work_update_id UUID REFERENCES work_updates(id) ON DELETE CASCADE,
            filename      TEXT NOT NULL,
            stored_path   TEXT NOT NULL,
            content_type  TEXT,
            size_bytes    BIGINT,
            -- So the same photo uploaded twice is visible as the same photo.
            sha256        TEXT,
            uploaded_by   UUID,
            uploaded_by_name TEXT,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_wattach_item "
        "ON work_attachments (work_item_id, created_at)"))

    # An update is somebody's account of what happened at a moment. Editing
    # it afterwards is rewriting the record, so the database refuses.
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION work_updates_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'work_updates is append-only. % was refused.', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
    """))
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_wupdates_append_only ON work_updates"))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_wupdates_append_only
        BEFORE UPDATE OR DELETE ON work_updates
        FOR EACH ROW EXECUTE FUNCTION work_updates_append_only()
    """))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_wupdates_append_only ON work_updates"))
    conn.execute(sa.text("DROP FUNCTION IF EXISTS work_updates_append_only()"))
    for t in ("work_attachments", "work_updates", "work_items"):
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {t} CASCADE"))
