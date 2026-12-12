"""Draft job profiles, one per staff category.

WHAT THESE ARE
--------------
A starting point for the person advertising a vacancy. Choosing a category
on the "Advertise a position" form fills the title, department, reporting
line, summary, responsibilities, requirements and screening thresholds from
the profile below, and every one of those fields stays editable. Nothing
here is saved to a vacancy until somebody presses Save.

They are COMPANY content, written for Bonnesante Medicals -- a wound-care
manufacturer in Enugu making Hera Gel, Wound Clex and WoundCare Honey Gauze.
They are not a template bought in from anywhere and they are not a statement
of what the law requires. Where a profile touches NAFDAC, GMP, tax or
clinical practice it describes how this company expects its own staff to
behave. Have the manager who owns the role read the profile before it is
advertised.

WHAT THEY DELIBERATELY DO NOT CONTAIN
-------------------------------------
No salary figures and no salary ceiling. What a role pays is a decision for
management, it changes, and a number invented here would end up in a public
advert and in a screening threshold that rejects people. The remuneration
field is left for a person to fill, and `salary_ceiling` is left unset so
the screening engine reports it as "not compared" rather than scoring
against a guess.

No claim that the company holds any certification. A job advert is public.
Writing "ISO 13485 certified" or "NAFDAC approved" into one states something
about the company to every applicant who reads it, and these profiles have
no way of knowing whether it is true today. They ask instead for people who
will work to the company's own batch-record and hygiene discipline, which is
a fact about the job rather than a claim about the company.

HOW A PROFILE IS SHAPED
-----------------------
    title            the default job title
    department       where the role sits
    reports_to       the line manager, by post and not by name
    employment_type  one of recruitment.EMPLOYMENT_TYPES
    summary          why the post exists, in a few sentences
    responsibilities one duty per line, written as an instruction
    requirements     what somebody needs to do the job
    screen_criteria  thresholds the screening engine can actually compare:
                     min_qualification, min_years, licence_required, keywords

`screen_criteria` matters more than it looks. An opening created without it
screens every applicant to "Nothing on this application could be compared
against the role" -- the engine refuses to invent a verdict, which is
correct, but it means screening does nothing at all. These thresholds are
what switch it on, and they are editable on the form for the same reason
everything else is.
"""
from __future__ import annotations

from typing import Any, Optional

