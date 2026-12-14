"""Who did it, where they were, and when -- for every entry in the app.

WHY TRIGGERS AND NOT APPLICATION CODE
=====================================
`audit_logs` has existed since the first schema and holds 583 rows, every one
of them an authentication event. Nothing else was ever written to it, because
writing to it was something each endpoint had to remember. That is the failure
mode this replaces: coverage that depends on being remembered is coverage you
do not have.

This codebase writes through the ORM in some places and raw `text()` SQL in
many others. An application-level hook sees only one of those. A DATABASE
trigger sees every write by construction -- ORM, raw SQL, a script, or
somebody typing into psql at three in the morning. There is no path around it,
which is the entire point of an audit trail.

TWO TABLES, BECAUSE THEY ANSWER TWO QUESTIONS
=============================================
`audit_events`  -- one row per request: who, from where, which route, when.
`record_changes` -- one row per row changed: which field went from what to
                    what.

They share a `request_id`, so "Arinze, 14:25, from this phone at this place,
changed three fields on order SO-20260921" is one join and not a guess.

HOW THE TRIGGER KNOWS WHO
=========================
The application sets Postgres session variables at the start of each request
(`audit.user_id`, `audit.ip`, `audit.gps`, ...) and the trigger reads them with
`current_setting(..., true)`. The `true` means MISSING IS NULL rather than an
error: a migration, a maintenance script or a direct psql session has no user,
and the correct record of that is an empty actor, not a failed write. An audit
trail that can block a write is an outage waiting for a quiet weekend.

WHAT IS NOT RECORDED
====================
Columns whose names look like a credential -- password, token, secret, pin,
hash, key -- are replaced with '[redacted]' before the row is written. An audit
trail is read by more people than the table it audits.

Revision ID: s2023456789r
Revises: r2023456789q
"""
from alembic import op
import sqlalchemy as sa

revision = 's2023456789r'
down_revision = 'r2023456789q'
branch_labels = None
depends_on = None


# Tables that must NOT be audited.
#
#   * the audit tables themselves, or a write loops forever;
#   * alembic's bookkeeping;
#   * tables that are already append-only records of an event -- auditing an
#     immutable log says only "the log was appended to", which the log says
#     better;
#   * high-churn machine traffic, where the trail would be mostly noise and
#     would bury the human actions somebody is actually looking for.
EXCLUDED = (
    'audit_events', 'record_changes', 'audit_logs', 'alembic_version',
    'stock_movements', 'push_subscriptions', 'registration_link_attempts',
    'job_runs', 'settlements', 'payment_reconciliations',
    'qms_requirement_events', 'return_credits', 'product_batches',
)


