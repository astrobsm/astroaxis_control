"""Damaged transfers and refunds name who did what, and not the same person twice.

TWO MORE PLACES WITH THE CUSTODY SHAPE AND NONE OF THE CONTROL
==============================================================
`damaged_product_transfers` already had `received_by` and `received_at` --
the only stock table that did. But nothing stopped the person who created
and dispatched a transfer from receiving it a second later, and `/dispatch`
read no actor at all: it accepted an authorization header and never looked
at it, and there was no column to put a dispatcher in even if it had.

`returned_stock.refund_status` is a free string that any authenticated user
could set to anything through a PUT. No approver was recorded, no states
were defined, and 'processed' could be set without 'approved' ever having
been. A refund is money leaving the company.

THE SAME RULE, A THIRD AND FOURTH TIME
======================================
    received_by        <> created_by           (damaged transfers)
    refund_approved_by <> recorded_by_user_id  (refunds)

Both NOT VALID: rows written before anybody's identity was captured cannot
be judged against a rule they predate.

A NOTE ON THIS TABLE'S DDL
==========================
`damaged_product_transfers` has never had a migration. It is created by
CREATE TABLE IF NOT EXISTS inside GET handlers, in two separate files. Those
strings are updated alongside this migration; if they are not, a fresh
deployment silently gets a different table from a migrated one.
"""
from alembic import op

revision = 'e2023456789d'
down_revision = 'd2023456789c'
branch_labels = None
depends_on = None


def upgrade():
    # ---- damaged transfers -------------------------------------------------
    # CREATE IF NOT EXISTS because the table is born from runtime DDL and may
    # not exist yet on a database that has never served a GET.
    op.execute("""
        CREATE TABLE IF NOT EXISTS damaged_product_transfers (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            transfer_number VARCHAR(64) UNIQUE NOT NULL,
            from_warehouse_id UUID NOT NULL REFERENCES warehouses(id),
            to_warehouse_id UUID NOT NULL REFERENCES warehouses(id),
            product_id UUID REFERENCES products(id),
            raw_material_id UUID REFERENCES raw_materials(id),
            quantity NUMERIC(18,6) NOT NULL,
            damage_type VARCHAR(100) NOT NULL,
            damage_reason TEXT,
            action_taken VARCHAR(100),
            status VARCHAR(32) NOT NULL DEFAULT 'pending',
            notes TEXT,
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMPTZ DEFAULT NOW(),
            dispatched_at TIMESTAMPTZ,
            received_by UUID REFERENCES users(id),
            received_at TIMESTAMPTZ,
            receipt_notes TEXT,
            receipt_condition VARCHAR(100)
        )
    """)

    for ddl in (
        "ALTER TABLE damaged_product_transfers ADD COLUMN IF NOT EXISTS "
        "  created_by_name VARCHAR(255)",
        "ALTER TABLE damaged_product_transfers ADD COLUMN IF NOT EXISTS "
        "  dispatched_by UUID REFERENCES users(id)",
        "ALTER TABLE damaged_product_transfers ADD COLUMN IF NOT EXISTS "
        "  dispatched_by_name VARCHAR(255)",
        "ALTER TABLE damaged_product_transfers ADD COLUMN IF NOT EXISTS "
        "  received_by_name VARCHAR(255)",
    ):
        op.execute(ddl)

    op.execute("ALTER TABLE damaged_product_transfers DROP CONSTRAINT IF "
               "EXISTS ck_damaged_transfer_two_party")
    op.execute("""
        ALTER TABLE damaged_product_transfers ADD CONSTRAINT
            ck_damaged_transfer_two_party
            CHECK (received_by IS NULL OR created_by IS NULL
                   OR received_by <> created_by) NOT VALID
    """)

    op.execute("ALTER TABLE damaged_product_transfers DROP CONSTRAINT IF "
               "EXISTS ck_damaged_transfer_status")
    op.execute("""
        ALTER TABLE damaged_product_transfers ADD CONSTRAINT
            ck_damaged_transfer_status
            CHECK (lower(status) IN
                ('pending','dispatched','received','cancelled')) NOT VALID
    """)

    # ---- refunds -----------------------------------------------------------
    for ddl in (
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  recorded_by_user_id UUID REFERENCES users(id)",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  refund_approved_by UUID REFERENCES users(id)",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  refund_approved_by_name VARCHAR(255)",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  refund_approved_at TIMESTAMPTZ",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  refund_decision_reason TEXT",
    ):
        op.execute(ddl)

    op.execute("UPDATE returned_stock SET refund_status = "
               "lower(trim(refund_status)) WHERE refund_status IS NOT NULL")

    op.execute("ALTER TABLE returned_stock DROP CONSTRAINT IF EXISTS "
               "ck_refund_status")
    op.execute("""
        ALTER TABLE returned_stock ADD CONSTRAINT ck_refund_status
            CHECK (refund_status IS NULL OR lower(refund_status) IN
                ('pending','approved','rejected','processed','none'))
            NOT VALID
    """)

    # A refund is money leaving the company. The person who recorded the
    # return is not the person who decides it is owed.
    op.execute("ALTER TABLE returned_stock DROP CONSTRAINT IF EXISTS "
               "ck_refund_two_party")
    op.execute("""
        ALTER TABLE returned_stock ADD CONSTRAINT ck_refund_two_party
            CHECK (refund_approved_by IS NULL OR recorded_by_user_id IS NULL
                   OR refund_approved_by <> recorded_by_user_id) NOT VALID
    """)

    # Approved or rejected means somebody decided. An unexplained rejection
    # leaves a customer with no answer and the company with no record of why.
    op.execute("ALTER TABLE returned_stock DROP CONSTRAINT IF EXISTS "
               "ck_refund_decided")
    op.execute("""
        ALTER TABLE returned_stock ADD CONSTRAINT ck_refund_decided
            CHECK (lower(COALESCE(refund_status, '')) NOT IN
                       ('approved','rejected')
                   OR refund_approved_by IS NOT NULL) NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_returns_awaiting_refund "
               "ON returned_stock (created_at DESC) "
               "WHERE lower(refund_status) = 'pending'")


def downgrade():
    for name in ("ck_damaged_transfer_two_party",
                 "ck_damaged_transfer_status"):
        op.execute("ALTER TABLE damaged_product_transfers DROP CONSTRAINT "
                   f"IF EXISTS {name}")
    for col in ("created_by_name", "dispatched_by", "dispatched_by_name",
                "received_by_name"):
        op.execute("ALTER TABLE damaged_product_transfers DROP COLUMN IF "
                   f"EXISTS {col}")
    for name in ("ck_refund_status", "ck_refund_two_party",
                 "ck_refund_decided"):
        op.execute(f"ALTER TABLE returned_stock DROP CONSTRAINT IF EXISTS {name}")
    op.execute("DROP INDEX IF EXISTS ix_returns_awaiting_refund")
    for col in ("recorded_by_user_id", "refund_approved_by",
                "refund_approved_by_name", "refund_approved_at",
                "refund_decision_reason"):
        op.execute(f"ALTER TABLE returned_stock DROP COLUMN IF EXISTS {col}")
