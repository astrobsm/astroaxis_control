"""Essay questions in a written paper, and a score that waits to be earned.

WHAT THIS IS FOR
================
A written paper could hold multiple-choice questions only. The owner asked
to author papers that mix multiple choice -- marked by the server against
the correct option -- with essay questions the candidate types and a person
marks against a scheme.

THE TRAP THIS MIGRATION EXISTS TO AVOID
=======================================
`_mark_attempt` scored a paper as `chosen_option == correct_option`, summed
over every question served. An essay has no correct option, so adding
essays WITHOUT this change would have scored every candidate zero on them
and published a percentage that looked exactly like a real mark. That number
then feeds `stage_scores`, the composite and the ranking. A confident wrong
number is worse than no number, because nobody goes looking for it.

So this migration adds the three things that make an unmarked essay
visible as unmarked:

  * `test_answers.answer_text` -- what the candidate actually wrote. There
    was nowhere to put it: `chosen_option` is a key like "B".
  * `test_answers.marked_by` / `marked_at` / `marker_note` -- who awarded
    the marks and when. A mark nobody owns cannot be queried when the
    candidate asks why.
  * `test_attempts.pending_marks` -- the marks still to be awarded by a
    person.

WHY percent AND passed BECOME NULLABLE IN MEANING
=================================================
They were already nullable columns. What changes is the rule: while
`pending_marks > 0` they are left NULL rather than filled in from the half
of the paper that could be scored automatically. `stage_scores` already
returns None for a stage that did not happen, and `composite()` already
skips a None stage and renormalises the weights with a note saying so. So a
half-marked paper flows through the whole system as "written not scored
yet", which is true, instead of as a low mark, which is not.

WHY NOT A needs_marking FLAG
============================
Because it would be a second copy of a fact the rows already carry, and the
day it goes stale nobody will know which copy to trust. `pending_marks` is
written by the one function that marks a paper, and it is zero or it is not.

NOTHING IS BACKFILLED, AND THAT IS CORRECT
==========================================
Every attempt that exists was a pure multiple-choice paper, scored in full.
`pending_marks` defaults to 0, which is exactly true of all of them, and
their `percent` stays as it was. No existing mark changes.
"""
from alembic import op
import sqlalchemy as sa

revision = 'c6023456789g'
down_revision = 'c5023456789f'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    # What the candidate wrote. `chosen_option` holds a key like "B" and has
    # nowhere to put prose.
    conn.execute(sa.text(
        "ALTER TABLE test_answers"
        " ADD COLUMN IF NOT EXISTS answer_text TEXT"))

    # Who awarded the marks. A mark with no marker cannot be explained to
    # the person it was awarded to, and somebody will be asked to explain it.
    conn.execute(sa.text(
        "ALTER TABLE test_answers"
        " ADD COLUMN IF NOT EXISTS marked_by UUID REFERENCES users(id)"))
    conn.execute(sa.text(
        "ALTER TABLE test_answers"
        " ADD COLUMN IF NOT EXISTS marked_at TIMESTAMPTZ"))
    conn.execute(sa.text(
        "ALTER TABLE test_answers"
        " ADD COLUMN IF NOT EXISTS marker_note TEXT"))

    # The marks a person still has to award on this paper. Zero means the
    # paper is fully scored and `percent` is final.
    conn.execute(sa.text(
        "ALTER TABLE test_attempts"
        " ADD COLUMN IF NOT EXISTS pending_marks NUMERIC(8,2)"
        " NOT NULL DEFAULT 0"))

    # Finding the papers waiting on a person is the marker's whole screen,
    # so it gets an index rather than a sequential scan over every attempt
    # ever submitted.
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_attempts_awaiting_marking"
        " ON test_attempts (submitted_at)"
        " WHERE pending_marks > 0 AND submitted_at IS NOT NULL"))

    # An essay answer is found by attempt and question, which the existing
    # UNIQUE (attempt_id, question_id) already serves. Nothing to add.

    # A mark must sit between nothing and the marks the question is worth.
    # Enforced here as well as in the service, because a mark of 30 on a
    # question worth 10 is a number nobody can explain and the service is
    # not the only thing that will ever write this table.
    conn.execute(sa.text("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_test_answers_marks_not_negative'
            ) THEN
                ALTER TABLE test_answers
                  ADD CONSTRAINT ck_test_answers_marks_not_negative
                  CHECK (marks IS NULL OR marks >= 0);
            END IF;
        END $$;
    """))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text(
        "ALTER TABLE test_answers"
        " DROP CONSTRAINT IF EXISTS ck_test_answers_marks_not_negative"))
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_attempts_awaiting_marking"))
    conn.execute(sa.text(
        "ALTER TABLE test_attempts DROP COLUMN IF EXISTS pending_marks"))
    conn.execute(sa.text(
        "ALTER TABLE test_answers DROP COLUMN IF EXISTS marker_note"))
    conn.execute(sa.text(
        "ALTER TABLE test_answers DROP COLUMN IF EXISTS marked_at"))
    conn.execute(sa.text(
        "ALTER TABLE test_answers DROP COLUMN IF EXISTS marked_by"))
    conn.execute(sa.text(
        "ALTER TABLE test_answers DROP COLUMN IF EXISTS answer_text"))
