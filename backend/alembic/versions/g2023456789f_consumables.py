"""Factory consumables: what they are, and the unit they are counted in.

WHY A FLAG AND NOT A CATEGORY
=============================
`raw_materials.category` already works and is in use -- Packaging, Raw
Ingredient, General. It answers "what IS this material". Being a factory
consumable answers a different question: "how is it consumed". Gloves are
General and also a consumable; forcing one column to carry both axes would
mean losing one of them.

So a flag, not a category value. The category stays what it is.

THE UNIT PROBLEM THE SPEC IS EMPHATIC ABOUT
===========================================
Gloves are bought by the box and used by the pair. If the ledger ever holds
a figure without knowing which, every consumption number is wrong by a
factor of fifty and nothing in the system can tell.

The rule here is narrow and absolute:

    STOCK IS ALWAYS HELD IN THE STOCK UNIT.
    Conversion happens once, at the purchasing boundary, and never again.

`stock_levels`, `stock_movements` and every report therefore speak one unit
per material. A box is a thing you order, not a thing the ledger has ever
heard of. There is no path by which a box can be mistaken for a pair,
because boxes do not exist downstream of receiving.

THRESHOLDS THE SPEC DISTINGUISHES AND THIS TABLE DID NOT
========================================================
`reorder_level` already exists. Two more are needed and were not there:

    critical_level   below which production is at risk, not merely low
    target_level     what a replenishment should bring stock back up to

Without the third, "how much should I order" has no answer except a guess,
and the spec is specific that the suggestion is target minus available.

ON THE TWO UNIT COLUMNS ALREADY HERE
====================================
`unit` and `uom` hold the same value on every row but ten, where `uom` is
blank. They are redundant. This migration treats `unit` as authoritative and
leaves `uom` alone rather than deepening the split; untangling them is a
separate job with its own risk, and guessing which one a given report reads
is not a risk worth taking today.
"""
from alembic import op

revision = 'g2023456789f'
down_revision = 'f2023456789e'
branch_labels = None
depends_on = None


def upgrade():
    for ddl in (
        "ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS "
        "  is_consumable BOOLEAN NOT NULL DEFAULT FALSE",
        # How it is bought, and how many stock units that is. Both null for
        # anything bought in the same unit it is used in.
        "ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS "
        "  purchase_unit VARCHAR(32)",
        "ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS "
        "  stock_units_per_purchase_unit NUMERIC(18,6)",
        "ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS "
        "  critical_level NUMERIC(18,6)",
        "ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS "
        "  target_level NUMERIC(18,6)",
        "ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS "
        "  lead_time_days INTEGER",
        "ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS "
        "  is_active BOOLEAN NOT NULL DEFAULT TRUE",
    ):
        op.execute(ddl)

    # A purchase unit with no conversion is worse than none: it invites
    # somebody to enter boxes where pairs are expected.
    op.execute("ALTER TABLE raw_materials DROP CONSTRAINT IF EXISTS "
               "ck_rm_purchase_conversion")
    op.execute("""
        ALTER TABLE raw_materials ADD CONSTRAINT ck_rm_purchase_conversion
            CHECK ((purchase_unit IS NULL
                    AND stock_units_per_purchase_unit IS NULL)
                   OR (purchase_unit IS NOT NULL
                       AND stock_units_per_purchase_unit IS NOT NULL
                       AND stock_units_per_purchase_unit > 0)) NOT VALID
    """)

    # Thresholds have to make sense against each other, or the status a
    # dashboard shows is arbitrary.
    op.execute("ALTER TABLE raw_materials DROP CONSTRAINT IF EXISTS "
               "ck_rm_thresholds")
    op.execute("""
        ALTER TABLE raw_materials ADD CONSTRAINT ck_rm_thresholds
            CHECK ((critical_level IS NULL OR critical_level >= 0)
               AND (target_level IS NULL OR target_level >= 0)
               AND (critical_level IS NULL OR reorder_level IS NULL
                    OR critical_level <= reorder_level)
               AND (target_level IS NULL OR reorder_level IS NULL
                    OR target_level >= reorder_level)) NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_rm_consumables "
               "ON raw_materials (name) WHERE is_consumable")

    # ---- classify what is already here ------------------------------------
    # Only the three that unmistakably are. Everything else is left for
    # somebody who knows the store to mark, because a wrong classification
    # puts an item on a dashboard that nobody is responsible for.
    op.execute("""
        UPDATE raw_materials SET is_consumable = TRUE
         WHERE sku IN ('RM-FM', 'RM-LG', 'RM-SGS8')
    """)

    # Gloves are counted in pairs and bought by the box of fifty. The
    # existing figures were confirmed to be pairs already, so the label
    # changes and the numbers do not -- no quantity is touched here.
    op.execute("""
        UPDATE raw_materials
           SET unit = 'pairs',
               purchase_unit = 'box',
               stock_units_per_purchase_unit = 50
         WHERE sku IN ('RM-LG', 'RM-SGS8')
    """)

    # Masks are counted and bought as pieces; no conversion applies.
    op.execute("""
        UPDATE raw_materials SET unit = 'pcs'
         WHERE sku = 'RM-FM' AND unit IS DISTINCT FROM 'pcs'
    """)

    op.execute("""
        INSERT INTO app_settings (key, value, value_type, description)
        VALUES
          ('CONSUMABLES_LOOKBACK_DAYS', '30', 'INTEGER',
           'How many days of posted consumption to average when estimating daily usage. Too short and one busy week looks like a trend; too long and a real change takes months to show.'),
          ('CONSUMABLES_MIN_DAYS_HISTORY', '7', 'INTEGER',
           'Below this many days of recorded consumption, no average is shown at all. An estimate from three days of data is a guess wearing a number.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM app_settings WHERE key IN "
               "('CONSUMABLES_LOOKBACK_DAYS','CONSUMABLES_MIN_DAYS_HISTORY')")
    for name in ("ck_rm_purchase_conversion", "ck_rm_thresholds"):
        op.execute(f"ALTER TABLE raw_materials DROP CONSTRAINT IF EXISTS {name}")
    op.execute("DROP INDEX IF EXISTS ix_rm_consumables")
    for col in ("is_consumable", "purchase_unit",
                "stock_units_per_purchase_unit", "critical_level",
                "target_level", "lead_time_days", "is_active"):
        op.execute(f"ALTER TABLE raw_materials DROP COLUMN IF EXISTS {col}")
