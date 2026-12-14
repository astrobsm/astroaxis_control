"""Drafted procedures for quality assurance and document control.

WHAT THESE ARE
==============
Working drafts written to Bonnesante's actual arrangements, not generic
templates: a hybrid record system where the signed paper is the master and
this app is the controlled register, a three-year retention on batch records,
and a quality function separated from production.

They enter the register as DRAFT. Nothing here is in force until somebody has
read it against what the plant actually does and taken it through review and
approval. That is the point of the lifecycle -- a procedure nobody checked
against the floor is the kind an inspector reads back to you.

ROLES, NOT PEOPLE
=================
Every responsibility names a post: QA Officer, Factory Supervisor, Operator.
Who holds each post belongs in the organogram and job descriptions (QMS-004),
so appointing somebody or changing hands does not mean reissuing fourteen
documents. It also means a vacant post shows up as a vacancy rather than
hiding inside a procedure that reads as though it is covered.

THE INDEPENDENCE RULE
=====================
SOP-QA-011 is explicit that batch release is performed by somebody who did
not make the batch. With one Factory Supervisor running production, he cannot
release his own work, and writing it any other way would put a sentence in
the quality system that the plant cannot honour.
"""
from __future__ import annotations

# The nine sections already used by the eleven SOPs on file. Keeping the same
# shape means a new procedure reads like the ones staff already know.
SECTION_ORDER = [
    "purpose", "scope", "responsibilities", "materials_equipment_required",
    "procedures", "safety_precautions", "documentation_records",
    "approval_workflow", "deviation_handling",
]

RETENTION = {
    "Batch records (BMR, BPR, release certificates, CoA)": "3 years",
    "Quality system records (deviations, CAPA, audits, reviews)": "5 years",
    "Training records": "Duration of employment plus 3 years",
    "Complaints, adverse incidents and recalls": "5 years",
    "Calibration and maintenance records": "5 years",
}

