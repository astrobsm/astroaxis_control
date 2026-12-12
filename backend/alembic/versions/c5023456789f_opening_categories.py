"""One advert, several positions, and the link does not change.

WHAT THIS IS FOR
================
A vacancy carried exactly one staff category. Advertising for a marketing
officer and a sales representative at the same time meant two adverts, two
links and two WhatsApp messages, and a candidate who would take either had
to apply twice.

The owner asked for the opposite: add categories to an advert -- including
one ALREADY PUBLISHED -- and have applicants keep arriving through the link
that is already in people's phones.

WHY THE LINK CAN SURVIVE THIS
=============================
Nothing about the apply token depends on the category. `apply_token_lookup`
is a fingerprint of the token and is set once, at publication; resolving it
finds the opening, and the categories are read from the opening afterwards.
So adding a category is an insert against the opening, and the token is not
touched.

That matters more here than it looks. Every link in this module is shown
ONCE when it is made, and reissuing one destroys the copy the candidate is
holding. A design that needed a new link to add a position would quietly
cost the company every applicant who had not yet opened the old one.

WHY job_openings.staff_category STAYS
=====================================
It is read in a dozen places -- the share message, the filters, the question
bank chooser -- and it is NOT NULL on rows going back to the first vacancy.
Removing it would mean rewriting all of that in the same change that adds a
table, with no way to tell a bug in the new behaviour from a bug in the
migration of the old.

So it stays, as the PRIMARY category: the one the advert leads with and the
one the share message names. Every category of an opening, primary included,
is also a row in `job_opening_categories`, so "which positions does this
advert cover" is one query and never a UNION of a column and a table. The
backfill below puts the existing category in for every opening that exists.

PER-CATEGORY SCREENING THRESHOLDS
=================================
A driver needs a licence and three years; an accountant needs an HND and
different key terms. One set of thresholds across both would screen every
applicant against the wrong bar, which is worse than not screening at all --
it produces a confident number that means nothing. Each category therefore
carries its own `screen_criteria`, and screening uses the criteria of the
category the applicant actually chose, falling back to the opening's own
only when the category has none.

WHICH POSITION DID THEY APPLY FOR
=================================
`job_applications.staff_category` is new, and it is what makes an
application assessable: it selects the screening thresholds and the question
bank. It is nullable because every application written before today has no
answer to the question, and inventing one would be a fabricated record. The
backfill sets it to the opening's category for existing rows, which is not
an invention -- at the time they applied, that was the only position the
advert offered.
"""
from alembic import op
import sqlalchemy as sa

revision = 'c5023456789f'
down_revision = 'c4023456789e'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS job_opening_categories (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            opening_id      UUID NOT NULL
                            REFERENCES job_openings(id) ON DELETE CASCADE,
            staff_category  VARCHAR(50) NOT NULL,
            title           TEXT,
            positions       INTEGER NOT NULL DEFAULT 1,
            -- Per-category thresholds. Empty means "use the opening's".
            screen_criteria JSONB NOT NULL DEFAULT '{}'::jsonb,
            is_primary      BOOLEAN NOT NULL DEFAULT FALSE,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            created_by      UUID,
            created_by_name TEXT,
            CONSTRAINT uq_opening_category UNIQUE (opening_id, staff_category),
            CONSTRAINT ck_opening_category_positions CHECK (positions >= 1)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_opening_categories_opening"
        " ON job_opening_categories (opening_id)"))

    # Exactly one primary per opening, enforced by the database rather than
    # by whichever code path happens to write next.
    conn.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_opening_one_primary"
        " ON job_opening_categories (opening_id) WHERE is_primary"))

    conn.execute(sa.text(
        "ALTER TABLE job_applications"
        " ADD COLUMN IF NOT EXISTS staff_category VARCHAR(50)"))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_applications_category"
        " ON job_applications (opening_id, staff_category)"))

    # ---- backfill ---------------------------------------------------------
    # Every existing opening becomes a one-category opening, carrying its own
    # title, positions and thresholds across so nothing reads differently
    # after this migration than before it.
    conn.execute(sa.text("""
        INSERT INTO job_opening_categories
            (opening_id, staff_category, title, positions, screen_criteria,
             is_primary, created_by, created_by_name)
        SELECT o.id, o.staff_category, o.title, COALESCE(o.positions, 1),
               COALESCE(o.screen_criteria, '{}'::jsonb), TRUE,
               o.created_by, o.created_by_name
          FROM job_openings o
         WHERE o.staff_category IS NOT NULL
        ON CONFLICT (opening_id, staff_category) DO NOTHING
    """))

    # A question bank belongs to a vacancy and a stage. With one category
    # per vacancy that was enough to identify it; with several it is not --
    # bank selection is "the latest published bank for this opening and
    # stage", so a marketing applicant would be served the driver's written
    # test. The bank now carries the category it was written for, and
    # selection prefers an exact match.
    conn.execute(sa.text(
        "ALTER TABLE question_banks"
        " ADD COLUMN IF NOT EXISTS staff_category VARCHAR(50)"))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_banks_opening_stage_category"
        " ON question_banks (opening_id, stage, staff_category)"))
    conn.execute(sa.text("""
        UPDATE question_banks b
           SET staff_category = o.staff_category
          FROM job_openings o
         WHERE o.id = b.opening_id
           AND b.staff_category IS NULL
    """))

    # An application made before today was made against an advert offering
    # one position. Recording that is not a guess.
    conn.execute(sa.text("""
        UPDATE job_applications a
           SET staff_category = o.staff_category
          FROM job_openings o
         WHERE o.id = a.opening_id
           AND a.staff_category IS NULL
    """))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_banks_opening_stage_category"))
    conn.execute(sa.text(
        "ALTER TABLE question_banks DROP COLUMN IF EXISTS staff_category"))
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_applications_category"))
    conn.execute(sa.text(
        "ALTER TABLE job_applications DROP COLUMN IF EXISTS staff_category"))
    conn.execute(sa.text("DROP INDEX IF EXISTS uq_opening_one_primary"))
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_opening_categories_opening"))
    conn.execute(sa.text("DROP TABLE IF EXISTS job_opening_categories"))
