"""Hiring, from the advert to the signed handbook.

WHAT THIS MODULE IS FOR
=======================
One vacancy, followed all the way: advertised, applied to through a link,
screened, tested, interviewed, scored, decided, offered, and -- only then --
onboarded against a policy the new employee has read, been examined on, and
signed. Every one of those steps already happens at Bonnesante. None of them
currently leaves a record that survives the person who ran it.

WHY THE LINK IS THE CREDENTIAL
==============================
An applicant has no account and must never be given one. A candidate sitting
a test has no account either, and neither does somebody reading the handbook
the week before they resume. So each of those three audiences gets a long
random token in a URL, and the token IS the credential -- the same decision
already taken for `delivery_codes`, `distributor_portal_links` and meeting
guest links.

Only a fingerprint of each token is stored (`*_token_lookup`), so a dump of
this schema does not hand over working links. The fingerprint is an HMAC under
a company-wide pepper, which is what lets it carry a unique index -- a salted
per-row hash cannot be searched BY the token, and searching by the token is
the only thing the holder's own URL can do.

WHY THE ANSWERS LIVE IN THE SAME TABLE AS THE QUESTIONS
=======================================================
`interview_questions` holds the question, its options, the correct option, the
model answer and the marking guide in one row. Splitting the answers into a
separate table would LOOK safer and would not be: two tables mean two places
to remember to filter, and the candidate-facing route would eventually join
the wrong one. Instead the confidentiality is enforced where it can be read
and tested -- every candidate-facing query names its columns, none of them
names an answer column, and a test asserts that for every such route.

WHY SCORES ARE PER INTERVIEWER PER QUESTION
===========================================
`oral_scores` is one row for one interviewer's mark on one question. A single
total per candidate cannot show that one panellist scored every applicant from
one town highly, and that is precisely the thing a hiring process is accused of
and needs to be able to answer.

WHY THE TRAIL CANNOT BE EDITED
==============================
`recruitment_events` refuses UPDATE and DELETE by trigger. A rejected
applicant who believes the process was unfair is the reader this table exists
for, and a trail that can be tidied afterwards tells them nothing.

Revision ID: a7023456789z
Revises: z2023456789y
"""
from alembic import op
import sqlalchemy as sa

