"""Accepting an offer: the signature, the scan, and the clock.

WHAT THIS IS FOR
================
Accepting an offer was a button. It set `candidate_response = 'accepted'`
and a timestamp, and that was the whole record. The owner asked for an
acceptance that is worth having: the candidate reads the company policy,
signs, and either types their acceptance or uploads a scan of the letter
they signed by hand -- with the timing kept.

WHAT A SIGNATURE HAS TO CARRY TO BE WORTH ANYTHING
==================================================
Four things, and a row missing any of them proves less than it appears to:

  * WHAT was signed. `hiring_outcomes.letter_body` holds the letter as it
    was sent, but an acceptance that merely points at it would be unable
    to show the letter had not changed since. So the acceptance stores a
    DIGEST of the letter text it was given against. If the two ever
    disagree, the record says so instead of hiding it.
  * THE WORDS IT WAS GIVEN UNDER. A typed name with no declaration above
    it is a name, not an agreement. `declaration` stores the exact text
    shown, the way policy_acknowledgements already does.
  * WHICH POLICY WAS IN FORCE. Captured as values -- codes, versions and a
    digest -- not as a join, because this row must still mean something
    after the handbook is revised. An EMPTY list is a real answer, and the
    honest one while no policy is active: it records that nothing was
    shown rather than implying something was.
  * WHEN. See below.

WHY THE TIMES ARE NAMED "ON SCREEN" AND NOT "READING"
=====================================================
The timing comes from the candidate's own browser. It is evidence of how
long a policy was on their screen, which is not the same as evidence that
they read it, and a column called `read_seconds` would quietly become the
latter in somebody's mind. So it is `seconds_on_screen`, and the screens
that show it say the same thing in words. Nothing here can prove reading,
and a record that claims to is worse than one that does not.

WHY A SCAN AND A TYPED NAME ARE BOTH KEPT, AND WHICH ONE BINDS
==============================================================
The typed name under the declaration is the signature: that is the form an
electronic signature takes in this system already, and it is the one the
database requires. A drawn signature and a photographed wet-ink letter are
supporting evidence -- they are what a person reaches for when they want to
see a signature rather than read about one -- and either may be absent.
Making the drawing the binding article would mean an acceptance could fail
because somebody had a trackpad.

WHY THE TABLE IS APPEND-ONLY
============================
An acceptance is a thing that happened at a time. Editing one is rewriting
it. The trigger refuses UPDATE and DELETE, the same way recruitment_events
and policy_acknowledgements already do -- which is how the audit UPDATE I
tried to run against the trail earlier today got refused, correctly.

A CORRECTION IS THEREFORE A SECOND ROW
======================================
`supersedes` points at the row being corrected and `superseded_at` is set
on nothing -- it cannot be, the table is append-only. The newest row for an
outcome is the live one, and the older ones stay readable, which is what
makes "who changed this, and when" answerable at all.
"""
from alembic import op
import sqlalchemy as sa

