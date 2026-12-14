"""Company calendar: years, holidays, templates, events, logs, roles.

WHAT THIS MIGRATION DOES AND DOES NOT DO
========================================
It creates tables. It seeds NOTHING. The 2027 calendar -- 565 events, 9 daily
routine templates, 21 holidays -- is imported by
`app.services.calendar.import_seed`, from the files in app/data/calendar/,
matching on `event_id` so that re-importing changes nothing.

That split is deliberate. 277 KB of JSON pasted into a migration as a Python
literal would be unreadable, undiffable, and impossible to correct without a
second migration. Worse, a migration runs on every deploy by definition,
whereas loading a year of somebody's calendar is a decision a person takes
once and should be able to re-run safely when the source file is corrected.

WHY THE ROLE TABLE EXISTS
=========================
The 2027 seed assigns its work to role names: "Managing Director" leads 120
events, "Production Supervisor" 119, "Store Keeper" 76, "QC Officer" 38.
NONE of those is a user account or a staff position in this application --
production has five accounts (admin, sales_staff, customer_care, marketer,
production_staff) and twelve staff whose positions are variations on
"Production Staff".

So a calendar that notified "the QC Officer" would notify nobody, 38 times,
and nothing on screen would say so. `calendar_roles` holds the role names the
calendar actually uses and `calendar_role_members` maps each to named users.
Every screen that resolves a person goes through that mapping, and the module
reports which roles are unassigned and how many events hang off each, so an
empty mapping is a visible fact rather than silence.

Participant strings are kept as TEXT exactly as the seed wrote them. There
are 38 variants -- "Sales lead", "sales reps", "Sales reps", "sales team" --
and several are not staff at all: "Pest-control contractor", "Shareholders",
"key customers", "students". Normalising those into roles would be inventing
an org chart. They are displayed, not resolved.

APPEND-ONLY
===========
`calendar_event_logs` records what happened at an event, and
`calendar_events_audit` records every change to an event. Both refuse UPDATE
and DELETE through a trigger: an outcome that can be rewritten after the fact
is not a record of anything, and the audit trail of a moved board meeting is
the only evidence of why it moved.

A log is nonetheless editable WHILE IT IS A DRAFT, which is not a
contradiction: a draft lives in `calendar_event_logs` only once submitted.
Drafts are held in `calendar_event_log_drafts`, one per event per person,
ordinary mutable rows, and submitting copies the draft into the append-only
table.
"""
from alembic import op
import sqlalchemy as sa

