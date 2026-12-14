"""From order to the customer's hands, with a name on every step.

THE GAP THIS CLOSES
===================
`delivery_manifests` and `manifest_customers` already model a van run and its
drops. Two things were missing, and they are the two that matter for
accountability:

  1. A drop had no link to the SALES ORDER it was fulfilling, so the factory
     had no list of "orders confirmed and waiting to be assembled".

  2. Proof of delivery was `signature_collected BOOLEAN` -- a tick box the
     delivering marketer sets himself. The person who benefits from the order
     being marked delivered is the only person asked whether it was. That is
     not evidence; it is a self-certification.

So this adds a chain where each step is signed by somebody who had to prove
they were there:

    confirmed -> assembled -> handed over -> delivered

  * ASSEMBLED  -- the factory supervisor picks the order and says what is in
                  the parcel.
  * HANDED OVER -- supervisor AND marketer each enter their own staff code on
                  one screen, at the same place and time. Two people, one
                  record. Neither can produce it alone.
  * DELIVERED  -- the marketer proves he is standing with the customer by
                  reading something only the customer has: a QR code or a
                  four-digit PIN issued when the order was created.

WHY A SECRET THE CUSTOMER HOLDS
===============================
Every other proof can be produced by the person delivering: a signature can be
scribbled, a photograph can be taken anywhere, a tick box costs nothing. A
code the customer was sent and nobody else knows can only be obtained by
reaching the customer. That is the whole design.

The customer is told, in the message carrying it, not to give the code to
anyone until the goods are in their hands.

WHAT IS STORED, AND WHAT IS NOT
===============================
Neither the PIN nor the QR token is stored. Only a SHA-256 hash of each, with
a per-row salt. A code is single use and expires. Five wrong PINs lock it and
need a supervisor to reissue -- four digits is 10,000 guesses, which is
nothing without a limit and plenty with one.

Revision ID: v2023456789u
Revises: u2023456789t
"""
from alembic import op
import sqlalchemy as sa

revision = 'v2023456789u'
down_revision = 'u2023456789t'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    # ---- one row per order being fulfilled -------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS order_fulfilments (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            sales_order_id  UUID NOT NULL UNIQUE,

            -- awaiting_assembly | assembled | handed_over | delivered
            --                   | failed | returned
            stage           TEXT NOT NULL DEFAULT 'awaiting_assembly',

            -- Assembly: who picked it and what they say is in the parcel.
            assembled_by    UUID,
            assembled_by_name TEXT,
            assembled_at    TIMESTAMPTZ,
            parcel_count    INTEGER,
            assembly_notes  TEXT,

            -- Handover: TWO people, one moment, one place.
            handed_over_at  TIMESTAMPTZ,
            released_by     UUID,
            released_by_name TEXT,
            received_by     UUID,
            received_by_name TEXT,
            handover_lat    DOUBLE PRECISION,
            handover_lng    DOUBLE PRECISION,
            handover_accuracy_m DOUBLE PRECISION,

            -- Delivery: proved with something only the customer had.
            delivered_at    TIMESTAMPTZ,
            delivered_by    UUID,
            delivered_by_name TEXT,
            -- 'qr' | 'pin' | 'override'
            proof_method    TEXT,
            recipient_name  TEXT,
            delivery_lat    DOUBLE PRECISION,
            delivery_lng    DOUBLE PRECISION,
            delivery_accuracy_m DOUBLE PRECISION,

            failure_reason  TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_fulfilment_stage CHECK (stage IN (
                'awaiting_assembly','assembled','handed_over',
                'delivered','failed','returned')),
            -- A handover needs two DIFFERENT people. One person holding both
            -- codes is the single thing this design exists to prevent.
            CONSTRAINT ck_fulfilment_two_people CHECK (
                released_by IS NULL OR received_by IS NULL
                OR released_by <> received_by)
        )
    """))
    for ddl in (
        "CREATE INDEX IF NOT EXISTS ix_fulfilment_stage "
        "ON order_fulfilments (stage, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS ix_fulfilment_order "
        "ON order_fulfilments (sales_order_id)",
        "CREATE INDEX IF NOT EXISTS ix_fulfilment_marketer "
        "ON order_fulfilments (received_by, stage)",
    ):
        conn.execute(sa.text(ddl))

    # ---- the trail: append-only, one row per step ------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS fulfilment_events (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            -- clock_timestamp(), not now(): several events can share one
            -- transaction and would otherwise carry an identical time and no
            -- order. seq settles ties outright.
            seq           BIGSERIAL,
            occurred_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            fulfilment_id UUID,
            sales_order_id UUID NOT NULL,
            event         TEXT NOT NULL,

            -- WHO. The name is copied, not joined: it must still read true
            -- after the person is renamed or leaves.
            actor_id      UUID,
            actor_name    TEXT,
            actor_role    TEXT,

            -- WHERE. 'ok', 'denied', 'unavailable', 'unsupported' -- a
            -- refusal is recorded as a refusal, never as a blank.
            lat           DOUBLE PRECISION,
            lng           DOUBLE PRECISION,
            accuracy_m    DOUBLE PRECISION,
            gps_status    TEXT,
            ip_address    TEXT,

            detail        JSONB NOT NULL DEFAULT '{}'::jsonb
        )
    """))
    for ddl in (
        "CREATE INDEX IF NOT EXISTS ix_fevents_order "
        "ON fulfilment_events (sales_order_id, seq)",
        "CREATE INDEX IF NOT EXISTS ix_fevents_at "
        "ON fulfilment_events (seq DESC)",
        "CREATE INDEX IF NOT EXISTS ix_fevents_actor "
        "ON fulfilment_events (actor_id, seq DESC)",
    ):
        conn.execute(sa.text(ddl))

    # ---- the customer's proof of delivery --------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS delivery_codes (
            id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            sales_order_id UUID NOT NULL UNIQUE,

            -- Hashes only. The PIN and the token themselves are shown once,
            -- to the customer, and never written down here. A support person
            -- reading this table cannot deliver somebody else's order.
            salt           TEXT NOT NULL,
            pin_hash       TEXT NOT NULL,
            token_hash     TEXT NOT NULL UNIQUE,

            issued_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at     TIMESTAMPTZ NOT NULL,
            used_at        TIMESTAMPTZ,
            used_method    TEXT,

            -- Four digits is 10,000 guesses: nothing without a limit.
            attempts       INTEGER NOT NULL DEFAULT 0,
            locked_at      TIMESTAMPTZ,

            sent_to        TEXT,
            sent_at        TIMESTAMPTZ,
            -- 'cloud_api' | 'wa_link' | 'read_out' | 'failed' | NULL
            send_channel   TEXT,
            send_note      TEXT,

            reissued_count INTEGER NOT NULL DEFAULT 0,
            created_by     UUID
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_delivery_codes_token "
        "ON delivery_codes (token_hash)"))

    # ---- the trail cannot be rewritten -----------------------------------
    # A chain of custody somebody can edit afterwards proves nothing at all.
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION fulfilment_events_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'fulfilment_events is append-only. % was refused.', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
    """))
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_fevents_append_only ON fulfilment_events"))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_fevents_append_only
        BEFORE UPDATE OR DELETE ON fulfilment_events
        FOR EACH ROW EXECUTE FUNCTION fulfilment_events_append_only()
    """))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_fevents_append_only ON fulfilment_events"))
    conn.execute(sa.text(
        "DROP FUNCTION IF EXISTS fulfilment_events_append_only()"))
    for t in ("delivery_codes", "fulfilment_events", "order_fulfilments"):
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {t}"))
