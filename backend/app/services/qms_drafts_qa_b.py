"""The remaining quality assurance procedures, QA-004 to QA-014.

They inherit their numbering, approval route, record handling and correction
rules from SOP-QA-001 to QA-003, and say so rather than restating them. A
procedure that repeats another's rules is a procedure that will one day
contradict it.

Every role named here is a post, never a person, and every cross-reference is
to a document that exists in the catalogue -- `qms_validate` proves both.
"""
from __future__ import annotations

DRAFTS_B: list[dict] = [

    {
        "code": "SOP-QA-004", "title": "Change Control",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Ensure no change to a process, material, supplier, document, "
                "equipment or premises is made until its effect on product "
                "quality has been assessed and the change approved.",
            "scope":
                "Every planned change. An unplanned event is a deviation "
                "under SOP-QA-005, not a change.",
            "responsibilities": {
                "Originator": "Raise the change request before making any "
                              "change, describing what and why.",
                "Factory Supervisor": "Assess the effect on production and "
                                      "name what must be done first.",
                "QA Officer": "Classify, approve or reject, set the actions "
                              "and verify they are complete before closing.",
                "Managing Director": "Approve major changes and any change "
                                     "requiring notification to NAFDAC.",
            },
            "materials_equipment_required": [
                "Change control form (FORM-QA-004)",
                "Change control register, held in this application",
            ],
            "procedures": [
                "RAISE. The originator completes FORM-QA-004 before anything "
                "changes, stating the present position, the proposed change "
                "and the reason. A change already made is a deviation.",

                "CLASSIFY. The QA Officer classifies the change as MINOR (no "
                "effect on product quality, fit, safety or registration) or "
                "MAJOR (any effect on these, or on a registered particular). "
                "If classification is uncertain, it is MAJOR.",

                "ASSESS. The assessment names, at minimum: affected "
                "documents, affected equipment, whether validation or "
                "re-qualification is needed, whether staff need retraining, "
                "whether stock already made is affected, and whether NAFDAC "
                "must be notified under SOP-QA-014.",

                "APPROVE. A MINOR change is approved by the QA Officer. A "
                "MAJOR change is approved by the QA Officer and the Managing "
                "Director. Approval lists the actions that must be completed "
                "before the change takes effect.",

                "IMPLEMENT. Actions are completed and evidenced. Documents "
                "are revised under SOP-QA-001; a change to any step raises "
                "the major version and requires retraining before the new "
                "version is effective.",

                "CLOSE. The QA Officer verifies every action is complete and "
                "evidenced, then closes the change in the register. A change "
                "is never closed on the promise of an outstanding action.",

                "REVIEW. Open changes are reviewed monthly by the QA Officer "
                "and reported at management review (SOP-QA-009).",
            ],
            "safety_precautions": [
                "A change made before approval is a deviation and the product "
                "made under it is quarantined until assessed.",
                "A temporary change is still a change and is raised the same "
                "way, with the date it will be reversed stated on the form.",
            ],
            "documentation_records": [
                "FORM-QA-004 change control form",
                "Change control register",
                "Evidence of each completed action",
            ],
            "approval_workflow": [
                "Originator raises and signs FORM-QA-004",
                "Factory Supervisor assesses production effect and signs",
                "QA Officer classifies, approves or rejects and signs",
                "Managing Director countersigns MAJOR changes",
                "QA Officer verifies actions and closes",
            ],
            "deviation_handling": [
                "A change implemented without approval is recorded as a "
                "deviation under SOP-QA-005 and investigated.",
                "A change whose actions cannot be completed is reversed, not "
                "left open.",
            ],
        },
    },

    {
        "code": "SOP-QA-005", "title": "Deviation Handling",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how any departure from an approved procedure, "
                "specification or instruction is recorded, investigated and "
                "closed, so that its effect on product is known before the "
                "product is released.",
            "scope":
                "Every departure from an approved instruction, whether "
                "noticed during the work or afterwards, in production, "
                "warehousing, testing, cleaning or documentation.",
            "responsibilities": {
                "Any member of staff": "Report a deviation as soon as it is "
                                       "noticed, before the shift ends.",
                "Factory Supervisor": "Secure the affected material and "
                                      "product immediately.",
                "QA Officer": "Classify, investigate, decide the effect on "
                              "product and close.",
                "Managing Director": "Approve the disposition of any batch "
                                     "affected by a critical deviation.",
            },
            "materials_equipment_required": [
                "Deviation report form (FORM-QA-005)",
                "Deviation register, held in this application",
                "Quarantine labels and a designated quarantine area",
            ],
            "procedures": [
                "REPORT. The person who notices the deviation records it on "
                "FORM-QA-005 the same day, describing what happened, when, "
                "and what was affected. Reporting is never penalised; not "
                "reporting is.",

                "SECURE. The Factory Supervisor identifies and quarantines "
                "any material or product affected, labelled under SOP-WH-004. "
                "Affected product is not released, used or dispatched until "
                "the deviation is closed.",

                "CLASSIFY. The QA Officer classifies within one working day: "
                "CRITICAL (may affect patient safety or product sterility), "
                "MAJOR (may affect product quality or a registered "
                "particular) or MINOR (no effect on product). Where "
                "classification is uncertain it is treated as the higher.",

                "INVESTIGATE. The investigation establishes what happened, "
                "how far it extends (which batches, which dates, which "
                "materials) and why. A cause of 'operator error' is not "
                "accepted on its own: the reason the procedure allowed the "
                "error is the cause.",

                "DECIDE THE PRODUCT. The QA Officer decides the disposition "
                "of affected product: release, release with restriction, "
                "rework under SOP-PROD-006, or reject under SOP-WH-006. A "
                "critical deviation disposition is countersigned by the "
                "Managing Director.",

                "CORRECT. Where the cause can recur, a CAPA is raised under "
                "SOP-QA-006. Not every deviation needs a CAPA; every repeated "
                "deviation does.",

                "CLOSE. The QA Officer closes the deviation when the "
                "investigation is complete, the product decided, and any CAPA "
                "raised. Target closure is thirty days; an overdue deviation "
                "is reported at management review.",
            ],
            "safety_precautions": [
                "Product affected by an open deviation is never dispatched, "
                "whatever the commercial pressure.",
                "A deviation discovered after dispatch is assessed for recall "
                "under SOP-DIST-004 the same day.",
            ],
            "documentation_records": [
                "FORM-QA-005 deviation report",
                "Deviation register with classification and closure date",
                "Quarantine records",
                "Product disposition decision, signed",
            ],
            "approval_workflow": [
                "Reporter records and signs FORM-QA-005",
                "Factory Supervisor secures affected material and signs",
                "QA Officer classifies, investigates and decides disposition",
                "Managing Director countersigns critical dispositions",
                "QA Officer closes",
            ],
            "deviation_handling": [
                "A deviation not reported within the shift in which it was "
                "noticed is itself a deviation.",
                "A deviation open beyond thirty days is escalated to the "
                "Managing Director.",
            ],
        },
    },

    {
        "code": "SOP-QA-006", "title": "Corrective and Preventive Action",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how the causes of quality problems are removed so "
                "that the same problem does not recur, and how the "
                "effectiveness of that removal is checked.",
            "scope":
                "Actions arising from deviations, complaints, audit findings, "
                "out-of-specification results, recalls and management review.",
            "responsibilities": {
                "QA Officer": "Raise, track and close CAPAs, and verify "
                              "effectiveness.",
                "Action owner": "Complete the assigned action by the agreed "
                                "date, or say before the date that it cannot "
                                "be done.",
                "Managing Director": "Provide the means to complete actions "
                                     "and review overdue CAPAs.",
            },
            "materials_equipment_required": [
                "CAPA form (FORM-QA-006)",
                "CAPA register, held in this application",
            ],
            "procedures": [
                "RAISE. A CAPA is raised where a cause can recur. The source "
                "is named: the deviation, complaint, audit finding or OOS it "
                "arose from.",

                "FIND THE CAUSE. The cause is established before actions are "
                "chosen. Asking why repeatedly until the answer is something "
                "that can be changed is sufficient method; stopping at the "
                "first answer is not.",

                "CORRECTIVE ACTION. What removes the cause of what happened. "
                "Each action names one owner and one date. An action owned by "
                "a department is an action owned by nobody.",

                "PREVENTIVE ACTION. What stops the same cause producing the "
                "problem elsewhere -- another line, another product, another "
                "shift. Recorded even when the answer is that it cannot.",

                "COMPLETE. The owner completes and evidences each action. "
                "Evidence is the revised document, the training record, the "
                "calibration certificate -- not an assertion that it is done.",

                "CHECK EFFECTIVENESS. The QA Officer checks, no sooner than "
                "three months after completion, whether the problem has "
                "recurred. A CAPA is not closed at the point the action is "
                "done; it is closed when the action is shown to have worked.",

                "ESCALATE. A CAPA overdue by thirty days is escalated to the "
                "Managing Director and reported at management review.",
            ],
            "safety_precautions": [
                "Retraining alone is rarely a corrective action. If the "
                "procedure permitted the error, the procedure is the cause.",
                "A CAPA closed without an effectiveness check is not closed.",
            ],
            "documentation_records": [
                "FORM-QA-006 CAPA form",
                "CAPA register with owner, due date and closure date",
                "Evidence of each completed action",
                "Effectiveness check record",
            ],
            "approval_workflow": [
                "QA Officer raises and assigns",
                "Action owner completes and evidences",
                "QA Officer verifies evidence",
                "QA Officer performs effectiveness check and closes",
            ],
            "deviation_handling": [
                "A recurrence of a problem whose CAPA was closed reopens that "
                "CAPA and the effectiveness check is recorded as failed.",
            ],
        },
    },

    {
        "code": "SOP-QA-007",
        "title": "Out-of-Specification Results Investigation",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how a test result outside specification is "
                "investigated, so that a true failure is never discarded as "
                "a testing error.",
            "scope":
                "Every result outside specification on raw materials, "
                "in-process samples, finished product and stability samples.",
            "responsibilities": {
                "Analyst": "Report the result before discarding anything, "
                           "and retain the sample, solutions and data.",
                "QA Officer": "Conduct the investigation and decide the "
                              "result.",
                "Factory Supervisor": "Provide production records for the "
                                      "affected batch.",
            },
            "materials_equipment_required": [
                "OOS investigation form (FORM-QA-007)",
                "The original sample, retained solutions and raw data",
            ],
            "procedures": [
                "STOP AND RETAIN. On obtaining an out-of-specification "
                "result, the analyst stops, retains the sample, solutions, "
                "glassware and raw data, and reports to the QA Officer the "
                "same day. Nothing is discarded and no retest is performed "
                "before the investigation is opened.",

                "PHASE ONE -- LABORATORY. Review the method, calculation, "
                "standards, reagents, equipment calibration and the analyst's "
                "technique against the record. An assignable laboratory cause "
                "must be identified and evidenced; a suspicion is not a "
                "cause.",

                "RETEST. A retest is performed only where phase one "
                "identifies an assignable laboratory cause, and only by a "
                "second analyst on the retained sample. The number of "
                "retests is fixed in advance and recorded. Testing until a "
                "passing result appears is falsification.",

                "PHASE TWO -- PRODUCTION. Where no laboratory cause is found, "
                "the result stands and the batch record, materials and "
                "process are investigated as a deviation under SOP-QA-005.",

                "DECIDE. The QA Officer records the conclusion: invalid "
                "result with assignable cause, or confirmed out of "
                "specification. A confirmed result means the batch fails and "
                "is dispositioned under SOP-QA-005.",

                "EXTEND. Where a result is confirmed, other batches made with "
                "the same materials or on the same equipment are assessed.",
            ],
            "safety_precautions": [
                "An out-of-specification result is never averaged with "
                "passing results to bring it within limit.",
                "An original result is never deleted or overwritten, whatever "
                "the investigation concludes.",
            ],
            "documentation_records": [
                "FORM-QA-007 OOS investigation form",
                "Original and retest raw data",
                "Batch disposition decision",
            ],
            "approval_workflow": [
                "Analyst reports and signs the original result",
                "QA Officer opens the investigation",
                "Second analyst performs any approved retest and signs",
                "QA Officer records the conclusion and signs",
            ],
            "deviation_handling": [
                "A retest performed before the investigation is opened "
                "invalidates the retest and is recorded as a deviation.",
                "A discarded sample prevents the investigation and the result "
                "stands as confirmed out of specification.",
            ],
        },
    },

    {
        "code": "SOP-QA-008", "title": "Internal Audit (Self-Inspection)",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how the company inspects itself against its own "
                "quality system and applicable requirements, so that gaps are "
                "found internally rather than by NAFDAC.",
            "scope":
                "Every area of the quality system, covered at least once in "
                "each twelve-month period under the annual schedule "
                "(QMS-012).",
            "responsibilities": {
                "QA Officer": "Prepare the schedule, lead audits and track "
                              "findings to closure.",
                "Auditor": "Audit an area they do not themselves work in.",
                "Area owner": "Make records and staff available, and own the "
                              "resulting actions.",
                "Managing Director": "Review audit outcomes at management "
                                     "review.",
            },
            "materials_equipment_required": [
                "Annual internal audit schedule (QMS-012)",
                "Audit checklist and report form (FORM-QA-008)",
            ],
            "procedures": [
                "SCHEDULE. The QA Officer prepares an annual schedule "
                "covering every area, approved by the Managing Director. An "
                "area with a poor history is audited more often.",

                "INDEPENDENCE. Nobody audits their own work. Where the "
                "company is too small to provide an independent internal "
                "auditor for an area, an external auditor is engaged and "
                "that fact is recorded.",

                "PREPARE. The auditor reviews the relevant procedures, the "
                "previous audit report and any open findings before "
                "attending the area.",

                "AUDIT. The audit is performed against records and practice "
                "in the area, not against a desk conversation. Each finding "
                "states what was seen, and which requirement or procedure it "
                "departs from.",

                "CLASSIFY. Findings are CRITICAL (product safety at risk), "
                "MAJOR (a system requirement not met) or MINOR (an isolated "
                "lapse). An observation that is not a finding is recorded "
                "separately so it is not inflated later.",

                "REPORT. The report is issued within ten working days and "
                "sent to the area owner and the Managing Director.",

                "CLOSE. Findings become CAPAs under SOP-QA-006. The audit is "
                "closed when every finding is closed, and the closure date is "
                "recorded against the schedule.",
            ],
            "safety_precautions": [
                "An audit that produces no findings in any area is itself "
                "reviewed: the usual cause is that it was not performed "
                "against records.",
            ],
            "documentation_records": [
                "QMS-012 annual audit schedule",
                "FORM-QA-008 audit checklist and report",
                "Finding register, linked to CAPA records",
            ],
            "approval_workflow": [
                "QA Officer prepares the schedule; Managing Director approves",
                "Auditor performs and signs the report",
                "Area owner acknowledges findings and signs",
                "QA Officer verifies closure of every finding",
            ],
            "deviation_handling": [
                "An audit not performed in its scheduled month is a deviation "
                "and is rescheduled within thirty days.",
            ],
        },
    },

    {
        "code": "SOP-QA-009", "title": "Management Review",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how management reviews the quality system at planned "
                "intervals to confirm it remains suitable, adequate and "
                "effective, and decides what must change.",
            "scope":
                "The whole quality system, reviewed at least once in every "
                "twelve-month period.",
            "responsibilities": {
                "QA Officer": "Prepare the input data and the minutes.",
                "Managing Director": "Chair the review and decide actions and "
                                     "resources.",
                "Factory Supervisor": "Present production and equipment "
                                      "performance.",
            },
            "materials_equipment_required": [
                "Management review agenda and minutes (FORM-QA-009)",
                "Quality objectives from QMS-002",
            ],
            "procedures": [
                "SCHEDULE. The review is held at least annually, on a date "
                "set at the previous review.",

                "INPUTS. The agenda covers at minimum: progress against the "
                "quality objectives; deviations by classification and trend; "
                "CAPA status including overdue; internal and external audit "
                "findings; complaints and adverse incidents; recalls and mock "
                "recalls; out-of-specification results; change controls; "
                "supplier performance; training completion; equipment and "
                "calibration status; environmental monitoring trends; and "
                "actions outstanding from the previous review.",

                "TRENDS, NOT COUNTS. Each input is presented as a trend "
                "against the previous period. A count on its own cannot show "
                "whether the system is improving.",

                "DECIDE. For each input the review records a decision: no "
                "action, an action with an owner and a date, or a resource "
                "commitment. 'Noted' is not a decision.",

                "OBJECTIVES. The quality objectives are reviewed and reset "
                "for the coming period, and recorded in QMS-002.",

                "MINUTE. The QA Officer issues minutes within ten working "
                "days, signed by the Managing Director. Minutes are a "
                "controlled record retained for five years.",

                "FOLLOW UP. Actions are tracked as CAPAs under SOP-QA-006 and "
                "their status is the first input at the next review.",
            ],
            "safety_precautions": [
                "A review held without the input data is not a management "
                "review and is rescheduled.",
            ],
            "documentation_records": [
                "FORM-QA-009 agenda and minutes, signed",
                "Action list with owners and dates",
                "Revised quality objectives",
            ],
            "approval_workflow": [
                "QA Officer prepares inputs and circulates the agenda",
                "Managing Director chairs and decides",
                "QA Officer issues minutes",
                "Managing Director signs the minutes",
            ],
            "deviation_handling": [
                "A review not held within twelve months of the previous one "
                "is a deviation reported to the Managing Director.",
            ],
        },
    },

    {
        "code": "SOP-QA-010", "title": "Risk Management",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how risks to product quality and patient safety are "
                "identified, evaluated, controlled and reviewed across the "
                "life of each product, following the ISO 14971 approach.",
            "scope":
                "Every product family, and every change, deviation or new "
                "process that may affect product quality or patient safety.",
            "responsibilities": {
                "QA Officer": "Maintain the risk management file for each "
                              "product family and lead assessments.",
                "Factory Supervisor": "Contribute process and equipment "
                                      "knowledge.",
                "Managing Director": "Accept or refuse residual risk.",
            },
            "materials_equipment_required": [
                "Risk management file per product family (QMS-007)",
                "Risk assessment form (FORM-QA-010)",
            ],
            "procedures": [
                "IDENTIFY. For each product family, identify hazards across "
                "materials, process, packaging, labelling, storage, transport "
                "and use. Foreseeable misuse is included: a dressing applied "
                "wrongly is a hazard whether or not the instructions were "
                "followed.",

                "EVALUATE. Each hazard is scored for severity of harm and "
                "probability of occurrence, using the scales fixed in the "
                "risk management file. The scales are fixed before scoring, "
                "not chosen to suit the result.",

                "CONTROL. Controls are applied in order: design or material "
                "change first, then protective measures in the process, then "
                "information for safety such as labelling. Labelling is the "
                "weakest control and is never the first one chosen.",

                "RESIDUAL RISK. Risk remaining after control is evaluated "
                "again. Residual risk is accepted in writing by the Managing "
                "Director, or the product is not made.",

                "LINK TO VALIDATION. Any control relied on is validated or "
                "qualified under SOP-QA-013. A control nobody has proved "
                "works is not a control.",

                "REVIEW. Each risk management file is reviewed annually, and "
                "on any change, deviation, complaint or adverse incident that "
                "touches it. Production information from the field is fed "
                "back into the file.",
            ],
            "safety_precautions": [
                "Risk is never reduced on paper by lowering a score. It is "
                "reduced by changing something in the product or process.",
            ],
            "documentation_records": [
                "QMS-007 risk management file per product family",
                "FORM-QA-010 risk assessment records",
                "Residual risk acceptance, signed",
            ],
            "approval_workflow": [
                "QA Officer leads the assessment and signs",
                "Factory Supervisor contributes and signs",
                "Managing Director accepts residual risk in writing",
            ],
            "deviation_handling": [
                "A hazard realised in practice that is absent from the file "
                "reopens the assessment within five working days.",
            ],
        },
    },

    {
        "code": "SOP-QA-011", "title": "Batch Record Review and Batch Release",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how a completed batch is reviewed and released for "
                "sale, so that no batch reaches a patient without somebody "
                "independent of its manufacture confirming it was made and "
                "checked as required.",
            "scope":
                "Every batch of finished product. No batch is dispatched, "
                "sold or given away before release under this procedure.",
            "responsibilities": {
                "Factory Supervisor": "Assemble the complete batch record and "
                                      "confirm manufacture was performed as "
                                      "instructed.",
                "QA Officer": "Review and release or reject. THE QA OFFICER "
                              "MUST NOT HAVE PERFORMED OR SUPERVISED THE "
                              "MANUFACTURE OF THE BATCH BEING RELEASED.",
                "Managing Director": "Appoint the releasing authority in "
                                     "writing and ensure the independence "
                                     "above is maintained.",
            },
            "materials_equipment_required": [
                "Complete batch manufacturing record and batch packaging "
                "record",
                "Batch release certificate (FORM-QA-011)",
                "Certificate of Analysis for the batch",
            ],
            "procedures": [
                "INDEPENDENCE. Release is performed by a person who did not "
                "make or supervise the batch. Where the only available "
                "reviewer took part in manufacture, the batch is held and "
                "released by the Managing Director or a contracted quality "
                "professional. The batch is not released by its maker under "
                "any circumstance.",

                "ASSEMBLE. The Factory Supervisor assembles the batch record: "
                "manufacturing record, packaging record, line clearance "
                "checklist, label reconciliation, in-process results, "
                "finished product results, deviation references and yield "
                "reconciliation.",

                "REVIEW. The QA Officer checks that every step is signed and "
                "dated, every result is within specification, the yield "
                "reconciles within limit, label reconciliation balances, "
                "every deviation on the batch is closed, the materials used "
                "were approved and within date, and the equipment used was "
                "calibrated and in date.",

                "SHELF LIFE. Confirm the expiry date assigned matches the "
                "shelf life supported by stability data under SOP-QC-004, and "
                "that the batch number, manufacture date and expiry date on "
                "the product match the record.",

                "DECIDE. The QA Officer releases, rejects, or holds pending "
                "further information. The decision is recorded on FORM-QA-011 "
                "with signature and date. A rejected batch is handled under "
                "SOP-WH-006.",

                "NO CONDITIONAL RELEASE. A batch is not released subject to a "
                "result being received later. Either the evidence is complete "
                "or the batch stays held.",

                "RECORD. The release decision is recorded in this application "
                "against the batch, so distribution under SOP-DIST-001 can "
                "only draw on released batches.",
            ],
            "safety_precautions": [
                "An unreleased batch is physically segregated and labelled so "
                "it cannot be picked for dispatch.",
                "Commercial urgency is never a reason to release an "
                "incomplete batch record.",
            ],
            "documentation_records": [
                "FORM-QA-011 batch release certificate, signed",
                "Complete batch record retained three years",
                "Certificate of Analysis",
                "Written appointment of the releasing authority",
            ],
            "approval_workflow": [
                "Factory Supervisor assembles the record and signs completeness",
                "QA Officer reviews every element and signs",
                "QA Officer releases or rejects and signs FORM-QA-011",
                "Managing Director releases where independence cannot "
                "otherwise be achieved",
            ],
            "deviation_handling": [
                "A batch dispatched without release is a critical deviation, "
                "assessed for recall under SOP-DIST-004 the same day.",
                "A batch record found incomplete after release reopens the "
                "release decision.",
            ],
        },
    },

    {
        "code": "SOP-QA-012", "title": "Supplier Qualification and Evaluation",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how suppliers of materials and outsourced services "
                "are qualified before use and evaluated afterwards, so that "
                "nothing enters the product from a source nobody assessed.",
            "scope":
                "Suppliers of raw materials, packaging materials, and "
                "outsourced services affecting quality, including "
                "sterilisation, calibration and testing.",
            "responsibilities": {
                "QA Officer": "Qualify, maintain the approved supplier list "
                              "and perform periodic evaluation.",
                "Managing Director": "Approve new suppliers and removals.",
                "Factory Supervisor": "Report supplier problems as they "
                                      "arise.",
            },
            "materials_equipment_required": [
                "Approved supplier list (QMS-010)",
                "Supplier qualification questionnaire (FORM-QA-012)",
                "Supplier evaluation record",
            ],
            "procedures": [
                "QUALIFY BEFORE USE. No material is used in product from a "
                "supplier not on the approved supplier list. A trial "
                "quantity is still use.",

                "ASSESS. Qualification considers: the supplier's licence or "
                "registration, their quality system, specification "
                "agreement, certificates of analysis, and samples tested "
                "against specification under SOP-QC-001.",

                "OUTSOURCED SERVICES. A supplier performing a quality "
                "function, including sterilisation, requires a written "
                "quality agreement stating what each party does, and evidence "
                "of their qualification. Outsourcing the work does not "
                "outsource the responsibility.",

                "APPROVE. The QA Officer recommends and the Managing Director "
                "approves addition to the approved supplier list, recording "
                "which materials or services the approval covers. An approval "
                "is specific to what was assessed.",

                "EVALUATE. Each supplier is evaluated at least annually on "
                "quality of deliveries, rejections, complaints, and "
                "reliability of documentation. The evaluation is recorded "
                "whatever its outcome.",

                "REMOVE. A supplier whose performance fails is removed from "
                "the list by the Managing Director, and material in stock "
                "from that supplier is assessed.",
            ],
            "safety_precautions": [
                "A certificate of analysis from an unqualified supplier is "
                "not evidence of anything.",
            ],
            "documentation_records": [
                "QMS-010 approved supplier list with scope of approval",
                "FORM-QA-012 qualification questionnaire and assessment",
                "Quality agreements for outsourced services",
                "Annual evaluation records",
            ],
            "approval_workflow": [
                "QA Officer assesses and recommends",
                "Managing Director approves addition or removal",
                "QA Officer updates the approved supplier list",
            ],
            "deviation_handling": [
                "Material received from an unapproved supplier is quarantined "
                "under SOP-WH-001 and recorded as a deviation.",
            ],
        },
    },

    {
        "code": "SOP-QA-013",
        "title": "Validation and Qualification (IQ, OQ, PQ)",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how equipment, utilities, processes and cleaning are "
                "shown to do reliably what they are relied on to do, before "
                "being relied on.",
            "scope":
                "Equipment and utilities affecting product quality, "
                "manufacturing processes, cleaning procedures, and any "
                "control relied on by a risk assessment under SOP-QA-010.",
            "responsibilities": {
                "QA Officer": "Approve protocols and reports, and maintain "
                              "the validation master plan.",
                "Factory Supervisor": "Execute protocols and record raw "
                                      "results.",
                "Managing Director": "Provide resources and approve the "
                                     "validation master plan.",
            },
            "materials_equipment_required": [
                "Validation master plan (QMS-006)",
                "Protocol and report forms (FORM-QA-013)",
                "Calibrated instruments, within date",
            ],
            "procedures": [
                "PLAN. The validation master plan lists what must be "
                "validated, in what order, and when it is revalidated. It is "
                "approved by the QA Officer and the Managing Director.",

                "PROTOCOL FIRST. The protocol, including acceptance criteria, "
                "is written and approved BEFORE execution. Acceptance "
                "criteria set after seeing results are not acceptance "
                "criteria.",

                "IQ -- INSTALLATION QUALIFICATION. Confirm the equipment as "
                "installed matches the specification and the supplier's "
                "documentation: identity, services connected, instruments "
                "fitted and calibrated, manuals and drawings held.",

                "OQ -- OPERATIONAL QUALIFICATION. Confirm it operates across "
                "the intended range, including at the limits, and that alarms "
                "and interlocks work.",

                "PQ -- PERFORMANCE QUALIFICATION. Confirm it performs as "
                "required in routine use with the actual product and "
                "materials, over a defined number of runs stated in the "
                "protocol.",

                "CLEANING VALIDATION. Confirm the cleaning procedure removes "
                "residues to the defined limit, sampling the hardest places "
                "to clean rather than the easiest.",

                "REPORT. Results are recorded as obtained. A deviation during "
                "execution is recorded under SOP-QA-005 and its effect on the "
                "conclusion stated. The report concludes pass or fail against "
                "the pre-set criteria, and is approved by the QA Officer.",

                "REVALIDATE. On the schedule in the master plan, and on any "
                "change assessed under SOP-QA-004 as affecting validated "
                "status.",
            ],
            "safety_precautions": [
                "Equipment is not used for product before qualification is "
                "complete and approved.",
                "A failed criterion is reported as a failure, not adjusted.",
            ],
            "documentation_records": [
                "QMS-006 validation master plan",
                "FORM-QA-013 approved protocols and executed reports",
                "Raw data from execution",
                "Calibration certificates for instruments used",
            ],
            "approval_workflow": [
                "QA Officer approves the protocol before execution",
                "Factory Supervisor executes and signs each result",
                "QA Officer reviews and approves the report",
                "Managing Director approves the validation master plan",
            ],
            "deviation_handling": [
                "Execution before protocol approval invalidates the exercise "
                "and it is repeated.",
                "A failure is investigated under SOP-QA-005 before any "
                "repeat.",
            ],
        },
    },

    {
        "code": "SOP-QA-014",
        "title": "Regulatory Affairs and NAFDAC Notifications",
        "doc_type": "SOP", "category": "QA",
        "document": {
            "purpose":
                "Define how product registrations are obtained, maintained "
                "and renewed, and how changes and incidents are notified to "
                "NAFDAC within the required time.",
            "scope":
                "All products manufactured or distributed by Bonnesante "
                "Medicals, and all dealings with NAFDAC concerning them.",
            "responsibilities": {
                "QA Officer": "Maintain the registration register, prepare "
                              "submissions and track renewal dates.",
                "Managing Director": "Sign submissions and approve "
                                     "notifications.",
            },
            "materials_equipment_required": [
                "Product registration register with certificate numbers and "
                "expiry dates",
                "Submission file per product",
            ],
            "procedures": [
                "REGISTER. Every product is entered in the registration "
                "register with its certificate number, date of issue and date "
                "of expiry. A product not registered is not sold.",

                "RENEWAL. Renewal is started at least six months before "
                "expiry. The QA Officer sets a reminder at nine months. A "
                "lapsed registration stops sale of that product immediately.",

                "CHANGES REQUIRING NOTIFICATION. Any change assessed under "
                "SOP-QA-004 as affecting a registered particular -- "
                "formulation, specification, manufacturing site, sterilisation "
                "method, shelf life, labelling or claims -- is notified to "
                "NAFDAC before implementation unless the regulation permits "
                "otherwise.",

                "ADVERSE INCIDENTS. Reportable incidents are notified under "
                "SOP-DIST-003 within the time the regulation requires, and "
                "the notification is recorded here.",

                "RECALLS. NAFDAC is informed of any recall under "
                "SOP-DIST-004 at the time the recall is decided, not after "
                "it is complete.",

                "CORRESPONDENCE. All correspondence with NAFDAC is filed in "
                "the product submission file and retained for five years "
                "beyond the life of the registration.",

                "INSPECTION. On notice of inspection, the QA Officer assembles "
                "the site master file (QMS-003), the master document list "
                "(QMS-005) and the current quality manual (QMS-001).",
            ],
            "safety_precautions": [
                "No product is sold under a lapsed or suspended registration, "
                "whatever stock is held.",
                "A change implemented before a required notification is a "
                "regulatory breach and is reported to the Managing Director "
                "immediately.",
            ],
            "documentation_records": [
                "Product registration register",
                "Submission files and NAFDAC correspondence",
                "Notification records with dates sent",
                "Renewal reminders and evidence of timely submission",
            ],
            "approval_workflow": [
                "QA Officer prepares the submission or notification",
                "Managing Director reviews and signs",
                "QA Officer submits and records the date and reference",
                "QA Officer files the acknowledgement on receipt",
            ],
            "deviation_handling": [
                "A missed renewal deadline stops sale of the product and is "
                "escalated to the Managing Director the same day.",
                "A notification sent late is recorded as a deviation with the "
                "reason for the delay.",
            ],
        },
    },
]
