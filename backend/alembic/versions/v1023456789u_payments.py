"""Taking a payment: a gateway that verifies, and a human route that is audited.

Revision ID: v1023456789u
Revises: u1023456789t
Create Date: 2026-10-04

TWO ROUTES, AND THEY ARE NOT THE SAME KIND OF THING
===================================================
    Paystack        a signed webhook, then a re-query of Paystack's own API
                    before anything changes. No person decides.
    Staff-verified  a named member of staff who has looked at the company
                    bank account. No machine decides.

They share a destination and nothing else, which is why `payment_intents`
records which route settled an intent and `manual_payment_approvals` exists
separately. Collapsing them into one table with a `method` column would make
the two indistinguishable in exactly the place it matters: the question
"who decided this was paid".

WHY AN INTENT RATHER THAN A PAYMENT
===================================
A customer who opens a checkout page and closes it has done something, and
the system should know. An intent is created when the link is issued and
settles -- or does not -- afterwards. Without it, an abandoned checkout is
indistinguishable from a link nobody ever sent, and nobody can tell whether
the payment page is working.

THE WEBHOOK IS NOT TRUSTED, EVEN WHEN IT IS SIGNED
==================================================
`paystack_events` stores every callback BEFORE it is interpreted, exactly as
`call_provider_events` does for telephony. Signature verification happens, and
then the transaction is re-queried against Paystack's API, because a forged
webhook that passes signature checks because a secret leaked still cannot
invent a transaction Paystack itself will confirm.

`event_id` is unique: Paystack retries, and a retried webhook must not settle
an invoice twice.

THE MANUAL ROUTE CARRIES THE RISK THIS COMPANY ALREADY HAS
==========================================================
Invoices carry a notice, added earlier this year, telling customers that cash
paid to a marketer is not accepted -- because customers were paying cash and
the money was not reaching the company.

A staff-approved payment route is where that problem can re-enter wearing a
uniform. So the approval records which company bank account the money landed
in and what reference the approver checked, the approver may not be the person
on the order, and a monthly exception report lists approvals with no matching
bank credit. The first two are paperwork; the third is the control that
actually works, because it surfaces a false approval within weeks whatever
anybody wrote on the form.
"""
from alembic import op

revision = 'v1023456789u'
down_revision = 'u1023456789t'
branch_labels = None
depends_on = None


