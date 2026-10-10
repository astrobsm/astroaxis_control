"""Approve production without stock, deduct when it arrives, record what was really used.

THREE THINGS WERE CONFLATED AND ARE NOW SEPARATE
================================================
Approving a run, materials leaving the store, and what the batch actually
consumed are three different events that happen at three different times.
The old `approve-production` did all three at once and refused outright if
stock was short, which is why a shortage stopped the paperwork rather than
just stopping the picking.

    approved_at           somebody decided to make this
    materials_deducted_at the store actually handed the materials over
    actuals_recorded_at   the batch is made and we know what it really took

A run can sit approved with nothing deducted for a week while a drum is on
order. That is a normal state, and it now has somewhere to live.

APPROVING SHORT REQUIRES A REASON
=================================
`approved_with_shortage` cannot be true without `approval_reason`, by CHECK.
An override nobody has to justify is an override nobody can question
afterwards, and this one commits the company to buying materials.

THE BOM IS SNAPSHOTTED, ON PURPOSE
==================================
`qty_per_unit` and `unit_cost` are copied onto each line at approval. This
looks like the stored-copy mistake the inbox migration warns about, and it is
the opposite: what a past run was SUPPOSED to use is a historical fact, and
reading it live from `boms` would let a recipe change next month silently
rewrite what last month's batch was costed at. The Hera BOM was corrected
only days ago; every run before that correction must keep reporting the
numbers it was actually run against.

PARTIAL DEDUCTION IS THE NORMAL CASE
====================================
`deducted_quantity` is what has really left stock, which may be less than
`quantity_required` when a run was approved short. Topping up later deducts
only the difference. Re-deducting the full quantity is the obvious bug here
and the one that would quietly empty a store.
"""
from alembic import op

revision = 'z1023456789y'
down_revision = 'y1023456789x'
branch_labels = None
depends_on = None


def upgrade():
    # ---- the run ----------------------------------------------------------
    for ddl in (
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  warehouse_id UUID REFERENCES warehouses(id)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  approved_by UUID REFERENCES users(id)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  approved_by_name VARCHAR(255)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  approved_at TIMESTAMPTZ",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  approved_with_shortage BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  approval_reason TEXT",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  materials_deducted_at TIMESTAMPTZ",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  actuals_recorded_at TIMESTAMPTZ",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  actuals_recorded_by UUID REFERENCES users(id)",
        "ALTER TABLE production_orders ADD COLUMN IF NOT EXISTS "
        "  total_material_cost NUMERIC(18,2)",
    ):
        op.execute(ddl)

    # An override that nobody has to justify is an override nobody can
    # question later. NOT VALID: existing rows predate the rule and are not
    # claiming to have been overridden.
    op.execute("""
        ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS
            ck_production_shortage_reason
    """)
    op.execute("""
        ALTER TABLE production_orders ADD CONSTRAINT
            ck_production_shortage_reason CHECK (
                NOT approved_with_shortage
                OR (approval_reason IS NOT NULL
                    AND length(trim(approval_reason)) >= 5)
            ) NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_production_orders_awaiting "
               "ON production_orders (approved_at) "
               "WHERE approved_at IS NOT NULL "
               "  AND materials_deducted_at IS NULL")

    # ---- the lines --------------------------------------------------------
    for ddl in (
        "ALTER TABLE production_order_materials ADD COLUMN IF NOT EXISTS "
        "  qty_per_unit NUMERIC(18,6)",
        "ALTER TABLE production_order_materials ADD COLUMN IF NOT EXISTS "
        "  unit VARCHAR(50)",
        "ALTER TABLE production_order_materials ADD COLUMN IF NOT EXISTS "
        "  unit_cost NUMERIC(18,2)",
        "ALTER TABLE production_order_materials ADD COLUMN IF NOT EXISTS "
        "  deducted_quantity NUMERIC(18,6) NOT NULL DEFAULT 0",
        "ALTER TABLE production_order_materials ADD COLUMN IF NOT EXISTS "
        "  shortage_at_approval NUMERIC(18,6) NOT NULL DEFAULT 0",
        "ALTER TABLE production_order_materials ADD COLUMN IF NOT EXISTS "
        "  variance_note TEXT",
    ):
        op.execute(ddl)

    op.execute("""
        ALTER TABLE production_order_materials DROP CONSTRAINT IF EXISTS
            ck_pom_deducted_not_negative
    """)
    op.execute("""
        ALTER TABLE production_order_materials ADD CONSTRAINT
            ck_pom_deducted_not_negative CHECK (deducted_quantity >= 0)
            NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_pom_outstanding "
               "ON production_order_materials (production_order_id) "
               "WHERE deducted_quantity < quantity_required")

    # ---- what happened, and who said so -----------------------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS production_order_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            production_order_id UUID NOT NULL
                REFERENCES production_orders(id) ON DELETE CASCADE,

            event VARCHAR(32) NOT NULL,
            detail TEXT,
            reason TEXT,

            -- What moved, when something moved. Null for events that are
            -- decisions rather than movements.
            raw_material_id UUID REFERENCES raw_materials(id),
            quantity NUMERIC(18,6),

            actor_id UUID REFERENCES users(id),
            actor_name VARCHAR(255),
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            CONSTRAINT ck_poe_event CHECK (event IN
                ('APPROVED','APPROVED_SHORT','DEDUCTED','PARTIALLY_DEDUCTED',
                 'TOPPED_UP','ACTUALS_RECORDED','VARIANCE_POSTED',
                 'RETURNED_TO_STOCK','CANCELLED'))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_poe_order "
               "ON production_order_events (production_order_id, created_at)")

    # The record of why a shortage was waved through, and of material that
    # left the store. Neither may be quietly removed.
    op.execute("""
        CREATE OR REPLACE FUNCTION trg_no_delete_production_order_events()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
              'production_order_events is append-only: it is the record of who approved a shortage and what left the store';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS no_delete_production_order_events "
               "ON production_order_events")
    op.execute("""
        CREATE TRIGGER no_delete_production_order_events
            BEFORE DELETE ON production_order_events
            FOR EACH ROW EXECUTE FUNCTION
                trg_no_delete_production_order_events()
    """)

    # ---- the switch -------------------------------------------------------
    op.execute("""
        INSERT INTO app_settings (key, value, value_type, description)
        VALUES ('PRODUCTION_ALLOW_SHORT_APPROVAL', 'true', 'BOOLEAN',
                'Allow a production run to be approved when stock is short, provided a reason is given. Materials are deducted as they become available.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM app_settings WHERE key = "
               "'PRODUCTION_ALLOW_SHORT_APPROVAL'")
    op.execute("DROP TABLE IF EXISTS production_order_events CASCADE")
    op.execute("DROP FUNCTION IF EXISTS "
               "trg_no_delete_production_order_events()")
    op.execute("ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS "
               "ck_production_shortage_reason")
    op.execute("ALTER TABLE production_order_materials DROP CONSTRAINT IF "
               "EXISTS ck_pom_deducted_not_negative")
    for col in ("warehouse_id", "approved_by", "approved_by_name",
                "approved_at", "approved_with_shortage", "approval_reason",
                "materials_deducted_at", "actuals_recorded_at",
                "actuals_recorded_by", "total_material_cost"):
        op.execute(f"ALTER TABLE production_orders DROP COLUMN IF EXISTS {col}")
    for col in ("qty_per_unit", "unit", "unit_cost", "deducted_quantity",
                "shortage_at_approval", "variance_note"):
        op.execute("ALTER TABLE production_order_materials "
                   f"DROP COLUMN IF EXISTS {col}")