revision = 'a7023456789z'
down_revision = 'z2023456789y'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    # ---------------------------------------------------------------- advert
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS job_openings (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ref             TEXT UNIQUE NOT NULL,
            title           TEXT NOT NULL,

            -- The words the owner used when asking for this module: "the
            -- category of staff needed". It drives which question bank is
            -- generated, so it is a constrained vocabulary, not free text.
            staff_category  TEXT NOT NULL,
            department      TEXT,
            location        TEXT,
            employment_type TEXT NOT NULL DEFAULT 'full_time',
            positions       INTEGER NOT NULL DEFAULT 1,
            reports_to      TEXT,
            grade           TEXT,

            summary         TEXT,
            responsibilities TEXT,
            requirements    TEXT,
            remuneration    TEXT,

            -- The requirements again, as values a machine can compare
            -- against. The prose above is for the applicant; this is what
            -- the screen actually uses, so that a candidate marked down can
            -- be shown the specific threshold they missed rather than a
            -- paragraph somebody has to interpret.
            -- {"min_years": 2, "min_qualification": "bsc",
            --  "licence_required": false, "salary_ceiling": 250000,
            --  "keywords": ["gmp", "batch record"]}
            screen_criteria JSONB,

            opens_on        DATE,
            closes_on       DATE,

            -- draft | open | closed | filled | cancelled
            status          TEXT NOT NULL DEFAULT 'draft',

            -- How the three stages combine into one comparable number.
            -- Stored per opening because a driver is not weighted like a
            -- quality officer, and a single company-wide weighting would
            -- quietly make one of them wrong.
            screen_weight   NUMERIC(5,2) NOT NULL DEFAULT 20,
            written_weight  NUMERIC(5,2) NOT NULL DEFAULT 30,
            oral_weight     NUMERIC(5,2) NOT NULL DEFAULT 50,
            pass_mark       NUMERIC(5,2) NOT NULL DEFAULT 50,

            -- The public application link. Fingerprint only.
            apply_token_lookup TEXT UNIQUE,
            apply_opened_count INTEGER NOT NULL DEFAULT 0,
            share_message   TEXT,

            created_by      UUID REFERENCES users(id),
            created_by_name TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            published_at    TIMESTAMPTZ,
            closed_at       TIMESTAMPTZ,
            closed_reason   TEXT
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_job_openings_status "
        "ON job_openings (status, closes_on)"))

    # ----------------------------------------------------------- application
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS job_applications (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ref             TEXT UNIQUE NOT NULL,
            opening_id      UUID NOT NULL REFERENCES job_openings(id)
                                ON DELETE CASCADE,

            full_name       TEXT NOT NULL,
            email           TEXT,
            phone           TEXT NOT NULL,
            gender          TEXT,
            date_of_birth   DATE,
            address         TEXT,
            state_of_origin TEXT,

            highest_qualification TEXT,
            course_of_study TEXT,
            institution     TEXT,
            graduation_year INTEGER,
            years_experience NUMERIC(5,2),
            current_employer TEXT,
            -- NOT `current_role`: that is a reserved word in
            -- PostgreSQL (a built-in function), and an unquoted
            -- column of that name is a syntax error.
            current_position TEXT,
            expected_salary NUMERIC(14,2),
            nysc_status     TEXT,
            has_licence     BOOLEAN NOT NULL DEFAULT FALSE,
            cover_note      TEXT,

            cv_path         TEXT,
            cv_name         TEXT,
            cv_bytes        INTEGER,

            -- link | walk_in | referral | headhunted
            source          TEXT NOT NULL DEFAULT 'link',
            referred_by     TEXT,

            -- received | screened | shortlisted | rejected | invited
            -- | tested | interviewed | offered | accepted | declined
            -- | hired | withdrawn
            status          TEXT NOT NULL DEFAULT 'received',

            -- What the screen concluded, and on what basis. `screen_flags`
            -- keeps the individual checks so a reviewer can disagree with one
            -- of them instead of with a bare number.
            screen_score    NUMERIC(6,2),
            screen_flags    JSONB,
            screen_notes    TEXT,
            screened_at     TIMESTAMPTZ,
            screened_by     UUID REFERENCES users(id),

            rejected_reason TEXT,

            -- The candidate's own link: test, outcome, offer, acceptance.
            candidate_token_lookup TEXT UNIQUE,

            submitted_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
            submitted_ip    TEXT,
            submitted_lat   DOUBLE PRECISION,
            submitted_lng   DOUBLE PRECISION,
            submitted_gps_status TEXT,
            submitted_accuracy_m NUMERIC(10,2),

            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_job_applications_opening "
        "ON job_applications (opening_id, status)"))
    # One person, one application per opening. Enforced on the email where
    # there is one, because that is what an applicant reuses when they press
    # submit twice on a slow connection -- and on the phone number always,
    # because at this factory the phone is the identifier that is never blank.
    conn.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_job_applications_email "
        "ON job_applications (opening_id, lower(email)) "
        "WHERE email IS NOT NULL AND email <> ''"))
    conn.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_job_applications_phone "
        "ON job_applications (opening_id, "
        "regexp_replace(phone, '[^0-9]', '', 'g')) "
        "WHERE phone IS NOT NULL AND phone <> ''"))

    # ------------------------------------------------------------ invitation
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS interview_invitations (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            application_id  UUID NOT NULL REFERENCES job_applications(id)
                                ON DELETE CASCADE,
            -- written | oral | panel | practical
            stage           TEXT NOT NULL DEFAULT 'oral',
            scheduled_for   TIMESTAMPTZ,
            duration_minutes INTEGER,
            -- in_person | video | phone
            mode            TEXT NOT NULL DEFAULT 'in_person',
            venue           TEXT,
            instructions    TEXT,
            panel           JSONB,

            -- draft | sent | confirmed | attended | absent | cancelled
            status          TEXT NOT NULL DEFAULT 'draft',
            message_body    TEXT,
            sent_at         TIMESTAMPTZ,
            sent_via        TEXT,
            send_error      TEXT,
            confirmed_at    TIMESTAMPTZ,
            attended_at     TIMESTAMPTZ,

            created_by      UUID REFERENCES users(id),
            created_by_name TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_invitations_application "
        "ON interview_invitations (application_id, stage)"))

    # -------------------------------------------------------- question banks
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS question_banks (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            -- NULL for the policy handbook exam, which belongs to no vacancy
            opening_id      UUID REFERENCES job_openings(id) ON DELETE CASCADE,
            -- written_mcq | oral | policy_mcq
            stage           TEXT NOT NULL,
            title           TEXT NOT NULL,
            instructions    TEXT,
            duration_minutes INTEGER NOT NULL DEFAULT 30,
            pass_mark       NUMERIC(5,2) NOT NULL DEFAULT 50,
            -- generated | manual | mixed
            origin          TEXT NOT NULL DEFAULT 'generated',
            -- draft | published | retired
            status          TEXT NOT NULL DEFAULT 'draft',
            -- How many questions to serve a candidate out of the bank. A
            -- bank larger than the paper means two candidates sitting at
            -- the same table do not get the same questions.
            serve_count     INTEGER,
            shuffle         BOOLEAN NOT NULL DEFAULT TRUE,
            created_by      UUID REFERENCES users(id),
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            published_at    TIMESTAMPTZ
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_question_banks_opening "
        "ON question_banks (opening_id, stage, status)"))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS interview_questions (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            bank_id         UUID NOT NULL REFERENCES question_banks(id)
                                ON DELETE CASCADE,
            seq             INTEGER NOT NULL DEFAULT 0,
            -- mcq | oral
            kind            TEXT NOT NULL DEFAULT 'mcq',
            competency      TEXT,
            prompt          TEXT NOT NULL,

            -- [{"key": "A", "text": "..."}, ...]
            options         JSONB,

            -- ========================================================
            -- CONFIDENTIAL. No candidate-facing query may name these
            -- three columns. See the module docstring, and
            -- tests/test_recruitment.py::test_no_candidate_route_leaks
            -- ========================================================
            correct_option  TEXT,
            model_answer    TEXT,
            marking_guide   TEXT,

            max_marks       NUMERIC(6,2) NOT NULL DEFAULT 1,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_interview_questions_bank "
        "ON interview_questions (bank_id, seq)"))

    # ------------------------------------------------------- written attempt
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS test_attempts (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            bank_id         UUID NOT NULL REFERENCES question_banks(id),
            -- An interview test belongs to an application; a handbook exam
            -- may belong to an application (not yet resumed) or to a member
            -- of staff already on the payroll. Exactly one is set.
            application_id  UUID REFERENCES job_applications(id)
                                ON DELETE CASCADE,
            staff_id        UUID REFERENCES staff(id),

            -- Which questions this candidate was served, in order. Kept so a
            -- disputed paper can be reconstructed exactly, even after the
            -- bank has been edited.
            served_ids      JSONB,

            started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            submitted_at    TIMESTAMPTZ,
            expires_at      TIMESTAMPTZ,

            score           NUMERIC(8,2),
            max_score       NUMERIC(8,2),
            percent         NUMERIC(6,2),
            passed          BOOLEAN,

            CONSTRAINT ck_test_attempts_subject CHECK (
                (application_id IS NOT NULL) <> (staff_id IS NOT NULL))
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_test_attempts_application "
        "ON test_attempts (application_id)"))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS test_answers (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            attempt_id      UUID NOT NULL REFERENCES test_attempts(id)
                                ON DELETE CASCADE,
            question_id     UUID NOT NULL REFERENCES interview_questions(id),
            chosen_option   TEXT,
            is_correct      BOOLEAN,
            marks           NUMERIC(6,2),
            answered_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (attempt_id, question_id)
        )
    """))

    # ---------------------------------------------------------- oral scoring
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS interview_assessments (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            application_id  UUID NOT NULL REFERENCES job_applications(id)
                                ON DELETE CASCADE,
            bank_id         UUID REFERENCES question_banks(id),
            interviewer_id  UUID NOT NULL REFERENCES users(id),
            interviewer_name TEXT,
            total           NUMERIC(8,2),
            max_total       NUMERIC(8,2),
            percent         NUMERIC(6,2),
            -- strong_yes | yes | maybe | no | strong_no
            recommendation  TEXT,
            strengths       TEXT,
            concerns        TEXT,
            comments        TEXT,
            submitted_at    TIMESTAMPTZ,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            -- One assessment per interviewer per candidate. A panellist who
            -- changes their mind edits their own row; they do not add a
            -- second vote.
            UNIQUE (application_id, interviewer_id)
        )
    """))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS oral_scores (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            assessment_id   UUID NOT NULL REFERENCES interview_assessments(id)
                                ON DELETE CASCADE,
            question_id     UUID NOT NULL REFERENCES interview_questions(id),
            marks           NUMERIC(6,2) NOT NULL DEFAULT 0,
            max_marks       NUMERIC(6,2) NOT NULL DEFAULT 1,
            remark          TEXT,
            scored_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (assessment_id, question_id)
        )
    """))

    # -------------------------------------------------------------- decision
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS hiring_outcomes (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            application_id  UUID NOT NULL UNIQUE
                                REFERENCES job_applications(id)
                                ON DELETE CASCADE,

            screen_percent  NUMERIC(6,2),
            written_percent NUMERIC(6,2),
            oral_percent    NUMERIC(6,2),
            composite       NUMERIC(6,2),
            rank_in_opening INTEGER,

            -- offer | reject | waitlist | hold
            decision        TEXT NOT NULL,
            decision_note   TEXT,

            offer_position  TEXT,
            offer_salary    NUMERIC(14,2),
            offer_currency  TEXT NOT NULL DEFAULT 'NGN',
            resumption_date DATE,
            probation_months INTEGER,
            offer_expires_on DATE,

            -- The letter as it was sent. Stored rather than regenerated,
            -- because a letter regenerated after the template changed is not
            -- the letter the candidate received.
            letter_ref      TEXT,
            letter_body     TEXT,
            letter_generated_at TIMESTAMPTZ,

            published_at    TIMESTAMPTZ,
            published_by    UUID REFERENCES users(id),
            published_by_name TEXT,

            -- accepted | declined
            candidate_response TEXT,
            response_note   TEXT,
            responded_at    TIMESTAMPTZ,

            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ
        )
    """))

    # --------------------------------------------------------- training memo
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS training_memos (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            application_id  UUID NOT NULL REFERENCES job_applications(id)
                                ON DELETE CASCADE,
            ref             TEXT UNIQUE,
            -- [{"topic","why","mode","days","owner"}]
            items           JSONB,
            total_days      NUMERIC(6,2),
            body            TEXT,
            start_on        DATE,
            complete_by     DATE,
            prepared_by     UUID REFERENCES users(id),
            prepared_by_name TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            issued_at       TIMESTAMPTZ
        )
    """))

    # ----------------------------------------------------- policy, signature
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS policy_documents (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            code            TEXT NOT NULL,
            title           TEXT NOT NULL,
            category        TEXT NOT NULL,
            seq             INTEGER NOT NULL DEFAULT 0,
            version         TEXT NOT NULL DEFAULT '1.0',
            body            TEXT NOT NULL,
            summary         TEXT,
            effective_from  DATE,
            -- draft | active | superseded
            status          TEXT NOT NULL DEFAULT 'active',
            supersedes_id   UUID REFERENCES policy_documents(id),
            -- TRUE for the sections a new employee must read before resuming
            required_reading BOOLEAN NOT NULL DEFAULT TRUE,
            created_by      UUID REFERENCES users(id),
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ,
            UNIQUE (code, version)
        )
    """))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS onboarding_packs (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            ref             TEXT UNIQUE,
            application_id  UUID REFERENCES job_applications(id)
                                ON DELETE CASCADE,
            staff_id        UUID REFERENCES staff(id),
            person_name     TEXT NOT NULL,
            person_phone    TEXT,
            person_email    TEXT,

            -- The handbook as issued: the exact document versions this
            -- person was asked to read.
            policy_versions JSONB,
            exam_bank_id    UUID REFERENCES question_banks(id),
            training_memo_id UUID REFERENCES training_memos(id),

            -- The link the new employee opens. Fingerprint only.
            token_lookup    TEXT UNIQUE,
            opened_count    INTEGER NOT NULL DEFAULT 0,
            first_opened_at TIMESTAMPTZ,

            -- issued | reading | examined | signed | void
            status          TEXT NOT NULL DEFAULT 'issued',
            exam_passed     BOOLEAN,
            exam_percent    NUMERIC(6,2),
            signed_at       TIMESTAMPTZ,
            due_on          DATE,

            issued_by       UUID REFERENCES users(id),
            issued_by_name  TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),

            CONSTRAINT ck_onboarding_subject CHECK (
                application_id IS NOT NULL OR staff_id IS NOT NULL)
        )
    """))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS policy_acknowledgements (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            pack_id         UUID REFERENCES onboarding_packs(id)
                                ON DELETE SET NULL,
            application_id  UUID REFERENCES job_applications(id)
                                ON DELETE SET NULL,
            staff_id        UUID REFERENCES staff(id),

            signer_name     TEXT NOT NULL,
            signer_email    TEXT,
            signer_phone    TEXT,

            -- What was signed, captured as values rather than as a join:
            -- this row must still mean something after the handbook is
            -- revised and the pack is deleted.
            policy_versions JSONB NOT NULL,
            handbook_digest TEXT,

            -- The signature itself: the name the person typed, plus the
            -- declaration text they were shown above the box. A signature
            -- without the words it was given under proves nothing.
            typed_name      TEXT NOT NULL,
            declaration     TEXT NOT NULL,

            exam_attempt_id UUID REFERENCES test_attempts(id),
            exam_percent    NUMERIC(6,2),

            signed_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            signed_ip       TEXT,
            signed_lat      DOUBLE PRECISION,
            signed_lng      DOUBLE PRECISION,
            signed_gps_status TEXT,
            signed_accuracy_m NUMERIC(10,2),
            user_agent      TEXT
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_policy_ack_staff "
        "ON policy_acknowledgements (staff_id, signed_at DESC)"))

    # A signature that can be edited afterwards is not a signature.
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION recruitment_append_only()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION
                '% is append-only: % is not allowed on it',
                TG_TABLE_NAME, TG_OP;
        END;
        $$ LANGUAGE plpgsql
    """))
    conn.execute(sa.text("""
        DROP TRIGGER IF EXISTS trg_policy_ack_append_only
            ON policy_acknowledgements
    """))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_policy_ack_append_only
        BEFORE UPDATE OR DELETE ON policy_acknowledgements
        FOR EACH ROW EXECUTE FUNCTION recruitment_append_only()
    """))

    # ----------------------------------------------------------------- trail
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS recruitment_events (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            event_type      TEXT NOT NULL,
            opening_id      UUID,
            application_id  UUID,
            pack_id         UUID,
            actor_user_id   UUID,
            actor_label     TEXT,
            detail          JSONB,
            ip              TEXT,
            lat             DOUBLE PRECISION,
            lng             DOUBLE PRECISION,
            gps_status      TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_recruitment_events_application "
        "ON recruitment_events (application_id, created_at DESC)"))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_recruitment_events_opening "
        "ON recruitment_events (opening_id, created_at DESC)"))
    conn.execute(sa.text("""
        DROP TRIGGER IF EXISTS trg_recruitment_events_append_only
            ON recruitment_events
    """))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_recruitment_events_append_only
        BEFORE UPDATE OR DELETE ON recruitment_events
        FOR EACH ROW EXECUTE FUNCTION recruitment_append_only()
    """))


