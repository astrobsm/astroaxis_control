"""Production orders that are created, approved, and then report what came out.

THE LIFECYCLE, WRITTEN DOWN
===========================
    DRAFT      created, batch number issued, materials costed, nothing moved
    APPROVED   materials issued from the store (in full, or short with a reason)
    COMPLETED  output recorded: good units into stock, damage written off
    CANCELLED  abandoned before anything was made

A DRAFT exists so the requirement sheet can be printed, carried to the store
and argued about before a single drum is opened. The old console calculated
requirements into thin air: close the tab and the figures were gone, and
nothing tied the paper somebody was holding to anything the system knew about.

EFFICIENCY AND LOSS ARE NOT STORED
==================================
Both are arithmetic over three numbers that ARE stored -- planned, good and
damaged -- so they are computed on read. A stored percentage is a copy of a
fact that lives somewhere else, and the moment somebody corrects a damage
figure the stored copy is a lie that still looks authoritative. This is the
same rule migration e0123456789d sets out for notifications.

DAMAGE NEEDS A REASON
=====================
`quantity_damaged > 0` requires `damage_reason`, by CHECK. Writing off stock
is the one operation here that destroys value with no counterparty, and an
unexplained write-off is indistinguishable from theft after the fact.

THE BATCH IS ISSUED AT CREATION, NOT AT OUTPUT
==============================================
The batch number goes on the paperwork the operator carries, and on the
goods as they are made. Issuing it only once output is recorded would mean
the floor invents its own numbering in the meantime, which is exactly how a
recall becomes untraceable.

Registering the batch puts no stock anywhere -- `batches.create_batch` is
explicit about that, and recording output is what actually moves goods.
"""
from alembic import op

revision = 'a2023456789z'
down_revision = 'z1023456789y'
branch_labels = None
depends_on = None


def upgrade():
    for ddl in (
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  batch_id UUID REFERENCES product_batches(id)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  batch_number VARCHAR(64)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  expiry_date DATE",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  output_warehouse_id UUID REFERENCES warehouses(id)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  quantity_good NUMERIC(18,6)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  quantity_damaged NUMERIC(18,6)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  damage_reason TEXT",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  output_recorded_at TIMESTAMPTZ",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  output_recorded_by UUID REFERENCES users(id)",
    ):
        op.execute(ddl)

    # Lower case, because that is what this table has always held and what
    # the production module compares against literally -- `order.status !=
    # 'planned'` in half a dozen places. An earlier draft of this migration
    # upper-cased the column and refused every new order the older module
    # tried to create. See b2023456789a, which adds the normalising trigger.
    op.execute("ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS "
               "ck_production_status")

    op.execute("UPDATE production_orders SET status = lower(trim(status))")
    op.execute("""
        ALTER TABLE production_orders ADD CONSTRAINT ck_production_status
            CHECK (lower(status) IN ('draft','planned','approved',
                                     'in_progress','completed','cancelled'))
            NOT VALID
    """)

    # Writing off stock destroys value with no counterparty. An unexplained
    # write-off is indistinguishable from theft after the fact.
    op.execute("ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS "
               "ck_production_damage_reason")
    op.execute("""
        ALTER TABLE production_orders ADD CONSTRAINT
            ck_production_damage_reason CHECK (
                COALESCE(quantity_damaged, 0) = 0
                OR (damage_reason IS NOT NULL
                    AND length(trim(damage_reason)) >= 3)
            ) NOT VALID
    """)

    op.execute("ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS "
               "ck_production_output_not_negative")
    op.execute("""
        ALTER TABLE production_orders ADD CONSTRAINT
            ck_production_output_not_negative CHECK (
                COALESCE(quantity_good, 0) >= 0
                AND COALESCE(quantity_damaged, 0) >= 0
            ) NOT VALID
    """)

    # Output recorded means a good figure exists, even if it is zero: a run
    # that produced nothing is a fact, a run with no figure is an omission.
    op.execute("ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS "
               "ck_production_output_complete")
    op.execute("""
        ALTER TABLE production_orders ADD CONSTRAINT
            ck_production_output_complete CHECK (
                output_recorded_at IS NULL OR quantity_good IS NOT NULL
            ) NOT VALID
    """)

    # One batch per order. Two orders sharing a batch number makes a recall
    # unable to say which run the goods came from.
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_production_batch
            ON production_orders (batch_id) WHERE batch_id IS NOT NULL
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_production_orders_open "
               "ON production_orders (status, created_at DESC)")

    op.execute("""
        ALTER TABLE production_order_events DROP CONSTRAINT IF EXISTS
            ck_poe_event
    """)
    op.execute("""
        ALTER TABLE production_order_events ADD CONSTRAINT ck_poe_event
            CHECK (event IN
                ('CREATED','APPROVED','APPROVED_SHORT','DEDUCTED',
                 'PARTIALLY_DEDUCTED','TOPPED_UP','ACTUALS_RECORDED',
                 'VARIANCE_POSTED','RETURNED_TO_STOCK','OUTPUT_RECORDED',
                 'DAMAGE_RECORDED','BATCH_ISSUED','CANCELLED'))
    """)

    op.execute("""
        INSERT INTO app_settings (key, value, value_type, description)
        VALUES ('PRODUCT_SHELF_LIFE_MONTHS', '24', 'INTEGER',
                'Default shelf life used to propose a batch expiry date when a production order is created. Can be overridden per order.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM app_settings WHERE key = 'PRODUCT_SHELF_LIFE_MONTHS'")
    op.execute("DROP INDEX IF EXISTS ux_production_batch")
    op.execute("DROP INDEX IF EXISTS ix_production_orders_open")
    for name in ("ck_production_status", "ck_production_damage_reason",
                 "ck_production_output_not_negative",
                 "ck_production_output_complete"):
        op.execute(f"ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS {name}")
    for col in ("batch_id", "batch_number", "expiry_date",
                "output_warehouse_id", "quantity_good", "quantity_damaged",
                "damage_reason", "output_recorded_at", "output_recorded_by"):
        op.execute(f"ALTER TABLE production_orders DROP COLUMN IF EXISTS {col}")