def upgrade():
    # ---- what we asked the customer to pay -------------------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS payment_intents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            reference VARCHAR(64) UNIQUE NOT NULL,

            invoice_id UUID REFERENCES invoices(id),
            customer_id UUID REFERENCES customers(id),

            -- Kobo. Paystack works in the minor unit and so does this, so no
            -- rounding happens between what is asked for and what is charged.
            amount_kobo BIGINT NOT NULL,
            currency VARCHAR(8) NOT NULL DEFAULT 'NGN',

            status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
            route VARCHAR(16),

            authorization_url TEXT,
            access_code VARCHAR(120),
            gateway_reference VARCHAR(120),
            paid_at TIMESTAMPTZ,
            failure_reason TEXT,

            expires_at TIMESTAMPTZ,
            created_by UUID REFERENCES users(id),
            created_by_name VARCHAR(255),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_intent_amount CHECK (amount_kobo > 0),
            CONSTRAINT ck_intent_status CHECK (status IN
                ('PENDING','PAID','FAILED','ABANDONED','CANCELLED')),
            CONSTRAINT ck_intent_route CHECK (route IS NULL OR route IN
                ('PAYSTACK','STAFF_VERIFIED')),
            -- Paid means we can say how. An intent marked paid with no route
            -- is a payment nobody can trace to a decision.
            CONSTRAINT ck_intent_paid CHECK (
                status <> 'PAID'
                OR (route IS NOT NULL AND paid_at IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_intents_invoice "
               "ON payment_intents (invoice_id, created_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_intents_open "
               "ON payment_intents (expires_at) WHERE status = 'PENDING'")
    op.execute("CREATE INDEX IF NOT EXISTS ix_intents_gateway "
               "ON payment_intents (gateway_reference) "
               "WHERE gateway_reference IS NOT NULL")

    # ---- every callback, stored before it is believed ---------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS paystack_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

            -- Paystack retries. Unique so a retry settles nothing twice.
            event_id VARCHAR(160) UNIQUE,
            event_type VARCHAR(64),
            reference VARCHAR(120),

            signature_valid BOOLEAN NOT NULL DEFAULT FALSE,
            verified_with_api BOOLEAN NOT NULL DEFAULT FALSE,
            outcome VARCHAR(32) NOT NULL DEFAULT 'RECEIVED',
            detail TEXT,

            payload JSONB,
            source_ip VARCHAR(64),
            received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            CONSTRAINT ck_pse_outcome CHECK (outcome IN
                ('RECEIVED','APPLIED','IGNORED','REFUSED','DUPLICATE','ERROR'))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_paystack_events_ref "
               "ON paystack_events (reference, received_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_paystack_events_refused "
               "ON paystack_events (received_at DESC) "
               "WHERE outcome IN ('REFUSED','ERROR')")

    op.execute("""
        CREATE OR REPLACE FUNCTION trg_paystack_event_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'paystack_events is append-only: it is the record of what the '
                'provider sent and what was done about it';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS no_delete_paystack_events "
               "ON paystack_events")
    op.execute("""
        CREATE TRIGGER no_delete_paystack_events
        BEFORE DELETE ON paystack_events
        FOR EACH ROW EXECUTE FUNCTION trg_paystack_event_append_only()
    """)

    # ---- the human route --------------------------------------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS manual_payment_approvals (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            invoice_id UUID NOT NULL REFERENCES invoices(id),
            payment_intent_id UUID REFERENCES payment_intents(id),

            amount NUMERIC(18,2) NOT NULL,

            -- NOT the amount on the evidence: the amount as it appears in the
            -- company bank account. The approval form asks for this and not
            -- "does the receipt look right", because those two questions feel
            -- identical and are completely different in effect.
            bank_account VARCHAR(120) NOT NULL,
            bank_reference VARCHAR(160) NOT NULL,
            value_date DATE NOT NULL,

            evidence_url TEXT,
            note TEXT,

            approved_by UUID NOT NULL REFERENCES users(id),
            approved_by_name VARCHAR(255) NOT NULL,
            -- Who took the order, carried so separation of duties can be
            -- checked after the fact as well as enforced at the time.
            order_taken_by UUID REFERENCES users(id),

            journal_entry_id UUID,
            reconciled_at TIMESTAMPTZ,
            reconciled_by_name VARCHAR(255),

            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_mpa_amount CHECK (amount > 0),
            CONSTRAINT ck_mpa_bank CHECK (
                length(trim(bank_account)) >= 3
                AND length(trim(bank_reference)) >= 3)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_mpa_invoice "
               "ON manual_payment_approvals (invoice_id)")
    # The monthly exception report: approvals nobody has matched to a bank
    # credit. This is the control that actually works.
    op.execute("CREATE INDEX IF NOT EXISTS ix_mpa_unreconciled "
               "ON manual_payment_approvals (value_date) "
               "WHERE reconciled_at IS NULL")

    op.execute("DROP TRIGGER IF EXISTS no_delete_manual_approvals "
               "ON manual_payment_approvals")
    op.execute("""
        CREATE TRIGGER no_delete_manual_approvals
        BEFORE DELETE ON manual_payment_approvals
        FOR EACH ROW EXECUTE FUNCTION trg_paystack_event_append_only()
    """)

    op.execute("""
        INSERT INTO app_settings (key, value, value_type, description) VALUES
          ('PAYSTACK_ENABLED', 'false', 'BOOLEAN',
           'Allow payment links to be created. Off until the Paystack '
           'business is activated and the flow has been tested.'),
          ('PAYMENT_LINK_VALID_HOURS', '72', 'INTEGER',
           'How long a payment link stands before it lapses.'),
          ('MANUAL_PAYMENT_SEPARATION_OF_DUTIES', 'true', 'BOOLEAN',
           'Refuse a manual payment approval from the person recorded against '
           'the order. Turning this off removes the simplest protection '
           'against cash collected and never banked.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS no_delete_manual_approvals "
               "ON manual_payment_approvals")
    op.execute("DROP TABLE IF EXISTS manual_payment_approvals CASCADE")
    op.execute("DROP TRIGGER IF EXISTS no_delete_paystack_events "
               "ON paystack_events")
    op.execute("DROP TABLE IF EXISTS paystack_events CASCADE")
    op.execute("DROP FUNCTION IF EXISTS trg_paystack_event_append_only()")
    op.execute("DROP TABLE IF EXISTS payment_intents CASCADE")
    op.execute("DELETE FROM app_settings WHERE key IN "
               "('PAYSTACK_ENABLED','PAYMENT_LINK_VALID_HOURS',"
               "'MANUAL_PAYMENT_SEPARATION_OF_DUTIES')")
