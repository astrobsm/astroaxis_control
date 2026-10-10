"""Loading a van is a custody hand-off, not a stock movement.

THE DOUBLE-DEDUCTION THIS AVOIDS
================================
Stock for a delivery leaves `stock_levels` when the invoice is raised, in
`payment_tracking.py`. `services/delivery.py` says so in capitals -- "NO
STOCK MOVES ON DISPATCH" -- precisely because the goods have already gone by
the time a van is loaded.

So a SALES_TO_VEHICLE custody transfer must not move stock. If it did, the
same cartons would be deducted twice: once at invoicing and once at loading.
That error is quiet, compounding, and almost impossible to unpick afterwards
because the two deductions look equally legitimate.

WHAT IT RECORDS INSTEAD
=======================
Who handed the goods over and who took them. That was missing entirely:
`delivery_manifests.driver_name` is free text, no route compared the
dispatcher to the confirmer, and in practice one office user both dispatched
a run and marked every drop delivered.

The custody record supplies the two signatures. The manifest keeps owning
the goods, the route and the delivery outcome. `manifest_id` ties them
together so neither has to guess.

MOVES_STOCK IS A PROPERTY OF THE HAND-OFF
=========================================
Stored on the row rather than inferred from the kind at read time. A report
reading these rows in a year should not have to know a rule that lived in a
Python dict, and the rule may change for one kind without rewriting history
for the others.
"""
from alembic import op

revision = 'f2023456789e'
down_revision = 'e2023456789d'
branch_labels = None
depends_on = None


def upgrade():
    for ddl in (
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  manifest_id UUID REFERENCES delivery_manifests(id)",
        # TRUE for every existing row: they all moved stock, because until
        # now every kind did.
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  moves_stock BOOLEAN NOT NULL DEFAULT TRUE",
    ):
        op.execute(ddl)

    # A van load belongs to a run. Without the link, the same cartons are
    # tracked in two places that can disagree and neither knows about the
    # other.
    op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF EXISTS "
               "ck_transfer_vehicle_manifest")
    op.execute("""
        ALTER TABLE warehouse_transfers ADD CONSTRAINT
            ck_transfer_vehicle_manifest
            CHECK (transfer_kind <> 'SALES_TO_VEHICLE'
                   OR manifest_id IS NOT NULL) NOT VALID
    """)

    # And a van load never moves stock, because the invoice already did.
    op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF EXISTS "
               "ck_transfer_vehicle_no_stock")
    op.execute("""
        ALTER TABLE warehouse_transfers ADD CONSTRAINT
            ck_transfer_vehicle_no_stock
            CHECK (transfer_kind <> 'SALES_TO_VEHICLE'
                   OR moves_stock = FALSE) NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_transfers_manifest "
               "ON warehouse_transfers (manifest_id) "
               "WHERE manifest_id IS NOT NULL")


def downgrade():
    for name in ("ck_transfer_vehicle_manifest",
                 "ck_transfer_vehicle_no_stock"):
        op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF "
                   f"EXISTS {name}")
    op.execute("DROP INDEX IF EXISTS ix_transfers_manifest")
    for col in ("manifest_id", "moves_stock"):
        op.execute(f"ALTER TABLE warehouse_transfers DROP COLUMN IF EXISTS {col}")
