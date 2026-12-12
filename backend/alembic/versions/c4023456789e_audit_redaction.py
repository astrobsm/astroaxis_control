"""Stop the audit trail redacting things that are not credentials.

WHAT WAS WRONG
==============
`audit_row_change()` blanked any column whose NAME matched

    (pass|secret|token|pin|hash|salt|key|otp|credential)

as a SUBSTRING, case-insensitively. The intent was right -- more people can
read an audit log than can read the table it audits -- but a substring match
over English words catches a great deal that is not a credential.

Fifty-eight columns in this database matched. Among them:

    user_module_access.module_key    "key"  -- which module was granted
    job_openings.pass_mark           "pass" -- the mark needed to pass
    question_banks.pass_mark         "pass"
    test_attempts.passed             "pass" -- whether a candidate passed
    onboarding_packs.exam_passed     "pass"
    notices.pinned                   "pin"
    purchase_orders.shipping_cost    "pin"  -- inside "shipping"
    system_settings.password_min_length and password_require_*
    call_provider_events.secret_ok   -- a boolean, not the secret
    wallet_ledger.idempotency_key, wallet_expenses.idempotency_key
    attention_acknowledgements.item_key, scheduled_job_runs.run_key

So the trail recorded that somebody was granted a module but never WHICH
module; that a pass mark was changed but not from what to what; and that a
candidate's `passed` flag moved but not which way. Those are precisely the
facts the trail exists to hold. An exam pass mark quietly lowered, or a
test result flipped, left a record saying `[redacted]`.

WHAT REPLACES IT
================
Two rules instead of one.

1. Match on whole underscore-separated SEGMENTS, not substrings. "pin" no
   longer fires on "shipping"; "key" no longer fires on "module_key". Bare
   `pass`, `key` and `hash` are gone as terms -- everything genuinely
   sensitive is caught by a more specific one:

       hashed_password -> _password     pin_hash    -> pin_
       password_hash   -> password_     clock_pin   -> _pin
       passcode_hash   -> passcode_     salt        -> salt
       token_sha256    -> token_        smtp_password -> _password
       candidate_token_lookup -> _token_
       currency_api_key, sms_api_key   -> _api_key

   `content_hash` on the two signature tables is no longer redacted. A
   document fingerprint is not a secret, and it is worth more in a trail
   than out of it.

2. An explicit short list of names that still look sensitive but are not.
   `password_min_length` and `password_require_*` are password POLICY -- a
   change to them is a security change somebody should be able to SEE in
   the trail, which is the opposite of a reason to hide it.

Verified against every matching column in this database: nothing that holds
a credential, a token, a PIN, a salt or an API key loses its redaction.

WHAT THIS DOES NOT DO
=====================
It does not go back and un-redact history. Rows already written keep their
`[redacted]` values, because the original value was never stored -- the
trigger redacted before INSERT, so there is nothing to recover. Only
changes from here on carry the real names.

A column added later with a genuinely secret value and an unusual name --
`recovery_code`, say -- will not be caught. The list below is the place to
add it, and it is worth a look whenever a credential column is created.
"""
from alembic import op
import sqlalchemy as sa

revision = 'c4023456789e'
down_revision = 'c3023456789d'
branch_labels = None
depends_on = None


