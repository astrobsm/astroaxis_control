"""The end-of-day consumables record: what was used, and when it hits the ledger.

A DRAFT IS NOT A DEDUCTION
==========================
The whole point of the status column. A supervisor typing figures at six in
the evening has not yet changed anybody's stock; the record moves stock
exactly once, when it is posted, and the status says plainly which side of
that line it is on.

    draft      being filled in; nothing has moved
    submitted  finished, waiting for somebody to check it
    returned   sent back with a reason
    approved   checked, not yet posted
    posted     the stock movements exist
    reversed   posted and then undone, both halves kept

POSTING IS IDEMPOTENT, BY THE DATABASE
======================================
`posting_reference` is UNIQUE. A double-clicked button, a retried request, a
browser refresh and a synchronisation retry all try to claim the same
reference, and exactly one of them wins. The others find the record already
posted and do nothing.

That is a stronger guarantee than checking the status first and then
writing, which has a window between the check and the write that two
requests can both pass through.

RECEIPTS ARE NOT RE-POSTED
==========================
A delivery that arrived during the day is already in `stock_movements` --
whoever received it put it there. The record SHOWS receipts so the day's
arithmetic is legible, and posts only consumption and damage. Posting
receipts again would add the same cartons twice.

This is why `receipts` has no column here: it is read from the ledger, not
stored. A stored copy would be a second version of a fact that already
exists, and the two would eventually disagree.

A PHYSICAL COUNT RAISES A DISCREPANCY, IT DOES NOT WIN
=====================================================
If the shelf says 74 and the arithmetic says 80, the difference is recorded
and left for somebody to explain. Silently setting the balance to 74 loses
the only evidence that six went missing.

ONE RECORD PER STORE PER DAY PER SHIFT
======================================
By partial unique index, excluding reversed records so a day can be redone
after a reversal. Two records for one day means the same consumption can be
posted twice by two people who each think they are the one doing it.
"""
from alembic import op

