"""Chain of custody: goods move only when one person releases and another accepts.

THE PROBLEM THIS SOLVES
=======================
There is exactly one same-person check anywhere in this system, and it is on
money, not goods -- `wallet.py` refuses to let somebody decide their own
request for funds. Nothing comparable guards stock.

What exists today is two-STEP, one-PARTY:

  * `warehouse_transfers` posts TRANSFER_OUT and TRANSFER_IN in one
    transaction, so a transfer is complete the instant it is typed. There is
    no window in which goods are in transit, and nobody confirms arrival.
  * `damaged_product_transfers` does have a receive step and a `received_by`,
    but nothing stops the same person creating, dispatching and receiving a
    second apart -- and `/dispatch` reads no actor at all.

A custody chain is worth nothing if both signatures can be the same hand.
So the rule here is enforced, not implied: `received_by` may not equal
`dispatched_by`.

IN TRANSIT IS A REAL QUANTITY, NOT AN ABSENCE
=============================================
Damaged transfers already deduct from the source on creation and add to the
destination on receipt. Between those two moments the goods are in nobody's
balance -- invisible in `stock_levels`, recoverable only by summing transfer
rows. A van that never arrives therefore looks like it never left.

Here, in-transit is DERIVED and reportable: dispatched minus received, over
lines whose transfer is still open. Derived rather than stored for the usual
reason -- a stored figure is a copy of a fact that lives elsewhere, and it
starts rotting the moment somebody corrects a receipt.

WHAT ARRIVED IS WHAT IS RECORDED
================================
The receiver enters the quantity that actually turned up. If it differs from
what was sent, the difference is recorded against the line as an open
discrepancy and the shortfall lands nowhere: it is not quietly absorbed by
the sending store, not quietly credited to the receiving one. Somebody has
to explain it.

NOT A NEW CONCEPT
=================
`warehouse_transfers` is extended rather than replaced. It was never under
Alembic control -- it existed only as an ORM model, and
`damaged_product_transfers` is created by CREATE TABLE IF NOT EXISTS inside
GET handlers -- so this migration also brings it under version control. It
holds no rows, so there is nothing to preserve.

Lines are new because they have to be: the table was one product per row
with a UNIQUE transfer number, so a transfer of six raw materials could not
be represented at all, and raw materials had no column to go in.
"""
from alembic import op

revision = 'c2023456789b'
down_revision = 'b2023456789a'
branch_labels = None
depends_on = None