# Every title here is a post, not a person.
PROFILES: dict[str, dict[str, Any]] = {

    "production_operator": {
        "title": "Production Operator",
        "department": "Production",
        "reports_to": "Production Supervisor",
        "employment_type": "full_time",
        "summary": (
            "Production operators make the product. They weigh, mix, fill, "
            "seal and pack wound-care items to the written procedure for "
            "the line they are on, and they record what they did as they "
            "do it.\n\n"
            "Everything made here goes onto broken skin. A patient cannot "
            "inspect it or test it, so the care taken on the line is the "
            "only protection they have. This is the reason the role is "
            "built around following the procedure exactly and writing down "
            "what actually happened."
        ),
        "responsibilities": (
            "Work to the written procedure for your line, and stop and ask "
            "if the procedure and the instruction you are given differ.\n"
            "Weigh, mix, fill, seal and pack to the batch record, within "
            "the stated tolerances.\n"
            "Complete the batch record as the work happens, not at the end "
            "of the shift, and sign only for what you personally did.\n"
            "Check that materials you are issued carry the right batch "
            "number and are within date before using them.\n"
            "Keep your area clean and your tools where they belong; clear "
            "down fully between batches so no material carries over.\n"
            "Report any deviation, spillage, damaged stock or equipment "
            "fault to your supervisor immediately, however small.\n"
            "Report an open cut, skin infection or infectious illness "
            "BEFORE entering a production area; you will be moved to other "
            "work and you will not lose pay for saying so.\n"
            "Wear the company clothing and footwear for your area and "
            "follow the hand-washing rule every time you enter."
        ),
        "requirements": (
            "SSCE / WAEC / NECO. A trade test or ND is an advantage but is "
            "not required.\n"
            "Able to read and follow a written procedure in English, and to "
            "write a legible record of what was done.\n"
            "Comfortable with simple weighing and measuring, and with "
            "recording numbers accurately.\n"
            "Previous work in food, pharmaceutical or cosmetics production "
            "is an advantage; the discipline transfers.\n"
            "Physically able to stand for a shift and to lift and move "
            "materials.\n"
            "Honest about mistakes. On this line a mistake that is reported "
            "is a cost; a mistake that is hidden reaches a patient."
        ),
        "screen_criteria": {
            "min_qualification": "ssce",
            "min_years": 0,
            "licence_required": False,
            "keywords": ["production", "manufacturing", "factory", "packing",
                         "batch", "gmp", "hygiene"],
        },
    },

    "production_supervisor": {
        "title": "Production Supervisor",
        "department": "Production",
        "reports_to": "Production Manager",
        "employment_type": "full_time",
        "summary": (
            "The production supervisor runs a shift: the plan for the day, "
            "the people on the line, the batch records that come off it and "
            "the decision to stop when something is not right.\n\n"
            "The post carries real authority to halt production. It is held "
            "by somebody who will use it, because the alternative is a "
            "batch that should not have been released."
        ),
        "responsibilities": (
            "Plan and run the shift against the production schedule, and "
            "say early when the plan cannot be met.\n"
            "Issue materials against the batch record and confirm the batch "
            "numbers and expiry dates before the line starts.\n"
            "Check every batch record for completeness and signature before "
            "it leaves the floor; return anything incomplete to the person "
            "who should have completed it.\n"
            "Stop the line for any deviation, contamination risk or "
            "equipment fault, and raise it to Quality Control before "
            "restarting.\n"
            "Supervise line clearance between batches and sign for it.\n"
            "Train new operators on the procedure for their line and record "
            "that the training happened.\n"
            "Record output, downtime, wastage and the reason for each.\n"
            "Enforce hygiene, clothing and area rules without exception, "
            "including for yourself and for visitors."
        ),
        "requirements": (
            "HND or B.Sc in a science, engineering or production discipline; "
            "a strong ND with substantial supervisory experience will be "
            "considered.\n"
            "At least four years in manufacturing, of which at least two "
            "supervising a team.\n"
            "Working knowledge of good manufacturing practice and of why "
            "batch records exist.\n"
            "Able to hold a line to a standard under schedule pressure, and "
            "to say no to a manager when the product requires it.\n"
            "Clear written English: this post writes records other people "
            "rely on.\n"
            "Experience in pharmaceutical, medical device, food or "
            "cosmetics manufacture is a strong advantage."
        ),
        "screen_criteria": {
            "min_qualification": "hnd",
            "min_years": 4,
            "licence_required": False,
            "keywords": ["supervisor", "production", "manufacturing", "gmp",
                         "batch", "shift", "team lead", "quality"],
        },
    },

    "quality_control": {
        "title": "Quality Control Officer",
        "department": "Quality Assurance",
        "reports_to": "Quality Assurance Manager",
        "employment_type": "full_time",
        "summary": (
            "Quality control decides whether what was made may be sold. The "
            "officer inspects and tests incoming materials, in-process work "
            "and finished batches, and records the result whichever way it "
            "goes.\n\n"
            "The post reports outside the production line on purpose. A "
            "release decision that can be overruled by the person whose "
            "output is being judged is not a release decision."
        ),
        "responsibilities": (
            "Inspect and test incoming raw materials and packaging against "
            "specification, and quarantine anything that fails.\n"
            "Carry out in-process checks at the points the procedure "
            "requires, and record the readings as taken.\n"
            "Test and review finished batches, and recommend release, "
            "rework or rejection with the reasons written down.\n"
            "Review the batch record before release and refuse a batch "
            "whose record is incomplete.\n"
            "Investigate deviations, complaints and out-of-specification "
            "results, and follow them to a cause rather than to a "
            "signature.\n"
            "Keep retained samples, labels and test records so a batch can "
            "be reconstructed long after it has shipped.\n"
            "Support recall exercises and traceability checks.\n"
            "Report a result honestly even when it is unwelcome, and "
            "escalate if asked to change one."
        ),
        "requirements": (
            "B.Sc or HND in Chemistry, Biochemistry, Microbiology, "
            "Pharmacy, Pharmaceutical Science or a related discipline.\n"
            "At least two years in quality control or a laboratory, "
            "preferably in regulated manufacturing.\n"
            "Comfortable with laboratory technique, specifications and "
            "simple statistics.\n"
            "Meticulous record-keeping. A test that was not recorded did "
            "not happen.\n"
            "Willing to hold an unpopular position and to put it in "
            "writing.\n"
            "Familiarity with NAFDAC expectations for a manufacturing site "
            "is an advantage."
        ),
        "screen_criteria": {
            "min_qualification": "bsc",
            "min_years": 2,
            "licence_required": False,
            "keywords": ["quality", "qc", "laboratory", "microbiology",
                         "chemistry", "testing", "specification", "nafdac",
                         "gmp"],
        },
    },

    "store_keeper": {
        "title": "Store Keeper",
        "department": "Stores & Logistics",
        "reports_to": "Logistics Manager",
        "employment_type": "full_time",
        "summary": (
            "The store keeper is accountable for what is in the store: what "
            "came in, what went out, what is left and whether the record "
            "agrees with the shelf.\n\n"
            "Because the product carries batch numbers and expiry dates, "
            "this post is also the first line of traceability. If a batch "
            "has to be recalled, the store record is how the company finds "
            "it."
        ),
        "responsibilities": (
            "Receive deliveries against the purchase order and the waybill, "
            "and record quantity, batch number and expiry on receipt.\n"
            "Reject or quarantine anything damaged, short, mislabelled or "
            "out of specification, and tell Quality Control the same day.\n"
            "Issue materials and finished goods only against an approved "
            "request, and record every issue as it happens.\n"
            "Operate first-expiry-first-out so nothing is left to expire on "
            "a shelf behind newer stock.\n"
            "Keep the store clean, dry, ordered and secure; control who "
            "holds a key.\n"
            "Count stock to the agreed cycle, investigate every difference "
            "and report it rather than adjusting it away.\n"
            "Flag slow-moving, damaged and near-expiry stock early enough "
            "for somebody to act on it.\n"
            "Keep the system record and the physical shelf in step daily."
        ),
        "requirements": (
            "ND, NCE or equivalent; SSCE with strong stores experience will "
            "be considered.\n"
            "At least two years in a store, warehouse or inventory role.\n"
            "Numerate and accurate, and comfortable entering transactions "
            "into a computer system every day.\n"
            "Understands why batch numbers and expiry dates matter and will "
            "not shortcut them.\n"
            "Organised, and willing to report a shortfall rather than hide "
            "it.\n"
            "Experience of stock in a regulated or batch-controlled "
            "environment is an advantage."
        ),
        "screen_criteria": {
            "min_qualification": "ond",
            "min_years": 2,
            "licence_required": False,
            "keywords": ["store", "stores", "warehouse", "inventory",
                         "stock", "logistics", "supply", "batch"],
        },
    },

    "house_keeper": {
        "title": "House Keeper",
        "department": "Factory Services",
        "reports_to": "Production Manager",
        "employment_type": "full_time",
        "summary": (
            "The house keeper keeps the factory clean, ordered and ready to "
            "work in, and keeps the register of the tools and equipment the "
            "factory runs on.\n\n"
            "In a plant that makes wound-care products, housekeeping is not "
            "tidiness for its own sake. A dusty surface, a tool left on a "
            "line, a bin that was not emptied -- each is a route for "
            "contamination into something that will be put on an open "
            "wound. The post exists because that risk is controlled by "
            "somebody whose job it is, not by whoever happens to notice.\n\n"
            "The second half of the post is the tool and equipment "
            "register: knowing what the factory owns, where each item is "
            "kept and whether it is still there. This is deliberately "
            "separate from the store keeper, who accounts for materials and "
            "finished goods. Tools and equipment are this post's count; "
            "stock is not."
        ),
        "responsibilities": (
            "Clean the production, packing, store and office areas to the "
            "written schedule, and record each clean as it is done.\n"
            "Return every tool, trolley, container and piece of equipment "
            "to its marked place at the end of each shift, so the next "
            "shift starts from a known state.\n"
            "Keep the tool and equipment register: every item the factory "
            "holds, where it is kept, and its condition.\n"
            "Count the tools and equipment to the agreed cycle, and report "
            "anything missing, broken or unsafe the same day rather than "
            "quietly replacing or hiding it.\n"
            "Keep cleaning materials labelled, stored away from product and "
            "used at the stated dilution; never decant a chemical into an "
            "unlabelled container.\n"
            "Keep walkways, exits, fire points and electrical panels clear "
            "and unobstructed at all times.\n"
            "Segregate and remove waste, including product waste, to the "
            "agreed points so nothing accumulates in a working area.\n"
            "Report any spill, leak, pest sighting, damaged surface or "
            "broken fitting to the supervisor immediately, because each is "
            "a contamination risk and not merely untidiness.\n"
            "Work around production without interrupting it, and never "
            "clean a running line or move a tool that is in use without "
            "telling the operator."
        ),
        "requirements": (
            "SSCE or equivalent; candidates with strong practical "
            "housekeeping experience and no certificate will be "
            "considered.\n"
            "At least one year of cleaning, housekeeping or janitorial work, "
            "preferably in a factory, hospital, hotel or other setting with "
            "a written standard.\n"
            "Able to read and sign a cleaning schedule and keep a simple "
            "written register accurately.\n"
            "Methodical: puts things back in the same place every time, "
            "which is the whole of what makes a tool findable.\n"
            "Honest about a missing or broken item. A tool reported missing "
            "can be replaced; a tool quietly gone cannot be relied on when "
            "somebody needs it.\n"
            "Physically able to stand, bend, lift and work through a shift, "
            "and willing to wear the protective clothing the area "
            "requires.\n"
            "Understands that this is a factory making a medical product, "
            "and that cleaning here protects a patient."
        ),
        "screen_criteria": {
            "min_qualification": "ssce",
            "min_years": 1,
            "licence_required": False,
            "keywords": ["cleaning", "cleaner", "housekeeping",
                         "janitorial", "hygiene", "sanitation",
                         "housekeeper", "factory", "tools", "inventory"],
        },
    },

    "logistics_driver": {
        "title": "Driver / Logistics Assistant",
        "department": "Stores & Logistics",
        "reports_to": "Logistics Manager",
        "employment_type": "full_time",
        "summary": (
            "The driver moves company goods and company people safely and "
            "on time, and brings back the paperwork that proves the "
            "delivery happened.\n\n"
            "A delivery is not complete when the goods are handed over. It "
            "is complete when the signed waybill or the delivery code comes "
            "back, because that is what the company can rely on afterwards."
        ),
        "responsibilities": (
            "Load, secure and deliver goods against the waybill, checking "
            "quantity and condition before leaving.\n"
            "Obtain the customer's signature or delivery code on every drop "
            "and return the documentation the same day.\n"
            "Protect the product in transit from heat, damp and damage.\n"
            "Carry out and record daily vehicle checks -- tyres, oil, "
            "water, lights, brakes -- and report a fault before driving.\n"
            "Keep the vehicle clean, fuelled and serviced to schedule, and "
            "keep fuel and repair receipts.\n"
            "Drive within the law and within the speed limit. A late "
            "delivery is a problem; a crash is a different order of "
            "problem.\n"
            "Report any accident, damage, loss or theft immediately and in "
            "full.\n"
            "Never carry unauthorised goods or passengers in a company "
            "vehicle."
        ),
        "requirements": (
            "A valid Nigerian driver's licence for the class of vehicle, "
            "held for at least three years and current.\n"
            "SSCE or equivalent; able to read a waybill and an address and "
            "to write a short report.\n"
            "At least three years of professional driving, preferably "
            "commercial delivery.\n"
            "Good knowledge of Enugu and the routes to the South-East and "
            "beyond.\n"
            "A clean driving record. The company will verify the licence.\n"
            "Trustworthy with goods and with cash, and reachable by phone "
            "while on the road."
        ),
        "screen_criteria": {
            "min_qualification": "ssce",
            "min_years": 3,
            "licence_required": True,
            "keywords": ["driver", "driving", "logistics", "delivery",
                         "dispatch", "waybill", "haulage", "transport"],
        },
    },

    "sales_representative": {
        "title": "Sales Representative",
        "department": "Sales & Marketing",
        "reports_to": "Sales Manager",
        "employment_type": "full_time",
        "summary": (
            "The sales representative sells Bonnesante wound-care products "
            "to hospitals, clinics, pharmacies and distributors, and keeps "
            "those accounts supplied, informed and paying.\n\n"
            "The product is clinical. The representative is often the only "
            "person from this company a nurse or a pharmacist ever meets, "
            "so what is said about the product in that room is what the "
            "company has said."
        ),
        "responsibilities": (
            "Meet the agreed sales target for your territory, and say early "
            "when it is at risk rather than at the month end.\n"
            "Open new accounts among hospitals, clinics, pharmacies and "
            "distributors, and keep existing ones active.\n"
            "Describe the product accurately. Never claim a clinical "
            "outcome the company has not evidenced.\n"
            "Record every visit the same day -- who was seen, what was "
            "agreed, what happens next.\n"
            "Take orders cleanly and get them to the office in time to be "
            "filled, with the correct customer and delivery details.\n"
            "Follow up receivables in your territory and escalate an "
            "account that is slipping.\n"
            "Report competitor activity, pricing and customer complaints "
            "back to the office.\n"
            "Carry and account for any samples or stock issued to you."
        ),
        "requirements": (
            "ND, HND or B.Sc. A background in nursing, pharmacy or a life "
            "science is an advantage when selling to clinical buyers.\n"
            "At least two years in field sales, preferably pharmaceutical, "
            "medical or consumer health.\n"
            "Confident in front of clinical staff, and able to take a "
            "technical question back rather than answer it with a guess.\n"
            "Self-managing: this post is largely unsupervised, and the "
            "visit record is how the work is seen.\n"
            "Willing to travel across the territory, and to hold a valid "
            "driver's licence if the territory requires it.\n"
            "Honest with figures. An inflated pipeline is found out at the "
            "month end and costs more than an honest one."
        ),
        "screen_criteria": {
            "min_qualification": "ond",
            "min_years": 2,
            "licence_required": False,
            "keywords": ["sales", "medical rep", "representative",
                         "pharmaceutical", "territory", "distributor",
                         "hospital", "pharmacy", "business development"],
        },
    },

    "marketing_officer": {
        "title": "Marketing Officer",
        "department": "Sales & Marketing",
        "reports_to": "Sales Manager",
        "employment_type": "full_time",
        "summary": (
            "The marketing officer builds demand for Bonnesante wound-care "
            "products and keeps the company's name in front of the people "
            "who prescribe, dispense and buy them.\n\n"
            "Everything this post publishes is a statement by a medical "
            "manufacturer about a product that goes onto a wound. Claims "
            "are checked before they go out, not after."
        ),
        "responsibilities": (
            "Plan and run marketing activity for the product range against "
            "an agreed budget and calendar.\n"
            "Produce accurate promotional material. Any clinical claim is "
            "cleared with the clinical lead before publication.\n"
            "Build and maintain the facility and contact register, with the "
            "relationship status kept current.\n"
            "Log every facility visit the same day -- contact person, "
            "outcome, next action.\n"
            "Organise product demonstrations, clinical meetings and "
            "exhibitions, and follow up every lead they produce.\n"
            "Hand qualified leads to Sales within 24 hours of a buying "
            "signal.\n"
            "Run the company's digital presence and respond to enquiries "
            "within the agreed time.\n"
            "Review your own performance scorecard weekly and act on the "
            "gaps.\n"
            "Report market feedback, competitor pricing and complaints to "
            "the office."
        ),
        "requirements": (
            "HND or B.Sc in Marketing, Business, Mass Communication or a "
            "life science.\n"
            "At least two years in marketing, preferably pharmaceutical, "
            "medical or consumer health.\n"
            "Able to write clear, plain, accurate copy and to resist "
            "overstating a product.\n"
            "Competent with digital channels, basic design tools and "
            "simple analytics.\n"
            "Organised enough to keep a contact register that other people "
            "can rely on.\n"
            "Comfortable in a clinical setting and willing to travel."
        ),
        "screen_criteria": {
            "min_qualification": "hnd",
            "min_years": 2,
            "licence_required": False,
            "keywords": ["marketing", "brand", "digital", "communications",
                         "promotion", "pharmaceutical", "product",
                         "campaign"],
        },
    },

    "accountant": {
        "title": "Accountant",
        "department": "Finance",
        "reports_to": "Finance Manager",
        "employment_type": "full_time",
        "summary": (
            "The accountant keeps the company's financial records complete, "
            "current and defensible: sales, purchases, cash, bank, payroll "
            "and the statutory returns that follow from them.\n\n"
            "The test of this post is not whether the books balance at the "
            "year end. It is whether somebody can pick up any single entry "
            "and find the document behind it."
        ),
        "responsibilities": (
            "Post sales, purchases, cash and bank transactions promptly and "
            "to the correct account.\n"
            "Reconcile bank, cash, customer and supplier accounts monthly "
            "and clear differences rather than carrying them.\n"
            "Manage receivables: age them, chase them, and escalate an "
            "account that has stopped paying.\n"
            "Prepare payroll, and compute and remit PAYE, pension and other "
            "statutory deductions to their deadlines.\n"
            "Prepare VAT and other tax returns accurately and on time.\n"
            "Produce monthly management accounts and explain the movements "
            "rather than only presenting them.\n"
            "Keep the supporting document for every entry, filed so it can "
            "be found without you.\n"
            "Support stock counts and reconcile the stock value to the "
            "ledger.\n"
            "Raise anything that looks irregular. Finding it is the job; "
            "overlooking it is not."
        ),
        "requirements": (
            "HND or B.Sc in Accounting, Finance or Economics. ICAN or ACCA, "
            "qualified or part-qualified, is a strong advantage.\n"
            "At least three years in an accounting role; experience in "
            "manufacturing is an advantage because of stock and costing.\n"
            "Working knowledge of Nigerian PAYE, VAT and pension "
            "obligations.\n"
            "Competent in accounting software and strong in spreadsheets.\n"
            "Discreet. This post sees salaries, margins and bank balances.\n"
            "Will not sign, post or certify anything they have not "
            "verified."
        ),
        "screen_criteria": {
            "min_qualification": "hnd",
            "min_years": 3,
            "licence_required": False,
            "keywords": ["accountant", "accounting", "finance", "ican",
                         "acca", "audit", "payroll", "tax", "vat",
                         "reconciliation"],
        },
    },

    "nurse_clinical": {
        "title": "Clinical Support Nurse",
        "department": "Clinical",
        "reports_to": "Clinical Lead",
        "employment_type": "full_time",
        "summary": (
            "The clinical support nurse is the company's clinical voice: "
            "the person who can answer a wound-care question from a nurse "
            "or a doctor correctly, train users on the product and judge "
            "whether a reported outcome needs to be escalated.\n\n"
            "The post sits between the product and the patient. It exists "
            "so that clinical questions are answered by somebody "
            "clinically qualified rather than by somebody selling."
        ),
        "responsibilities": (
            "Provide accurate clinical information on the product range to "
            "nurses, doctors, pharmacists and patients.\n"
            "Train clinical users on correct application, dressing choice "
            "and frequency of change.\n"
            "Support demonstrations and clinical meetings alongside Sales, "
            "and correct any claim that overstates the product.\n"
            "Receive, document and escalate adverse events and product "
            "complaints the same day they are reported.\n"
            "Contribute clinical review to promotional material before it "
            "is published.\n"
            "Keep patient-identifiable information confidential and record "
            "consent before any wound image is taken or used.\n"
            "Maintain your own registration and continuing education.\n"
            "Feed clinical observations from the field back to Quality and "
            "to product development."
        ),
        "requirements": (
            "Registered Nurse (RN) with a current, valid practising "
            "licence. RM, BNSc or a wound-care qualification is an "
            "advantage.\n"
            "At least two years of clinical practice; hands-on wound care "
            "experience is strongly preferred.\n"
            "Able to explain clinical matters plainly to non-clinical "
            "colleagues and to customers.\n"
            "Understands the limits of a product claim and will not exceed "
            "them to help a sale.\n"
            "Careful with patient information and with consent.\n"
            "Willing to travel to facilities."
        ),
        "screen_criteria": {
            "min_qualification": "rn",
            "min_years": 2,
            "licence_required": True,
            "keywords": ["nurse", "nursing", "clinical", "wound", "rn",
                         "dressing", "patient", "theatre", "ward"],
        },
    },

    "admin_officer": {
        "title": "Administrative Officer",
        "department": "Administration",
        "reports_to": "Administration Manager",
        "employment_type": "full_time",
        "summary": (
            "The administrative officer keeps the office running: records, "
            "correspondence, visitors, suppliers of office services, and "
            "the small arrangements that let everybody else do their "
            "work.\n\n"
            "Much of the value of this post is in records being where they "
            "should be on the day somebody needs them."
        ),
        "responsibilities": (
            "Maintain company files and staff records accurately, "
            "confidentially and in a filing scheme other people can "
            "follow.\n"
            "Handle incoming correspondence, calls and visitors, and route "
            "them to the right person.\n"
            "Draft routine letters, memos and minutes, and circulate them "
            "promptly.\n"
            "Support recruitment and onboarding administration.\n"
            "Order and control office consumables against budget.\n"
            "Keep the staff attendance and leave record current.\n"
            "Arrange travel, meetings and company events.\n"
            "Keep licences, insurances, tenancies and service contracts "
            "under review and flag a renewal before it expires."
        ),
        "requirements": (
            "ND, HND or B.Sc in Business Administration, Secretarial "
            "Studies, the Social Sciences or a related field.\n"
            "At least two years in an administrative or office role.\n"
            "Competent with word processing, spreadsheets and email.\n"
            "Clear written and spoken English.\n"
            "Organised and discreet. This post handles staff records.\n"
            "Able to hold several small tasks without dropping any of "
            "them."
        ),
        "screen_criteria": {
            "min_qualification": "ond",
            "min_years": 2,
            "licence_required": False,
            "keywords": ["admin", "administrative", "office", "secretary",
                         "clerical", "records", "front desk", "hr"],
        },
    },

    "support_services": {
        "title": "Support Services Officer (Cleaning / Security)",
        "department": "Support Services",
        "reports_to": "Administration Officer",
        "employment_type": "full_time",
        "summary": (
            "Support services keep the premises clean, orderly and secure.\n\n"
            "In a place that makes wound-care products, cleaning is not "
            "housekeeping -- the standard of a production area is part of "
            "the product. The post is written on that basis."
        ),
        "responsibilities": (
            "Clean offices, production support areas and shared spaces to "
            "the schedule and method set for each area.\n"
            "Use only the approved cleaning materials, at the stated "
            "dilution, and never substitute one for another.\n"
            "Keep the cleaning record for your area and sign it as the work "
            "is done.\n"
            "Never enter a production or packing area except as the "
            "procedure allows, and in the clothing it requires.\n"
            "Control and record entry of visitors and vehicles where the "
            "post covers security, and escort anybody who is not staff.\n"
            "Secure doors, gates, windows and keys at the close of each "
            "day.\n"
            "Report immediately any damage, leak, fault, intrusion or "
            "anything missing.\n"
            "Report an infectious illness before coming on site."
        ),
        "requirements": (
            "FSLC or SSCE. Able to understand and follow spoken and simple "
            "written instructions in English.\n"
            "Reliable attendance and punctuality; this post is the first "
            "on site and often the last off it.\n"
            "Physically fit for the duties of the role.\n"
            "Trustworthy and discreet: the post has access to the whole "
            "premises.\n"
            "For a security post, previous security experience and "
            "verifiable references are required.\n"
            "Willing to work a shift pattern including weekends where the "
            "post requires it."
        ),
        "screen_criteria": {
            "min_qualification": "fslc",
            "min_years": 0,
            "licence_required": False,
            "keywords": ["cleaning", "cleaner", "security", "guard",
                         "janitor", "housekeeping", "premises"],
        },
    },

    "it_officer": {
        "title": "IT Officer",
        "department": "Information Technology",
        "reports_to": "Administration Manager",
        "employment_type": "full_time",
        "summary": (
            "The IT officer keeps the company's systems, network and data "
            "working and protected -- the ERP, the devices on it, the "
            "connection they run over and the backups that make a bad day "
            "survivable.\n\n"
            "Company records here include batch records, staff records and "
            "customer data. Losing them or exposing them is the risk this "
            "post exists to manage."
        ),
        "responsibilities": (
            "Keep the ERP, email, network and shared systems available, and "
            "respond to faults within the agreed time.\n"
            "Take, verify and store backups. A backup that has never been "
            "restored is not a backup.\n"
            "Manage user accounts and access rights: grant the minimum "
            "needed, and remove access the day somebody leaves.\n"
            "Keep devices patched and protected, and control what may be "
            "connected to the company network.\n"
            "Maintain an asset register of company hardware, licences and "
            "subscriptions.\n"
            "Train staff on safe use, and on recognising a phishing "
            "attempt.\n"
            "Protect staff and customer data, and report any suspected "
            "breach immediately rather than investigating it quietly "
            "first.\n"
            "Support the production floor and the field team, who cannot "
            "wait for office hours."
        ),
        "requirements": (
            "HND or B.Sc in Computer Science, Information Technology or a "
            "related field.\n"
            "At least two years supporting business systems, networks and "
            "end users.\n"
            "Practical knowledge of Windows, networking, backup and basic "
            "security.\n"
            "Experience with an ERP or other business application is a "
            "strong advantage.\n"
            "Able to explain a technical matter to a non-technical "
            "colleague without condescension.\n"
            "Discreet, and able to hold administrative access responsibly."
        ),
        "screen_criteria": {
            "min_qualification": "hnd",
            "min_years": 2,
            "licence_required": False,
            "keywords": ["it", "information technology", "network",
                         "support", "systems", "erp", "database",
                         "security", "computer"],
        },
    },

    "intern_nysc": {
        "title": "Intern / NYSC Member",
        "department": "To be assigned",
        "reports_to": "Departmental Supervisor",
        "employment_type": "nysc",
        "summary": (
            "An internship or NYSC placement at Bonnesante Medicals is a "
            "working placement in a named department, with a supervisor, "
            "real tasks and a written assessment at the end.\n\n"
            "The placement is meant to be worth something to the person "
            "doing it. It is not an unpaid pair of hands, and the "
            "department taking one is expected to teach."
        ),
        "responsibilities": (
            "Work to the instructions of your assigned supervisor and to "
            "the procedures of your department.\n"
            "Observe every safety, hygiene and confidentiality rule that "
            "applies to permanent staff; none of them is relaxed for a "
            "placement.\n"
            "Keep a logbook of what you did and what you learned, and have "
            "it reviewed at the agreed interval.\n"
            "Ask when you are unsure. Nobody expects you to know; "
            "everybody expects you to ask.\n"
            "Complete assigned tasks and small projects to the agreed "
            "date.\n"
            "Never enter a production area, handle product or sign a record "
            "unless you have been trained and authorised for it.\n"
            "Treat anything you see about staff, customers or patients as "
            "confidential, during the placement and after it."
        ),
        "requirements": (
            "A current NYSC call-up letter, or enrolment on a recognised "
            "programme requiring industrial attachment (SIWES or "
            "equivalent).\n"
            "Studying or recently graduated in a discipline relevant to the "
            "department applied for.\n"
            "Willing to learn, to be corrected, and to follow a procedure "
            "exactly while learning it.\n"
            "Punctual and reliable for the full period of the placement.\n"
            "Basic computer literacy.\n"
            "No prior work experience is required or expected."
        ),
        "screen_criteria": {
            "min_qualification": "ond",
            "min_years": 0,
            "licence_required": False,
            "keywords": ["intern", "internship", "nysc", "siwes",
                         "industrial training", "graduate", "student"],
        },
    },
}


def profile_for(category: str) -> Optional[dict[str, Any]]:
    """The draft profile for one staff category, or None if there is none.

    A copy is returned. The caller fills a form from it and the person then
    edits that form, and a shared dict would let one advert's edits leak
    into the next one drawn from the same category.
    """
    found = PROFILES.get((category or "").strip())
    if not found:
        return None
    copied = dict(found)
    copied["screen_criteria"] = dict(found.get("screen_criteria") or {})
    keywords = copied["screen_criteria"].get("keywords")
    if keywords is not None:
        copied["screen_criteria"]["keywords"] = list(keywords)
    return copied


def coverage() -> dict[str, Any]:
    """Which categories have a profile. Used by the test that keeps this
    file in step with recruitment.STAFF_CATEGORIES."""
    return {
        "profiles": len(PROFILES),
        "categories": sorted(PROFILES),
    }
