"""Advertising a vacancy, and everything that arrives because of it.

THE LINK IS THE WHOLE POINT
===========================
Bonnesante hires by sending a message. A WhatsApp broadcast, a church
noticeboard, a post in a group of nursing graduates. What that message has
always lacked is somewhere for the reply to land, so replies land in one
person's phone and the hiring stops when that phone is lost.

`publish_opening` issues a link. The message that carries it is generated
here, because the owner asked for "a link with the message stating the
category of staff needed" -- that is one artefact, not two, and a link
pasted under somebody's own improvised wording is how applicants end up
sending CVs to a personal number.

THE TOKEN IS SHOWN ONCE
=======================
Only `apply_token_lookup`, an HMAC fingerprint, is stored. The link itself
is returned by the call that creates it and never again. Reissuing makes a
new link and kills the old one -- which is the right behaviour for a job
advert and the wrong behaviour to discover by accident, so `reissue` says so
in its return value.

SCREENING IS A CALCULATION, NOT A VERDICT
=========================================
`screen_application` compares what the applicant typed against the
thresholds on the opening and returns a number with the individual checks
beside it. It never sets a status by itself. A human shortlists, and can
shortlist somebody the screen scored 40 -- the flags are there to be argued
with. A screen that silently rejected would be the single most consequential
unreviewed decision in this module.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.job_profiles import PROFILES

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

# The categories of staff this factory actually hires. Constrained, because
# the category selects a question bank: free text would generate a paper of
# generic questions and nobody would notice it had stopped being relevant.
STAFF_CATEGORIES = {
    "production_operator": "Production operator",
    "production_supervisor": "Production supervisor",
    "quality_control": "Quality control officer",
    "store_keeper": "Store keeper",
    "house_keeper": "House keeper (factory housekeeping)",
    "logistics_driver": "Driver / logistics",
    "sales_representative": "Sales representative",
    "marketing_officer": "Marketing officer",
    "accountant": "Accountant",
    "nurse_clinical": "Nurse / clinical support",
    "admin_officer": "Administrative officer",
    "support_services": "Support services (cleaning, security)",
    "it_officer": "IT officer",
    "intern_nysc": "Intern / NYSC",
}

EMPLOYMENT_TYPES = ("full_time", "part_time", "contract", "internship",
                    "nysc", "locum")


def default_job_title(category: str) -> str:
    """The job title to advertise when nobody typed one.

    The STAFF_CATEGORIES label is written to be unambiguous in a dropdown
    -- "House keeper (factory housekeeping)", "Support services (cleaning,
    security)" -- which is exactly wrong on a public advert, where it reads
    as though the company could not decide what the post is called. The
    job profile carries a real title, so use that and keep the label for
    the dropdown it was written for.
    """
    profile = PROFILES.get(category) or {}
    return (profile.get("title") or "").strip() or STAFF_CATEGORIES.get(
        category, category)


# The ladder a Nigerian application form produces. Ranked so "HND" and
# "B.Sc" can be compared at all; the ranking is deliberately flat between
# HND and BSc because treating one as junior to the other is a policy
# decision, not a fact, and this company has not taken it.
QUALIFICATION_RANK = {
    "none": 0, "fslc": 1, "ssce": 2, "waec": 2, "neco": 2, "gce": 2,
    "trade_test": 3, "nce": 4, "ond": 4, "nd": 4,
    "hnd": 6, "bsc": 6, "ba": 6, "beng": 6, "bpharm": 7, "bnsc": 6,
    "rn": 5, "rm": 5,
    "pgd": 7, "msc": 8, "mba": 8, "mpharm": 8, "mbbs": 9, "phd": 10,
}

APPLICATION_STATUSES = (
    "received", "screened", "shortlisted", "rejected", "invited",
    "tested", "interviewed", "offered", "accepted", "declined",
    "hired", "withdrawn",
)


# ---------------------------------------------------------------------------
# Tokens and references
# ---------------------------------------------------------------------------

def new_token() -> str:
    """A link credential. 24 random bytes, url-safe."""
    return secrets.token_urlsafe(24)


def fingerprint(token: str, *, purpose: str) -> str:
    """A searchable fingerprint of a link token.

    The same construction as `fulfilment.token_lookup`, with one addition:
    the purpose goes into the message. Without it an application token and a
    delivery token of the same string would fingerprint identically, and a
    future lookup written against the wrong table would quietly succeed.

    Safe to index: the token is 24 random bytes, so there is no dictionary to
    run against the fingerprint. The same is NOT true of a PIN, which is why
    PINs in this codebase are salted per row instead.
    """
    pepper = (os.getenv("SECRET_KEY") or "astroaxis").encode()
    msg = f"{purpose}:{token or ''}".encode()
    return hmac.new(pepper, msg, hashlib.sha256).hexdigest()


async def _next_ref(session: AsyncSession, *, table: str, prefix: str) -> str:
    """A human reference: BSM-JOB-2026-0007.

    Counted per calendar year from the rows already there rather than from a
    sequence, so that restoring a backup does not start handing out
    references that are already printed on somebody's offer letter.
    """
    year = datetime.now(timezone.utc).year
    like = f"{prefix}-{year}-%"
    n = (await session.execute(
        text(f"SELECT count(*) FROM {table} WHERE ref LIKE :l"),
        {"l": like})).scalar() or 0
    return f"{prefix}-{year}-{n + 1:04d}"


# ---------------------------------------------------------------------------
# The trail
# ---------------------------------------------------------------------------

async def log_event(session: AsyncSession, *, event_type: str,
                    opening_id=None, application_id=None, pack_id=None,
                    actor=None, actor_label: Optional[str] = None,
                    detail: Optional[dict] = None,
                    where: Optional[dict] = None) -> None:
    """Append to the trail. Never raises: a trail that can block the thing
    it is recording gets removed by the next person who is in a hurry."""
    w = where or {}
    try:
        await session.execute(text("""
            INSERT INTO recruitment_events
                (event_type, opening_id, application_id, pack_id,
                 actor_user_id, actor_label, detail, ip, lat, lng, gps_status)
            VALUES (:t, :o, :a, :p, :u, :label, CAST(:d AS JSONB),
                    :ip, :lat, :lng, :gs)
        """), {
            "t": event_type,
            "o": str(opening_id) if opening_id else None,
            "a": str(application_id) if application_id else None,
            "p": str(pack_id) if pack_id else None,
            "u": str(getattr(actor, "id", "")) or None if actor else None,
            "label": actor_label or (
                getattr(actor, "full_name", None)
                or getattr(actor, "username", None) if actor else None),
            "d": json.dumps(detail or {}),
            "ip": w.get("ip"), "lat": w.get("lat"), "lng": w.get("lng"),
            "gs": w.get("gps_status"),
        })
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Openings
# ---------------------------------------------------------------------------

def clean_screen_criteria(raw: Any) -> dict:
    """Make screening thresholds safe to store and safe to compare against.

    The form sends every number as a string and an untouched number field as
    "". `analyse` treats `min_years` as set whenever it is not None, so a
    stored "" reached `float("")` and raised -- the screening route answered
    500 for an opening whose only fault was a box nobody typed in.

    An unusable value is DROPPED rather than defaulted. A threshold that is
    absent is reported as "not compared" and carries no weight either way,
    which is the honest outcome; inventing a zero would silently fail every
    applicant who left the matching field blank.
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}

    qual = str(raw.get("min_qualification") or "").strip().lower()
    if qual in QUALIFICATION_RANK:
        out["min_qualification"] = qual

    for key in ("min_years", "salary_ceiling"):
        value = raw.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number >= 0:
            out[key] = number

    if raw.get("licence_required"):
        out["licence_required"] = True

    words = raw.get("keywords")
    if isinstance(words, str):
        words = words.split(",")
    if isinstance(words, (list, tuple)):
        seen, kept = set(), []
        for word in words:
            word = str(word).strip().lower()
            if word and word not in seen:
                seen.add(word)
                kept.append(word)
        if kept:
            out["keywords"] = kept

    return out