def downgrade():
    conn = op.get_bind()
    for stmt in (
        "DROP TRIGGER IF EXISTS trg_recruitment_events_append_only "
        "ON recruitment_events",
        "DROP TRIGGER IF EXISTS trg_policy_ack_append_only "
        "ON policy_acknowledgements",
        "DROP TABLE IF EXISTS recruitment_events",
        "DROP TABLE IF EXISTS policy_acknowledgements",
        "DROP TABLE IF EXISTS onboarding_packs",
        "DROP TABLE IF EXISTS policy_documents",
        "DROP TABLE IF EXISTS training_memos",
        "DROP TABLE IF EXISTS hiring_outcomes",
        "DROP TABLE IF EXISTS oral_scores",
        "DROP TABLE IF EXISTS interview_assessments",
        "DROP TABLE IF EXISTS test_answers",
        "DROP TABLE IF EXISTS test_attempts",
        "DROP TABLE IF EXISTS interview_questions",
        "DROP TABLE IF EXISTS question_banks",
        "DROP TABLE IF EXISTS interview_invitations",
        "DROP TABLE IF EXISTS job_applications",
        "DROP TABLE IF EXISTS job_openings",
        "DROP FUNCTION IF EXISTS recruitment_append_only()",
    ):
        conn.execute(sa.text(stmt))
