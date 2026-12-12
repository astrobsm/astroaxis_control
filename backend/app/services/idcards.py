"""Headshots, staff numbers, printed cards, and the check at the gate.

THE TOKEN IS DERIVED, NOT REMEMBERED
====================================
The QR on a card has to survive the card. A supervisor reprinting a damaged
card from a different laptop six months later must produce the same QR, or
the reprint is a different card wearing the same number -- and the holder
would be carrying a code that fails at the gate.

So the token is not random-and-stored. It is

    HMAC-SHA256(SECRET_KEY, "staffcard:" + card_id)

derived afresh whenever it is needed, from a secret that lives only on the
server. The database stores sha256(token) and nothing else, so a reader of
the database cannot mint a working QR; `SECRET_KEY` is required as well, and
that is not in the database.

A re-issue makes a NEW card row with a new id, so it gets a different token
for free, and the old card's token stops verifying the moment the old row is
marked revoked. A re-print is the same row, and therefore the same QR.

WHAT THE VERIFY PAGE IS ALLOWED TO SAY
======================================
`verify()` returns a fixed, small dictionary. It is built by naming fields,
never by handing out a row, because a row grows columns and a `SELECT *`
answer would publish the next one somebody adds. The phone number is on the
card and is deliberately not in that dictionary: showing a card to a guard
is a choice the holder makes once, to one person; a scannable number is a
choice they cannot unmake.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# ---------------------------------------------------------------------------
# Groups
# ---------------------------------------------------------------------------

GROUPS = {
    "PRD": "Production",
    "QC": "Quality Control",
    "STR": "Stores",
    "LOG": "Logistics",
    "SLS": "Sales",
    "MKT": "Marketing",
    "FIN": "Finance",
    "ADM": "Administration",
    "ICT": "ICT",
    "SUP": "Support Services",
}

# Words that place a position in a group. Ordered most specific first, since
# "production manager" contains both "production" and "manager".
_GROUP_HINTS = (
    ("QC", ("quality", "qc", "qa", "analyst", "laborator")),
    ("STR", ("store", "warehouse", "stock keeper", "inventory")),
    ("LOG", ("driver", "logistic", "dispatch", "delivery", "rider",
             "fleet")),
    ("SLS", ("sales", "representative", "rep ", "distributor", "account "
             "officer")),
    ("MKT", ("marketing", "brand", "promot", "detailing")),
    ("FIN", ("account", "finance", "cashier", "treasur", "audit", "payroll")),
    ("ICT", ("ict", "it ", "developer", "software", "network", "system")),
    ("SUP", ("clean", "security", "guard", "gardener", "steward", "cook",
             "support")),
    ("PRD", ("production", "operator", "machine", "mixer", "packag",
             "blend", "technician", "factory")),
    ("ADM", ("admin", "secretar", "front desk", "receptionist", "hr ",
             "human resource", "manager", "officer")),
)


def group_for(position: Optional[str]) -> str:
    """A first guess at the group from the person's position.

    A guess, shown in the issue dialog for a human to correct. Nothing is
    allocated from it without somebody confirming, because the group becomes
    part of a number that is then permanent.
    """
    p = f" {(position or '').lower()} "
    for code, words in _GROUP_HINTS:
        if any(w in p for w in words):
            return code
    return "ADM"


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

def _secret() -> bytes:
    return (os.getenv("SECRET_KEY") or "astroaxis").encode()


# 22 base64 characters is 132 bits, over the 128 the brief asks for, and
# short enough that the whole verify URL fits a QR the eye reads as a small
# square on the back of a card rather than as a block that crowds out the
# signature. Every character cut from the URL takes a row of modules out of
# the printed code, and a denser code is the first thing to fail when the
# card is scanned through scratched lamination.
TOKEN_CHARS = 22


def derive_token(card_id) -> str:
    """The card's QR token. Same card, same token, forever."""
    mac = hmac.new(_secret(), f"staffcard:{card_id}".encode(),
                   hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")[:TOKEN_CHARS]


def token_hash(token: str) -> str:
    """What the database stores. sha256, as the brief asks."""
    return hashlib.sha256((token or "").encode()).hexdigest()


def public_base() -> str:
    return (os.getenv("PUBLIC_BASE_URL")
            or os.getenv("APP_BASE_URL")
            or "https://astroaxis-control.com").rstrip("/")


def verify_url(token: str) -> str:
    """What the QR encodes."""
    return f"{public_base()}/verify-staff/{token}"


# ---------------------------------------------------------------------------
# Headshots
# ---------------------------------------------------------------------------

MAX_PHOTO_BYTES = 300 * 1024

# JPEG, and only JPEG. The capture control in the browser centre-crops to
# 3:4, resizes to 600px and encodes before upload, so this is what arrives.
# Accepting PNG and WebP as well would mean the card renderer needed an
# imaging library to turn them into something reportlab can place, and the
# production image would gain a dependency to re-do work the device already
# did correctly.
JPEG_MAGIC = b"\xff\xd8\xff"


def check_jpeg(raw: bytes) -> None:
    if not raw:
        raise ValueError("No image was received.")
    if len(raw) > MAX_PHOTO_BYTES:
        raise ValueError(
            f"That photo is {len(raw) // 1024} KB. The limit is "
            f"{MAX_PHOTO_BYTES // 1024} KB -- retake it with the camera "
            "button, which shrinks it for you.")
    if not raw.startswith(JPEG_MAGIC):
        raise ValueError(
            "Only JPEG photographs are accepted. Use the camera button, "
            "which converts whatever you pick.")
    if raw[-2:] != b"\xff\xd9":
        # Truncated uploads are common on a dropping mobile connection and
        # produce a half-grey face on the printed card, which nobody looks
        # at closely until it is laminated.
        raise ValueError("That photo did not arrive complete. Try again.")


def decode_data_url(value: str) -> bytes:
    """Take the `data:image/jpeg;base64,...` the browser canvas produces."""
    if not value:
        raise ValueError("No image was received.")
    if "," in value and value.lower().startswith("data:"):
        header, _, payload = value.partition(",")
        if "image/jpeg" not in header.lower():
            raise ValueError("Only JPEG photographs are accepted.")
    else:
        payload = value
    try:
        return base64.b64decode(payload, validate=True)
    except Exception:
        raise ValueError("That image could not be read.")


async def save_photo(session: AsyncSession, *, staff_id, data_url: str,
                     thumb_url: Optional[str] = None, user=None,
                     source: str = "camera",
                     width: Optional[int] = None,
                     height: Optional[int] = None) -> dict:
    raw = decode_data_url(data_url)
    check_jpeg(raw)
    thumb = None
    if thumb_url:
        thumb = decode_data_url(thumb_url)
        check_jpeg(thumb)

    exists = (await session.execute(text(
        "SELECT id FROM staff_photos WHERE staff_id = :s"),
        {"s": str(staff_id)})).first()
    params = {
        "s": str(staff_id), "b": len(raw), "d": raw, "t": thumb,
        "tb": len(thumb) if thumb else None,
        "w": width, "h": height, "src": source,
        "u": str(user.id) if user is not None else None,
        "un": (getattr(user, "full_name", None)
               or getattr(user, "username", None)) if user is not None
              else None,
    }
    if exists:
        await session.execute(text("""
            UPDATE staff_photos
               SET mime = 'image/jpeg', bytes = :b, data = :d, thumb = :t,
                   thumb_bytes = :tb, width = :w, height = :h,
                   source = :src, uploaded_by = :u, uploaded_by_name = :un,
                   updated_at = now()
             WHERE staff_id = :s
        """), params)
    else:
        await session.execute(text("""
            INSERT INTO staff_photos
                (staff_id, mime, bytes, data, thumb, thumb_bytes,
                 width, height, source, uploaded_by, uploaded_by_name)
            VALUES (:s, 'image/jpeg', :b, :d, :t, :tb, :w, :h, :src, :u, :un)
        """), params)
    await session.commit()
    return {"ok": True, "bytes": len(raw)}


async def get_photo(session: AsyncSession, *, staff_id,
                    thumb: bool = False) -> Optional[bytes]:
    col = "COALESCE(thumb, data)" if thumb else "data"
    row = (await session.execute(text(
        f"SELECT {col} AS img FROM staff_photos WHERE staff_id = :s"),
        {"s": str(staff_id)})).first()
    return bytes(row[0]) if row and row[0] is not None else None


async def photo_status(session: AsyncSession, *, staff_ids=None) -> dict:
    """Who has a photograph. Drives the 'ask for their photo first' notice."""
    rows = (await session.execute(text(
        "SELECT staff_id FROM staff_photos"))).all()
    have = {str(r[0]) for r in rows}
    if staff_ids is None:
        return {"have": sorted(have)}
    return {str(s): (str(s) in have) for s in staff_ids}


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

async def allocate_staff_no(session: AsyncSession, *, staff_id, grp: str,
                            user=None) -> dict:
    """The person's number, allocated once and kept for life.

    The counter row is taken with FOR UPDATE, so two supervisors issuing
    cards at the same moment queue instead of both reading 7. This needs the
    network and a live database -- there is no offline path, and the UI says
    so, because an offline allocation is a guess at what the counter will be
    and a guess here is a duplicate badge.
    """
    grp = (grp or "").strip().upper()
    if grp not in GROUPS:
        raise ValueError(
            f"{grp!r} is not one of the staff groups: "
            + ", ".join(sorted(GROUPS)))

    existing = (await session.execute(text("""
        SELECT staff_no, prefix, grp, seq FROM staff_ids WHERE staff_id = :s
    """), {"s": str(staff_id)})).mappings().first()
    if existing:
        # Already has one. Keeping it is the whole point; the group they are
        # being carded under today does not rewrite the number other people
        # already have in their gate books.
        return dict(existing) | {"allocated": False}

    prefix = (await session.execute(text(
        "SELECT prefix FROM staff_id_card_settings WHERE id = 1"))
    ).scalar() or "BSM"

    row = (await session.execute(text("""
        SELECT next_number FROM staff_id_sequences
         WHERE prefix = :p AND grp = :g
           FOR UPDATE
    """), {"p": prefix, "g": grp})).first()
    if row is None:
        await session.execute(text("""
            INSERT INTO staff_id_sequences (prefix, grp, label, next_number)
            VALUES (:p, :g, :l, 1)
            ON CONFLICT (prefix, grp) DO NOTHING
        """), {"p": prefix, "g": grp, "l": GROUPS[grp]})
        row = (await session.execute(text("""
            SELECT next_number FROM staff_id_sequences
             WHERE prefix = :p AND grp = :g FOR UPDATE
        """), {"p": prefix, "g": grp})).first()
    seq = int(row[0])
    staff_no = f"{prefix}-{grp}-{seq:04d}"

    await session.execute(text("""
        UPDATE staff_id_sequences
           SET next_number = next_number + 1, updated_at = now()
         WHERE prefix = :p AND grp = :g
    """), {"p": prefix, "g": grp})
    await session.execute(text("""
        INSERT INTO staff_ids
            (staff_id, staff_no, prefix, grp, seq, allocated_by,
             allocated_by_name)
        VALUES (:s, :no, :p, :g, :q, :u, :un)
    """), {"s": str(staff_id), "no": staff_no, "p": prefix, "g": grp,
           "q": seq,
           "u": str(user.id) if user is not None else None,
           "un": (getattr(user, "full_name", None)
                  or getattr(user, "username", None)) if user is not None
                 else None})
    return {"staff_no": staff_no, "prefix": prefix, "grp": grp, "seq": seq,
            "allocated": True}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

_SETTINGS_FIELDS = ("company_name", "company_sub", "prefix", "tagline",
                    "footer_line", "signatory_name", "signatory_title",
                    "validity_months")


async def get_settings(session: AsyncSession, *, with_images: bool = False
                       ) -> dict:
    cols = ", ".join(_SETTINGS_FIELDS) + ", updated_at, updated_by_name"
    row = (await session.execute(text(f"""
        SELECT {cols},
               (logo_data IS NOT NULL) AS has_logo,
               (signature_data IS NOT NULL) AS has_signature
        FROM staff_id_card_settings WHERE id = 1
    """))).mappings().first()
    if not row:
        # The migration seeds it; a database restored without the seed row
        # should still render a card rather than refuse to.
        return {"company_name": "AstroBSM", "company_sub":
                "BonneSante Medicals", "prefix": "BSM",
                "tagline": "", "footer_line": "www.bonnesantemedicals.com",
                "signatory_name": "Managing Director",
                "signatory_title": "Authorised Signatory",
                "validity_months": 12, "has_logo": False,
                "has_signature": False}
    out = dict(row)
    if with_images:
        img = (await session.execute(text(
            "SELECT logo_data, signature_data"
            " FROM staff_id_card_settings WHERE id = 1"))).first()
        out["logo_data"] = bytes(img[0]) if img and img[0] else None
        out["signature_data"] = bytes(img[1]) if img and img[1] else None
    return out


async def update_settings(session: AsyncSession, *, data: dict, user) -> dict:
    sets, params = [], {
        "u": str(user.id),
        "un": getattr(user, "full_name", None) or getattr(
            user, "username", None)}
    for f in _SETTINGS_FIELDS:
        if f in data:
            sets.append(f"{f} = :{f}")
            params[f] = data[f]
    for field, key in (("logo", "logo_data"), ("signature",
                                               "signature_data")):
        if data.get(f"{field}_jpeg"):
            raw = decode_data_url(data[f"{field}_jpeg"])
            check_jpeg(raw)
            sets.append(f"{key} = :{key}")
            sets.append(f"{field}_mime = 'image/jpeg'")
            params[key] = raw
    if not sets:
        return await get_settings(session)
    await session.execute(text(f"""
        UPDATE staff_id_card_settings
           SET {', '.join(sets)}, updated_at = now(),
               updated_by = :u, updated_by_name = :un
         WHERE id = 1
    """), params)
    await session.commit()
    return await get_settings(session)


# ---------------------------------------------------------------------------
# Cards
# ---------------------------------------------------------------------------

async def _staff_row(session: AsyncSession, staff_id) -> dict:
    row = (await session.execute(text("""
        SELECT id, employee_id, first_name, last_name, phone, position,
               is_active
        FROM staff WHERE id = :i
    """), {"i": str(staff_id)})).mappings().first()
    if not row:
        raise LookupError("That staff member does not exist.")
    return dict(row)


def _full_name(staff: dict) -> str:
    return " ".join(x for x in (staff.get("first_name"),
                                staff.get("last_name")) if x).strip()


async def issue_card(session: AsyncSession, *, staff_id, user,
                     grp: Optional[str] = None,
                     role_label: Optional[str] = None,
                     replaces_id=None,
                     reissue_reason: Optional[str] = None) -> dict:
    """Allocate a number if needed, freeze the printed values, issue a card.

    Returns the token. It is derived, so it can be derived again -- the
    return value is a convenience, not the only copy.
    """
    staff = await _staff_row(session, staff_id)
    photo = await get_photo(session, staff_id=staff_id, thumb=True)
    if not photo:
        raise ValueError(
            f"{_full_name(staff)} has no photograph yet. Ask for their "
            "photo first -- a card without a face is not an ID card.")

    grp = (grp or group_for(staff.get("position"))).upper()
    number = await allocate_staff_no(session, staff_id=staff_id, grp=grp,
                                     user=user)

    settings = await get_settings(session)
    months = int(settings.get("validity_months") or 12)
    expires_on = date.today() + timedelta(days=int(months * 30.44))

    # Retire whatever is live, so the partial unique index is satisfied and
    # so the old QR stops answering VALID the moment the new card exists.
    live = (await session.execute(text("""
        SELECT id FROM staff_id_cards
         WHERE staff_id = :s AND revoked_at IS NULL
    """), {"s": str(staff_id)})).first()
    if live:
        if replaces_id is None:
            replaces_id = live[0]
        await session.execute(text("""
            UPDATE staff_id_cards
               SET revoked_at = now(), revoked_by = :u,
                   revoked_by_name = :un, revoked_reason = :r
             WHERE id = :i
        """), {"i": str(live[0]), "u": str(user.id),
               "un": getattr(user, "full_name", None) or getattr(
                   user, "username", None),
               "r": reissue_reason or "replaced"})

    card_id = uuid.uuid4()
    token = derive_token(card_id)
    grp_label = GROUPS.get(number["grp"], number["grp"])
    await session.execute(text("""
        INSERT INTO staff_id_cards
            (id, staff_id, staff_no, full_name, role_label, band, band_label,
             contact, photo, photo_mime, token_hash, issued_by,
             issued_by_name, expires_on, replaces_id)
        VALUES (:id, :s, :no, :name, :role, :band, :bandl, :contact, :photo,
                'image/jpeg', :th, :u, :un, :exp, :rep)
    """), {
        "id": str(card_id), "s": str(staff_id), "no": number["staff_no"],
        "name": _full_name(staff),
        "role": role_label or staff.get("position") or grp_label,
        "band": number["grp"], "bandl": grp_label,
        "contact": staff.get("phone"), "photo": photo,
        "th": token_hash(token),
        "u": str(user.id),
        "un": getattr(user, "full_name", None) or getattr(
            user, "username", None),
        "exp": expires_on, "rep": str(replaces_id) if replaces_id else None,
    })
    await session.commit()
    return {
        "ok": True, "card_id": str(card_id), "staff_no": number["staff_no"],
        "number_allocated": number["allocated"],
        "expires_on": expires_on.isoformat(),
        "verify_url": verify_url(token),
        "replaced": str(replaces_id) if replaces_id else None,
    }


async def reissue_card(session: AsyncSession, *, staff_id, user,
                       reason: str) -> dict:
    if not (reason or "").strip():
        raise ValueError("Say why the card is being replaced.")
    return await issue_card(session, staff_id=staff_id, user=user,
                            reissue_reason=reason.strip())


async def revoke_card(session: AsyncSession, *, card_id, user,
                      reason: str) -> dict:
    if not (reason or "").strip():
        raise ValueError("Say why the card is being revoked.")
    res = await session.execute(text("""
        UPDATE staff_id_cards
           SET revoked_at = now(), revoked_by = :u, revoked_by_name = :un,
               revoked_reason = :r
         WHERE id = :i AND revoked_at IS NULL
    """), {"i": str(card_id), "u": str(user.id),
           "un": getattr(user, "full_name", None) or getattr(
               user, "username", None),
           "r": reason.strip()})
    await session.commit()
    if res.rowcount == 0:
        raise LookupError("That card does not exist, or is already revoked.")
    return {"ok": True, "status": "revoked"}


def _status(row) -> str:
    if row.get("revoked_at"):
        return "revoked"
    exp = row.get("expires_on")
    if exp and exp < date.today():
        return "expired"
    return "valid"


async def list_cards(session: AsyncSession, *, staff_id=None,
                     status: Optional[str] = None) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT c.id, c.staff_id, c.staff_no, c.full_name, c.role_label,
               c.band, c.band_label, c.issued_at, c.issued_by_name,
               c.expires_on, c.revoked_at, c.revoked_by_name,
               c.revoked_reason, c.print_count, c.last_printed_at,
               c.replaces_id,
               (c.photo IS NOT NULL) AS has_photo,
               s.employee_id, s.is_active,
               -- What this card would print as its contact if printed
               -- now: the live staff phone, or the copy taken at issue.
               COALESCE(NULLIF(TRIM(s.phone), ''),
                        NULLIF(TRIM(c.contact), '')) AS contact
        FROM staff_id_cards c
        JOIN staff s ON s.id = c.staff_id
        WHERE (CAST(:s AS uuid) IS NULL OR c.staff_id = CAST(:s AS uuid))
        ORDER BY c.issued_at DESC
    """), {"s": str(staff_id) if staff_id else None})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["status"] = _status(d)
        # Said plainly, because a card is printed on plastic and handed
        # over: finding out afterwards is finding out too late.
        d["has_contact"] = bool(d.get("contact"))
        if not d["has_contact"]:
            d["contact_note"] = (
                "No phone number is on this person's staff record, so this "
                "card will print with no contact. Add their phone and print "
                "again -- the card does not need reissuing, and reissuing "
                "would stop the QR on any copy already in their wallet.")
        if status and d["status"] != status:
            continue
        out.append(d)
    return out


async def card_token(session: AsyncSession, *, card_id) -> str:
    """The card's own token, for the managers who may print it.

    Re-derived rather than read. The stored hash is checked against it, so a
    row whose hash does not match -- a restore from a database carrying a
    different SECRET_KEY, say -- is caught here rather than printed onto a
    card whose QR answers "not found".
    """
    row = (await session.execute(text(
        "SELECT id, token_hash FROM staff_id_cards WHERE id = :i"),
        {"i": str(card_id)})).mappings().first()
    if not row:
        raise LookupError("That card does not exist.")
    token = derive_token(row["id"])
    if not hmac.compare_digest(token_hash(token), row["token_hash"]):
        raise RuntimeError(
            "This card's QR code cannot be regenerated on this server: the "
            "signing secret has changed since it was issued. Re-issue the "
            "card (the staff number is kept).")
    return token


# ---------------------------------------------------------------------------
# The contact number
# ---------------------------------------------------------------------------

def normalise_staff_phone(value):
    """A Nigerian mobile number, in one shape, or a refusal saying why.

    Returns the number to store. Raises ValueError with a sentence a person
    can act on -- "that is not a valid phone number" tells somebody staring
    at eleven digits nothing at all.

    Stored as 0XXXXXXXXXX because that is what somebody in Enugu reads off
    a card and dials. +234 is accepted and converted; a number typed with
    spaces, dashes or brackets is cleaned rather than refused, because
    people paste numbers from contacts.
    """
    raw = (value or "").strip()
    if not raw:
        raise ValueError("Type the phone number.")

    digits = "".join(ch for ch in raw if ch.isdigit())
    plus = raw.lstrip().startswith("+")

    if digits.startswith("234") and (plus or len(digits) >= 13):
        rest = digits[3:]
        if len(rest) != 10:
            raise ValueError(
                f"A +234 number has 10 digits after the 234. {raw!r} has "
                f"{len(rest)}.")
        return "0" + rest

    if len(digits) == 11 and digits.startswith("0"):
        return digits

    if len(digits) == 10 and not digits.startswith("0"):
        # 8031234567 -- the leading zero left off, which happens constantly.
        return "0" + digits

    raise ValueError(
        f"A Nigerian mobile number is 11 digits starting 0, or +234 and 10 "
        f"digits. {raw!r} has {len(digits)} digit(s). If this is a number "
        "from outside Nigeria, record it on the staff record instead.")


async def set_staff_phone(session: AsyncSession, *, staff_id, phone,
                          user) -> dict:
    """Set a staff member's phone, so their card can print a contact.

    Narrow on purpose. This is reachable with the idCards grant and it
    writes ONE column; it is not a route into editing staff records.

    The card is NOT reissued. The card prints the live number, so the next
    print carries it -- and reissuing would derive a new QR and stop any
    printed copy already in a wallet from verifying, which is a serious
    thing to do over a phone number.
    """
    row = (await session.execute(text(
        "SELECT id, first_name, last_name, phone FROM staff WHERE id = :i"),
        {"i": str(staff_id)})).mappings().first()
    if not row:
        raise LookupError("That staff member does not exist.")

    cleaned = normalise_staff_phone(phone)
    before = (row["phone"] or "").strip()

    # Compared on the last ten digits at BOTH ends. Records hold a mix of
    # "08031234567" and "+234 803 123 4567" for the same line, and a
    # comparison that normalised only one side would never find a clash --
    # which is the whole thing this is for.
    clash = (await session.execute(text(
        "SELECT first_name, last_name FROM staff"
        " WHERE id <> :i"
        "   AND right(regexp_replace(coalesce(phone, ''), '[^0-9]', '',"
        "                            'g'), 10) = :d"),
        {"i": str(staff_id), "d": cleaned[-10:]}
    )).mappings().first()

    await session.execute(text(
        "UPDATE staff SET phone = :p WHERE id = :i"),
        {"p": cleaned, "i": str(staff_id)})
    await session.commit()

    name = _full_name(dict(row))
    note = (f"{name} will print {cleaned} on their card from the next print. "
            "The card has not been reissued and its QR still works.")
    if clash:
        other = " ".join(x for x in (clash["first_name"], clash["last_name"])
                         if x)
        # Not refused: two people genuinely can share a phone. But said,
        # because the likelier explanation is a typo.
        note += (f" Note: {other} already has this number. If that is not "
                 "deliberate, one of them is wrong.")

    return {"ok": True, "staff_id": str(staff_id), "phone": cleaned,
            "changed": cleaned != before, "previous": before or None,
            "shared_with": " ".join(
                x for x in (clash["first_name"], clash["last_name"]) if x)
            if clash else None,
            "note": note}


async def roster(session: AsyncSession) -> list[dict]:
    """Everybody who could be carded, with what is missing."""
    rows = (await session.execute(text("""
        SELECT s.id, s.employee_id, s.first_name, s.last_name, s.position,
               s.phone, s.is_active,
               (p.staff_id IS NOT NULL) AS has_photo,
               n.staff_no,
               c.id AS card_id, c.expires_on, c.revoked_at
        FROM staff s
        LEFT JOIN staff_photos p ON p.staff_id = s.id
        LEFT JOIN staff_ids n ON n.staff_id = s.id
        LEFT JOIN staff_id_cards c
               ON c.staff_id = s.id AND c.revoked_at IS NULL
        WHERE s.is_active IS NOT FALSE
        ORDER BY s.first_name, s.last_name
    """))).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["full_name"] = _full_name(d)
        d["suggested_group"] = d.get("staff_no", "")[4:7] if d.get(
            "staff_no") else group_for(d.get("position"))
        d["card_status"] = _status(d) if d.get("card_id") else "none"
        out.append(d)
    return out


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------

VERIFY_RATE_WINDOW_SECONDS = 60
VERIFY_RATE_LIMIT = 20


async def verify(session: AsyncSession, *, token: str,
                 ip: Optional[str] = None,
                 user_agent: Optional[str] = None) -> dict:
    """Answer a scan. Public, anonymous, rate-limited, logged.

    Returns a dictionary built field by field. The phone number printed on
    the card is NOT in it.
    """
    th = token_hash(token)

    since = datetime.now(timezone.utc) - timedelta(
        seconds=VERIFY_RATE_WINDOW_SECONDS)
    if ip:
        recent = (await session.execute(text("""
            SELECT count(*) FROM staff_id_card_verify_log
             WHERE ip = :ip AND checked_at > :since
        """), {"ip": ip, "since": since})).scalar() or 0
        if recent >= VERIFY_RATE_LIMIT:
            await _log_check(session, card_id=None, token_hash_=th,
                             result="rate_limited", ip=ip, ua=user_agent)
            raise PermissionError(
                "Too many checks from this connection. Wait a minute and "
                "scan again.")

    row = (await session.execute(text("""
        SELECT id, staff_no, full_name, role_label, band_label, expires_on,
               revoked_at, revoked_reason, issued_at,
               (photo IS NOT NULL) AS has_photo
        FROM staff_id_cards WHERE token_hash = :h
    """), {"h": th})).mappings().first()

    if not row:
        await _log_check(session, card_id=None, token_hash_=th,
                         result="not_found", ip=ip, ua=user_agent)
        return {"found": False, "valid": False, "reason": "not_found",
                "message": "This code does not match any card issued by "
                           "AstroBSM BonneSante Medicals."}

    card = dict(row)
    status = _status(card)
    await _log_check(session, card_id=card["id"], token_hash_=th,
                     result=status, ip=ip, ua=user_agent)

    message = {
        "valid": "This is a current AstroBSM staff identification card.",
        "revoked": "This card has been withdrawn and is no longer valid.",
        "expired": "This card expired and is no longer valid.",
    }[status]

    return {
        "found": True,
        "valid": status == "valid",
        "reason": status,
        "message": message,
        "staff_no": card["staff_no"],
        "full_name": card["full_name"],
        "role_label": card["role_label"],
        "band": card["band_label"],
        "issued_on": card["issued_at"].date().isoformat()
                     if card.get("issued_at") else None,
        "expires_on": card["expires_on"].isoformat()
                      if card.get("expires_on") else None,
        "has_photo": bool(card["has_photo"]),
        "company": "AstroBSM - BonneSante Medicals",
        # Deliberately absent: contact. See the module docstring.
    }


async def verify_photo(session: AsyncSession, *, token: str
                       ) -> Optional[bytes]:
    """The face printed on that card. Frozen at issue, not the current one."""
    row = (await session.execute(text(
        "SELECT photo FROM staff_id_cards WHERE token_hash = :h"),
        {"h": token_hash(token)})).first()
    return bytes(row[0]) if row and row[0] is not None else None


async def _log_check(session: AsyncSession, *, card_id, token_hash_,
                     result: str, ip, ua) -> None:
    try:
        await session.execute(text("""
            INSERT INTO staff_id_card_verify_log
                (card_id, token_hash, result, ip, user_agent)
            VALUES (:c, :h, :r, :ip, :ua)
        """), {"c": str(card_id) if card_id else None, "h": token_hash_,
               "r": result, "ip": ip, "ua": (ua or "")[:500]})
        await session.commit()
    except Exception:
        # A gate check must not fail because its own logging failed.
        await session.rollback()


async def verify_history(session: AsyncSession, *, card_id,
                         limit: int = 50) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT result, ip, user_agent, checked_at
        FROM staff_id_card_verify_log
        WHERE card_id = :c ORDER BY checked_at DESC LIMIT :n
    """), {"c": str(card_id), "n": limit})).mappings().all()
    return [dict(r) for r in rows]