def upgrade():
    conn = op.get_bind()

    # ---- one row per request -------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS audit_events (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            seq           BIGSERIAL,
            request_id    UUID NOT NULL,
            -- clock_timestamp(), NOT now(). now() is the time the TRANSACTION
            -- began, so every change made in one transaction would carry an
            -- identical timestamp and could not be put in order. `seq` settles
            -- ties outright: two writes in the same millisecond still have an
            -- order, and an audit trail that cannot say which came first
            -- cannot answer the only question anybody asks of it.
            occurred_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            -- WHO. user_name is copied rather than joined: a person can be
            -- renamed or removed, and the trail must still say who it was at
            -- the time. That is the one place in this system where copying a
            -- fact is right -- the fact being recorded IS "what it said then".
            user_id       UUID,
            user_name     TEXT,
            user_role     TEXT,

            -- WHAT
            method        TEXT NOT NULL,
            path          TEXT NOT NULL,
            route         TEXT,
            module        TEXT,
            status_code   INTEGER,
            duration_ms   INTEGER,

            -- WHERE
            ip_address    TEXT,
            user_agent    TEXT,
            gps_lat       DOUBLE PRECISION,
            gps_lng       DOUBLE PRECISION,
            gps_accuracy_m DOUBLE PRECISION,
            -- Why there are no coordinates, in the device's own words:
            -- 'ok', 'denied', 'unavailable', 'timeout', 'unsupported',
            -- 'insecure-origin', or NULL where the page never asked. A blank
            -- must never be mistaken for a refusal.
            gps_status    TEXT,
            warehouse_id  UUID,
            warehouse_name TEXT
        )
    """))
    for ddl in (
        "CREATE INDEX IF NOT EXISTS ix_audit_events_at ON audit_events (seq DESC)",
        "CREATE INDEX IF NOT EXISTS ix_audit_events_user ON audit_events (user_id, occurred_at DESC)",
        "CREATE INDEX IF NOT EXISTS ix_audit_events_req ON audit_events (request_id)",
        "CREATE INDEX IF NOT EXISTS ix_audit_events_module ON audit_events (module, occurred_at DESC)",
    ):
        conn.execute(sa.text(ddl))

    # ---- one row per row changed ----------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS record_changes (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            -- See audit_events: ordering within one transaction needs more
            -- than now(), which is the same instant for all of them.
            seq         BIGSERIAL,
            request_id  UUID,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            table_name  TEXT NOT NULL,
            record_id   TEXT,
            operation   TEXT NOT NULL CHECK (operation IN ('INSERT','UPDATE','DELETE')),

            -- {"field": {"from": ..., "to": ...}} -- ONLY the fields that
            -- actually changed. An UPDATE that touches forty columns and
            -- alters one should read as one line, or nobody will read it.
            changed     JSONB NOT NULL DEFAULT '{}'::jsonb,

            -- Denormalised onto the row so a change is readable on its own,
            -- without its request. A write from a script has no request.
            user_id     UUID,
            user_name   TEXT,
            ip_address  TEXT,
            gps_lat     DOUBLE PRECISION,
            gps_lng     DOUBLE PRECISION,
            source      TEXT
        )
    """))
    for ddl in (
        "CREATE INDEX IF NOT EXISTS ix_record_changes_at ON record_changes (seq DESC)",
        "CREATE INDEX IF NOT EXISTS ix_record_changes_rec ON record_changes (table_name, record_id, seq DESC)",
        "CREATE INDEX IF NOT EXISTS ix_record_changes_user ON record_changes (user_id, occurred_at DESC)",
        "CREATE INDEX IF NOT EXISTS ix_record_changes_req ON record_changes (request_id)",
    ):
        conn.execute(sa.text(ddl))

    # ---- the trigger ------------------------------------------------------
    conn.execute(sa.text(r"""
CREATE OR REPLACE FUNCTION audit_row_change() RETURNS TRIGGER AS $$
DECLARE
    old_j   JSONB;
    new_j   JSONB;
    diff    JSONB := '{}'::jsonb;
    k       TEXT;
    rec_id  TEXT;
    sensitive TEXT := '(pass|secret|token|pin|hash|salt|key|otp|credential)';
BEGIN
    IF TG_OP <> 'INSERT' THEN old_j := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN new_j := to_jsonb(NEW); END IF;

    -- Anything that looks like a credential never reaches the trail. More
    -- people can read an audit log than can read the table it audits.
    IF old_j IS NOT NULL THEN
        FOR k IN SELECT jsonb_object_keys(old_j) LOOP
            IF k ~* sensitive THEN old_j := jsonb_set(old_j, ARRAY[k], '"[redacted]"'::jsonb); END IF;
        END LOOP;
    END IF;
    IF new_j IS NOT NULL THEN
        FOR k IN SELECT jsonb_object_keys(new_j) LOOP
            IF k ~* sensitive THEN new_j := jsonb_set(new_j, ARRAY[k], '"[redacted]"'::jsonb); END IF;
        END LOOP;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        FOR k IN SELECT jsonb_object_keys(new_j) LOOP
            IF (new_j -> k) IS DISTINCT FROM (old_j -> k) THEN
                diff := diff || jsonb_build_object(
                    k, jsonb_build_object('from', old_j -> k, 'to', new_j -> k));
            END IF;
        END LOOP;
        -- An UPDATE that changed nothing is not a change. Recording it would
        -- bury the real ones; every save button in the app fires one.
        IF diff = '{}'::jsonb THEN RETURN NEW; END IF;
    ELSIF TG_OP = 'INSERT' THEN
        FOR k IN SELECT jsonb_object_keys(new_j) LOOP
            diff := diff || jsonb_build_object(
                k, jsonb_build_object('from', NULL, 'to', new_j -> k));
        END LOOP;
    ELSE
        FOR k IN SELECT jsonb_object_keys(old_j) LOOP
            diff := diff || jsonb_build_object(
                k, jsonb_build_object('from', old_j -> k, 'to', NULL));
        END LOOP;
    END IF;

    rec_id := COALESCE(new_j ->> 'id', old_j ->> 'id');

    INSERT INTO record_changes (
        request_id, table_name, record_id, operation, changed,
        user_id, user_name, ip_address, gps_lat, gps_lng, source)
    VALUES (
        NULLIF(current_setting('audit.request_id', true), '')::uuid,
        TG_TABLE_NAME, rec_id, TG_OP, diff,
        NULLIF(current_setting('audit.user_id', true), '')::uuid,
        NULLIF(current_setting('audit.user_name', true), ''),
        NULLIF(current_setting('audit.ip', true), ''),
        NULLIF(current_setting('audit.gps_lat', true), '')::double precision,
        NULLIF(current_setting('audit.gps_lng', true), '')::double precision,
        -- No session context means this did not come through the app. Saying
        -- so is more useful than leaving it blank and letting somebody assume
        -- the trail simply missed it.
        COALESCE(NULLIF(current_setting('audit.source', true), ''),
                 CASE WHEN NULLIF(current_setting('audit.user_id', true), '') IS NULL
                      THEN 'direct-database' ELSE 'app' END));

    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
    """))

    # ---- attach it to every business table --------------------------------
    excluded = "', '".join(EXCLUDED)
    tables = conn.execute(sa.text(f"""
        SELECT c.relname
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relkind = 'r'
           AND c.relname NOT IN ('{excluded}')
         ORDER BY c.relname
    """)).scalars().all()

    for table in tables:
        # Every table carries the same trigger under the same name, so a
        # table added later is one statement away from being audited and a
        # re-run of this migration is a no-op.
        conn.execute(sa.text(
            f'DROP TRIGGER IF EXISTS trg_audit_{table} ON "{table}"'))
        conn.execute(sa.text(f"""
            CREATE TRIGGER trg_audit_{table}
            AFTER INSERT OR UPDATE OR DELETE ON "{table}"
            FOR EACH ROW EXECUTE FUNCTION audit_row_change()
        """))

    # ---- the trail cannot be edited ---------------------------------------
    # An audit trail somebody can quietly correct is a story, not evidence.
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION audit_is_append_only() RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'The audit trail is append-only. % on % was refused.',
                TG_OP, TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql;
    """))
    for t in ('audit_events', 'record_changes'):
        conn.execute(sa.text(f'DROP TRIGGER IF EXISTS trg_{t}_append_only ON {t}'))
        conn.execute(sa.text(f"""
            CREATE TRIGGER trg_{t}_append_only
            BEFORE UPDATE OR DELETE ON {t}
            FOR EACH ROW EXECUTE FUNCTION audit_is_append_only()
        """))


def downgrade():
    conn = op.get_bind()
    tables = conn.execute(sa.text("""
        SELECT c.relname FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relkind = 'r'
    """)).scalars().all()
    for table in tables:
        conn.execute(sa.text(
            f'DROP TRIGGER IF EXISTS trg_audit_{table} ON "{table}"'))
    for t in ('audit_events', 'record_changes'):
        conn.execute(sa.text(f'DROP TRIGGER IF EXISTS trg_{t}_append_only ON {t}'))
    conn.execute(sa.text("DROP FUNCTION IF EXISTS audit_row_change()"))
    conn.execute(sa.text("DROP FUNCTION IF EXISTS audit_is_append_only()"))
    conn.execute(sa.text("DROP TABLE IF EXISTS record_changes"))
    conn.execute(sa.text("DROP TABLE IF EXISTS audit_events"))
