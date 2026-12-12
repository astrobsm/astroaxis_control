"""Accepting an offer of appointment.

WHAT THIS MODULE IS FOR
=======================
The letter itself is built and stored by hiring.py -- `build_letter`,
`generate_letter`, `publish_outcome` -- and that does not change: the
letter is kept as it was SENT, never regenerated, because a letter
regenerated after the template changed is not the letter the candidate
received. This module is about the other half: the candidate reading it,
reading whatever company policy is in force, and signing.

WHAT AN ACCEPTANCE HAS TO CARRY
===============================
See the migration c7023456789h docstring for the four things in full. In
short: what was signed (a digest of the letter text), the words it was
signed under (the declaration), which policy was in force (as values, not
a join), and when.

THE TYPED NAME IS THE SIGNATURE
===============================
A drawn squiggle and a photograph of a wet-ink letter are supporting
evidence and both may be absent -- making the drawing binding would mean
an acceptance could fail because somebody only had a trackpad. The typed
name under the declaration is what the database requires, which is the
same form the handbook acknowledgement already uses.

WHAT "TRACKED IN TIME" CAN AND CANNOT MEAN
==========================================
Everything here is timed, and none of it proves reading. The seconds come
from the candidate's own browser; they are evidence of how long something
was on a screen. Every column, every response key and every line of UI
text says `seconds_on_screen` rather than `read_seconds`, because the
shorter name is the one that would quietly turn into a claim nobody can
support. A tick saying "I have read this" is recorded as the candidate's
claim, which is all a tick can ever be.

WHILE NO POLICY IS ACTIVE
=========================
The owner's handbook is eighteen DRAFT policies and nothing active. An
acceptance gate that waited for them would mean no offer could be accepted
at all. So the gate is on whatever IS active: with nothing active, the
candidate is told plainly that no policy has been issued, accepts the
offer alone, and the acceptance records `policies_shown = 0` and an empty
version list. That is a fact about the company at that moment rather than
a hole in the record, and activating the handbook later turns the gate on
by itself with no change here.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import handbook as hb
from .hiring import resolve_candidate_token
from .recruitment import log_event

# The declaration shown above the signature box. Stored WITH every
# acceptance rather than only referenced, so a row still means something
# after this constant is edited -- and it will be, the first time a lawyer
# reads it.
DECLARATION = (
    "I confirm that I have read the letter of appointment above and the "
    "company policy made available to me, that the particulars I gave in "
    "my application are true, and that I accept this appointment on the "
    "terms set out in the letter. I am typing my name below as my "
    "signature."
)

DECLINE_DECLARATION = (
    "I confirm that I have read the letter of appointment above and that I "
    "do not accept this appointment. I am typing my name below as my "
    "signature."
)

# Where the scans and drawn signatures live. Same arrangement as the
# announcements module: the droplet bind-mounts backend/ to /app, so
# /app/uploads is a real directory on the host and survives a container
# restart. The deploy ships a file manifest and never deletes, so it
# cannot sweep these away.
UPLOAD_PRIMARY = Path("/app/uploads/offer-acceptances")
UPLOAD_FALLBACK = Path("uploads/offer-acceptances")

ALLOWED_SCAN_TYPES = {
    "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png",
    "image/heic": ".heic", "image/webp": ".webp", "application/pdf": ".pdf",
}
MAX_SCAN_BYTES = 12 * 1024 * 1024

# A phone photograph of an A4 letter is routinely 4-8 MB, so the ceiling is
# generous. It is enforced on the bytes actually received rather than on a
# declared Content-Length, which a client controls.


def _upload_dir() -> Path:
    for candidate in (UPLOAD_PRIMARY, UPLOAD_FALLBACK):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            continue
    raise RuntimeError(
        "Nowhere to store the signed copy. The uploads directory could not "
        "be created.")


def letter_digest(body: Optional[str]) -> str:
    """A fingerprint of the letter text as signed.

    Whitespace is normalised first: a letter that differs only in how it
    was wrapped is the same letter, and a digest that said otherwise would
    cry wolf on every reflow.
    """
    normalised = re.sub(r"\s+", " ", (body or "")).strip()
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


async def _outcome_for(session: AsyncSession, application_id) -> dict:
    row = (await session.execute(text("""
        SELECT id, application_id, decision, letter_ref, letter_body,
               letter_generated_at, published_at, offer_expires_on,
               offer_position, offer_salary, offer_currency,
               resumption_date, probation_months,
               candidate_response, responded_at, acceptance_id,
               letter_first_opened_at, letter_opened_count
          FROM hiring_outcomes WHERE application_id = :a
    """), {"a": str(application_id)})).mappings().first()
    if not row:
        raise LookupError("There is no decision on this application yet.")
    return dict(row)


async def policies_to_read(session: AsyncSession) -> list[dict]:
    """The policy a candidate must read before accepting.

    Whatever is ACTIVE and marked required reading. Empty is a real and
    currently correct answer -- see the module docstring.
    """
    sections = await hb._active_sections(session, required_only=True)
    return [{
        "id": str(s["id"]),
        "code": s["code"],
        "title": s["title"],
        "category": s["category"],
        "version": s["version"],
        "summary": s["summary"],
        "body": s["body"],
    } for s in sections]


async def offer_for_candidate(session: AsyncSession, token: str) -> dict:
    """The letter, the policy, and what is left to do before signing.

    Reached with a candidate's own link. Nothing confidential about other
    candidates, the scoring or the marking schemes is named here.
    """
    app = await resolve_candidate_token(session, token)
    outcome = await _outcome_for(session, app["id"])

    if not outcome["published_at"]:
        raise LookupError(
            "Your letter has not been issued yet. You will be contacted "
            "when there is something to read.")

    # First open, and a count. The first time matters: it is the start of
    # whatever period the candidate had to decide.
    await session.execute(text("""
        UPDATE hiring_outcomes
           SET letter_first_opened_at = coalesce(letter_first_opened_at,
                                                 now()),
               letter_opened_count = letter_opened_count + 1
         WHERE id = :i
    """), {"i": str(outcome["id"])})
    await session.commit()
    outcome = await _outcome_for(session, app["id"])

    policies = await policies_to_read(session)
    reads = {r["policy_code"]: dict(r) for r in (await session.execute(text("""
        SELECT policy_code, opens, seconds_on_screen, confirmed_at,
               first_opened_at, last_opened_at
          FROM offer_policy_reads WHERE application_id = :a
    """), {"a": str(app["id"])})).mappings().all()}

    for p in policies:
        seen = reads.get(p["code"])
        p["opens"] = seen["opens"] if seen else 0
        p["seconds_on_screen"] = seen["seconds_on_screen"] if seen else 0
        p["confirmed_at"] = seen["confirmed_at"] if seen else None
        p["confirmed"] = bool(seen and seen["confirmed_at"])

    outstanding = [p["code"] for p in policies if not p["confirmed"]]
    acceptance = await _latest_acceptance(session, outcome["id"])

    return {
        "application_ref": app["ref"],
        "full_name": app["full_name"],
        "position": outcome["offer_position"] or app.get("opening_title"),
        "decision": outcome["decision"],
        "letter_ref": outcome["letter_ref"],
        "letter_body": outcome["letter_body"],
        "letter_digest": letter_digest(outcome["letter_body"]),
        "letter_first_opened_at": outcome["letter_first_opened_at"],
        "letter_opened_count": outcome["letter_opened_count"],
        "resumption_date": outcome["resumption_date"],
        "respond_by": outcome["offer_expires_on"],
        "already_responded": outcome["candidate_response"],
        "responded_at": outcome["responded_at"],
        "policies": policies,
        "policies_outstanding": outstanding,
        "can_sign": (outcome["decision"] == "offer"
                     and not outcome["candidate_response"]
                     and not outstanding),
        "declaration": DECLARATION,
        "decline_declaration": DECLINE_DECLARATION,
        "no_policy_issued": len(policies) == 0,
        "policy_note": (
            "No company policy has been issued yet, so there is none to "
            "read before you accept. You are accepting the offer alone, "
            "and that is recorded on your signature."
            if not policies else
            "Open each policy below and confirm you have read it. The time "
            "each one is on your screen is recorded."),
        "timing_note": (
            "Times recorded here come from this device and show how long "
            "something was on your screen. They are not a measure of "
            "reading."),
        "acceptance": acceptance,
    }


async def _latest_acceptance(session: AsyncSession, outcome_id) -> Optional[dict]:
    row = (await session.execute(text("""
        SELECT id, response, typed_name, signed_at, letter_digest,
               policies_shown, policies_read, policy_seconds_on_screen,
               (scan_path IS NOT NULL) AS has_scan,
               (drawn_path IS NOT NULL) AS has_drawn_signature,
               scan_filename, supersedes
          FROM offer_acceptances
         WHERE outcome_id = :o
         ORDER BY created_at DESC, id DESC LIMIT 1
    """), {"o": str(outcome_id)})).mappings().first()
    if not row:
        return None
    d = dict(row)
    d["id"] = str(d["id"])
    d["supersedes"] = str(d["supersedes"]) if d["supersedes"] else None
    return d


async def record_policy_open(session: AsyncSession, *, token: str,
                             policy_code: str,
                             seconds: int = 0,
                             confirm: bool = False,
                             where: Optional[dict] = None) -> dict:
    """Note that a policy was opened, for how long, and whether confirmed.

    Accumulates. A candidate who opens a policy four times gets one row
    holding the total, rather than four rows somebody has to know to add
    together. `seconds` is the time since the LAST report, not a running
    total, and it is added -- so a reload cannot talk the stored figure
    down, because nothing a client sends ever replaces it.
    """
    app = await resolve_candidate_token(session, token)
    policies = {p["code"]: p for p in await policies_to_read(session)}
    policy = policies.get(policy_code)
    if not policy:
        raise LookupError(
            "That is not a policy you have been asked to read.")

    try:
        add = max(0, int(seconds or 0))
    except (TypeError, ValueError):
        add = 0
    # An hour of claimed screen time on one policy is a tab left open
    # overnight, not reading. Capped per call so the total stays a figure
    # somebody can look at without having to discount it.
    add = min(add, 3600)

    await session.execute(text("""
        INSERT INTO offer_policy_reads
            (application_id, policy_id, policy_code, policy_title,
             policy_version, seconds_on_screen, confirmed_at)
        VALUES (:a, :pid, :code, :title, :ver, :secs,
                CASE WHEN :confirm THEN now() ELSE NULL END)
        ON CONFLICT (application_id, policy_code) DO UPDATE
           SET opens = offer_policy_reads.opens + 1,
               last_opened_at = now(),
               -- Only ever up: :secs is a non-negative delta, so this
               -- cannot be driven downwards by anything a client sends.
               seconds_on_screen =
                   offer_policy_reads.seconds_on_screen + :secs,
               policy_version = :ver,
               policy_title = :title,
               confirmed_at = CASE
                   WHEN :confirm THEN coalesce(
                       offer_policy_reads.confirmed_at, now())
                   ELSE offer_policy_reads.confirmed_at END
    """), {"a": str(app["id"]), "pid": policy["id"], "code": policy_code,
           "title": policy["title"], "ver": policy["version"],
           "secs": add, "confirm": bool(confirm)})
    await session.commit()

    row = (await session.execute(text(
        "SELECT opens, seconds_on_screen, confirmed_at"
        "  FROM offer_policy_reads"
        " WHERE application_id = :a AND policy_code = :c"),
        {"a": str(app["id"]), "c": policy_code})).mappings().first()
    return {"ok": True, "policy_code": policy_code,
            "opens": row["opens"],
            "seconds_on_screen": row["seconds_on_screen"],
            "confirmed": row["confirmed_at"] is not None}


async def sign_offer(session: AsyncSession, *, token: str, response: str,
                     typed_name: str, note: Optional[str] = None,
                     letter_seconds: int = 0,
                     drawn_signature: Optional[bytes] = None,
                     where: Optional[dict] = None) -> dict:
    """Accept or decline, with a signature. Once.

    Refused rather than silently repeated if the offer has already been
    answered: an offer answered twice is two different records of one
    decision, and nobody can tell which the company acted on.
    """
    if response not in ("accepted", "declined"):
        raise ValueError(
            "An offer is either accepted or declined. "
            f"{response!r} is neither.")

    app = await resolve_candidate_token(session, token)
    outcome = await _outcome_for(session, app["id"])

    if outcome["decision"] != "offer":
        raise ValueError(
            "There is no offer on this application to accept.")
    if not outcome["published_at"]:
        raise ValueError(
            "This letter has not been issued yet.")
    if outcome["candidate_response"]:
        raise PermissionError(
            f"This offer was already {outcome['candidate_response']} on "
            f"{outcome['responded_at']:%d %B %Y}. If that is wrong, speak "
            "to the office -- it is not something to change from here.")

    typed = (typed_name or "").strip()
    if not typed:
        raise ValueError("Type your full name as your signature.")
    if not hb._names_match(typed, app["full_name"]):
        raise ValueError(
            "That is not the name on your application. Type your full name "
            f"as it appears there: {app['full_name']}. Initials are not a "
            "signature.")

    policies = await policies_to_read(session)
    reads = {r["policy_code"]: dict(r) for r in (await session.execute(text("""
        SELECT policy_code, policy_version, seconds_on_screen, confirmed_at
          FROM offer_policy_reads WHERE application_id = :a
    """), {"a": str(app["id"])})).mappings().all()}

    # Accepting requires the policy to have been confirmed read. Declining
    # does not: making somebody read eighteen policies in order to say no
    # would be a way of not letting them say no.
    if response == "accepted":
        missing = [p["code"] for p in policies
                   if not (reads.get(p["code"])
                           and reads[p["code"]]["confirmed_at"])]
        if missing:
            raise ValueError(
                "Confirm you have read each policy before accepting: "
                + ", ".join(missing) + ".")

    declaration = DECLARATION if response == "accepted" \
        else DECLINE_DECLARATION

    drawn_path = drawn_sha = None
    if drawn_signature:
        drawn_path, drawn_sha = _store_bytes(
            drawn_signature, app["ref"], suffix=".png", kind="signature")

    policy_versions = [
        {"code": p["code"], "title": p["title"], "version": p["version"],
         "seconds_on_screen": (reads.get(p["code"]) or {}).get(
             "seconds_on_screen", 0),
         "confirmed_at": ((reads.get(p["code"]) or {}).get("confirmed_at")
                          or None)}
        for p in policies
    ]
    policy_seconds = sum(v["seconds_on_screen"] or 0
                         for v in policy_versions)
    confirmed_count = sum(1 for v in policy_versions if v["confirmed_at"])

    w = where or {}
    row = (await session.execute(text("""
        INSERT INTO offer_acceptances
            (outcome_id, application_id, response, response_note,
             letter_ref, letter_digest, typed_name, declaration,
             drawn_path, drawn_sha256,
             policy_versions, policy_digest, policies_shown, policies_read,
             policy_seconds_on_screen,
             letter_first_opened_at, letter_seconds_on_screen,
             signed_ip, signed_lat, signed_lng, signed_gps_status,
             user_agent)
        VALUES (:o, :a, :resp, :note, :lref, :ldig, :typed, :decl,
                :dpath, :dsha,
                CAST(:pv AS JSONB), :pdig, :pshown, :pread, :psecs,
                :lopened, :lsecs,
                :ip, :lat, :lng, :gs, :ua)
        RETURNING id, signed_at
    """), {
        "o": str(outcome["id"]), "a": str(app["id"]), "resp": response,
        "note": (note or "").strip() or None,
        "lref": outcome["letter_ref"],
        "ldig": letter_digest(outcome["letter_body"]),
        "typed": typed, "decl": declaration,
        "dpath": drawn_path, "dsha": drawn_sha,
        "pv": json.dumps(policy_versions, default=str),
        "pdig": hb._digest(
            [{"seq": i, "code": p["code"], "version": p["version"],
              "body": p["body"]} for i, p in enumerate(policies)]
        ) if policies else None,
        "pshown": len(policies), "pread": confirmed_count,
        "psecs": policy_seconds,
        "lopened": outcome["letter_first_opened_at"],
        "lsecs": min(max(0, int(letter_seconds or 0)), 86400),
        "ip": w.get("ip"), "lat": w.get("lat"), "lng": w.get("lng"),
        "gs": w.get("gps_status"), "ua": w.get("user_agent"),
    })).mappings().first()

    await session.execute(text("""
        UPDATE hiring_outcomes
           SET candidate_response = :r, response_note = :n,
               responded_at = now(), acceptance_id = :acc,
               updated_at = now()
         WHERE id = :i
    """), {"r": response, "n": (note or "").strip() or None,
           "acc": str(row["id"]), "i": str(outcome["id"])})

    await session.execute(text("""
        UPDATE job_applications
           SET status = CASE WHEN :r = 'accepted' THEN 'accepted'
                             ELSE 'declined' END,
               updated_at = now()
         WHERE id = :a
    """), {"r": response, "a": str(app["id"])})

    await log_event(session, event_type=f"offer_{response}",
                    application_id=app["id"],
                    opening_id=app["opening_id"],
                    actor_label=app["full_name"], where=where,
                    detail={"acceptance_id": str(row["id"]),
                            "letter_ref": outcome["letter_ref"],
                            "policies_shown": len(policies),
                            "policies_confirmed": confirmed_count,
                            "policy_seconds_on_screen": policy_seconds,
                            "signature": "typed name",
                            "drawn_signature": bool(drawn_signature)})
    await session.commit()

    return {
        "ok": True,
        "acceptance_id": str(row["id"]),
        "response": response,
        "signed_at": row["signed_at"],
        "typed_name": typed,
        "letter_ref": outcome["letter_ref"],
        "policies_shown": len(policies),
        "next": (
            "Your acceptance is recorded. You may upload a photograph or "
            "scan of the letter signed by hand as well -- it is not "
            "required, and your typed signature above already stands."
            if response == "accepted" else
            "Your decision is recorded. Thank you for telling us."),
        "note": (
            "No company policy had been issued at the time you signed, so "
            "none was shown to you. That is recorded on this acceptance."
            if not policies else
            f"{confirmed_count} of {len(policies)} policies confirmed read."),
    }


def _store_bytes(data: bytes, ref: str, *, suffix: str,
                 kind: str) -> tuple[str, str]:
    """Write a file and return (path, sha256)."""
    digest = hashlib.sha256(data).hexdigest()
    name = f"{ref}-{kind}-{digest[:12]}{suffix}"
    # The reference is ours and the digest is hex, so the name cannot carry
    # a path separator out of the directory. Belt and braces anyway.
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    target = _upload_dir() / name
    target.write_bytes(data)
    return str(target), digest


async def attach_signed_copy(session: AsyncSession, *, token: str,
                             filename: str, content_type: str, data: bytes,
                             where: Optional[dict] = None) -> dict:
    """Attach a photograph or scan of the hand-signed letter.

    Supporting evidence, not the signature: the acceptance already exists
    and already binds. So this REQUIRES an acceptance to exist -- a scan
    with no acceptance behind it would be a document nobody had agreed to.
    """
    app = await resolve_candidate_token(session, token)
    outcome = await _outcome_for(session, app["id"])
    acceptance = await _latest_acceptance(session, outcome["id"])
    if not acceptance:
        raise ValueError(
            "Sign the acceptance above first. A scan on its own is a "
            "picture of a letter; it is the signature that accepts it.")
    if acceptance["response"] != "accepted":
        raise ValueError(
            "This offer was declined, so there is no signed copy to "
            "attach.")

    if not data:
        raise ValueError("That file is empty.")
    if len(data) > MAX_SCAN_BYTES:
        raise ValueError(
            f"That file is {len(data) / 1048576:.1f} MB. The limit is "
            f"{MAX_SCAN_BYTES // 1048576} MB -- photograph the pages one at "
            "a time, or scan in black and white.")
    suffix = ALLOWED_SCAN_TYPES.get((content_type or "").lower())
    if not suffix:
        raise ValueError(
            "Upload a photograph or a PDF. "
            f"{content_type or 'that kind of file'} cannot be read here.")

    path, digest = _store_bytes(data, app["ref"], suffix=suffix, kind="signed")

    # offer_acceptances is append-only, so the scan goes on a NEW row that
    # supersedes the one it belongs to, carrying the same signature
    # forward. The older row stays readable, which is what makes "what
    # changed and when" answerable.
    row = (await session.execute(text("""
        INSERT INTO offer_acceptances
            (outcome_id, application_id, response, response_note,
             letter_ref, letter_digest, typed_name, declaration,
             drawn_path, drawn_sha256,
             scan_filename, scan_path, scan_content_type, scan_size_bytes,
             scan_sha256,
             policy_versions, policy_digest, policies_shown, policies_read,
             policy_seconds_on_screen, letter_first_opened_at,
             letter_seconds_on_screen,
             signed_ip, signed_lat, signed_lng, signed_gps_status,
             user_agent, supersedes, signed_at)
        SELECT outcome_id, application_id, response, response_note,
               letter_ref, letter_digest, typed_name, declaration,
               drawn_path, drawn_sha256,
               :fname, :fpath, :ctype, :size, :sha,
               policy_versions, policy_digest, policies_shown, policies_read,
               policy_seconds_on_screen, letter_first_opened_at,
               letter_seconds_on_screen,
               signed_ip, signed_lat, signed_lng, signed_gps_status,
               user_agent, id, signed_at
          FROM offer_acceptances WHERE id = :old
        RETURNING id
    """), {"fname": filename[:300], "fpath": path,
           "ctype": (content_type or "").lower()[:120],
           "size": len(data), "sha": digest,
           "old": acceptance["id"]})).mappings().first()

    await session.execute(text(
        "UPDATE hiring_outcomes SET acceptance_id = :acc, updated_at = now()"
        " WHERE id = :i"), {"acc": str(row["id"]), "i": str(outcome["id"])})
    await log_event(session, event_type="offer_signed_copy_attached",
                    application_id=app["id"],
                    opening_id=app["opening_id"],
                    actor_label=app["full_name"], where=where,
                    detail={"acceptance_id": str(row["id"]),
                            "supersedes": acceptance["id"],
                            "bytes": len(data), "sha256": digest})
    await session.commit()
    return {
        "ok": True,
        "acceptance_id": str(row["id"]),
        "filename": filename,
        "bytes": len(data),
        "note": ("Received. Your typed signature was already what accepted "
                 "the offer; this is kept alongside it."),
    }


# ---------------------------------------------------------------------------
# The desk
# ---------------------------------------------------------------------------

async def acceptance_detail(session: AsyncSession, *, application_id) -> dict:
    """Everything recorded about one acceptance, for the office.

    Includes the check that matters and that nothing else performs: does
    the letter on file still match the letter that was signed?
    """
    outcome = await _outcome_for(session, application_id)
    rows = (await session.execute(text("""
        SELECT id, response, response_note, letter_ref, letter_digest,
               typed_name, declaration, drawn_path, scan_filename,
               scan_path, scan_content_type, scan_size_bytes, scan_sha256,
               policy_versions, policy_digest, policies_shown,
               policies_read, policy_seconds_on_screen,
               letter_first_opened_at, letter_seconds_on_screen,
               signed_at, signed_ip, signed_lat, signed_lng,
               signed_gps_status, user_agent, supersedes
          FROM offer_acceptances
         WHERE application_id = :a
         ORDER BY created_at, id
    """), {"a": str(application_id)})).mappings().all()

    history = []
    for r in rows:
        d = dict(r)
        d["id"] = str(d["id"])
        d["supersedes"] = str(d["supersedes"]) if d["supersedes"] else None
        d["has_drawn_signature"] = bool(d.pop("drawn_path", None))
        d["has_scan"] = bool(d.get("scan_path"))
        # The path is where it is on the server's disk; nobody outside the
        # server has any use for it, and it is not somebody's business.
        d.pop("scan_path", None)
        if isinstance(d.get("policy_versions"), str):
            d["policy_versions"] = json.loads(d["policy_versions"] or "[]")
        history.append(d)

    live = history[-1] if history else None
    current = letter_digest(outcome["letter_body"])
    matches = bool(live and live["letter_digest"] == current)

    reads = [dict(r) for r in (await session.execute(text("""
        SELECT policy_code, policy_title, policy_version, opens,
               seconds_on_screen, first_opened_at, last_opened_at,
               confirmed_at
          FROM offer_policy_reads
         WHERE application_id = :a
         ORDER BY policy_code
    """), {"a": str(application_id)})).mappings().all()]

    return {
        "letter_ref": outcome["letter_ref"],
        "letter_body": outcome["letter_body"],
        "letter_first_opened_at": outcome["letter_first_opened_at"],
        "letter_opened_count": outcome["letter_opened_count"],
        "decision": outcome["decision"],
        "candidate_response": outcome["candidate_response"],
        "responded_at": outcome["responded_at"],
        "acceptance": live,
        "history": history,
        "policy_reads": reads,
        "letter_matches_signed": matches,
        "integrity_note": (
            None if not live else (
                "The letter on file is the letter that was signed."
                if matches else
                "WARNING: the letter on file no longer matches the one that "
                "was signed. Somebody has changed letter_body since this "
                "acceptance. The signed text is gone; only its fingerprint "
                "remains, which is how you know.")),
        "timing_note": (
            "Times are reported by the candidate's own device and show how "
            "long something was on their screen. They are not evidence of "
            "reading."),
    }


async def signed_copy_path(session: AsyncSession, *, acceptance_id) -> dict:
    """Where the uploaded scan is, for the office to open it."""
    row = (await session.execute(text(
        "SELECT scan_path, scan_filename, scan_content_type"
        "  FROM offer_acceptances WHERE id = :i"),
        {"i": str(acceptance_id)})).mappings().first()
    if not row or not row["scan_path"]:
        raise LookupError("No signed copy was uploaded for that acceptance.")
    path = Path(row["scan_path"])
    if not path.exists():
        raise LookupError(
            "The uploaded file is recorded but is not on disk. Ask the "
            "candidate to upload it again.")
    return {"path": str(path), "filename": row["scan_filename"],
            "content_type": row["scan_content_type"]}
