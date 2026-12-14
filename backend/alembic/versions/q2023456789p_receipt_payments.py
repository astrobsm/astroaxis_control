"""A receipt follows a recorded payment; it never stands in for one.

WHAT WENT WRONG
===============
Thirty orders worth 2,655,370 are flagged paid with no payment record behind
them. A receipt saying PAID was handed to the customer while the statement
went on showing the full amount outstanding, because the receipt read a flag
and the statement is computed from actual payments.

Neither screen was lying. The money simply was not recorded anywhere, so
nothing in the system can say whether it arrived.

THE RULE THAT PREVENTS THE NEXT ONE
===================================
A receipt is evidence that money was received. Issuing one without recording
the money is how thirty orders became unexplainable. So the order is inverted:
the payment is recorded first and the receipt is produced from it. There is no
longer a path that marks an order paid without a Payment row.

RESOLVING THE THIRTY IS A HUMAN DECISION
========================================
Nothing here repairs them automatically, and nothing should. Only the business
knows whether the cash arrived. Each order is either confirmed -- the money
came, record it properly -- or cleared -- it never came, the receipt was
issued in error and the debt is real. Both outcomes are recorded against a
name with a reason, because a correction nobody can account for is how the
same confusion starts again.

Revision ID: q2023456789p
Revises: p2023456789o
"""
from alembic import op

revision = 'q2023456789p'
down_revision = 'p2023456789o'
branch_labels = None
depends_on = None


def upgrade():
    # Every decision taken about a mismatched order. Append-only: an order
    # confirmed as paid and later found not to be is two facts, not a
    # correction of one.
    op.execute("""
        CREATE TABLE IF NOT EXISTS payment_reconciliations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            sales_order_id UUID NOT NULL REFERENCES sales_orders(id),
            decision VARCHAR(16) NOT NULL,
            reason TEXT NOT NULL,
            amount NUMERIC(18,2),
            payment_method VARCHAR(50),
            reference VARCHAR(255),
            paid_on DATE,
            invoice_id UUID,
            payment_id UUID,
            decided_by VARCHAR(255) NOT NULL,
            decided_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            CONSTRAINT ck_reconciliation_decision CHECK (
                decision IN ('CONFIRMED', 'CLEARED')),
            -- Confirming that money arrived means saying how much and when.
            -- "It was paid" with no figure is what created this mess.
            CONSTRAINT ck_reconciliation_confirmed CHECK (
                decision <> 'CONFIRMED'
                OR (amount IS NOT NULL AND amount > 0
                    AND payment_method IS NOT NULL AND paid_on IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_payment_reconciliations_order "
               "ON payment_reconciliations (sales_order_id, decided_at DESC)")

    op.execute("""
        CREATE OR REPLACE FUNCTION payment_reconciliations_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'payment_reconciliations is append-only: record a new decision';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS trg_payment_reconciliations_append_only "
               "ON payment_reconciliations")
    op.execute("""
        CREATE TRIGGER trg_payment_reconciliations_append_only
        BEFORE UPDATE OR DELETE ON payment_reconciliations
        FOR EACH ROW EXECUTE FUNCTION payment_reconciliations_append_only()
    """)

    # What a receipt was issued for. A receipt covering a part payment has to
    # be able to say how much was received and what is still owed, and that
    # has to be reproducible months later from the record rather than
    # recalculated from a balance that has moved since.
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS "
               "  receipt_number VARCHAR(64)")
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS "
               "  balance_after NUMERIC(18,2)")
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS "
               "  recorded_by VARCHAR(255)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_payments_receipt_number "
               "ON payments (receipt_number) WHERE receipt_number IS NOT NULL")


def downgrade():
    op.execute("DROP INDEX IF EXISTS ux_payments_receipt_number")
    for col in ("receipt_number", "balance_after", "recorded_by"):
        op.execute(f"ALTER TABLE payments DROP COLUMN IF EXISTS {col}")
    op.execute("DROP TRIGGER IF EXISTS trg_payment_reconciliations_append_only "
               "ON payment_reconciliations")
    op.execute("DROP FUNCTION IF EXISTS payment_reconciliations_append_only()")
    op.execute("DROP TABLE IF EXISTS payment_reconciliations")
