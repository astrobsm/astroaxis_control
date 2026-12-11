"""Staff headshots, staff numbers, printed ID cards and the verify page.

WHAT THIS MODULE IS FOR
-----------------------
A Bonnesante driver arriving at a hospital store, a marketer calling on a
pharmacy, a technician asking to be let into a plant room: each of them is
asked who they are, and until now the answer was a name and a company polo.
This module issues the card that answers it, and the page that checks the
card is not a photocopy.

WHY THE NUMBER IS ALLOCATED ON THE SERVER
-----------------------------------------
A staff number is printed, laminated and then quoted in waybills, gate books
and incident reports for years. Two people holding BSM-LOG-0007 is not a
display bug; it is two signatures that cannot be told apart afterwards. So
the number comes from a counter row taken with SELECT ... FOR UPDATE inside
the issuing transaction, never from counting the rows already there -- a
count is wrong the moment a card is deleted, and it is wrong concurrently
even when nothing is deleted.

The number, once allocated, belongs to the person and not to the card.
`staff_ids` holds it; `staff_id_cards` references it. A lost card is
replaced with a new card, a new token and the same number, because the
number is what everybody else already wrote down.

WHY THE TOKEN IS A HASH
-----------------------
The QR on the back carries a URL with a 160-bit random token. Anyone holding
the card can read it; that is the point. What must not happen is that
somebody who reaches the database can mint a working QR for a revoked card,
so only sha256(token) is stored, with a unique index on it. Verification
hashes what arrives and looks it up. There is no path from the stored row
back to the printed URL -- which is why re-printing a card uses the stored
PDF-able fields and the ORIGINAL token is unavailable: re-print therefore
re-uses the card row and its QR only if the caller still holds the token,
and otherwise the card must be re-issued. See services/idcards.py, which
makes that choice explicit rather than silently producing a dead QR.

WHY THE PHOTO IS COPIED ONTO THE CARD
-------------------------------------
`staff_photos` is the person's current headshot and changes when they send a
better one. `staff_id_cards.photo` is a frozen copy taken at issue. The
verify page must show the face that is printed on the card in the guard's
hand, not the face in the app today -- otherwise a card issued last year
verifies against a photo nobody at the gate can match, and the check becomes
theatre.

WHY THE VERIFY LOG CANNOT BE EDITED
-----------------------------------
It is the record of who checked which card, when, and what they were told.
It is append-only by trigger.

Revision ID: b1023456789a
Revises: a7023456789z
Create Date: 2026-12-11

"""
from alembic import op
import sqlalchemy as sa


revision = 'b1023456789a'
down_revision = 'a7023456789z'
branch_labels = None
depends_on = None


# The groups the number is cut by. Deliberately a department-level split --
# fine enough that a number says roughly where its holder works, coarse
# enough that a transfer between two lines does not require a new card.
GROUPS = (
    ('PRD', 'Production'),
    ('QC', 'Quality Control'),
    ('STR', 'Stores'),
    ('LOG', 'Logistics'),
    ('SLS', 'Sales'),
    ('MKT', 'Marketing'),
    ('FIN', 'Finance'),
    ('ADM', 'Administration'),
    ('ICT', 'ICT'),
    ('SUP', 'Support Services'),
)


