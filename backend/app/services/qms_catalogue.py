"""What a wound-care manufacturer has to be able to show an inspector.

WHY A CATALOGUE AND NOT JUST A FOLDER OF DOCUMENTS
==================================================
A document register answers "what do we have". It cannot answer "what are we
missing", and the second question is the one an inspection turns on. Somebody
asks for the pest control SOP and the honest answers are "here it is",
"it is drafted but not approved" or "we have not written it" -- and a register
of existing documents can only ever give the first.

So this is the required set, held separately from the documents themselves.
Each entry says what must exist, which area owns it, what kind of document it
is and why it is required. A document in `reg_documents` is then LINKED to the
requirement it satisfies. Readiness is the proportion of requirements with an
effective document behind them, and the gap is everything else, named.

THE CONTENT IS NOT WRITTEN HERE
===============================
This file lists what must exist. It deliberately does not contain the body of
44 procedures. A procedure that does not describe what the plant actually does
is worse than no procedure: staff cannot follow it, and an inspector reading
it against the floor finds the two disagree. Writing them is work for the
people who run the rooms, and the system's job is to make the gap visible,
give them somewhere to write, and control the result.

NUMBERING
=========
Codes follow the existing scheme in `sop_templates.CATEGORIES`, so a new SOP
sits beside the eleven already written rather than in a parallel series.
"""
from __future__ import annotations

# Sections an inspector works through, in the order they usually ask.
SECTIONS = {
    "QMS": "Quality management system documents",
    "QA": "Quality assurance and document control",
    "HR": "Personnel and hygiene",
    "PREM": "Premises, utilities and environment",
    "ENG": "Equipment",
    "WH": "Materials and warehouse",
    "PROD": "Production",
    "QC": "Quality control laboratory",
    "DIST": "Distribution and post-market",
    "REC": "Records, logs and registers",
}