def upgrade():
    # ---- the header, brought under version control ------------------------
    # CREATE IF NOT EXISTS because production already has this table from the
    # ORM, with no migration behind it. A fresh database gets the same shape.
    op.execute("""
        CREATE TABLE IF NOT EXISTS warehouse_transfers (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            transfer_number VARCHAR(64) UNIQUE NOT NULL,
            from_warehouse_id UUID NOT NULL REFERENCES warehouses(id),
            to_warehouse_id UUID NOT NULL REFERENCES warehouses(id),
            product_id UUID REFERENCES products(id),
            quantity NUMERIC(18,6),
            reason TEXT NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'completed',
            notes TEXT,
            created_by UUID REFERENCES users(id),
            created_at TIMESTAMPTZ DEFAULT NOW()
        )
    """)

    # product_id and quantity move to the lines. Kept nullable rather than
    # dropped so the existing ORM model and the one-shot path keep working
    # while both are migrated over.
    op.execute("ALTER TABLE warehouse_transfers "
               "ALTER COLUMN product_id DROP NOT NULL")
    op.execute("ALTER TABLE warehouse_transfers "
               "ALTER COLUMN quantity DROP NOT NULL")

    for ddl in (
        # What kind of hand-off this is. The chain is not one flow but
        # several, and a report that cannot tell a goods-in receipt from a
        # van being loaded is no use to anybody.
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  transfer_kind VARCHAR(32) NOT NULL DEFAULT 'WAREHOUSE'",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  dispatched_by UUID REFERENCES users(id)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  dispatched_by_name VARCHAR(255)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  dispatched_at TIMESTAMPTZ",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  received_by UUID REFERENCES users(id)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  received_by_name VARCHAR(255)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  received_at TIMESTAMPTZ",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  receipt_condition VARCHAR(32)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  receipt_notes TEXT",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  has_discrepancy BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  discrepancy_resolved_at TIMESTAMPTZ",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  discrepancy_resolved_by UUID REFERENCES users(id)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  discrepancy_resolution TEXT",
        # Who physically carried it. Free text on purpose: a third-party
        # driver has no login, and pretending otherwise would mean inventing
        # user accounts for people who will never sign in.
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  carrier_name VARCHAR(255)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  carrier_phone VARCHAR(64)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  vehicle_details VARCHAR(255)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  waybill_number VARCHAR(64)",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  cancelled_at TIMESTAMPTZ",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  cancel_reason TEXT",
        "ALTER TABLE warehouse_transfers ADD COLUMN IF NOT EXISTS "
        "  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    ):
        op.execute(ddl)

    op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF EXISTS "
               "ck_transfer_status")
    op.execute("""
        ALTER TABLE warehouse_transfers ADD CONSTRAINT ck_transfer_status
            CHECK (lower(status) IN
                ('draft','in_transit','received','completed','cancelled'))
            NOT VALID
    """)

    op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF EXISTS "
               "ck_transfer_kind")
    op.execute("""
        ALTER TABLE warehouse_transfers ADD CONSTRAINT ck_transfer_kind
            CHECK (transfer_kind IN
                ('GOODS_IN','RAW_TO_PRODUCTION','PRODUCTION_TO_STORE',
                 'STORE_TO_SALES','SALES_TO_VEHICLE','DAMAGE_RETURN',
                 'WAREHOUSE')) NOT VALID
    """)

    # THE RULE. Two signatures, two hands. A chain of custody where both ends
    # can be the same person records nothing a determined person could not
    # simply assert.
    op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF EXISTS "
               "ck_transfer_two_party")
    op.execute("""
        ALTER TABLE warehouse_transfers ADD CONSTRAINT ck_transfer_two_party
            CHECK (received_by IS NULL OR dispatched_by IS NULL
                   OR received_by <> dispatched_by) NOT VALID
    """)

    # A sender and a receiver that are the same store is not a transfer.
    op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF EXISTS "
               "ck_transfer_distinct_stores")
    op.execute("""
        ALTER TABLE warehouse_transfers ADD CONSTRAINT
            ck_transfer_distinct_stores
            CHECK (from_warehouse_id <> to_warehouse_id) NOT VALID
    """)

    op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF EXISTS "
               "ck_transfer_cancel_reason")
    op.execute("""
        ALTER TABLE warehouse_transfers ADD CONSTRAINT
            ck_transfer_cancel_reason
            CHECK (cancelled_at IS NULL
                   OR (cancel_reason IS NOT NULL
                       AND length(trim(cancel_reason)) >= 3)) NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_transfers_in_transit "
               "ON warehouse_transfers (to_warehouse_id, dispatched_at) "
               "WHERE lower(status) = 'in_transit'")
    op.execute("CREATE INDEX IF NOT EXISTS ix_transfers_discrepancy "
               "ON warehouse_transfers (received_at) "
               "WHERE has_discrepancy AND discrepancy_resolved_at IS NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_transfers_kind "
               "ON warehouse_transfers (transfer_kind, created_at DESC)")

    # ---- the lines --------------------------------------------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS stock_transfer_lines (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            transfer_id UUID NOT NULL
                REFERENCES warehouse_transfers(id) ON DELETE CASCADE,

            -- Exactly one of the two. Raw materials had nowhere to go in the
            -- old shape, which is half of what the chain has to carry.
            product_id UUID REFERENCES products(id),
            raw_material_id UUID REFERENCES raw_materials(id),
            batch_id UUID REFERENCES product_batches(id),

            unit VARCHAR(50),
            dispatched_quantity NUMERIC(18,6) NOT NULL,
            received_quantity NUMERIC(18,6),
            unit_cost NUMERIC(18,2),

            -- What the receiver found. 'short' and 'over' are recorded, not
            -- argued with: the count on the bay is the fact.
            line_condition VARCHAR(32),
            line_notes TEXT,

            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_line_one_item CHECK (
                (product_id IS NOT NULL AND raw_material_id IS NULL)
                OR (product_id IS NULL AND raw_material_id IS NOT NULL)),
            CONSTRAINT ck_line_dispatched CHECK (dispatched_quantity > 0),
            CONSTRAINT ck_line_received CHECK (
                received_quantity IS NULL OR received_quantity >= 0),
            CONSTRAINT ck_line_condition CHECK (
                line_condition IS NULL OR line_condition IN
                ('good','short','over','damaged','rejected'))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_transfer_lines_transfer "
               "ON stock_transfer_lines (transfer_id)")
    # The in-transit report: dispatched but not yet accounted for.
    op.execute("CREATE INDEX IF NOT EXISTS ix_transfer_lines_open "
               "ON stock_transfer_lines (transfer_id) "
               "WHERE received_quantity IS NULL")

    # ---- the custody log --------------------------------------------------
    # Modelled on `delivery_events`, which is the only actor-stamped,
    # append-only custody table in the system and the right pattern to copy.
    op.execute("""
        CREATE TABLE IF NOT EXISTS stock_transfer_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            transfer_id UUID NOT NULL
                REFERENCES warehouse_transfers(id) ON DELETE CASCADE,

            event VARCHAR(32) NOT NULL,
            from_status VARCHAR(32),
            to_status VARCHAR(32),
            detail TEXT,
            reason TEXT,

            actor_id UUID REFERENCES users(id),
            actor_name VARCHAR(255),
            actor_role VARCHAR(64),

            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            CONSTRAINT ck_transfer_event CHECK (event IN
                ('CREATED','DISPATCHED','RECEIVED','PARTIALLY_RECEIVED',
                 'DISCREPANCY_RAISED','DISCREPANCY_RESOLVED','CANCELLED',
                 'CARRIER_ASSIGNED'))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_transfer_events_transfer "
               "ON stock_transfer_events (transfer_id, created_at)")

    op.execute("""
        CREATE OR REPLACE FUNCTION trg_no_edit_stock_transfer_events()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
              'stock_transfer_events is append-only: it is the record of who released goods and who accepted them';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS no_edit_stock_transfer_events "
               "ON stock_transfer_events")
    op.execute("""
        CREATE TRIGGER no_edit_stock_transfer_events
            BEFORE UPDATE OR DELETE ON stock_transfer_events
            FOR EACH ROW EXECUTE FUNCTION
                trg_no_edit_stock_transfer_events()
    """)

    # ---- the batch guard has to know about the new despatch type ----------
    # A recalled or quarantined batch must not be able to leave a store
    # through a custody transfer either. Without this, the new path would be
    # a way around a control the database already enforces.
    op.execute("""
        CREATE OR REPLACE FUNCTION batch_dispatch_guard()
        RETURNS TRIGGER AS $$
        DECLARE
            b RECORD;
        BEGIN
            IF NEW.batch_id IS NULL THEN
                RETURN NEW;
            END IF;

            SELECT batch_number, status, expiry_date, product_id
              INTO b FROM product_batches WHERE id = NEW.batch_id;

            IF b.product_id IS DISTINCT FROM NEW.product_id THEN
                RAISE EXCEPTION USING MESSAGE =
                    'Batch ' || b.batch_number || ' belongs to a different '
                    'product and cannot be used for this movement.';
            END IF;

            -- Only outbound movements are blocked. Stock must still be able
            -- to come BACK IN: a recall works by returning goods, and a rule
            -- that stopped that would make recalled stock impossible to
            -- collect. TRANSIT_OUT is listed for the same reason the others
            -- are -- it is a despatch.
            IF NEW.movement_type IN
                  ('OUT','TRANSFER_OUT','PRODUCTION_OUT','TRANSIT_OUT') THEN
                IF b.status = 'RECALLED' THEN
                    RAISE EXCEPTION USING MESSAGE =
                        'Batch ' || b.batch_number || ' has been RECALLED and '
                        'cannot be despatched. Goods on hand must be returned '
                        'or destroyed, not sold.';
                END IF;
                IF b.status = 'QUARANTINED' THEN
                    RAISE EXCEPTION USING MESSAGE =
                        'Batch ' || b.batch_number || ' is QUARANTINED pending '
                        'investigation and cannot be despatched. Release it '
                        'first, with a reason.';
                END IF;
                IF b.status = 'WITHDRAWN' THEN
                    RAISE EXCEPTION USING MESSAGE =
                        'Batch ' || b.batch_number || ' has been withdrawn '
                        'from sale and cannot be despatched.';
                END IF;
                IF b.expiry_date IS NOT NULL AND b.expiry_date < CURRENT_DATE THEN
                    RAISE EXCEPTION USING MESSAGE =
                        'Batch ' || b.batch_number || ' expired on '
                        || b.expiry_date || ' and cannot be despatched.';
                END IF;
            END IF;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)

    # ---- the switches -----------------------------------------------------
    op.execute("""
        INSERT INTO app_settings (key, value, value_type, description)
        VALUES
          ('CUSTODY_TWO_PARTY_REQUIRED', 'true', 'BOOLEAN',
           'Require that the person who receives a transfer is not the person who dispatched it. Turning this off removes the only control that makes a custody record mean anything.'),
          ('CUSTODY_BLOCK_ON_DISCREPANCY', 'false', 'BOOLEAN',
           'Refuse a receipt whose quantity differs from what was sent. Off by default: goods on a loading bay should be recorded as they are, with the difference raised for review.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM app_settings WHERE key IN "
               "('CUSTODY_TWO_PARTY_REQUIRED','CUSTODY_BLOCK_ON_DISCREPANCY')")
    op.execute("DROP TABLE IF EXISTS stock_transfer_events CASCADE")
    op.execute("DROP TABLE IF EXISTS stock_transfer_lines CASCADE")
    op.execute("DROP FUNCTION IF EXISTS trg_no_edit_stock_transfer_events()")
    for name in ("ck_transfer_status", "ck_transfer_kind",
                 "ck_transfer_two_party", "ck_transfer_distinct_stores",
                 "ck_transfer_cancel_reason"):
        op.execute("ALTER TABLE warehouse_transfers DROP CONSTRAINT IF "
                   f"EXISTS {name}")
    for col in ("transfer_kind", "dispatched_by", "dispatched_by_name",
                "dispatched_at", "received_by", "received_by_name",
                "received_at", "receipt_condition", "receipt_notes",
                "has_discrepancy", "discrepancy_resolved_at",
                "discrepancy_resolved_by", "discrepancy_resolution",
                "carrier_name", "carrier_phone", "vehicle_details",
                "waybill_number", "cancelled_at", "cancel_reason",
                "updated_at"):
        op.execute("ALTER TABLE warehouse_transfers DROP COLUMN IF EXISTS "
                   f"{col}")