async def create_opening(session: AsyncSession, *, data: dict, user) -> dict:
    """Draft a vacancy. Drafts carry no link: nothing to leak yet."""
    category = (data.get("staff_category") or "").strip()
    if category not in STAFF_CATEGORIES:
        raise ValueError(
            "Choose the category of staff needed from the list. "
            f"Got {category!r}.")
    etype = (data.get("employment_type") or "full_time").strip()
    if etype not in EMPLOYMENT_TYPES:
        raise ValueError(f"{etype!r} is not an employment type.")

    # Blank means "use the category name", which is what the form promises.
    # Strip BEFORE falling back, so a field holding only spaces counts as
    # blank rather than stripping down to nothing after the fallback is past.
    title = (data.get("title") or "").strip() or default_job_title(category)
    if len(title) < 3:
        raise ValueError("A job title needs at least three characters.")

    ref = await _next_ref(session, table="job_openings", prefix="BSM-JOB")
    row = (await session.execute(text("""
        INSERT INTO job_openings
            (ref, title, staff_category, department, location,
             employment_type, positions, reports_to, grade,
             summary, responsibilities, requirements, remuneration,
             screen_criteria, opens_on, closes_on,
             screen_weight, written_weight, oral_weight, pass_mark,
             created_by, created_by_name)
        VALUES (:ref, :title, :cat, :dept, :loc, :etype, :pos, :rep, :grade,
                :sum, :resp, :req, :remun, CAST(:crit AS JSONB),
                :opens, :closes, :sw, :ww, :ow, :pass, :uid, :uname)
        RETURNING id, ref, status
    """), {
        "ref": ref,
        "title": title,
        "cat": category,
        "dept": data.get("department"),
        "loc": data.get("location") or "Enugu",
        "etype": etype,
        "pos": max(1, int(data.get("positions") or 1)),
        "rep": data.get("reports_to"),
        "grade": data.get("grade"),
        "sum": data.get("summary"),
        "resp": data.get("responsibilities"),
        "req": data.get("requirements"),
        "remun": data.get("remuneration"),
        "crit": json.dumps(clean_screen_criteria(data.get("screen_criteria"))),
        "opens": data.get("opens_on"),
        "closes": data.get("closes_on"),
        "sw": data.get("screen_weight", 20),
        "ww": data.get("written_weight", 30),
        "ow": data.get("oral_weight", 50),
        "pass": data.get("pass_mark", 50),
        "uid": str(user.id),
        "uname": getattr(user, "full_name", None) or getattr(
            user, "username", None),
    })).mappings().first()
    # The primary category is also a row in job_opening_categories, so
    # "which positions does this advert cover" is one query rather than a
    # column UNIONed with a table.
    await _write_category(
        session, opening_id=row["id"], staff_category=category,
        title=title, positions=max(1, int(data.get("positions") or 1)),
        screen_criteria=clean_screen_criteria(data.get("screen_criteria")),
        is_primary=True, user=user)

    await log_event(session, event_type="opening_created", actor=user,
                    opening_id=row["id"],
                    detail={"ref": ref, "category": category})
    await session.commit()
    return dict(row)


# ---------------------------------------------------------------------------
# The positions an advert covers
#
# One advert may carry several staff categories. Adding one to an advert
# that is ALREADY PUBLISHED must not disturb the apply link: every link in
# this module is shown once when it is made, and reissuing destroys the copy
# the candidate is holding. Nothing in this section touches
# `apply_token_lookup`, and a test asserts that.
# ---------------------------------------------------------------------------

async def _write_category(session: AsyncSession, *, opening_id,
                          staff_category: str, title: Optional[str],
                          positions: int, screen_criteria: dict,
                          is_primary: bool, user) -> dict:
    """Insert or update one position on an advert. No commit."""
    row = (await session.execute(text("""
        INSERT INTO job_opening_categories
            (opening_id, staff_category, title, positions, screen_criteria,
             is_primary, created_by, created_by_name)
        VALUES (:o, :cat, :title, :pos, CAST(:crit AS JSONB), :prim,
                :uid, :uname)
        ON CONFLICT (opening_id, staff_category) DO UPDATE
           SET title = EXCLUDED.title,
               positions = EXCLUDED.positions,
               screen_criteria = EXCLUDED.screen_criteria
        RETURNING id, staff_category, title, positions, screen_criteria,
                  is_primary
    """), {"o": str(opening_id), "cat": staff_category, "title": title,
           "pos": max(1, int(positions or 1)),
           "crit": json.dumps(screen_criteria or {}),
           "prim": bool(is_primary), "uid": str(user.id) if user else None,
           "uname": (getattr(user, "full_name", None) if user else None)}
    )).mappings().first()
    return dict(row)


async def list_opening_categories(session: AsyncSession, *,
                                  opening_id) -> list[dict]:
    """Every position on one advert, the primary one first."""
    rows = (await session.execute(text("""
        SELECT id, staff_category, title, positions, screen_criteria,
               is_primary, created_at
          FROM job_opening_categories
         WHERE opening_id = :o
         ORDER BY is_primary DESC, staff_category
    """), {"o": str(opening_id)})).mappings().all()
    out = []
    for row in rows:
        item = dict(row)
        item["category_label"] = STAFF_CATEGORIES.get(
            item["staff_category"], item["staff_category"])
        if isinstance(item.get("screen_criteria"), str):
            item["screen_criteria"] = json.loads(
                item["screen_criteria"] or "{}")
        out.append(item)
    return out