# (code, section, doc_type, title, why it is required)
#
# `doc_type` matches the vocabulary already in sop_templates.DOC_TYPES where
# one fits, and extends it where the QMS needs a kind that was not there.
CATALOGUE: list[tuple[str, str, str, str, str]] = [
    # ---- top-level QMS documents ----------------------------------------
    ("QMS-001", "QMS", "MANUAL", "Quality manual",
     "Scope, quality policy, organisation, and how each GMP or ISO 13485 "
     "requirement is met. Written before the SOPs because they refer to it."),
    ("QMS-002", "QMS", "POLICY", "Quality policy and quality objectives",
     "Signed by management. The objectives are what management review is "
     "measured against."),
    ("QMS-003", "QMS", "SMF", "Site master file",
     "Company profile, premises, utilities, equipment, products, personnel "
     "and QMS summary. Commonly the first document an inspector asks for."),
    ("QMS-004", "QMS", "ORG", "Organogram and job descriptions",
     "Every role, with deputies named for key posts. An undeputised key post "
     "is a finding on its own."),
    ("QMS-005", "QMS", "REGISTER", "Master document list",
     "Every SOP, form and specification with its number, version and status."),
    ("QMS-006", "QMS", "VMP", "Validation master plan",
     "What must be validated -- sterilisation, cleaning, key processes, "
     "equipment -- and when."),
    ("QMS-007", "QMS", "RMF", "Risk management file (per product family)",
     "ISO 14971 approach, one file per product family."),
    ("QMS-008", "QMS", "SPEC", "Product specifications",
     "Raw materials, packaging materials and finished products. Testing has "
     "nothing to compare against without these."),
    ("QMS-009", "QMS", "MFR", "Master formula / manufacturing instructions",
     "One per product. The batch record is derived from it."),
    ("QMS-010", "QMS", "REGISTER", "Approved supplier list",
     "Who may be bought from, and on what evidence."),
    ("QMS-011", "QMS", "PLAN", "Annual training plan",
     "What each role is trained on, and when."),
    ("QMS-012", "QMS", "PLAN", "Annual internal audit schedule",
     "Which areas are audited and when."),
    ("QMS-013", "QMS", "RECORD", "Management review minutes",
     "At least once a year, against the quality objectives."),

    # ---- QA and document control ----------------------------------------
    ("SOP-QA-001", "QA", "SOP", "Writing, approving and controlling SOPs",
     "The SOP on SOPs. Everything else inherits its numbering and approval "
     "rules from this one."),
    ("SOP-QA-002", "QA", "SOP", "Document and record control",
     "Issue, revision, archiving and retention."),
    ("SOP-QA-003", "QA", "SOP", "Good documentation practice",
     "How to fill in and correct a record. Most data-integrity findings come "
     "from the absence of this."),
    ("SOP-QA-004", "QA", "SOP", "Change control", "No change without it."),
    ("SOP-QA-005", "QA", "SOP", "Deviation handling",
     "What to do when something does not go to plan."),
    ("SOP-QA-006", "QA", "SOP", "Corrective and preventive action (CAPA)",
     "Closing findings so they do not recur."),
    ("SOP-QA-007", "QA", "SOP", "Out-of-specification (OOS) investigation",
     "A result outside specification cannot simply be retested away."),
    ("SOP-QA-008", "QA", "SOP", "Internal audit (self-inspection)",
     "Against the annual schedule."),
    ("SOP-QA-009", "QA", "SOP", "Management review",
     "How the review is run and what it must consider."),
    ("SOP-QA-010", "QA", "SOP", "Risk management",
     "How risk is assessed and controlled, feeding the risk management file."),
    ("SOP-QA-011", "QA", "SOP", "Batch record review and batch release",
     "Who may release a batch, and against what."),
    ("SOP-QA-012", "QA", "SOP", "Supplier qualification and evaluation",
     "How a supplier gets onto, and off, the approved list."),
    ("SOP-QA-013", "QA", "SOP", "Validation and qualification (IQ/OQ/PQ)",
     "How equipment and processes are qualified."),
    ("SOP-QA-014", "QA", "SOP", "Regulatory affairs and NAFDAC notifications",
     "Product registration, renewals and change notifications."),

    # ---- personnel and hygiene -------------------------------------------
    ("SOP-HR-001", "HR", "SOP", "Recruitment, induction and training",
     "Including training records and effectiveness checks."),
    ("SOP-HR-002", "HR", "SOP", "Personal hygiene and health checks",
     "For everybody entering production."),
    ("SOP-HR-003", "HR", "SOP", "Gowning and entry into production areas", ""),
    ("SOP-HR-004", "HR", "SOP", "Hand washing and sanitisation", ""),
    ("SOP-HR-005", "HR", "SOP", "Visitor and contractor entry",
     "People who have not been trained still enter the building."),

    # ---- premises, utilities, environment --------------------------------
    ("SOP-PREM-001", "PREM", "SOP",
     "Cleaning and disinfection of production rooms and line", ""),
    ("SOP-PREM-002", "PREM", "SOP", "Pest control",
     "Including the bait map."),
    ("SOP-PREM-003", "PREM", "SOP", "Environmental monitoring",
     "Settle plates, surface swabs, particle counts."),
    ("SOP-PREM-004", "PREM", "SOP", "Temperature and humidity monitoring", ""),
    ("SOP-PREM-005", "PREM", "SOP", "Water system",
     "Treatment, sanitisation and sampling."),
    ("SOP-PREM-006", "PREM", "SOP", "HVAC and air filtration maintenance",
     "If installed."),
    ("SOP-PREM-007", "PREM", "SOP", "Waste management",
     "General, production and clinical waste."),
    ("SOP-PREM-008", "PREM", "SOP",
     "Preparation and control of disinfectant solutions",
     "A disinfectant made up wrongly is worse than none, because the room is "
     "believed to be clean."),

    # ---- equipment --------------------------------------------------------
    ("SOP-ENG-001", "ENG", "SOP", "Operation of each major machine",
     "One per machine: cutting, folding, rolling, sealing, packing."),
    ("SOP-ENG-002", "ENG", "SOP", "Cleaning of each major machine", ""),
    ("SOP-ENG-003", "ENG", "SOP", "Preventive maintenance and breakdown repair",
     ""),
    ("SOP-ENG-004", "ENG", "SOP", "Calibration of instruments",
     "Balances, thermometers, gauges."),
    ("SOP-ENG-005", "ENG", "SOP", "Equipment status labelling",
     "Clean, dirty, under maintenance."),

    # ---- materials and warehouse -----------------------------------------
    ("SOP-WH-001", "WH", "SOP",
     "Receipt and quarantine of raw and packaging materials", ""),
    ("SOP-WH-002", "WH", "SOP", "Sampling of incoming materials", ""),
    ("SOP-WH-003", "WH", "SOP", "Storage conditions and stock rotation (FEFO)",
     "First expiry, first out -- not first in, first out."),
    ("SOP-WH-004", "WH", "SOP", "Status labelling",
     "Quarantine, approved, rejected."),
    ("SOP-WH-005", "WH", "SOP", "Dispensing and issue of materials to production",
     ""),
    ("SOP-WH-006", "WH", "SOP", "Handling of rejected materials and products",
     "Kept apart so they cannot be used by mistake."),
    ("SOP-WH-007", "WH", "SOP", "Finished goods storage and dispatch", ""),

    # ---- production -------------------------------------------------------
    ("SOP-PROD-001", "PROD", "SOP", "Line clearance before each batch",
     "What stops one batch ending up inside the next."),
    ("SOP-PROD-002", "PROD", "SOP", "Batch numbering and coding", ""),
    ("SOP-PROD-003", "PROD", "SOP", "In-process controls for each product", ""),
    ("SOP-PROD-004", "PROD", "SOP",
     "Packaging and labelling operations, including label reconciliation",
     "Unreconciled labels are how one product ends up in another's box."),
    ("SOP-PROD-005", "PROD", "SOP",
     "Sterilisation and sterility assurance",
     "EtO, gamma or steam, including control of the contractor if outsourced."),
    ("SOP-PROD-006", "PROD", "SOP", "Reprocessing and rework",
     "When it is permitted and who decides."),
    ("SOP-PROD-007", "PROD", "SOP", "Yield calculation and reconciliation",
     "An unexplained yield gap is material that went somewhere."),

    # ---- quality control laboratory --------------------------------------
    ("SOP-QC-001", "QC", "SOP", "Testing of raw materials against specifications",
     ""),
    ("SOP-QC-002", "QC", "SOP", "In-process and finished product testing",
     "Absorbency, weight, dimensions, thread count, sterility, bioburden."),
    ("SOP-QC-003", "QC", "SOP", "Retention samples",
     "What is kept, for how long, and where."),
    ("SOP-QC-004", "QC", "SOP", "Stability studies and shelf-life assignment",
     "The expiry date printed on a carton has to come from somewhere."),
    ("SOP-QC-005", "QC", "SOP", "Reagents, media and reference standards", ""),
    ("SOP-QC-006", "QC", "SOP", "Laboratory equipment calibration", ""),

    # ---- distribution and post-market ------------------------------------
    ("SOP-DIST-001", "DIST", "SOP", "Distribution records and batch traceability",
     "Which customers received which batch. A recall is impossible without it."),
    ("SOP-DIST-002", "DIST", "SOP", "Customer complaints handling", ""),
    ("SOP-DIST-003", "DIST", "SOP", "Adverse incident (vigilance) reporting",
     "To NAFDAC, within the required time."),
    ("SOP-DIST-004", "DIST", "SOP", "Product recall, including mock recall",
     "A recall procedure never tested is a recall procedure that fails."),
    ("SOP-DIST-005", "DIST", "SOP", "Returned goods handling", ""),

    # ---- records, logs and registers --------------------------------------
    # These are the forms the SOPs above name. An inspector spends most of the
    # visit on these rather than on the procedures.
    ("REC-BATCH", "REC", "RECORD", "Batch records",
     "BMR, BPR, line clearance checklist, label reconciliation, batch release "
     "certificate, Certificate of Analysis."),
    ("REC-MAT", "REC", "RECORD", "Materials records",
     "Goods received register, sampling record, material status labels, bin "
     "cards, dispensing record, rejection register."),
    ("REC-QC", "REC", "RECORD", "Quality control records",
     "Test worksheets, analytical logbooks, retention sample register, "
     "stability data, OOS reports."),
    ("REC-QA", "REC", "RECORD", "Quality assurance records",
     "Deviation reports, CAPA register, change control forms, internal audit "
     "reports, management review minutes, supplier evaluation records."),
    ("REC-PREM", "REC", "RECORD", "Premises records",
     "Cleaning logs, pest control log and bait map, temperature and humidity "
     "logs, environmental monitoring results, water test results."),
    ("REC-ENG", "REC", "RECORD", "Equipment records",
     "Equipment logbooks (use, cleaning, maintenance), calibration "
     "certificates and schedule, qualification and validation reports."),
    ("REC-STER", "REC", "RECORD", "Sterilisation records",
     "Cycle records, biological and chemical indicator results, contractor "
     "sterilisation certificates."),
    ("REC-HR", "REC", "RECORD", "Personnel records",
     "Training records and matrix, staff health and medical fitness records, "
     "gowning qualification records."),
    ("REC-POST", "REC", "RECORD", "Post-market records",
     "Distribution records, complaints register, adverse incident reports, "
     "recall and mock recall records, returned goods register."),
]

# Document kinds the QMS needs that the SOP vocabulary did not carry.
EXTRA_DOC_TYPES = ["MANUAL", "SMF", "ORG", "REGISTER", "RMF", "SPEC", "MFR",
                   "PLAN", "RECORD"]

# Retention is a regulatory floor, not a filing preference.
RETENTION_NOTE = (
    "Batch records are kept for at least one year beyond the product's expiry "
    "date, unless NAFDAC sets a longer period.")


def by_section() -> dict:
    """The catalogue grouped the way an inspection works through it."""
    out: dict[str, list] = {k: [] for k in SECTIONS}
    for code, section, doc_type, title, why in CATALOGUE:
        out[section].append({
            "code": code, "doc_type": doc_type, "title": title, "why": why,
        })
    return out