revision = 'c7023456789h'
down_revision = 'c6023456789g'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS offer_acceptances (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            outcome_id      UUID NOT NULL REFERENCES hiring_outcomes(id)
                                ON DELETE CASCADE,
            application_id  UUID NOT NULL REFERENCES job_applications(id)
                                ON DELETE CASCADE,

            -- accepted | declined. A decline is recorded with the same
            -- care as an acceptance: it is equally a decision somebody
            -- may later be asked about.
            response        TEXT NOT NULL,
            response_note   TEXT,

            -- The letter this was signed against, by content. If
            -- hiring_outcomes.letter_body is ever rewritten, this digest
            -- stops matching and the record shows it.
            letter_ref      TEXT,
            letter_digest   TEXT NOT NULL,

            -- The signature. typed_name is what binds; declaration is the
            -- text it was given under. Neither may be null.
            typed_name      TEXT NOT NULL,
            declaration     TEXT NOT NULL,

            -- Supporting evidence, both optional.
            -- A signature drawn with a finger or a mouse, as a PNG on disk.
            drawn_path      TEXT,
            drawn_sha256    TEXT,
            -- A photograph or scan of the letter signed by hand.
            scan_filename   TEXT,
            scan_path       TEXT,
            scan_content_type TEXT,
            scan_size_bytes BIGINT,
            scan_sha256     TEXT,

            -- What policy was in force, as values. An empty array means no
            -- policy was active and none was shown, which is a fact about
            -- the company at that moment, not a gap in the record.
            policy_versions JSONB NOT NULL DEFAULT '[]'::jsonb,
            policy_digest   TEXT,
            policies_shown  INTEGER NOT NULL DEFAULT 0,
            policies_read   INTEGER NOT NULL DEFAULT 0,
            policy_seconds_on_screen INTEGER NOT NULL DEFAULT 0,

            -- The clock. letter_first_opened_at is when the candidate first
            -- loaded the letter; signed_at is when they signed.
            letter_first_opened_at TIMESTAMPTZ,
            letter_seconds_on_screen INTEGER NOT NULL DEFAULT 0,
            signed_at       TIMESTAMPTZ NOT NULL DEFAULT now(),

            -- Where from. Same shape as every other signed thing here.
            signed_ip       TEXT,
            signed_lat      DOUBLE PRECISION,
            signed_lng      DOUBLE PRECISION,
            signed_gps_status TEXT,
            user_agent      TEXT,

            -- A correction is a new row pointing at the old one; see the
            -- module docstring.
            supersedes      UUID REFERENCES offer_acceptances(id),

            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),

            CONSTRAINT ck_offer_acceptance_response
                CHECK (response IN ('accepted', 'declined')),
            CONSTRAINT ck_offer_acceptance_typed_name
                CHECK (btrim(typed_name) <> ''),
            CONSTRAINT ck_offer_acceptance_declaration
                CHECK (btrim(declaration) <> '')
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_offer_acceptances_outcome"
        " ON offer_acceptances (outcome_id, created_at DESC)"))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_offer_acceptances_application"
        " ON offer_acceptances (application_id, created_at DESC)"))

    # ------------------------------------------------- per-policy timing
    # One row per candidate per policy, accumulating. UNIQUE so a candidate
    # who opens a policy four times has one row with the total, rather than
    # four rows somebody has to know to add up.
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS offer_policy_reads (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            application_id  UUID NOT NULL REFERENCES job_applications(id)
                                ON DELETE CASCADE,
            policy_id       UUID REFERENCES policy_documents(id)
                                ON DELETE SET NULL,
            -- Captured as values as well, so the row survives the policy
            -- being revised or withdrawn.
            policy_code     TEXT NOT NULL,
            policy_title    TEXT,
            policy_version  TEXT,

            first_opened_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_opened_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            opens           INTEGER NOT NULL DEFAULT 1,
            -- Time the policy was on the candidate's screen, reported by
            -- their browser. NOT evidence of reading -- see the docstring.
            seconds_on_screen INTEGER NOT NULL DEFAULT 0,
            -- They ticked "I have read this". Their claim, recorded as
            -- theirs, which is all a tick can ever be.
            confirmed_at    TIMESTAMPTZ,

            CONSTRAINT uq_offer_policy_read
                UNIQUE (application_id, policy_code),
            CONSTRAINT ck_offer_policy_seconds
                CHECK (seconds_on_screen >= 0)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_offer_policy_reads_application"
        " ON offer_policy_reads (application_id)"))

    # ------------------------------------------- the letter, and its clock
    conn.execute(sa.text(
        "ALTER TABLE hiring_outcomes"
        " ADD COLUMN IF NOT EXISTS letter_first_opened_at TIMESTAMPTZ"))
    conn.execute(sa.text(
        "ALTER TABLE hiring_outcomes"
        " ADD COLUMN IF NOT EXISTS letter_opened_count INTEGER"
        " NOT NULL DEFAULT 0"))
    # Set when an acceptance row is written, so the desk can find offers
    # answered through the new path without a join.
    conn.execute(sa.text(
        "ALTER TABLE hiring_outcomes"
        " ADD COLUMN IF NOT EXISTS acceptance_id UUID"
        " REFERENCES offer_acceptances(id)"))

    # ---------------------------------------------------- append-only
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION offer_acceptances_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'offer_acceptances is append-only: % is not allowed on it. '
                'Record a correcting acceptance that supersedes this one.',
                TG_OP;
        END;
        $$ LANGUAGE plpgsql;
    """))
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_offer_acceptances_append_only"
        " ON offer_acceptances"))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_offer_acceptances_append_only
        BEFORE UPDATE OR DELETE ON offer_acceptances
        FOR EACH ROW EXECUTE FUNCTION offer_acceptances_append_only();
    """))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_offer_acceptances_append_only"
        " ON offer_acceptances"))
    conn.execute(sa.text(
        "DROP FUNCTION IF EXISTS offer_acceptances_append_only()"))
    conn.execute(sa.text(
        "ALTER TABLE hiring_outcomes DROP COLUMN IF EXISTS acceptance_id"))
    conn.execute(sa.text(
        "ALTER TABLE hiring_outcomes"
        " DROP COLUMN IF EXISTS letter_opened_count"))
    conn.execute(sa.text(
        "ALTER TABLE hiring_outcomes"
        " DROP COLUMN IF EXISTS letter_first_opened_at"))
    conn.execute(sa.text("DROP TABLE IF EXISTS offer_policy_reads"))
    conn.execute(sa.text("DROP TABLE IF EXISTS offer_acceptances"))