revision = 'c1023456789b'
down_revision = 'b1023456789a'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    # ------------------------------------------------------------------
    # The year, and what makes a day unavailable
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_years (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            year            INTEGER NOT NULL UNIQUE,

            -- The financial year runs 21 Dec to 20 Dec, so FY2027 began on
            -- 21 Dec 2026. Stored rather than computed because a company
            -- can change its year end and the past must keep its boundary.
            fy_start        DATE NOT NULL,
            fy_end          DATE NOT NULL,

            -- First working day of January, and the Christmas closure.
            year_opens_on   DATE,
            closure_start   DATE,
            closure_end     DATE,
            resumes_on      DATE,

            -- draft while the generator is still producing it, published
            -- once a person has reviewed it. Publishing locks the year.
            status          TEXT NOT NULL DEFAULT 'draft',
            published_at    TIMESTAMPTZ,
            published_by    UUID REFERENCES users(id),
            published_by_name TEXT,
            source          TEXT,            -- seed_2027 | generated
            notes           TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_calendar_years_status
                CHECK (status IN ('draft', 'published', 'superseded'))
        )
    """))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_holidays (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            calendar_year_id UUID REFERENCES calendar_years(id)
                                  ON DELETE CASCADE,
            on_date         DATE NOT NULL,
            name            TEXT NOT NULL,

            -- public_holiday | election | observance. An election is not a
            -- holiday but movement is restricted, and an observance (Easter
            -- Sunday) is neither -- it is there so the calendar can shade it
            -- without claiming the office is closed.
            kind            TEXT NOT NULL DEFAULT 'public_holiday',

            -- FALSE for every Islamic date and every "observed, if declared"
            -- weekend substitute. Nigeria's Eid dates are declared by the
            -- Federal Government days ahead, so a date computed from a Hijri
            -- conversion is an ESTIMATE and the calendar must say so rather
            -- than print it like Christmas.
            confirmed       BOOLEAN NOT NULL DEFAULT TRUE,
            confirmed_at    TIMESTAMPTZ,
            confirmed_by    UUID REFERENCES users(id),
            source          TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (calendar_year_id, on_date, name)
        )
    """))
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_calendar_holidays_date
            ON calendar_holidays (on_date)
    """))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_blackouts (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            calendar_year_id UUID REFERENCES calendar_years(id)
                                  ON DELETE CASCADE,
            starts_on       DATE NOT NULL,
            ends_on         DATE NOT NULL,
            name            TEXT NOT NULL,

            -- closure: the office is shut (24 Dec to the first working day
            -- after New Year). observance: open, but no MAJOR event should
            -- be placed here -- Holy Week, Ramadan.
            kind            TEXT NOT NULL DEFAULT 'observance',
            blocks_major    BOOLEAN NOT NULL DEFAULT TRUE,
            blocks_all      BOOLEAN NOT NULL DEFAULT FALSE,
            notes           TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (calendar_year_id, starts_on, name),
            CONSTRAINT ck_calendar_blackouts_order CHECK (ends_on >= starts_on)
        )
    """))

    # ------------------------------------------------------------------
    # Roles -- see the module docstring for why this table exists
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_roles (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name            TEXT NOT NULL UNIQUE,
            description     TEXT,

            -- An external party -- "Pest-control contractor", "External
            -- auditor", "Accredited calibration provider". It can never be
            -- mapped to a user account, and marking it says so instead of
            -- leaving it looking like an unfilled vacancy forever.
            is_external     BOOLEAN NOT NULL DEFAULT FALSE,
            active          BOOLEAN NOT NULL DEFAULT TRUE,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_role_members (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            role_id         UUID NOT NULL REFERENCES calendar_roles(id)
                                 ON DELETE CASCADE,
            user_id         UUID NOT NULL REFERENCES users(id)
                                 ON DELETE CASCADE,
            is_primary      BOOLEAN NOT NULL DEFAULT FALSE,
            assigned_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            assigned_by     UUID REFERENCES users(id),
            assigned_by_name TEXT,

            -- Closed rather than deleted, so a past event still shows who
            -- held the role when it was held.
            ended_at        TIMESTAMPTZ,
            ended_reason    TEXT
        )
    """))
    # One LIVE assignment per person per role; a closed one may repeat.
    conn.execute(sa.text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_calendar_role_member_live
            ON calendar_role_members (role_id, user_id)
            WHERE ended_at IS NULL
    """))

    # ------------------------------------------------------------------
    # Templates -- the rules a year is generated from
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_event_templates (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            code            TEXT NOT NULL UNIQUE,
            title           TEXT NOT NULL,
            category        TEXT NOT NULL,
            department      TEXT,

            -- daily | weekly | monthly | quarterly | annual
            cadence         TEXT NOT NULL,
            recurrence_rule TEXT,
            start_time      TIME,
            end_time        TIME,

            lead_role       TEXT,
            participant_roles TEXT,
            output_record   TEXT,

            -- A major event may not land in Holy Week, within two working
            -- days after an election, or on the same day as another major
            -- event with the same lead.
            is_major        BOOLEAN NOT NULL DEFAULT FALSE,

            -- The ONLY way an event legitimately lands on a Saturday. Four
            -- community outreaches in the 2027 seed, and nothing else.
            allow_weekend   BOOLEAN NOT NULL DEFAULT FALSE,

            move_policy     TEXT NOT NULL DEFAULT 'next_working_day',
            prep_offset_days INTEGER,
            prep_title      TEXT,
            notify_offsets  JSONB NOT NULL DEFAULT '[]'::jsonb,
            outcome_form    TEXT,
            skip_dates      JSONB NOT NULL DEFAULT '[]'::jsonb,
            active          BOOLEAN NOT NULL DEFAULT TRUE,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_calendar_template_move CHECK (move_policy IN (
                'next_working_day', 'previous_working_day',
                'same_week_forward_then_back', 'none'))
        )
    """))

    # ------------------------------------------------------------------
    # The dated events
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_events (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),

            -- BSM27-0001 for a dated event, BSM27-DAILY-01 for a routine.
            -- UNIQUE because it is what the seed import matches on: the
            -- idempotence of the import is this constraint, not a check in
            -- Python that two concurrent imports could both pass.
            event_id        TEXT NOT NULL UNIQUE,

            calendar_year_id UUID REFERENCES calendar_years(id)
                                  ON DELETE CASCADE,
            template_id     UUID REFERENCES calendar_event_templates(id),

            on_date         DATE NOT NULL,
            start_time      TIME,
            end_time        TIME,
            title           TEXT NOT NULL,
            category        TEXT NOT NULL,
            department      TEXT,
            cadence         TEXT,

            lead_role       TEXT,
            -- Resolved through calendar_role_members, or set directly on
            -- the event when one person is named for this occurrence only.
            lead_user_id    UUID REFERENCES users(id),
            participant_roles TEXT,
            output_record   TEXT,
            venue           TEXT,
            notes           TEXT,

            -- scheduled | moved | held | cancelled | overdue_log
            status          TEXT NOT NULL DEFAULT 'scheduled',

            -- Kept when an event moves. The event_id NEVER changes, so a
            -- minute referring to BSM27-0123 still finds it.
            original_date   DATE,
            move_reason     TEXT,
            moved_at        TIMESTAMPTZ,
            moved_by        UUID REFERENCES users(id),
            cancel_reason   TEXT,

            is_major        BOOLEAN NOT NULL DEFAULT FALSE,
            allow_weekend   BOOLEAN NOT NULL DEFAULT FALSE,

            -- A prep event (board pack, seminar planning) points at what it
            -- prepares for, so the drawer can show them together.
            prepares_for_id UUID REFERENCES calendar_events(id)
                                 ON DELETE SET NULL,

            created_by      UUID REFERENCES users(id),
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_calendar_events_status CHECK (status IN (
                'scheduled', 'moved', 'held', 'cancelled', 'overdue_log'))
        )
    """))
    for name, cols in (
            ("ix_calendar_events_date", "on_date"),
            ("ix_calendar_events_year", "calendar_year_id, on_date"),
            ("ix_calendar_events_cat", "category, on_date"),
            ("ix_calendar_events_dept", "department, on_date"),
            ("ix_calendar_events_lead", "lead_role, on_date"),
            ("ix_calendar_events_status", "status, on_date"),
    ):
        conn.execute(sa.text(
            f"CREATE INDEX IF NOT EXISTS {name}"
            f" ON calendar_events ({cols})"))

    # ------------------------------------------------------------------
    # Outcome logging: a mutable draft, then an append-only record
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_event_log_drafts (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            event_id        UUID NOT NULL REFERENCES calendar_events(id)
                                 ON DELETE CASCADE,
            held_on         DATE,
            actual_start    TIME,
            actual_end      TIME,
            outcome         TEXT,
            attendance_count INTEGER,
            attendees       JSONB NOT NULL DEFAULT '[]'::jsonb,
            summary         TEXT,
            decisions       TEXT,
            action_items    JSONB NOT NULL DEFAULT '[]'::jsonb,
            kpi_values      JSONB NOT NULL DEFAULT '{}'::jsonb,
            attachments     JSONB NOT NULL DEFAULT '[]'::jsonb,
            logged_by       UUID REFERENCES users(id),
            logged_by_name  TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            -- One draft per event per person. Two people half-writing the
            -- same minute over each other is how a decision gets lost.
            UNIQUE (event_id, logged_by)
        )
    """))

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_event_logs (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            event_id        UUID NOT NULL REFERENCES calendar_events(id),

            held_on         DATE NOT NULL,
            actual_start    TIME,
            actual_end      TIME,

            -- held_as_planned | held_with_changes | postponed | cancelled
            outcome         TEXT NOT NULL,

            attendance_count INTEGER,
            attendees       JSONB NOT NULL DEFAULT '[]'::jsonb,
            summary         TEXT,
            decisions       TEXT,
            action_items    JSONB NOT NULL DEFAULT '[]'::jsonb,

            -- The category-specific figures: quorum and resolutions for a
            -- board meeting, batches released for a quality review, CPD
            -- points for a seminar, patients screened for an outreach.
            kpi_values      JSONB NOT NULL DEFAULT '{}'::jsonb,
            attachments     JSONB NOT NULL DEFAULT '[]'::jsonb,

            logged_by       UUID REFERENCES users(id),
            logged_by_name  TEXT,
            logged_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            approved_by     UUID REFERENCES users(id),
            approved_by_name TEXT,
            approved_at     TIMESTAMPTZ,
            CONSTRAINT ck_calendar_log_outcome CHECK (outcome IN (
                'held_as_planned', 'held_with_changes', 'postponed',
                'cancelled'))
        )
    """))
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_calendar_logs_event
            ON calendar_event_logs (event_id, logged_at DESC)
    """))

    # Action items are read from the logs' JSONB for display, but an item
    # somebody has to DO needs its own row: it has an owner, a due date and
    # a state that changes, and none of that belongs in an append-only blob.
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_action_items (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            log_id          UUID REFERENCES calendar_event_logs(id),
            event_id        UUID NOT NULL REFERENCES calendar_events(id),
            description     TEXT NOT NULL,
            owner_role      TEXT,
            owner_user_id   UUID REFERENCES users(id),
            due_on          DATE,
            status          TEXT NOT NULL DEFAULT 'open',
            closed_at       TIMESTAMPTZ,
            closed_by       UUID REFERENCES users(id),
            closed_note     TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_calendar_action_status
                CHECK (status IN ('open', 'done', 'dropped'))
        )
    """))
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_calendar_actions_owner
            ON calendar_action_items (owner_user_id, status, due_on)
    """))

    # ------------------------------------------------------------------
    # The audit trail
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS calendar_events_audit (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            event_id        UUID REFERENCES calendar_events(id)
                                 ON DELETE CASCADE,
            event_ref       TEXT,
            action          TEXT NOT NULL,
            -- Before and after, so "who changed what" is answerable without
            -- replaying every row.
            before_state    JSONB,
            after_state     JSONB,
            reason          TEXT,
            actor_id        UUID REFERENCES users(id),
            actor_label     TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_calendar_audit_event
            ON calendar_events_audit (event_id, created_at DESC)
    """))

    # ------------------------------------------------------------------
    # Append-only enforcement
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION calendar_append_only()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION
                '% is append-only: % is not allowed on it',
                TG_TABLE_NAME, TG_OP;
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
    """))
    # The audit trail takes the blanket rule: nothing about a recorded change
    # may ever be altered.
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_calendar_audit_append_only"
        " ON calendar_events_audit"))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_calendar_audit_append_only
        BEFORE UPDATE OR DELETE ON calendar_events_audit
        FOR EACH ROW EXECUTE FUNCTION calendar_append_only()
    """))

    # A submitted log needs ONE thing to stay writable -- the approval -- so
    # it gets a stricter guard rather than the blanket one: DELETE is
    # refused, every column except the approval columns must be unchanged,
    # and an approval once given cannot be altered. Giving this table the
    # blanket trigger instead would have meant either no approval step or a
    # second mutable copy of the record, and a second copy is what gets
    # quietly edited.
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION calendar_logs_guard()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION
                    'calendar_event_logs is append-only: DELETE is not '
                    'allowed on it';
            END IF;
            -- Everything except the approval columns must be unchanged.
            IF (NEW.event_id, NEW.held_on, NEW.actual_start, NEW.actual_end,
                NEW.outcome, NEW.attendance_count, NEW.attendees,
                NEW.summary, NEW.decisions, NEW.action_items,
                NEW.kpi_values, NEW.attachments, NEW.logged_by,
                NEW.logged_by_name, NEW.logged_at)
               IS DISTINCT FROM
               (OLD.event_id, OLD.held_on, OLD.actual_start, OLD.actual_end,
                OLD.outcome, OLD.attendance_count, OLD.attendees,
                OLD.summary, OLD.decisions, OLD.action_items,
                OLD.kpi_values, OLD.attachments, OLD.logged_by,
                OLD.logged_by_name, OLD.logged_at) THEN
                RAISE EXCEPTION
                    'calendar_event_logs is append-only: only the approval '
                    'columns may be set after submission';
            END IF;
            -- And an approval cannot be withdrawn once given.
            IF OLD.approved_at IS NOT NULL
               AND NEW.approved_at IS DISTINCT FROM OLD.approved_at THEN
                RAISE EXCEPTION
                    'this log has already been approved; an approval cannot '
                    'be changed';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_calendar_logs_append_only"
        " ON calendar_event_logs"))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_calendar_logs_append_only
        BEFORE UPDATE OR DELETE ON calendar_event_logs
        FOR EACH ROW EXECUTE FUNCTION calendar_logs_guard()
    """))


def downgrade():
    conn = op.get_bind()
    for table in (
            "calendar_action_items",
            "calendar_events_audit",
            "calendar_event_logs",
            "calendar_event_log_drafts",
            "calendar_events",
            "calendar_event_templates",
            "calendar_role_members",
            "calendar_roles",
            "calendar_blackouts",
            "calendar_holidays",
            "calendar_years",
    ):
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
    conn.execute(sa.text(
        "DROP FUNCTION IF EXISTS calendar_logs_guard() CASCADE"))
    conn.execute(sa.text(
        "DROP FUNCTION IF EXISTS calendar_append_only() CASCADE"))
