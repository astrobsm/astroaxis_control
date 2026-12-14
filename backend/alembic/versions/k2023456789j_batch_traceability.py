"""Batch, made-on and expiry travel from the production line to the invoice.

WHAT WAS MISSING
================
A batch was issued when output was recorded, but only if the order did not
already have one, and its `manufactured_on` was always `date.today()` -- the
day somebody typed the figures in, not the day the goods were made. Expiry was
derived from a shelf-life setting without anybody confirming it. If the order
already carried a batch, no dates were captured at all.

Downstream it got worse. `invoice_lines` had no batch column, so an invoice
could not say which batch the customer was being sent, and nothing recorded
that anyone had checked the cartons before they went onto a vehicle.

So the business could not answer the one question a recall asks: which
customers received which batch, and when does it expire.

WHY THE INVOICE KEEPS ITS OWN COPY
==================================
`invoice_lines` stores `batch_number`, `manufactured_on` and `expiry_date`
beside the `batch_id`, rather than joining to `product_batches` when it prints.
An invoice is a document issued to somebody on a date. If a batch record is
later corrected, every historic invoice would silently start printing the new
dates and would no longer match the paper the customer is holding. The id is
kept as well, so a recall can still find every invoice for a batch.

That is the same reason `sales_order_lines.unit_cost` is snapshotted.

CONFIRMED BEFORE IT LEAVES
==========================
`stock_transfer_lines` already carried a batch_id. What it did not carry was
any evidence that a person had looked at the physical cartons and agreed they
matched. The sales officer releasing goods to a vehicle now confirms the batch
and the expiry per line, against their name. Goods already loaded cannot be
unconfirmed; a mistake is corrected by recording the return of the goods, not
by editing the check away.

NOTHING HERE INVALIDATES WHAT IS ALREADY ON THE SHELF
=====================================================
Batches made before this carry no manufacture date and cannot now acquire a
true one. The CHECK that a production batch must know when it was made is
added NOT VALID, so it binds everything issued from today and leaves the
existing rows alone rather than inventing dates for them.

Revision ID: k2023456789j
Revises: j2023456789i
"""
from alembic import op

revision = 'k2023456789j'
down_revision = 'j2023456789i'
branch_labels = None
depends_on = None


def upgrade():
    # --- the invoice says what the customer is getting --------------------
    for ddl in (
        "ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS batch_id UUID "
        "  REFERENCES product_batches(id)",
        # Snapshotted, not joined. See the module notes.
        "ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS "
        "  batch_number VARCHAR(64)",
        "ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS "
        "  manufactured_on DATE",
        "ALTER TABLE invoice_lines ADD COLUMN IF NOT EXISTS expiry_date DATE",

        # --- checked before it goes onto the vehicle ----------------------
        "ALTER TABLE stock_transfer_lines ADD COLUMN IF NOT EXISTS "
        "  batch_confirmed_at TIMESTAMPTZ",
        "ALTER TABLE stock_transfer_lines ADD COLUMN IF NOT EXISTS "
        "  batch_confirmed_by UUID REFERENCES users(id)",
        "ALTER TABLE stock_transfer_lines ADD COLUMN IF NOT EXISTS "
        "  batch_confirmed_name VARCHAR(255)",
        # What the person actually read off the carton. Stored so a mismatch
        # between the shelf and the record is visible afterwards rather than
        # being corrected away at the moment of dispatch.
        "ALTER TABLE stock_transfer_lines ADD COLUMN IF NOT EXISTS "
        "  confirmed_batch_number VARCHAR(64)",
        "ALTER TABLE stock_transfer_lines ADD COLUMN IF NOT EXISTS "
        "  confirmed_expiry_date DATE",
    ):
        op.execute(ddl)

    # A confirmation is a person and a time together, or it is neither.
    op.execute("ALTER TABLE stock_transfer_lines DROP CONSTRAINT IF EXISTS "
               "ck_transfer_line_confirmation")
    op.execute("""
        ALTER TABLE stock_transfer_lines ADD CONSTRAINT
            ck_transfer_line_confirmation CHECK (
                (batch_confirmed_at IS NULL AND batch_confirmed_by IS NULL)
                OR (batch_confirmed_at IS NOT NULL
                    AND batch_confirmed_by IS NOT NULL))
    """)

    # --- a batch has to know when it was made and when it dies ------------
    #
    # NOT VALID: everything already on the shelf predates this and cannot
    # acquire a true manufacture date now. Inventing one would be worse than
    # leaving it blank, because a made-up date reads exactly like a real one.
    op.execute("ALTER TABLE product_batches DROP CONSTRAINT IF EXISTS "
               "ck_batch_production_dates")
    op.execute("""
        ALTER TABLE product_batches ADD CONSTRAINT ck_batch_production_dates
        CHECK (origin <> 'PRODUCTION'
               OR (manufactured_on IS NOT NULL AND expiry_date IS NOT NULL))
        NOT VALID
    """)

    # Goods cannot expire before they were made. This one applies to every
    # row, because it is not a question of missing history -- a batch whose
    # expiry precedes its manufacture is wrong whenever it was entered.
    op.execute("ALTER TABLE product_batches DROP CONSTRAINT IF EXISTS "
               "ck_batch_expiry_after_manufacture")
    op.execute("""
        ALTER TABLE product_batches ADD CONSTRAINT
            ck_batch_expiry_after_manufacture CHECK (
                manufactured_on IS NULL OR expiry_date IS NULL
                OR expiry_date > manufactured_on)
        NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_invoice_lines_batch "
               "ON invoice_lines (batch_id) WHERE batch_id IS NOT NULL")


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_invoice_lines_batch")
    op.execute("ALTER TABLE product_batches DROP CONSTRAINT IF EXISTS "
               "ck_batch_expiry_after_manufacture")
    op.execute("ALTER TABLE product_batches DROP CONSTRAINT IF EXISTS "
               "ck_batch_production_dates")
    op.execute("ALTER TABLE stock_transfer_lines DROP CONSTRAINT IF EXISTS "
               "ck_transfer_line_confirmation")
    for col in ("batch_confirmed_at", "batch_confirmed_by",
                "batch_confirmed_name", "confirmed_batch_number",
                "confirmed_expiry_date"):
        op.execute(
            f"ALTER TABLE stock_transfer_lines DROP COLUMN IF EXISTS {col}")
    for col in ("batch_id", "batch_number", "manufactured_on", "expiry_date"):
        op.execute(f"ALTER TABLE invoice_lines DROP COLUMN IF EXISTS {col}")