# The only line that differs between the two versions of the function is the
# redaction rule, so the body is built once and the rule is passed in. A
# second hand-maintained copy of eighty lines of PL/pgSQL would drift.
_FUNCTION = r"""
CREATE OR REPLACE FUNCTION audit_row_change() RETURNS TRIGGER AS $$
DECLARE
    old_j   JSONB;
    new_j   JSONB;
    diff    JSONB := '{}'::jsonb;
    k       TEXT;
    rec_id  TEXT;
%(decls)s
BEGIN
    IF TG_OP <> 'INSERT' THEN old_j := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN new_j := to_jsonb(NEW); END IF;

    -- Anything that looks like a credential never reaches the trail. More
    -- people can read an audit log than can read the table it audits.
    IF old_j IS NOT NULL THEN
        FOR k IN SELECT jsonb_object_keys(old_j) LOOP
            IF %(test)s THEN old_j := jsonb_set(old_j, ARRAY[k], '"[redacted]"'::jsonb); END IF;
        END LOOP;
    END IF;
    IF new_j IS NOT NULL THEN
        FOR k IN SELECT jsonb_object_keys(new_j) LOOP
            IF %(test)s THEN new_j := jsonb_set(new_j, ARRAY[k], '"[redacted]"'::jsonb); END IF;
        END LOOP;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        FOR k IN SELECT jsonb_object_keys(new_j) LOOP
            IF (new_j -> k) IS DISTINCT FROM (old_j -> k) THEN
                diff := diff || jsonb_build_object(
                    k, jsonb_build_object('from', old_j -> k, 'to', new_j -> k));
            END IF;
        END LOOP;
        -- An UPDATE that changed nothing is not a change. Recording it would
        -- bury the real ones; every save button in the app fires one.
        IF diff = '{}'::jsonb THEN RETURN NEW; END IF;
    ELSIF TG_OP = 'INSERT' THEN
        FOR k IN SELECT jsonb_object_keys(new_j) LOOP
            diff := diff || jsonb_build_object(
                k, jsonb_build_object('from', NULL, 'to', new_j -> k));
        END LOOP;
    ELSE
        FOR k IN SELECT jsonb_object_keys(old_j) LOOP
            diff := diff || jsonb_build_object(
                k, jsonb_build_object('from', old_j -> k, 'to', NULL));
        END LOOP;
    END IF;

    rec_id := COALESCE(new_j ->> 'id', old_j ->> 'id');

    INSERT INTO record_changes (
        request_id, table_name, record_id, operation, changed,
        user_id, user_name, ip_address, gps_lat, gps_lng, source)
    VALUES (
        NULLIF(current_setting('audit.request_id', true), '')::uuid,
        TG_TABLE_NAME, rec_id, TG_OP, diff,
        NULLIF(current_setting('audit.user_id', true), '')::uuid,
        NULLIF(current_setting('audit.user_name', true), ''),
        NULLIF(current_setting('audit.ip', true), ''),
        NULLIF(current_setting('audit.gps_lat', true), '')::double precision,
        NULLIF(current_setting('audit.gps_lng', true), '')::double precision,
        -- No session context means this did not come through the app. Saying
        -- so is more useful than leaving it blank and letting somebody assume
        -- the trail simply missed it.
        COALESCE(NULLIF(current_setting('audit.source', true), ''),
                 CASE WHEN NULLIF(current_setting('audit.user_id', true), '') IS NULL
                      THEN 'direct-database' ELSE 'app' END));

    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

# Whole segments between underscores, or the whole name. Deliberately no
# bare `pass`, `key` or `hash`: every credential column in this database is
# caught by one of the specific terms instead.
NEW_DECLS = """    sensitive TEXT := '(^|_)(password|passwd|passcode|secret|token|otp|pin|salt|credential|credentials|api_key|secret_key|private_key|access_key|encryption_key|signing_key)($|_)';
    -- Names that match the rule above but hold no credential. Password
    -- POLICY is the clearest case: somebody lowering the minimum length is
    -- making a security change, and the trail should show it, not hide it.
    not_sensitive TEXT := '^(password_min_length|password_require_[a-z_]+|secret_ok)$';"""
NEW_TEST = "k !~* not_sensitive AND k ~* sensitive"

OLD_DECLS = "    sensitive TEXT := '(pass|secret|token|pin|hash|salt|key|otp|credential)';"
OLD_TEST = "k ~* sensitive"


def upgrade():
    op.get_bind().execute(sa.text(
        _FUNCTION % {"decls": NEW_DECLS, "test": NEW_TEST}))


def downgrade():
    op.get_bind().execute(sa.text(
        _FUNCTION % {"decls": OLD_DECLS, "test": OLD_TEST}))