async def add_opening_category(session: AsyncSession, *, opening_id,
                               data: dict, user,
                               where: Optional[dict] = None) -> dict:
    """Add a position to an advert, published or not.

    Deliberately permitted on a published advert. That is the whole point:
    the owner decides to also recruit a store keeper, adds the position, and
    the link already circulating starts accepting store keepers. Nothing
    here touches the apply token.
    """
    opening = (await session.execute(text(
        "SELECT id, ref, status, staff_category FROM job_openings"
        " WHERE id = :i"), {"i": str(opening_id)})).mappings().first()
    if not opening:
        raise LookupError("No such opening.")
    if opening["status"] in ("closed", "filled", "cancelled"):
        raise ValueError(
            f"{opening['ref']} is {opening['status']}. Reopen it before "
            "adding a position, or the link will refuse the applicants it "
            "attracts.")

    category = (data.get("staff_category") or "").strip()
    if category not in STAFF_CATEGORIES:
        raise ValueError(
            "Choose the category of staff needed from the list. "
            f"Got {category!r}.")

    existing = (await session.execute(text(
        "SELECT 1 FROM job_opening_categories"
        " WHERE opening_id = :o AND staff_category = :cat"),
        {"o": str(opening_id), "cat": category})).first()
    if existing:
        raise ValueError(
            f"{STAFF_CATEGORIES[category]} is already on this advert.")

    title = (data.get("title") or "").strip() or default_job_title(category)
    if len(title) < 3:
        raise ValueError("A job title needs at least three characters.")

    written = await _write_category(
        session, opening_id=opening_id, staff_category=category, title=title,
        positions=data.get("positions") or 1,
        screen_criteria=clean_screen_criteria(data.get("screen_criteria")),
        is_primary=False, user=user)

    await log_event(session, event_type="opening_category_added", actor=user,
                    opening_id=opening_id, where=where,
                    detail={"ref": opening["ref"], "category": category,
                            "title": title,
                            "while_status": opening["status"]})
    await session.commit()
    written["category_label"] = STAFF_CATEGORIES[category]
    return written


async def update_opening_category(session: AsyncSession, *, opening_id,
                                  staff_category: str, data: dict, user,
                                  where: Optional[dict] = None) -> dict:
    """Change the title, the number of openings or the thresholds of one
    position. Partial: only the keys given are touched.

    THE CATEGORY ITSELF CANNOT BE CHANGED HERE
    Turning a store keeper into a driver is not an edit, it is a different
    position: the thresholds, the written paper and anybody who already
    applied all belong to the old one. Remove it and add the other, which
    the server refuses once somebody has applied -- and that refusal is the
    point.

    THE PRIMARY ROW AND job_openings ARE KEPT IN STEP
    The advert's own title, positions and screen_criteria mirror its primary
    category. If only one of the pair were written, screening would use the
    stale half -- silently, because both halves look perfectly valid. So an
    edit to the primary position writes both, and `update_opening` writes
    both from the other direction.

    WHAT THIS DOES NOT DO
    It does not re-score anybody already screened. `screen_opening` screens
    applications still at 'received', by design -- a score is a record of a
    judgement made at a time, not a live formula. The caller is told how
    many applications are already screened against the old thresholds so it
    can say so rather than imply a silent recalculation.
    """
    row = (await session.execute(text(
        "SELECT id, is_primary, title, positions, screen_criteria"
        "  FROM job_opening_categories"
        " WHERE opening_id = :o AND staff_category = :cat"),
        {"o": str(opening_id), "cat": staff_category})).mappings().first()
    if not row:
        raise LookupError("That position is not on this advert.")

    if "staff_category" in data and (data["staff_category"] or
                                     staff_category) != staff_category:
        raise ValueError(
            "A position's category cannot be changed. Remove this position "
            "and add the other one -- which is refused once somebody has "
            "applied for it, and that is deliberate.")

    sets, params = [], {"i": str(row["id"])}
    changed = []

    if "title" in data:
        title = (data.get("title") or "").strip() or default_job_title(
            staff_category)
        if len(title) < 3:
            raise ValueError("A job title needs at least three characters.")
        sets.append("title = :title")
        params["title"] = title
        changed.append("title")
    if "positions" in data:
        try:
            positions = int(data.get("positions") or 1)
        except (TypeError, ValueError):
            raise ValueError("The number of openings must be a whole number.")
        if positions < 1:
            raise ValueError("A position needs at least one opening.")
        sets.append("positions = :pos")
        params["pos"] = positions
        changed.append("positions")
    if "screen_criteria" in data:
        # An empty set is a real answer on a non-primary position: it means
        # "use the advert's own thresholds", which is how a position added
        # without thresholds has always behaved.
        sets.append("screen_criteria = CAST(:crit AS JSONB)")
        params["crit"] = json.dumps(
            clean_screen_criteria(data.get("screen_criteria")))
        changed.append("screen_criteria")

    if not sets:
        return {"ok": True, "changed": 0}

    await session.execute(text(
        "UPDATE job_opening_categories SET " + ", ".join(sets)
        + " WHERE id = :i"), params)

    if row["is_primary"]:
        await _mirror_primary_onto_opening(
            session, opening_id=opening_id, staff_category=staff_category)

    screened = (await session.execute(text(
        "SELECT count(*) FROM job_applications"
        " WHERE opening_id = :o AND staff_category = :cat"
        "   AND screen_score IS NOT NULL"),
        {"o": str(opening_id), "cat": staff_category})).scalar() or 0

    await log_event(session, event_type="opening_category_updated", actor=user,
                    opening_id=opening_id, where=where,
                    detail={"category": staff_category,
                            "fields": sorted(changed),
                            "already_screened": int(screened)})
    await session.commit()

    updated = (await session.execute(text(
        "SELECT id, staff_category, title, positions, screen_criteria,"
        "       is_primary FROM job_opening_categories WHERE id = :i"),
        {"i": str(row["id"])})).mappings().first()
    out = dict(updated)
    out["category_label"] = STAFF_CATEGORIES.get(staff_category,
                                                 staff_category)
    out["changed"] = sorted(changed)
    # So the screen can say "four applications were already screened against
    # the old thresholds and keep their scores" instead of implying that
    # editing a threshold rescored them.
    out["already_screened"] = int(screened)
    return out


async def _mirror_primary_onto_opening(session: AsyncSession, *, opening_id,
                                       staff_category: str) -> None:
    """Copy the primary position's title, openings and thresholds onto the
    advert row, so the pair cannot disagree.

    job_openings.title is what the share message names and what a dozen
    other screens read; the primary category row is what screening reads.
    Two sources for one fact is a bug waiting for the day somebody writes
    only one of them.
    """
    await session.execute(text("""
        UPDATE job_openings o
           SET title = c.title,
               positions = c.positions,
               screen_criteria = c.screen_criteria
          FROM job_opening_categories c
         WHERE c.opening_id = o.id
           AND c.staff_category = :cat
           AND c.is_primary
           AND o.id = :o
    """), {"o": str(opening_id), "cat": staff_category})