DRAFTS: list[dict] = [

    # ---------------------------------------------------------------- QA-001
    {
        "code": "SOP-QA-001",
        "title": "Writing, Approving and Controlling SOPs",
        "doc_type": "SOP",
        "category": "QA",
        "document": {
            "purpose":
                "Define how standard operating procedures at Bonnesante "
                "Medicals are written, numbered, reviewed, approved, revised "
                "and withdrawn, so that every person on the floor is working "
                "to the current instruction and can prove which one it was.",
            "scope":
                "Every SOP, form and controlled document used in "
                "manufacturing, warehousing, quality control, engineering, "
                "personnel and regulatory affairs. It does not cover batch "
                "records, which are controlled under SOP-QA-002, or "
                "engineering drawings supplied by equipment makers.",
            "responsibilities": {
                "Author (any competent member of staff)":
                    "Write the draft against what the task actually involves, "
                    "having watched or performed it.",
                "Factory Supervisor":
                    "Technical review: confirm the procedure describes what "
                    "the plant does and can be followed as written.",
                "QA Officer":
                    "Approve, issue, number, hold the master copy and "
                    "maintain the master document list. Withdraw superseded "
                    "versions from the floor.",
                "All staff":
                    "Work only to the issued current version and report any "
                    "step that cannot be followed as written.",
            },
            "materials_equipment_required": [
                "Master document list (QMS-005), held in this application",
                "Controlled document register (Quality & Regulatory module)",
                "SOP template carrying the nine standard sections",
                "Red 'MASTER' stamp and blue 'CONTROLLED COPY' stamp",
                "Lockable master file for signed originals",
            ],
            "procedures": [
                "NUMBERING. Each SOP is numbered SOP-<AREA>-<NNN>, where AREA "
                "is one of QA, PROD, QC, WH, ENG, HVAC, HR, REG, PREM or DIST, "
                "and NNN runs sequentially within that area from 001. Numbers "
                "are never reused, including for withdrawn documents.",

                "DRAFTING. The author writes the draft into the nine standard "
                "sections using the SOP template. Steps are written in the "
                "order performed, one instruction per step, in the words used "
                "on the floor. Where a step produces a record, the form "
                "number is named in that step.",

                "TECHNICAL REVIEW. The Factory Supervisor reads the draft "
                "against the task being performed, not at a desk. Any step "
                "that cannot be carried out as written is corrected before "
                "approval, not after.",

                "APPROVAL. The QA Officer approves by signing and dating the "
                "master copy. The QA Officer must not be the author of the "
                "procedure they approve. Approval is recorded in this "
                "application against the document record.",

                "VERSIONING. The first issued version is 1.0. A correction "
                "that does not change what anybody does (spelling, "
                "formatting, a clearer sentence) raises the minor number to "
                "1.1. Any change to a step, a limit, a responsibility or a "
                "form raises the major number to 2.0 and requires retraining "
                "of affected staff before the new version takes effect.",

                "EFFECTIVE DATE. The QA Officer sets an effective date at "
                "least five working days after approval, to allow training. "
                "The procedure is not followed before that date and the "
                "previous version is not followed after it.",

                "ISSUE. The signed original is stamped MASTER in red and "
                "filed in the master file. Copies for the floor are stamped "
                "CONTROLLED COPY in blue and numbered. The electronic record "
                "in this application carries the same version and is the "
                "searchable register.",

                "WITHDRAWAL. On the effective date of a new version, the QA "
                "Officer collects every controlled copy of the old version "
                "and destroys it, recording the number collected against the "
                "number issued. The master of the superseded version is "
                "stamped OBSOLETE, retained, and never returned to the floor.",

                "PERIODIC REVIEW. Every SOP is reviewed at least every two "
                "years, or sooner after a deviation, a change or an audit "
                "finding that touches it. A review that results in no change "
                "is still recorded, with the reviewer's signature and date.",
            ],
            "safety_precautions": [
                "A procedure that cannot be followed as written is stopped "
                "and reported, not worked around. Working around a step is "
                "how an undocumented practice becomes the real process.",
                "No handwritten amendment to an issued SOP is permitted. A "
                "change goes through change control (SOP-QA-004).",
            ],
            "documentation_records": [
                "Master document list (QMS-005): number, title, version, "
                "status, effective date, next review date",
                "SOP approval record, signed by author, reviewer and QA",
                "Controlled copy issue and retrieval log",
                "Periodic review record",
                "Training records for each version issued (SOP-HR-001)",
            ],
            "approval_workflow": [
                "Author writes and signs the draft",
                "Factory Supervisor performs technical review and signs",
                "QA Officer approves, signs and sets the effective date",
                "QA Officer issues controlled copies and records them in the "
                "master document list",
            ],
            "deviation_handling": [
                "A step that cannot be performed as written is recorded as a "
                "deviation under SOP-QA-005 before work continues.",
                "An SOP found in use after its superseded date is a deviation "
                "and requires the batches made under it to be reviewed.",
                "An uncontrolled copy found on the floor is removed "
                "immediately and recorded as a deviation.",
            ],
        },
    },

    # ---------------------------------------------------------------- QA-002
    {
        "code": "SOP-QA-002",
        "title": "Document and Record Control",
        "doc_type": "SOP",
        "category": "QA",
        "document": {
            "purpose":
                "Define how documents are issued and how completed records "
                "are collected, checked, stored, retrieved and eventually "
                "destroyed, so that what happened on any day can be "
                "reconstructed from the record for as long as it must be.",
            "scope":
                "All controlled documents and all completed records, in both "
                "paper and electronic form. Bonnesante operates a hybrid "
                "system and this procedure states which copy is the master.",
            "responsibilities": {
                "QA Officer":
                    "Issue documents, collect and check completed records, "
                    "maintain the archive and authorise destruction.",
                "Factory Supervisor":
                    "Ensure records for each shift are completed and handed "
                    "over the same day.",
                "Operator":
                    "Complete records at the time of the work, in accordance "
                    "with SOP-QA-003.",
                "All staff":
                    "Never remove a record from the site and never destroy "
                    "one without written authorisation.",
            },
            "materials_equipment_required": [
                "Lockable, dry archive with the year and record type labelled",
                "This application, as the searchable electronic register",
                "Record handover log",
                "Destruction authorisation form",
            ],
            "procedures": [
                "THE MASTER RECORD. Bonnesante operates a hybrid system: the "
                "signed paper record is the master, and the entry in this "
                "application is a controlled copy held for retrieval and "
                "review. Where the two disagree, THE SIGNED PAPER PREVAILS "
                "and the discrepancy is recorded as a deviation. A hybrid "
                "system that does not say which copy prevails is itself a "
                "finding.",

                "ENTRY INTO THE APPLICATION. The paper record is entered into "
                "this application within one working day of completion, by "
                "the person who completed it or by the Factory Supervisor. "
                "The entry names the paper record it came from.",

                "DAILY HANDOVER. At the end of each shift the Operator hands "
                "completed records to the Factory Supervisor, who checks each "
                "one is complete and signs the handover log. Records are not "
                "held in production areas overnight.",

                "QA CHECK. The QA Officer reviews each record within five "
                "working days: that every field is completed, every "
                "correction is made properly, and every signature is present. "
                "An incomplete record is returned to the originator the same "
                "day, and is corrected by the person who made it, never by "
                "somebody else.",

                "ARCHIVING. Checked records are filed by type and by year in "
                "the archive. The archive is lockable, dry, and accessible "
                "only to the QA Officer and the Managing Director.",

                "RETENTION. Records are retained as set out in the retention "
                "table in this procedure. The period for batch records is "
                "three years, being the twenty-four month shelf life plus one "
                "year beyond expiry. Where NAFDAC specifies longer for any "
                "record, the longer period applies.",

                "RETRIEVAL. Any record must be retrievable within one working "
                "day of a request. The electronic register is searched first; "
                "the paper master is produced where the record itself is "
                "required.",

                "DESTRUCTION. No record is destroyed without a destruction "
                "authorisation signed by the QA Officer and the Managing "
                "Director, listing what is being destroyed and confirming the "
                "retention period has expired. The authorisation is itself "
                "retained permanently.",
            ],
            "safety_precautions": [
                "A record is never altered to make it tidy. A correction is "
                "made under SOP-QA-003 and the original entry stays legible.",
                "A record is never recreated from memory. A lost record is a "
                "deviation and is investigated as one.",
            ],
            "documentation_records": [
                "Record handover log",
                "QA record review log",
                "Archive index by year and record type",
                "Destruction authorisation forms, retained permanently",
                "Retention table: " + "; ".join(
                    f"{k} -- {v}" for k, v in RETENTION.items()),
            ],
            "approval_workflow": [
                "Operator completes and signs the record",
                "Factory Supervisor checks for completeness and signs handover",
                "QA Officer reviews, accepts and archives",
                "QA Officer and Managing Director authorise destruction when "
                "the retention period expires",
            ],
            "deviation_handling": [
                "A missing or lost record is a deviation under SOP-QA-005 and "
                "the batch it relates to is not released until resolved.",
                "A disagreement between the paper master and the application "
                "entry is a deviation; the paper prevails and the entry is "
                "corrected with the reason recorded.",
                "A record destroyed without authorisation is a critical "
                "deviation and is reported to the Managing Director the same "
                "day.",
            ],
        },
    },

    # ---------------------------------------------------------------- QA-003
    {
        "code": "SOP-QA-003",
        "title": "Good Documentation Practice",
        "doc_type": "SOP",
        "category": "QA",
        "document": {
            "purpose":
                "Define how every entry in a record is made and corrected, so "
                "that the record is a reliable account of what was done, by "
                "whom and when. Most data integrity findings come from the "
                "absence of this procedure rather than from dishonesty.",
            "scope":
                "Every entry made by any member of staff in any record, paper "
                "or electronic, including batch records, logbooks, cleaning "
                "logs, test worksheets and training records.",
            "responsibilities": {
                "All staff":
                    "Make every entry in accordance with this procedure.",
                "Factory Supervisor":
                    "Check entries during the shift and correct practice at "
                    "the time, not afterwards.",
                "QA Officer":
                    "Check entries at review, train staff on this procedure, "
                    "and record repeated failures as deviations.",
            },
            "materials_equipment_required": [
                "Blue or black indelible ballpoint pen",
                "The current issued version of the record or form",
            ],
            "procedures": [
                "THE FIVE RULES. Every entry must be Attributable (it is "
                "clear who made it), Legible (it can be read by somebody "
                "else), Contemporaneous (made at the time of the work), "
                "Original (written into the record itself, not copied up from "
                "a scrap of paper) and Accurate (it says what actually "
                "happened).",

                "PENS. Entries are made in blue or black indelible ballpoint. "
                "Pencil is never used. Correction fluid and correction tape "
                "are never used and are not permitted in production areas.",

                "SIGNATURES. A signature is the person's own handwritten "
                "signature or initials as recorded in the signature register, "
                "with the date. One person never signs for another, and "
                "nobody signs for work they did not witness or perform.",

                "TIMING. Entries are made as the work is done. Writing up a "
                "shift afterwards from memory is not permitted, and a record "
                "completed in advance of the work is falsification.",

                "NO BLANK FIELDS. Every field is completed. Where a field "
                "does not apply, write N/A. A blank field cannot be told "
                "apart from a step that was forgotten.",

                "CORRECTIONS. Draw a single line through the incorrect entry "
                "so it remains legible. Write the correct entry beside it. "
                "Initial and date the correction, and write the reason. Never "
                "overwrite, never obliterate, never erase.",

                "ELECTRONIC ENTRIES. An entry made in this application is "
                "attributed to the signed-in user and timestamped "
                "automatically. Nobody uses another person's login. A "
                "submitted record is amended only by recording a correction "
                "with a reason; the original entry remains visible in the "
                "audit trail.",

                "DATES AND UNITS. Dates are written as DD/MM/YYYY. Times are "
                "written in the 24-hour clock. Units are always stated. A "
                "number without its unit is not a result.",
            ],
            "safety_precautions": [
                "Falsifying a record, signing for work not done, or "
                "completing a record in advance is a disciplinary matter and "
                "is reported to the Managing Director.",
                "If an entry cannot be made truthfully, stop and raise a "
                "deviation rather than writing something that will pass.",
            ],
            "documentation_records": [
                "Signature register: name, position, specimen signature, "
                "specimen initials, date of entry and of leaving",
                "Training record for this procedure, for every member of "
                "staff who makes any entry",
                "Deviation reports arising from documentation failures",
            ],
            "approval_workflow": [
                "Operator makes and signs entries as the work is done",
                "Factory Supervisor checks entries during the shift",
                "QA Officer verifies at record review and trains on failures",
            ],
            "deviation_handling": [
                "A record found with blank fields, illegible entries or "
                "improper corrections is returned to the originator and "
                "recorded as a deviation if it recurs.",
                "Use of correction fluid, pencil, or another person's "
                "signature is a deviation in every case, recorded "
                "immediately.",
                "A pattern of documentation failures by one person triggers "
                "retraining, recorded against that person's training file.",
            ],
        },
    },
]
