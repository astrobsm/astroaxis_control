"""Replenishment requests, as purchase requests rather than a second thing.

NO NEW TABLE, DELIBERATELY
==========================
`purchase_requests` and `purchase_request_items` already carry everything a
replenishment needs: a requester, an approver with real identity, a status
machine through to received, and line items with an `item_id`, quantity,
unit and estimated cost.

Building a parallel "replenishment_requests" table would mean two registers
of things the company intends to buy, two approval workflows, and an
eventual argument about which one procurement should look at. The spec is
explicit about not duplicating procurement, and it is right.

So a replenishment IS a purchase request, marked by its source.

WHAT WAS ACTUALLY MISSING
=========================
Two things, both small:

  warehouse_id  which store needs the goods. A request that does not say
                where is a request somebody has to ask about.
  source        whether this came from the consumables dashboard or was
                typed by hand. Without it the dashboard cannot tell which
                requests are its own, and cannot stop somebody raising a
                second one for an item already on order.

A REQUEST IS NOT STOCK
======================
Nothing here adds to any balance. The spec says it twice and it is worth
repeating: an approved request is a promise to buy, an order is a promise to
deliver, and only a receipt is stock. The dashboard shows what is on order
so nobody orders twice -- NOT so the figure can be counted as available.
"""
from alembic import op

revision = 'i2023456789h'
down_revision = 'h2023456789g'
branch_labels = None
depends_on = None


def upgrade():
    for ddl in (
        "ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS "
        "  warehouse_id UUID REFERENCES warehouses(id)",
        "ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS "
        "  source VARCHAR(32) NOT NULL DEFAULT 'manual'",
        "ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS "
        "  needed_by DATE",
    ):
        op.execute(ddl)

    op.execute("ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS "
               "ck_purchase_request_source")
    op.execute("""
        ALTER TABLE purchase_requests ADD CONSTRAINT
            ck_purchase_request_source
            CHECK (source IN ('manual','consumables','production'))
            NOT VALID
    """)

    # The question the dashboard asks on every refresh: what is already on
    # order for this item, so somebody does not order it again.
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_purchase_requests_open_consumables
            ON purchase_requests (warehouse_id, created_at DESC)
         WHERE source = 'consumables'
           AND lower(status) IN ('submitted','approved','ordered')
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_purchase_request_items_item "
               "ON purchase_request_items (item_id) "
               "WHERE item_id IS NOT NULL")


def downgrade():
    op.execute("ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS "
               "ck_purchase_request_source")
    op.execute("DROP INDEX IF EXISTS ix_purchase_requests_open_consumables")
    op.execute("DROP INDEX IF EXISTS ix_purchase_request_items_item")
    for col in ("warehouse_id", "source", "needed_by"):
        op.execute(f"ALTER TABLE purchase_requests DROP COLUMN IF EXISTS {col}")