async def _mirror_opening_onto_primary(session: AsyncSession, *,
                                       opening_id) -> None:
    """The same, from the other direction, after the advert itself is edited.

    Without this, editing the advert's title or thresholds left the primary
    category row holding the old values -- and screening prefers the
    category row, so the advert would have displayed the new bar and scored
    people against the old one.
    """
    await session.execute(text("""
        UPDATE job_opening_categories c
           SET title = o.title,
               positions = COALESCE(o.positions, c.positions),
               screen_criteria = COALESCE(o.screen_criteria, c.screen_criteria)
          FROM job_openings o
         WHERE o.id = c.opening_id
           AND c.is_primary
           AND c.opening_id = :o
    """), {"o": str(opening_id)})

async def remove_opening_category(session: AsyncSession, *, opening_id,
                                  staff_category: str, user,
                                  where: Optional[dict] = None) -> dict:
    """Take a position off an advert.

    Refused in two cases, both because the alternative loses information:
    the primary category is what the share message named and what the
    opening row still carries, and a position somebody has already applied
    for cannot be removed without orphaning their application.
    """
    row = (await session.execute(text(
        "SELECT id, is_primary FROM job_opening_categories"
        " WHERE opening_id = :o AND staff_category = :cat"),
        {"o": str(opening_id), "cat": staff_category})).mappings().first()
    if not row:
        raise LookupError("That position is not on this advert.")
    if row["is_primary"]:
        raise ValueError(
            "That is the position this advert was created for, and the "
            "share message already names it. Close the advert instead.")

    applied = (await session.execute(text(
        "SELECT count(*) FROM job_applications"
        " WHERE opening_id = :o AND staff_category = :cat"),
        {"o": str(opening_id), "cat": staff_category})).scalar() or 0
    if applied:
        raise ValueError(
            f"{applied} application(s) were made for that position. "
            "Removing it would leave them attached to nothing. Close the "
            "advert, or leave the position and reject them with a reason.")

    await session.execute(text(
        "DELETE FROM job_opening_categories WHERE id = :i"),
        {"i": str(row["id"])})
    await log_event(session, event_type="opening_category_removed",
                    actor=user, opening_id=opening_id, where=where,
                    detail={"category": staff_category})
    await session.commit()
    return {"ok": True, "removed": staff_category}


def _public_base() -> str:
    """Where a link points. One place, so a link cannot be half-right."""
    return (os.getenv("PUBLIC_BASE_URL")
            or os.getenv("APP_BASE_URL")
            or "https://astroaxis-control.com").rstrip("/")


# What stands where the link goes when the message is rebuilt after
# publishing. The server cannot write the real link back -- see
# current_share_message -- and a message that silently had no link in it
# would be pasted into a group as it stands.
LINK_PLACEHOLDER = "<<PASTE YOUR APPLICATION LINK HERE>>"


def build_share_message(*, opening: dict, link: str,
                        positions: Optional[list[dict]] = None) -> str:
    """The message that carries the link.

    It names the work wanted in its first line, because this is pasted into
    groups where the reader decides in one glance whether it concerns them,
    and "we are recruiting" concerns nobody.

    SEVERAL POSITIONS, ONE MESSAGE
    ------------------------------
    An advert may carry several positions behind one link. The message must
    name all of them: somebody who reads "VACANCY: SALES REPRESENTATIVE",
    decides it is not for them and scrolls past has not been told that the
    same link is also hiring a store keeper. That is not a cosmetic loss --
    it is the whole reason the position picker exists on the form.

    The leading position keeps its full detail, because that is the post
    the advert was written around and a message of six summaries is one
    nobody finishes. The others are listed with their title and how many
    are wanted, which is what a reader needs in order to open the link.
    """
    rows = [p for p in (positions or []) if p.get("staff_category")]
    lead = next((p for p in rows if p.get("is_primary")), None)

    def _label(p):
        return (p.get("category_label")
                or STAFF_CATEGORIES.get(p.get("staff_category") or "",
                                        p.get("staff_category") or "staff"))

    others = [p for p in rows if p is not lead]

    if others:
        # Several posts behind one link. The headline says so rather than
        # naming one of them and burying the rest.
        headline = f"*VACANCIES: {len(rows)} POSITIONS*"
    else:
        cat = _label(lead) if lead else STAFF_CATEGORIES.get(
            opening.get("staff_category") or "",
            opening.get("staff_category") or "staff")
        headline = f"*VACANCY: {cat.upper()}*"

    lines = [
        headline,
        f"Bonnesante Medicals, {opening.get('location') or 'Enugu'}",
        "",
    ]

    if others:
        lines.append("*Positions open*")
        for p in rows:
            n = p.get("positions") or 1
            title = p.get("title") or _label(p)
            lines.append(f"- {title}"
                         + (f" ({n} openings)" if n > 1 else " (1 opening)"))
        lines.append("")
        lines.append("One application link covers all of them. Choose the "
                     "position you are applying for on the form.")
        lines.append("")
        lines.append(f"*{opening.get('title')}* -- details")
    else:
        lines.append(f"Position: {opening.get('title')}")
        n = opening.get("positions") or 1
        if n > 1:
            lines.append(f"Openings: {n}")

    etype = (opening.get("employment_type") or "").replace("_", " ")
    if etype:
        lines.append(f"Engagement: {etype}")
    if opening.get("department"):
        lines.append(f"Department: {opening['department']}")
    if opening.get("summary"):
        lines += ["", opening["summary"].strip()]
    if opening.get("requirements"):
        lines += ["", "*Requirements*", opening["requirements"].strip()]
    if others:
        lines += ["", "The requirements for the other positions are shown "
                      "on the application form when you choose one."]
    if opening.get("closes_on"):
        lines += ["", f"Applications close: {opening['closes_on']}"]
    lines += [
        "",
        "Apply here (no account needed):",
        link,
        "",
        f"Quote reference {opening.get('ref')} in any enquiry.",
        "Bonnesante Medicals does not charge any fee to apply.",
    ]
    return "\n".join(lines)


async def current_share_message(session: AsyncSession, *, opening_id,
                                link: Optional[str] = None) -> dict:
    """The message as it would read TODAY, for an advert already published.

    WHY THE LINK IS NOT IN IT
    -------------------------
    The application link is shown once and only its fingerprint is stored,
    so this cannot put the real one back. The only way to obtain a working
    link from the server is to reissue -- and reissuing mints a new token
    and stops the one already in circulation from working, which would
    silently break the copy sitting in somebody's WhatsApp. Six people have
    opened the link on this advert.

    So the rebuilt message carries a placeholder, and whoever holds the
    link puts it back themselves. That is a small inconvenience in exchange
    for never destroying a live link to fix a wording.
    """
    opening = await _opening_row(session, opening_id)
    positions = await list_opening_categories(session, opening_id=opening_id)
    message = build_share_message(
        opening=opening, link=link or LINK_PLACEHOLDER, positions=positions)

    sent = opening.get("share_message") or ""
    return {
        "ref": opening["ref"],
        "message": message,
        "placeholder": LINK_PLACEHOLDER,
        "has_link": bool(link),
        "positions": [
            {"staff_category": p["staff_category"], "title": p["title"],
             "positions": p["positions"], "is_primary": p["is_primary"]}
            for p in positions
        ],
        "differs_from_sent": bool(sent) and _without_link(sent) != _without_link(message),
        "note": (
            "This is how the advert reads now. The link is not in it: a "
            "link is shown once and cannot be recovered, and reissuing one "
            "to rebuild a message would stop the link already in "
            "circulation from working. Paste your existing link in place "
            f"of {LINK_PLACEHOLDER}."),
    }


