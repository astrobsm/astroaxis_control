"""What the QMS must hold, against what it actually holds.

THE GAP IS THE POINT
====================
`reg_documents` already controls documents properly -- numbering, versions, a
DRAFT to OBSOLETE lifecycle, signatures and an audit trail. It was empty, and
more importantly it could never have answered the question an inspection turns
on: not "what do we have" but "what are we missing".

So the required set is held separately and each requirement points at the
document that satisfies it. Readiness becomes a count rather than an opinion,
and every gap has a name and an owner instead of being discovered on the day.

THE ELEVEN SOPs ALREADY WRITTEN ARE LINKED, NOT COPIED
======================================================
They live in `sop_templates` with their forms and execution logs, and they go
on living there -- that is what makes them executable. A requirement can point
at a `sop_templates` row instead of a `reg_documents` row, so the master
document list shows all of it in one place without a second copy of anything
drifting out of step with the first.

NOTHING HERE WRITES A PROCEDURE
===============================
The requirements are seeded; their content is not. A procedure that does not
describe what the plant actually does is worse than an absent one, because
staff cannot follow it and an inspector reading it against the floor finds the
two disagree. The system makes the gap visible and gives somebody somewhere to
write; it does not pretend the writing is done.

Revision ID: o2023456789n
Revises: n2023456789m
"""
from alembic import op

revision = 'o2023456789n'
down_revision = 'n2023456789m'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS qms_requirements (
            code VARCHAR(32) PRIMARY KEY,
            section VARCHAR(16) NOT NULL,
            doc_type VARCHAR(16) NOT NULL,
            title VARCHAR(255) NOT NULL,
            why TEXT,

            -- What satisfies it. Exactly one of these, or neither while the
            -- requirement is still open.
            document_id TEXT REFERENCES reg_documents(id),
            sop_code VARCHAR(64),

            -- Set by a person when a requirement genuinely does not apply --
            -- an HVAC procedure in a plant with no HVAC, for instance. It
            -- needs a reason, because "not applicable" is the easiest way to
            -- make a gap disappear without closing it.
            not_applicable BOOLEAN NOT NULL DEFAULT FALSE,
            not_applicable_reason TEXT,

            owner VARCHAR(255),
            target_date DATE,
            notes TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_qms_req_one_source CHECK (
                document_id IS NULL OR sop_code IS NULL),
            CONSTRAINT ck_qms_req_na_has_reason CHECK (
                not_applicable = FALSE OR not_applicable_reason IS NOT NULL),
            -- Something cannot be both not applicable and satisfied.
            CONSTRAINT ck_qms_req_na_is_empty CHECK (
                not_applicable = FALSE
                OR (document_id IS NULL AND sop_code IS NULL))
        )
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_qms_requirements_section "
               "ON qms_requirements (section)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_qms_requirements_open "
               "ON qms_requirements (section) "
               "WHERE document_id IS NULL AND sop_code IS NULL "
               "AND NOT not_applicable")

    # Linking the same document to two requirements hides a gap behind a
    # document that was written for something else.
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_qms_requirement_document
            ON qms_requirements (document_id) WHERE document_id IS NOT NULL
    """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_qms_requirement_sop
            ON qms_requirements (sop_code) WHERE sop_code IS NOT NULL
    """)

    # A trail of who closed which gap and when. Append-only: a requirement
    # that was satisfied and then was not is a fact about the QMS, and
    # editing that away is exactly what an audit trail exists to prevent.
    op.execute("""
        CREATE TABLE IF NOT EXISTS qms_requirement_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            code VARCHAR(32) NOT NULL REFERENCES qms_requirements(code),
            event VARCHAR(32) NOT NULL,
            detail TEXT,
            actor VARCHAR(255),
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_qms_req_events_code "
               "ON qms_requirement_events (code, created_at DESC)")

    op.execute("""
        CREATE OR REPLACE FUNCTION qms_requirement_events_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'qms_requirement_events is append-only: record a new event';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS trg_qms_req_events_append_only "
               "ON qms_requirement_events")
    op.execute("""
        CREATE TRIGGER trg_qms_req_events_append_only
        BEFORE UPDATE OR DELETE ON qms_requirement_events
        FOR EACH ROW EXECUTE FUNCTION qms_requirement_events_append_only()
    """)

    # `reg_documents.doc_type` is free text, so the QMS kinds need no DDL --
    # but the review date is what turns a controlled document into a
    # controlled document, and nothing indexed it.
    op.execute("CREATE INDEX IF NOT EXISTS ix_reg_documents_review "
               "ON reg_documents (review_date) "
               "WHERE review_date IS NOT NULL AND obsoleted_at IS NULL")


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_reg_documents_review")
    op.execute("DROP TRIGGER IF EXISTS trg_qms_req_events_append_only "
               "ON qms_requirement_events")
    op.execute("DROP FUNCTION IF EXISTS qms_requirement_events_append_only()")
    op.execute("DROP TABLE IF EXISTS qms_requirement_events")
    op.execute("DROP TABLE IF EXISTS qms_requirements")