revision = 'h2023456789g'
down_revision = 'g2023456789f'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS consumption_records (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            record_number VARCHAR(64) UNIQUE NOT NULL,

            warehouse_id UUID NOT NULL REFERENCES warehouses(id),
            record_date DATE NOT NULL,
            shift VARCHAR(32),

            status VARCHAR(16) NOT NULL DEFAULT 'draft',

            -- Who filled it in, who checked it, who posted it. Three
            -- different questions, and conflating them is how an unchecked
            -- record ends up looking approved.
            recorded_by UUID REFERENCES users(id),
            recorded_by_name VARCHAR(255),
            submitted_at TIMESTAMPTZ,

            verified_by UUID REFERENCES users(id),
            verified_by_name VARCHAR(255),
            verified_at TIMESTAMPTZ,
            return_reason TEXT,

            posted_by UUID REFERENCES users(id),
            posted_by_name VARCHAR(255),
            posted_at TIMESTAMPTZ,

            -- The idempotency key. UNIQUE, so two requests racing to post
            -- the same record cannot both succeed.
            posting_reference VARCHAR(80) UNIQUE,

            reversed_at TIMESTAMPTZ,
            reversed_by UUID REFERENCES users(id),
            reversal_reason TEXT,

            remarks TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_consumption_status CHECK (status IN
                ('draft','submitted','returned','approved','posted',
                 'reversed')),
            -- Posted means the movements exist and the reference was claimed.
            CONSTRAINT ck_consumption_posted CHECK (
                status <> 'posted'
                OR (posted_at IS NOT NULL AND posting_reference IS NOT NULL)),
            CONSTRAINT ck_consumption_returned CHECK (
                status <> 'returned'
                OR (return_reason IS NOT NULL
                    AND length(trim(return_reason)) >= 3)),
            CONSTRAINT ck_consumption_reversed CHECK (
                reversed_at IS NULL
                OR (reversal_reason IS NOT NULL
                    AND length(trim(reversal_reason)) >= 5))
        )
    """)

    # One live record per store per day per shift. Reversed records are
    # excluded so a day can be redone after one is undone.
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_consumption_day
            ON consumption_records
               (warehouse_id, record_date, COALESCE(shift, ''))
         WHERE status <> 'reversed'
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_consumption_open "
               "ON consumption_records (record_date DESC) "
               "WHERE status IN ('draft','submitted','approved')")

    op.execute("""
        CREATE TABLE IF NOT EXISTS consumption_lines (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            record_id UUID NOT NULL
                REFERENCES consumption_records(id) ON DELETE CASCADE,
            raw_material_id UUID NOT NULL REFERENCES raw_materials(id),

            -- Snapshot of the ledger when the record was opened. Stored
            -- because it is a statement about a moment that has passed:
            -- recomputing it tomorrow would give a different answer and
            -- silently change what the record says happened.
            opening_balance NUMERIC(18,6) NOT NULL DEFAULT 0,

            quantity_consumed NUMERIC(18,6) NOT NULL DEFAULT 0,
            quantity_damaged NUMERIC(18,6) NOT NULL DEFAULT 0,
            damage_reason TEXT,

            -- Counted on the shelf, if anybody counted. NULL means nobody
            -- did, which is different from counting zero.
            physical_closing NUMERIC(18,6),
            discrepancy_reason TEXT,

            unit VARCHAR(50),
            remarks TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_line_quantities CHECK (
                quantity_consumed >= 0 AND quantity_damaged >= 0),
            CONSTRAINT ck_line_physical CHECK (
                physical_closing IS NULL OR physical_closing >= 0),
            -- Writing off stock destroys value with no counterparty.
            CONSTRAINT ck_line_damage_reason CHECK (
                quantity_damaged = 0
                OR (damage_reason IS NOT NULL
                    AND length(trim(damage_reason)) >= 3))
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_consumption_line_item
            ON consumption_lines (record_id, raw_material_id)
    """)

    # ---- the trail --------------------------------------------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS consumption_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            record_id UUID NOT NULL
                REFERENCES consumption_records(id) ON DELETE CASCADE,
            event VARCHAR(32) NOT NULL,
            from_status VARCHAR(16),
            to_status VARCHAR(16),
            detail TEXT,
            reason TEXT,
            actor_id UUID REFERENCES users(id),
            actor_name VARCHAR(255),
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT ck_consumption_event CHECK (event IN
                ('OPENED','SAVED','SUBMITTED','RETURNED','APPROVED','POSTED',
                 'REVERSED','DISCREPANCY_RAISED'))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_consumption_events_record "
               "ON consumption_events (record_id, created_at)")
    op.execute("""
        CREATE OR REPLACE FUNCTION trg_no_edit_consumption_events()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
              'consumption_events is append-only: it is the record of who counted, who checked and who posted';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS no_edit_consumption_events "
               "ON consumption_events")
    op.execute("""
        CREATE TRIGGER no_edit_consumption_events
            BEFORE UPDATE OR DELETE ON consumption_events
            FOR EACH ROW EXECUTE FUNCTION trg_no_edit_consumption_events()
    """)

    op.execute("""
        INSERT INTO app_settings (key, value, value_type, description)
        VALUES
          ('CONSUMPTION_REQUIRE_APPROVAL', 'true', 'BOOLEAN',
           'Require a second person to check an end-of-day record before it posts. Turning this off lets the supervisor post their own figures.'),
          ('CONSUMPTION_ALLOW_NEGATIVE', 'false', 'BOOLEAN',
           'Allow posting consumption that would take stock below zero. Off: the shortage is reported instead, because a negative balance is a sign the records are wrong, not a fact about the shelf.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM app_settings WHERE key IN "
               "('CONSUMPTION_REQUIRE_APPROVAL','CONSUMPTION_ALLOW_NEGATIVE')")
    op.execute("DROP TABLE IF EXISTS consumption_events CASCADE")
    op.execute("DROP TABLE IF EXISTS consumption_lines CASCADE")
    op.execute("DROP TABLE IF EXISTS consumption_records CASCADE")
    op.execute("DROP FUNCTION IF EXISTS trg_no_edit_consumption_events()")