def _without_link(message: str) -> str:
    """The message with whatever stands where the link goes removed.

    So that "has this advert changed?" is not answered "yes" merely because
    one copy holds a token and the other holds the placeholder.
    """
    out = []
    for line in (message or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("http") or stripped == LINK_PLACEHOLDER:
            continue
        out.append(line)
    return "\n".join(out)


async def _opening_row(session: AsyncSession, opening_id) -> dict:
    row = (await session.execute(text("""
        SELECT id, ref, title, staff_category, department, location,
               employment_type, positions, reports_to, grade, summary,
               responsibilities, requirements, remuneration, screen_criteria,
               opens_on, closes_on, status, screen_weight, written_weight,
               oral_weight, pass_mark, share_message, apply_opened_count,
               created_by_name, created_at, published_at, closed_at,
               closed_reason, (apply_token_lookup IS NOT NULL) AS has_link
        FROM job_openings WHERE id = :i
    """), {"i": str(opening_id)})).mappings().first()
    if not row:
        raise LookupError("That opening does not exist.")
    return dict(row)


async def publish_opening(session: AsyncSession, *, opening_id, user,
                          where: Optional[dict] = None) -> dict:
    """Open the vacancy and issue its application link.

    The link is in the return value and nowhere else. If the caller loses
    it, `reissue_apply_link` makes a new one -- it cannot be recovered.
    """
    opening = await _opening_row(session, opening_id)
    if opening["status"] == "closed":
        raise ValueError("That opening is closed. Reopen it first.")

    token = new_token()
    link = f"{_public_base()}/apply/{token}"
    positions = await list_opening_categories(session, opening_id=opening_id)
    message = build_share_message(opening=opening, link=link,
                                  positions=positions)
    await session.execute(text("""
        UPDATE job_openings
           SET status = 'open',
               apply_token_lookup = :fp,
               share_message = :msg,
               published_at = COALESCE(published_at, now())
         WHERE id = :i
    """), {"fp": fingerprint(token, purpose="apply"), "msg": message,
           "i": str(opening_id)})
    await log_event(session, event_type="opening_published", actor=user,
                    opening_id=opening_id, where=where,
                    detail={"ref": opening["ref"]})
    await session.commit()
    return {"ok": True, "ref": opening["ref"], "link": link,
            "share_message": message,
            "note": "This link is shown once. Reissuing creates a new one "
                    "and stops the old one working."}


async def reissue_apply_link(session: AsyncSession, *, opening_id, user,
                             where: Optional[dict] = None) -> dict:
    """A new link. The one already circulating stops working."""
    out = await publish_opening(session, opening_id=opening_id, user=user,
                                where=where)
    await log_event(session, event_type="opening_link_reissued", actor=user,
                    opening_id=opening_id, where=where)
    await session.commit()
    out["note"] = ("The previous link no longer works. Anyone who had it "
                   "must be sent this one.")
    return out


async def close_opening(session: AsyncSession, *, opening_id, user,
                        status: str = "closed",
                        reason: Optional[str] = None,
                        where: Optional[dict] = None) -> dict:
    if status not in ("closed", "filled", "cancelled"):
        raise ValueError(f"{status!r} is not a way to close an opening.")
    await session.execute(text("""
        UPDATE job_openings
           SET status = :s, closed_at = now(), closed_reason = :r,
               apply_token_lookup = NULL
         WHERE id = :i
    """), {"s": status, "r": reason, "i": str(opening_id)})
    await log_event(session, event_type="opening_closed", actor=user,
                    opening_id=opening_id, where=where,
                    detail={"status": status, "reason": reason})
    await session.commit()
    # The link is dropped along with the status: a closed vacancy that still
    # accepts applications wastes the applicant's time, which is the one
    # cost in this module that falls entirely on somebody outside it.
    return {"ok": True, "status": status}


async def update_opening(session: AsyncSession, *, opening_id, data: dict,
                         user, where: Optional[dict] = None) -> dict:
    """Edit the advert. The share message is rebuilt only on republish,
    because the message in circulation is already in people's phones."""
    allowed = ("title", "department", "location", "reports_to", "grade",
               "summary", "responsibilities", "requirements", "remuneration",
               "opens_on", "closes_on", "screen_weight", "written_weight",
               "oral_weight", "pass_mark", "positions")
    sets, params = [], {"i": str(opening_id)}
    for key in allowed:
        if key in data:
            sets.append(f"{key} = :{key}")
            params[key] = data[key]
    if "screen_criteria" in data:
        sets.append("screen_criteria = CAST(:crit AS JSONB)")
        params["crit"] = json.dumps(clean_screen_criteria(data["screen_criteria"]))
    if not sets:
        return {"ok": True, "changed": 0}
    await session.execute(text(
        f"UPDATE job_openings SET {', '.join(sets)} WHERE id = :i"), params)
    # The primary position row mirrors the advert's title, openings and
    # thresholds. Writing only job_openings left the category row holding
    # the old values -- and screening prefers the category row, so the
    # advert would show the new bar and score people against the old one.
    if {"title", "positions", "screen_criteria"} & set(data):
        await _mirror_opening_onto_primary(session, opening_id=opening_id)
    await log_event(session, event_type="opening_updated", actor=user,
                    opening_id=opening_id, where=where,
                    detail={"fields": sorted(set(data) & set(allowed))})
    await session.commit()
    return {"ok": True, "changed": len(sets)}


async def list_openings(session: AsyncSession, *,
                        status: Optional[str] = None,
                        staff_category: Optional[str] = None
                        ) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT o.id, o.ref, o.title, o.staff_category, o.department,
               o.location, o.employment_type, o.positions, o.status,
               o.opens_on, o.closes_on, o.created_at, o.published_at,
               o.created_by_name, o.apply_opened_count,
               (o.apply_token_lookup IS NOT NULL) AS has_link,
               (SELECT count(*) FROM job_applications a
                 WHERE a.opening_id = o.id) AS applications,
               (SELECT count(*) FROM job_applications a
                 WHERE a.opening_id = o.id AND a.status = 'received')
                 AS unscreened,
               (SELECT count(*) FROM job_applications a
                 WHERE a.opening_id = o.id
                   AND a.status IN ('shortlisted','invited','tested',
                                    'interviewed')) AS in_process,
               (SELECT count(*) FROM job_applications a
                 WHERE a.opening_id = o.id AND a.status = 'hired') AS hired
        FROM job_openings o
        WHERE (CAST(:s AS text) IS NULL OR o.status = CAST(:s AS text))
          AND (CAST(:cat AS text) IS NULL OR o.staff_category = CAST(:cat AS text))
        ORDER BY (o.status = 'open') DESC, o.created_at DESC
    """), {"s": status, "cat": staff_category})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["category_label"] = STAFF_CATEGORIES.get(d["staff_category"],
                                                   d["staff_category"])
        out.append(d)
    return out


async def opening_detail(session: AsyncSession, *, opening_id) -> dict:
    opening = await _opening_row(session, opening_id)
    opening["category_label"] = STAFF_CATEGORIES.get(
        opening["staff_category"], opening["staff_category"])
    opening["categories"] = await list_opening_categories(
        session, opening_id=opening_id)
    opening["applications"] = await list_applications(
        session, opening_id=opening_id)
    opening["banks"] = (await session.execute(text("""
        SELECT id, stage, title, status, duration_minutes, pass_mark,
               serve_count, origin,
               (SELECT count(*) FROM interview_questions q
                 WHERE q.bank_id = b.id) AS questions
        FROM question_banks b
        WHERE b.opening_id = :i ORDER BY b.stage, b.created_at
    """), {"i": str(opening_id)})).mappings().all()
    opening["banks"] = [dict(b) for b in opening["banks"]]
    return opening


# ---------------------------------------------------------------------------
# The applicant's side
# ---------------------------------------------------------------------------

async def resolve_apply_token(session: AsyncSession, token: str) -> dict:
    """The one place an application token becomes an opening.

    Returns only what an advert would print. No ids a caller could change,
    no counts, no other applicants.
    """
    row = (await session.execute(text("""
        SELECT id, ref, title, staff_category, department, location,
               employment_type, positions, summary, responsibilities,
               requirements, remuneration, closes_on, status
        FROM job_openings
        WHERE apply_token_lookup = :fp
    """), {"fp": fingerprint(token, purpose="apply")})).mappings().first()
    if not row:
        raise LookupError("That application link is not valid.")
    opening = dict(row)
    if opening["status"] != "open":
        raise LookupError("This vacancy is no longer open.")
    if opening["closes_on"] and opening["closes_on"] < date.today():
        raise LookupError(
            f"Applications closed on {opening['closes_on']}.")
    await session.execute(text(
        "UPDATE job_openings SET apply_opened_count = apply_opened_count + 1"
        " WHERE id = :i"), {"i": str(opening["id"])})
    await session.commit()
    opening["category_label"] = STAFF_CATEGORIES.get(
        opening["staff_category"], opening["staff_category"])
    # Every position this advert covers. A candidate opening a link that now
    # carries three positions must be able to say which one they want, and
    # the thresholds in `screen_criteria` are nobody's business but ours.
    opening["positions_offered"] = [
        {"staff_category": c["staff_category"],
         "label": c["category_label"],
         "title": c["title"],
         "positions": c["positions"]}
        for c in await list_opening_categories(session,
                                               opening_id=opening["id"])
    ]
    return opening


def _digits(value: Optional[str]) -> str:
    return re.sub(r"[^0-9]", "", value or "")


async def submit_application(session: AsyncSession, *, token: str,
                             data: dict, where: Optional[dict] = None
                             ) -> dict:
    """Take an application through the public link.

    Returns the candidate's own link once. That link is how they later sit
    the test, read the outcome and accept an offer, so it is the single
    thing the confirmation screen must show them.
    """
    opening = await resolve_apply_token(session, token)

    name = (data.get("full_name") or "").strip()
    phone = (data.get("phone") or "").strip()
    if len(name) < 3:
        raise ValueError("Please enter your full name.")
    if len(_digits(phone)) < 10:
        raise ValueError("Please enter a phone number we can reach you on.")
    email = (data.get("email") or "").strip().lower() or None

    # Matched on the LAST TEN DIGITS, which is how distributors.py and
    # field_portal.py already match a phone number in this codebase.
    # 0803 123 4567 and +234 803 123 4567 are one number; comparing all the
    # digits makes them two, and a candidate who writes the international
    # form applies twice without meaning to.
    dup = (await session.execute(text("""
        SELECT ref FROM job_applications
         WHERE opening_id = :o
           AND (right(regexp_replace(phone, '[^0-9]', '', 'g'), 10) = :ph
                OR (CAST(:em AS text) IS NOT NULL
                    AND lower(email) = CAST(:em AS text)))
    """), {"o": str(opening["id"]), "ph": _digits(phone)[-10:],
           "em": email})).mappings().first()
    if dup:
        raise ValueError(
            "We already have an application from you for this role "
            f"({dup['ref']}). There is no need to apply twice.")

    # Which of the advert's positions they are applying for. An advert
    # offering one position does not ask, and the single position is used;
    # an advert offering several must be told, because the answer selects
    # the screening thresholds AND the written paper, and guessing it would
    # mean assessing somebody against a job they did not apply for.
    offered = {c["staff_category"]: c
               for c in await list_opening_categories(
                   session, opening_id=opening["id"])}
    chosen = (data.get("staff_category") or "").strip()
    if not offered:
        # Pre-dating the categories table, or a backfill that missed.
        chosen = opening["staff_category"]
    elif len(offered) == 1 and not chosen:
        chosen = next(iter(offered))
    elif not chosen:
        raise ValueError(
            "Please choose the position you are applying for: "
            + ", ".join(c["title"] or c["category_label"]
                        for c in offered.values()) + ".")
    elif chosen not in offered:
        raise ValueError(
            "That position is not on this advert. Please choose one of: "
            + ", ".join(c["title"] or c["category_label"]
                        for c in offered.values()) + ".")

    cand_token = new_token()
    ref = await _next_ref(session, table="job_applications", prefix="BSM-APP")
    w = where or {}
    row = (await session.execute(text("""
        INSERT INTO job_applications
            (ref, opening_id, full_name, email, phone, gender, date_of_birth,
             address, state_of_origin, highest_qualification,
             course_of_study, institution, graduation_year, years_experience,
             current_employer, current_position, expected_salary, nysc_status,
             has_licence, cover_note, source, referred_by, staff_category,
             candidate_token_lookup, submitted_ip, submitted_lat,
             submitted_lng, submitted_gps_status, submitted_accuracy_m)
        VALUES (:ref, :o, :name, :em, :ph, :gender, :dob, :addr, :state,
                :qual, :course, :inst, :gradyear, :years, :employer, :role,
                :salary, :nysc, :licence, :note, :source, :refby, :cat,
                :fp, :ip, :lat, :lng, :gs, :acc)
        RETURNING id, ref
    """), {
        "ref": ref, "o": str(opening["id"]), "name": name, "em": email,
        "ph": phone, "cat": chosen,
        "gender": data.get("gender"),
        "dob": data.get("date_of_birth") or None,
        "addr": data.get("address"),
        "state": data.get("state_of_origin"),
        "qual": (data.get("highest_qualification") or "").strip().lower()
                or None,
        "course": data.get("course_of_study"),
        "inst": data.get("institution"),
        "gradyear": data.get("graduation_year") or None,
        "years": data.get("years_experience") or None,
        "employer": data.get("current_employer"),
        # `current_position` is the column; the form has historically
        # called the field `current_role`, so accept either key.
        "role": data.get("current_position") or data.get("current_role"),
        "salary": data.get("expected_salary") or None,
        "nysc": data.get("nysc_status"),
        "licence": bool(data.get("has_licence")),
        "note": data.get("cover_note"),
        "source": data.get("source") or "link",
        "refby": data.get("referred_by"),
        "fp": fingerprint(cand_token, purpose="candidate"),
        "ip": w.get("ip"), "lat": w.get("lat"), "lng": w.get("lng"),
        "gs": w.get("gps_status"), "acc": w.get("accuracy_m"),
    })).mappings().first()

    await log_event(session, event_type="application_received",
                    opening_id=opening["id"], application_id=row["id"],
                    actor_label=name, where=where,
                    detail={"ref": row["ref"], "category": chosen,
                            "source": data.get("source") or "link"})
    await session.commit()
    return {
        "ok": True,
        "ref": row["ref"],
        "link": f"{_public_base()}/candidate/{cand_token}",
        "message": (
            "Your application has been received. Save the link below -- it "
            "is how you will sit any test, see the outcome and accept an "
            "offer. We do not charge any fee at any stage."),
    }


async def list_applications(session: AsyncSession, *, opening_id=None,
                            status: Optional[str] = None) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT a.id, a.ref, a.opening_id, a.full_name, a.email, a.phone,
               a.gender, a.highest_qualification, a.course_of_study,
               a.institution, a.graduation_year, a.years_experience,
               a.current_employer, a.current_position, a.expected_salary,
               a.nysc_status, a.has_licence, a.status, a.screen_score,
               a.screen_flags, a.screen_notes, a.rejected_reason,
               a.source, a.cv_name, a.submitted_at,
               o.ref AS opening_ref, o.title AS opening_title,
               -- The desk sorts and screens by the position applied for.
               COALESCE(a.staff_category, o.staff_category)
                   AS staff_category,
               h.composite, h.decision, h.rank_in_opening,
               (SELECT max(percent) FROM test_attempts t
                 WHERE t.application_id = a.id
                   AND t.submitted_at IS NOT NULL) AS written_percent,
               (SELECT round(avg(percent), 1) FROM interview_assessments i
                 WHERE i.application_id = a.id
                   AND i.submitted_at IS NOT NULL) AS oral_percent
        FROM job_applications a
        JOIN job_openings o ON o.id = a.opening_id
        LEFT JOIN hiring_outcomes h ON h.application_id = a.id
        WHERE (CAST(:o AS uuid) IS NULL OR a.opening_id = CAST(:o AS uuid))
          AND (CAST(:s AS text) IS NULL OR a.status = CAST(:s AS text))
        ORDER BY h.composite DESC NULLS LAST, a.screen_score DESC NULLS LAST,
                 a.submitted_at
    """), {"o": str(opening_id) if opening_id else None,
           "s": status})).mappings().all()
    return [dict(r) for r in rows]