def upgrade():
    conn = op.get_bind()

    # ------------------------------------------------------------------
    # The person's headshot. One per person, replaced in place.
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS staff_photos (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            staff_id    UUID NOT NULL UNIQUE
                        REFERENCES staff(id) ON DELETE CASCADE,

            -- JPEG only, checked by magic bytes on the way in. The browser
            -- centre-crops to 3:4 and encodes before upload, so this is the
            -- only format that ever arrives; refusing the others keeps the
            -- production image free of an imaging library it would
            -- otherwise need purely to re-encode what the device already
            -- encoded correctly.
            mime        TEXT NOT NULL DEFAULT 'image/jpeg',
            bytes       INTEGER NOT NULL,
            width       INTEGER,
            height      INTEGER,
            data        BYTEA NOT NULL,

            -- A smaller copy for lists and for the card. Kept beside the
            -- full one so a staff list of forty faces is forty small reads
            -- rather than forty 80 KB ones.
            thumb       BYTEA,
            thumb_bytes INTEGER,

            uploaded_by      UUID REFERENCES users(id),
            uploaded_by_name TEXT,
            source           TEXT DEFAULT 'camera',  -- camera | file | admin
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))

    # ------------------------------------------------------------------
    # The counter. One row per prefix and group.
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS staff_id_sequences (
            prefix      TEXT NOT NULL,
            grp         TEXT NOT NULL,
            label       TEXT,
            next_number INTEGER NOT NULL DEFAULT 1,
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (prefix, grp)
        )
    """))
    for code, label in GROUPS:
        conn.execute(sa.text("""
            INSERT INTO staff_id_sequences (prefix, grp, label)
            VALUES ('BSM', :g, :l)
            ON CONFLICT (prefix, grp) DO NOTHING
        """), {"g": code, "l": label})

    # ------------------------------------------------------------------
    # The number, which belongs to the person and not to the card.
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS staff_ids (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            staff_id    UUID NOT NULL UNIQUE
                        REFERENCES staff(id) ON DELETE CASCADE,
            staff_no    TEXT NOT NULL UNIQUE,
            prefix      TEXT NOT NULL,
            grp         TEXT NOT NULL,
            seq         INTEGER NOT NULL,
            allocated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            allocated_by      UUID REFERENCES users(id),
            allocated_by_name TEXT,
            UNIQUE (prefix, grp, seq)
        )
    """))

    # ------------------------------------------------------------------
    # The card itself. Every printed value is a snapshot: a card that says
    # "Store Keeper" goes on saying it after the holder is promoted, which
    # is correct -- the card in the drawer has not changed.
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS staff_id_cards (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            staff_id    UUID NOT NULL
                        REFERENCES staff(id) ON DELETE CASCADE,
            staff_no    TEXT NOT NULL,
            full_name   TEXT NOT NULL,
            role_label  TEXT,
            band        TEXT,
            band_label  TEXT,

            -- Printed on the back of the card, and NEVER returned by the
            -- public verify endpoint. The person holding the card chose to
            -- show it to the person in front of them; that is not the same
            -- as publishing it to anybody who scans a photograph of it.
            contact     TEXT,

            photo       BYTEA,
            photo_mime  TEXT,

            token_hash  TEXT NOT NULL UNIQUE,

            issued_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            issued_by       UUID REFERENCES users(id),
            issued_by_name  TEXT,
            expires_on      DATE NOT NULL,

            revoked_at      TIMESTAMPTZ,
            revoked_by      UUID REFERENCES users(id),
            revoked_by_name TEXT,
            revoked_reason  TEXT,

            -- Set when this card replaced an earlier one, so a lost-card
            -- history reads as a chain rather than as four unrelated rows.
            replaces_id     UUID REFERENCES staff_id_cards(id)
                            ON DELETE SET NULL,

            print_count     INTEGER NOT NULL DEFAULT 0,
            last_printed_at TIMESTAMPTZ,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_staff_id_cards_staff
            ON staff_id_cards (staff_id, issued_at DESC)
    """))
    # The one card per person that is currently live. A partial unique index
    # rather than a flag, so "two valid cards for one person" cannot be
    # written at all instead of being cleaned up afterwards.
    conn.execute(sa.text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_staff_id_cards_live
            ON staff_id_cards (staff_id)
         WHERE revoked_at IS NULL
    """))

    # ------------------------------------------------------------------
    # What the card looks like. One row, forced.
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS staff_id_card_settings (
            id              INTEGER PRIMARY KEY DEFAULT 1,
            company_name    TEXT NOT NULL DEFAULT 'AstroBSM',
            company_sub     TEXT DEFAULT 'BonneSante Medicals',
            prefix          TEXT NOT NULL DEFAULT 'BSM',
            tagline         TEXT DEFAULT
                'Advanced wound care, manufactured in Nigeria to '
                'international standard.',
            footer_line     TEXT DEFAULT 'www.bonnesantemedicals.com',
            signatory_name  TEXT,
            signatory_title TEXT DEFAULT 'Authorised Signatory',
            validity_months INTEGER NOT NULL DEFAULT 12,

            -- Both optional. Without a logo the renderer draws the wordmark;
            -- without a signature it prints a blank signing line, which is
            -- honest. A card that silently omits the signature block looks
            -- correct and is not.
            logo_data       BYTEA,
            logo_mime       TEXT,
            signature_data  BYTEA,
            signature_mime  TEXT,

            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_by      UUID REFERENCES users(id),
            updated_by_name TEXT,
            CONSTRAINT ck_staff_id_card_settings_single CHECK (id = 1)
        )
    """))
    conn.execute(sa.text("""
        INSERT INTO staff_id_card_settings (id, signatory_name)
        VALUES (1, 'Managing Director')
        ON CONFLICT (id) DO NOTHING
    """))

    # ------------------------------------------------------------------
    # Every check of every card, including the ones that matched nothing.
    # ------------------------------------------------------------------
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS staff_id_card_verify_log (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            card_id     UUID REFERENCES staff_id_cards(id) ON DELETE SET NULL,

            -- Recorded even when no card matched, so a run of misses from
            -- one address reads as what it is: somebody trying tokens.
            token_hash  TEXT,
            result      TEXT NOT NULL,   -- valid|revoked|expired|not_found
                                         -- |rate_limited
            ip          TEXT,
            user_agent  TEXT,
            checked_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_verify_log_card
            ON staff_id_card_verify_log (card_id, checked_at DESC)
    """))
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_verify_log_ip
            ON staff_id_card_verify_log (ip, checked_at DESC)
    """))

    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION staff_id_card_append_only()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION
                '% is append-only: % is not allowed on it',
                TG_TABLE_NAME, TG_OP;
        END;
        $$ LANGUAGE plpgsql
    """))
    conn.execute(sa.text(
        "DROP TRIGGER IF EXISTS trg_verify_log_append_only"
        " ON staff_id_card_verify_log"))
    conn.execute(sa.text("""
        CREATE TRIGGER trg_verify_log_append_only
        BEFORE UPDATE OR DELETE ON staff_id_card_verify_log
        FOR EACH ROW EXECUTE FUNCTION staff_id_card_append_only()
    """))


def downgrade():
    conn = op.get_bind()
    for stmt in (
        "DROP TRIGGER IF EXISTS trg_verify_log_append_only"
        " ON staff_id_card_verify_log",
        "DROP TABLE IF EXISTS staff_id_card_verify_log",
        "DROP TABLE IF EXISTS staff_id_card_settings",
        "DROP TABLE IF EXISTS staff_id_cards",
        "DROP TABLE IF EXISTS staff_ids",
        "DROP TABLE IF EXISTS staff_id_sequences",
        "DROP TABLE IF EXISTS staff_photos",
        "DROP FUNCTION IF EXISTS staff_id_card_append_only()",
    ):
        conn.execute(sa.text(stmt))