async def application_detail(session: AsyncSession, *, application_id
                             ) -> dict:
    rows = await list_applications(session)
    for r in rows:
        if str(r["id"]) == str(application_id):
            app = r
            break
    else:
        raise LookupError("That application does not exist.")
    app["trail"] = [dict(x) for x in (await session.execute(text("""
        SELECT event_type, actor_label, detail, created_at
        FROM recruitment_events WHERE application_id = :a
        ORDER BY created_at
    """), {"a": str(application_id)})).mappings().all()]
    app["invitations"] = [dict(x) for x in (await session.execute(text("""
        SELECT id, stage, scheduled_for, mode, venue, status, sent_at,
               duration_minutes, panel, created_by_name
        FROM interview_invitations WHERE application_id = :a
        ORDER BY created_at
    """), {"a": str(application_id)})).mappings().all()]
    return app


# ---------------------------------------------------------------------------
# Screening -- deliverable 3, "analyse the applications"
# ---------------------------------------------------------------------------

def _qual_rank(value: Optional[str]) -> int:
    key = re.sub(r"[^a-z]", "", (value or "").lower())
    for name, rank in sorted(QUALIFICATION_RANK.items(),
                             key=lambda kv: -len(kv[0])):
        if name in key:
            return rank
    return 0


def analyse(*, application: dict, criteria: dict) -> dict:
    """Compare one application against the thresholds on the opening.

    Returns a score out of 100 and the checks that produced it. A check that
    could not be made (the applicant left the field blank, or the opening
    set no threshold) is `unknown` and carries no weight either way -- it is
    neither a pass to be credited nor a failure to be punished, and
    collapsing those three states into a number is how screening tools come
    to reject people for leaving an optional field empty.
    """
    checks: list[dict] = []

    def check(name: str, weight: float, verdict: str, note: str,
              **extra: Any) -> None:
        checks.append({"check": name, "weight": weight, "verdict": verdict,
                       "note": note, **extra})

    # Qualification
    need = criteria.get("min_qualification")
    have = application.get("highest_qualification")
    if need and have:
        a, b = _qual_rank(have), _qual_rank(need)
        check("qualification", 30,
              "pass" if a >= b else ("partial" if a >= b - 2 else "fail"),
              f"Holds {have}; the role asks for {need}.",
              held=have, required=need)
    elif need:
        check("qualification", 30, "unknown",
              "The applicant did not state a qualification.",
              required=need)
    else:
        check("qualification", 0, "unknown",
              "This opening set no minimum qualification.")

    # Experience
    need_years = criteria.get("min_years")
    have_years = application.get("years_experience")
    if need_years is not None and have_years is not None:
        hy, ny = float(have_years), float(need_years)
        check("experience", 30,
              "pass" if hy >= ny else ("partial" if hy >= ny / 2 else "fail"),
              f"{hy:g} years stated; the role asks for {ny:g}.",
              held=hy, required=ny)
    elif need_years is not None:
        check("experience", 30, "unknown",
              "The applicant did not state years of experience.",
              required=need_years)
    else:
        check("experience", 0, "unknown",
              "This opening set no minimum experience.")

    # Licence / registration
    if criteria.get("licence_required"):
        check("licence", 10,
              "pass" if application.get("has_licence") else "fail",
              "Professional licence or registration required for this role.",
              held=bool(application.get("has_licence")))
    else:
        check("licence", 0, "unknown", "No licence required.")

    # Salary expectation against what the role can pay
    ceiling = criteria.get("salary_ceiling")
    want = application.get("expected_salary")
    if ceiling and want:
        c, w = float(ceiling), float(want)
        check("salary", 15,
              "pass" if w <= c else ("partial" if w <= c * 1.2 else "fail"),
              f"Expects {w:,.0f}; this role is budgeted to {c:,.0f}.",
              expected=w, ceiling=c)
    elif ceiling:
        check("salary", 15, "unknown",
              "The applicant did not state an expectation.", ceiling=ceiling)
    else:
        check("salary", 0, "unknown", "This opening set no salary ceiling.")

    # Relevance: do the words they used appear in what the role is about
    keywords = [k.lower().strip() for k in (criteria.get("keywords") or [])
                if k and k.strip()]
    if keywords:
        haystack = " ".join(str(application.get(f) or "") for f in (
            "cover_note", "current_position", "current_employer",
            "course_of_study")).lower()
        hits = [k for k in keywords if k in haystack]
        check("relevance", 15,
              "pass" if len(hits) >= max(1, len(keywords) // 2)
              else ("partial" if hits else "fail"),
              (f"Mentions {', '.join(hits)}." if hits
               else "None of the role's key terms appear in what they wrote."),
              matched=hits, looked_for=keywords)
    else:
        check("relevance", 0, "unknown", "This opening set no key terms.")

    credit = {"pass": 1.0, "partial": 0.5, "fail": 0.0}
    scored = [c for c in checks if c["weight"] and c["verdict"] != "unknown"]
    total_weight = sum(c["weight"] for c in scored)
    if total_weight:
        earned = sum(c["weight"] * credit[c["verdict"]] for c in scored)
        score = round(100.0 * earned / total_weight, 1)
    else:
        # Nothing could be compared. 0 would read as "a bad applicant".
        score = None

    blockers = [c["check"] for c in scored if c["verdict"] == "fail"]
    missing = [c["check"] for c in checks
               if c["weight"] and c["verdict"] == "unknown"]
    if score is None:
        summary = ("Nothing on this application could be compared against "
                   "the role. Set the screening thresholds on the opening, "
                   "or read it yourself.")
    elif blockers:
        summary = ("Falls short on " + ", ".join(blockers)
                   + f". Screen score {score:g}%.")
    elif score >= 70:
        summary = f"Meets the stated requirements. Screen score {score:g}%."
    else:
        summary = f"Partly meets the requirements. Screen score {score:g}%."
    if missing:
        summary += (" Not assessable: " + ", ".join(missing)
                    + " (left blank).")

    return {"score": score, "checks": checks, "summary": summary,
            "blockers": blockers, "unassessable": missing}


async def screen_application(session: AsyncSession, *, application_id, user,
                             where: Optional[dict] = None) -> dict:
    """Run the analysis and record it. Does not decide anything."""
    # The thresholds of the POSITION applied for, not of the advert. One
    # advert may offer a driver and an accountant; a single set of
    # thresholds across both would score every applicant against the wrong
    # bar, which is worse than not screening -- it produces a confident
    # number that means nothing.
    row = (await session.execute(text("""
        SELECT a.*, o.screen_criteria AS opening_criteria,
               c.screen_criteria AS category_criteria
        FROM job_applications a
        JOIN job_openings o ON o.id = a.opening_id
        LEFT JOIN job_opening_categories c
               ON c.opening_id = a.opening_id
              AND c.staff_category = a.staff_category
        WHERE a.id = :i
    """), {"i": str(application_id)})).mappings().first()
    if not row:
        raise LookupError("That application does not exist.")
    app = dict(row)

    def _as_dict(value):
        if isinstance(value, str):
            return json.loads(value or "{}")
        return value or {}

    # An empty set on the category is not an answer -- fall back to the
    # advert's own, which is what a single-category advert has always used.
    criteria = _as_dict(app.get("category_criteria")) \
        or _as_dict(app.get("opening_criteria"))
    app["screen_criteria"] = criteria

    result = analyse(application=app, criteria=criteria)
    await session.execute(text("""
        UPDATE job_applications
           SET screen_score = :s, screen_flags = CAST(:f AS JSONB),
               screen_notes = :n, screened_at = now(), screened_by = :u,
               status = CASE WHEN status = 'received' THEN 'screened'
                             ELSE status END,
               updated_at = now()
         WHERE id = :i
    """), {"s": result["score"], "f": json.dumps(result["checks"]),
           "n": result["summary"], "u": str(user.id),
           "i": str(application_id)})
    await log_event(session, event_type="application_screened", actor=user,
                    application_id=application_id,
                    opening_id=app["opening_id"], where=where,
                    detail={"score": result["score"],
                            "blockers": result["blockers"]})
    await session.commit()
    return result


async def screen_opening(session: AsyncSession, *, opening_id, user,
                         where: Optional[dict] = None) -> dict:
    """Screen everybody who has not been screened yet."""
    ids = [r[0] for r in (await session.execute(text(
        "SELECT id FROM job_applications WHERE opening_id = :o"
        " AND status = 'received'"), {"o": str(opening_id)})).all()]
    done = 0
    for app_id in ids:
        await screen_application(session, application_id=app_id, user=user,
                                 where=where)
        done += 1
    return {"screened": done}


async def set_status(session: AsyncSession, *, application_id, status: str,
                     user, reason: Optional[str] = None,
                     where: Optional[dict] = None) -> dict:
    """Move an application along. The reason is required to reject.

    A rejection without a reason cannot be explained to the person it
    happened to, and somebody will be asked to explain it.
    """
    if status not in APPLICATION_STATUSES:
        raise ValueError(f"{status!r} is not an application status.")
    if status == "rejected" and not (reason or "").strip():
        raise ValueError("Give the reason for the rejection.")
    await session.execute(text("""
        UPDATE job_applications
           SET status = :s, rejected_reason = CASE WHEN :s = 'rejected'
                             THEN :r ELSE rejected_reason END,
               updated_at = now()
         WHERE id = :i
    """), {"s": status, "r": reason, "i": str(application_id)})
    await log_event(session, event_type=f"application_{status}", actor=user,
                    application_id=application_id, where=where,
                    detail={"reason": reason})
    await session.commit()
    return {"ok": True, "status": status}


async def pipeline(session: AsyncSession, *, opening_id=None) -> dict:
    """The counters the desk shows at the top."""
    rows = (await session.execute(text("""
        SELECT status, count(*) AS n FROM job_applications
        WHERE (CAST(:o AS uuid) IS NULL OR opening_id = CAST(:o AS uuid))
        GROUP BY status
    """), {"o": str(opening_id) if opening_id else None})).mappings().all()
    counts = {s: 0 for s in APPLICATION_STATUSES}
    for r in rows:
        counts[r["status"]] = r["n"]
    counts["total"] = sum(r["n"] for r in rows)
    return counts
