"""The question library that interview banks are generated from.

WHERE THESE QUESTIONS COME FROM, STATED PLAINLY
-----------------------------------------------
No language model is wired into this backend, and this module does not
pretend otherwise. "Generate a question bank" means: take the core set every
candidate answers, add the set written for the staff category being
recruited, shuffle, and sample. The questions below were WRITTEN, not
produced on demand, and they are the company's own words.

That is a feature rather than a limitation. A question invented fresh for
each candidate cannot be compared across candidates, cannot be reviewed
before it is asked, and cannot be defended afterwards if somebody disputes
their score. A fixed, reviewed bank can.

A GENERATED BANK IS A DRAFT, NOT A PAPER
Every bank is created with status 'draft'. The panel is expected to read it,
delete what does not apply, fix what is worded badly for this vacancy, and
add what is missing. Nothing here is published to a candidate until a person
publishes it.

WHAT THESE QUESTIONS ARE NOT
They are COMPANY content. No regulator has reviewed them, and the marking
guides are a panel's starting point, not an authority. Where a question
touches NAFDAC, GMP, tax or clinical practice, it reflects how Bonnesante
Medicals expects its own staff to behave -- it is not a statement of what
the law requires. Have the relevant manager read the bank for their
department before it is used to reject anybody.

SHAPES
A multiple-choice question:
    {"competency": str,
     "prompt": str,
     "options": [{"key": "A", "text": str}, ...],
     "correct_option": "B",
     "max_marks": 1}

An oral question:
    {"competency": str,
     "prompt": str,
     "model_answer": str,      # what a good answer contains
     "marking_guide": str,     # how to turn an answer into marks
     "max_marks": 5}

`correct_option`, `model_answer` and `marking_guide` are confidential. They
are stored in columns no candidate-facing query may name -- see
app/services/recruitment.py and tests/test_recruitment.py.
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# The core paper: every candidate answers these, whatever the vacancy
# ---------------------------------------------------------------------------

CORE_MCQ: list[dict] = [
    {
        "competency": "Company knowledge",
        "prompt": "Bonnesante Medicals manufactures all but one of the "
                  "following. Which one is NOT our product?",
        "options": [
            {"key": "A", "text": "Hera Gel"},
            {"key": "B", "text": "Wound Clex"},
            {"key": "C", "text": "WoundCare Honey Gauze"},
            {"key": "D", "text": "Dextrose saline infusion"},
        ],
        "correct_option": "D",
        "max_marks": 1,
    },
    {
        "competency": "Company knowledge",
        "prompt": "Which of our products is supplied as a dressing applied "
                  "directly onto a wound?",
        "options": [
            {"key": "A", "text": "WoundCare Honey Gauze"},
            {"key": "B", "text": "Wound Clex"},
            {"key": "C", "text": "Hand sanitiser"},
            {"key": "D", "text": "None of them"},
        ],
        "correct_option": "A",
        "max_marks": 1,
    },
    {
        "competency": "Record keeping",
        "prompt": "You notice you have written the wrong batch number on a "
                  "record you have already signed. What is the correct way "
                  "to put it right?",
        "options": [
            {"key": "A", "text": "Use correction fluid and write the right "
                                 "number over it"},
            {"key": "B", "text": "Rule a single line through the error, "
                                 "write the correct entry beside it, then "
                                 "initial and date the change"},
            {"key": "C", "text": "Tear out the page and start a fresh one"},
            {"key": "D", "text": "Leave it; the batch number is on the "
                                 "carton anyway"},
        ],
        "correct_option": "B",
        "max_marks": 1,
    },
    {
        "competency": "Hygiene and safety",
        "prompt": "You have an open cut on your hand and you are rostered "
                  "on the production floor this morning. What should you do?",
        "options": [
            {"key": "A", "text": "Cover it with a plaster and carry on"},
            {"key": "B", "text": "Tell your supervisor before you enter the "
                                 "floor and let them decide where you work"},
            {"key": "C", "text": "Wear two pairs of gloves"},
            {"key": "D", "text": "Say nothing; it is a small cut"},
        ],
        "correct_option": "B",
        "max_marks": 1,
    },
    {
        "competency": "Integrity",
        "prompt": "A supplier offers you a personal gift while you are "
                  "deciding whether to accept their delivery. What is the "
                  "right thing to do?",
        "options": [
            {"key": "A", "text": "Accept it if it is small"},
            {"key": "B", "text": "Accept it and mention it later"},
            {"key": "C", "text": "Decline it and report the offer to your "
                                 "manager"},
            {"key": "D", "text": "Accept it on behalf of the whole team"},
        ],
        "correct_option": "C",
        "max_marks": 1,
    },
    {
        "competency": "Confidentiality",
        "prompt": "Which of these may you share outside the company without "
                  "permission?",
        "options": [
            {"key": "A", "text": "Our customer list"},
            {"key": "B", "text": "A batch manufacturing record"},
            {"key": "C", "text": "Our price list"},
            {"key": "D", "text": "None of them"},
        ],
        "correct_option": "D",
        "max_marks": 1,
    },
    {
        "competency": "Customer care",
        "prompt": "A customer phones you with a complaint about a product, "
                  "but complaints are not part of your job. What should you "
                  "do?",
        "options": [
            {"key": "A", "text": "Tell them to call back and ask for the "
                                 "right person"},
            {"key": "B", "text": "Write down what they said, including the "
                                 "batch number, and pass it to the person "
                                 "who handles complaints the same day"},
            {"key": "C", "text": "Explain that the product is fine"},
            {"key": "D", "text": "Offer them a replacement immediately"},
        ],
        "correct_option": "B",
        "max_marks": 1,
    },
    {
        "competency": "Regulatory awareness",
        "prompt": "A NAFDAC officer arrives at the gate unannounced and asks "
                  "to inspect the factory. What should happen?",
        "options": [
            {"key": "A", "text": "Turn them away; visits must be booked"},
            {"key": "B", "text": "Let them straight onto the production "
                                 "floor"},
            {"key": "C", "text": "Record their identity at the gate and "
                                 "inform management immediately so they are "
                                 "received properly"},
            {"key": "D", "text": "Ask them to come back when the MD is in"},
        ],
        "correct_option": "C",
        "max_marks": 1,
    },
    {
        "competency": "Hygiene and safety",
        "prompt": "What is the main reason staff change into company "
                  "clothing and footwear before entering the production "
                  "area?",
        "options": [
            {"key": "A", "text": "So everyone looks the same"},
            {"key": "B", "text": "To keep dust, hair and organisms from "
                                 "outside away from the product"},
            {"key": "C", "text": "To protect staff clothing from stains"},
            {"key": "D", "text": "Because the law says so"},
        ],
        "correct_option": "B",
        "max_marks": 1,
    },
    {
        "competency": "Stock discipline",
        "prompt": "You find a carton on a shelf whose expiry date passed "
                  "two months ago. What should you do?",
        "options": [
            {"key": "A", "text": "Move it to the front so it is sold first"},
            {"key": "B", "text": "Throw it in the general waste bin"},
            {"key": "C", "text": "Separate it from saleable stock, label it, "
                                 "and report it so it can be recorded and "
                                 "disposed of properly"},
            {"key": "D", "text": "Nothing; the storekeeper will find it"},
        ],
        "correct_option": "C",
        "max_marks": 1,
    },
    {
        "competency": "Conduct",
        "prompt": "You are going to be absent tomorrow because of a family "
                  "emergency. What does the company expect?",
        "options": [
            {"key": "A", "text": "Tell a colleague to cover for you"},
            {"key": "B", "text": "Inform your supervisor as early as you "
                                 "can and follow it up in writing"},
            {"key": "C", "text": "Explain when you return"},
            {"key": "D", "text": "Post it in the staff group chat"},
        ],
        "correct_option": "B",
        "max_marks": 1,
    },
    {
        "competency": "Conduct",
        "prompt": "Taking photographs or videos inside the production area "
                  "and posting them online is:",
        "options": [
            {"key": "A", "text": "Fine if no faces are shown"},
            {"key": "B", "text": "Good publicity for the company"},
            {"key": "C", "text": "Not allowed without written permission, "
                                 "because it can expose process and product "
                                 "information"},
            {"key": "D", "text": "Allowed outside working hours"},
        ],
        "correct_option": "C",
        "max_marks": 1,
    },
]


CORE_ORAL: list[dict] = [
    {
        "competency": "Motivation and company knowledge",
        "prompt": "Tell us what you understand Bonnesante Medicals to make, "
                  "who uses our products, and why you want to work here.",
        "model_answer":
            "A wound-care manufacturer in Enugu. Products include Hera Gel, "
            "Wound Clex and WoundCare Honey Gauze, used by hospitals, "
            "clinics, pharmacies and patients managing wounds. A strong "
            "answer connects the candidate's own reason for applying to that "
            "work -- the patient at the end of it, the manufacturing "
            "standard, or growth in a specific skill -- rather than to pay "
            "or convenience alone.",
        "marking_guide":
            "5 = names the company's field and at least one product "
            "correctly, and gives a specific, personal reason tied to the "
            "work. 4 = correct on the business, reason a little generic. "
            "3 = broadly right ('medical products') with a general reason. "
            "2 = vague; has clearly not looked us up. 1 = wrong about what "
            "we do. 0 = no answer. Do not reward reciting the website.",
        "max_marks": 5,
    },
    {
        "competency": "Integrity",
        "prompt": "Describe a time you found a mistake in your own work. "
                  "What did you do about it, and what happened?",
        "model_answer":
            "A real, specific incident; told their supervisor or corrected "
            "the record properly rather than hiding it; says what changed "
            "afterwards. The point of the question is whether bad news "
            "travels upward from this person.",
        "marking_guide":
            "5 = specific incident, reported it themselves, and can say what "
            "they changed so it would not repeat. 4 = reported it, less "
            "reflection. 3 = fixed it quietly but took it seriously. 2 = "
            "generic answer with no incident. 1 = describes hiding it, or "
            "blames someone else. 0 = claims never to have made a mistake "
            "-- treat that as a 0, not as perfection.",
        "max_marks": 5,
    },
    {
        "competency": "Judgement",
        "prompt": "Your supervisor tells you to do something you believe is "
                  "wrong or unsafe. Walk us through what you would do.",
        "model_answer":
            "Says so at the time, politely and specifically; asks for the "
            "instruction in writing or asks why; escalates above the "
            "supervisor if it is a safety or quality matter; does not simply "
            "refuse and walk off, and does not simply comply.",
        "marking_guide":
            "5 = raises it at the time, knows there is a route above their "
            "supervisor, and distinguishes 'I disagree' from 'this is "
            "unsafe'. 3 = raises it but would ultimately comply. 2 = would "
            "comply silently. 1 = would refuse outright with no "
            "conversation, or would ignore the instruction without saying "
            "so. 0 = no answer.",
        "max_marks": 5,
    },
    {
        "competency": "Confidentiality",
        "prompt": "What does confidentiality mean in a job like this? Give "
                  "us an example of something you would not discuss outside "
                  "work.",
        "model_answer":
            "Names a concrete category -- customer names and prices, batch "
            "and formulation records, staff pay, anything about a patient -- "
            "and understands it applies to family and to group chats, not "
            "only to competitors, and that it continues after they leave.",
        "marking_guide":
            "5 = concrete example plus understands it survives their "
            "employment and covers casual settings. 4 = concrete example. "
            "3 = understands the principle, example thin. 2 = repeats the "
            "word without content. 1 = sees no problem in discussing work "
            "details at home or online. 0 = no answer.",
        "max_marks": 5,
    },
    {
        "competency": "Growth",
        "prompt": "Where do you want to be in three years, and what would "
                  "you need from us to get there?",
        "model_answer":
            "An answer that is plausible for this role and this company, "
            "names a skill or qualification they want, and asks for "
            "something specific (training, exposure, responsibility) rather "
            "than only promotion.",
        "marking_guide":
            "5 = plausible path, names the skill, names what they would "
            "contribute in return. 3 = ambition without a path, or a path "
            "unrelated to this job. 2 = 'anywhere the company puts me'. "
            "1 = plans that are plainly incompatible with the role (e.g. "
            "leaving within the year). 0 = no answer. Honesty about "
            "intending to study further should NOT be marked down.",
        "max_marks": 5,
    },
]


# ---------------------------------------------------------------------------
# Per category. Keys match recruitment.STAFF_CATEGORIES.
# ---------------------------------------------------------------------------

CATEGORY_MCQ: dict[str, list[dict]] = {

    "production_operator": [
        {
            "competency": "GMP",
            "prompt": "What does a line clearance before a new batch "
                      "achieve?",
            "options": [
                {"key": "A", "text": "It confirms nothing from the previous "
                                     "product or batch is left on the line"},
                {"key": "B", "text": "It checks that staff have arrived"},
                {"key": "C", "text": "It resets the machine counters"},
                {"key": "D", "text": "It records the day's target"},
            ],
            "correct_option": "A",
            "max_marks": 1,
        },
        {
            "competency": "GMP",
            "prompt": "When should an entry be made in the batch "
                      "manufacturing record?",
            "options": [
                {"key": "A", "text": "At the end of the shift, from memory"},
                {"key": "B", "text": "At the time the step is done, by the "
                                     "person who did it"},
                {"key": "C", "text": "By the supervisor, the next morning"},
                {"key": "D", "text": "Only if something goes wrong"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Weighing",
            "prompt": "Before weighing a raw material you should FIRST:",
            "options": [
                {"key": "A", "text": "Pour the material out"},
                {"key": "B", "text": "Check that the balance is within its "
                                     "calibration date and reads zero"},
                {"key": "C", "text": "Ask a colleague what the quantity was "
                                     "last time"},
                {"key": "D", "text": "Write the weight in the record"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Deviations",
            "prompt": "Mid-batch, a step takes much longer than the record "
                      "allows. What should you do?",
            "options": [
                {"key": "A", "text": "Write down the time the record expects"},
                {"key": "B", "text": "Leave that box blank"},
                {"key": "C", "text": "Record what actually happened and "
                                     "report it as a deviation"},
                {"key": "D", "text": "Start the batch again"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Labelling",
            "prompt": "You are left with surplus printed labels carrying a "
                      "batch number at the end of a run. What happens to "
                      "them?",
            "options": [
                {"key": "A", "text": "Keep them for the next batch"},
                {"key": "B", "text": "Reconcile the count and destroy the "
                                     "surplus, recording both"},
                {"key": "C", "text": "Take them to the store"},
                {"key": "D", "text": "Put them in the general bin"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Hygiene",
            "prompt": "Cleaning equipment between two different products "
                      "matters mainly because:",
            "options": [
                {"key": "A", "text": "It makes the equipment last longer"},
                {"key": "B", "text": "Residue from one product could carry "
                                     "over into the next"},
                {"key": "C", "text": "It is part of the daily routine"},
                {"key": "D", "text": "It keeps the floor tidy"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "production_supervisor": [
        {
            "competency": "Batch control",
            "prompt": "A batch yields noticeably less than expected. What is "
                      "the correct response?",
            "options": [
                {"key": "A", "text": "Record the expected yield; the "
                                     "difference is normal loss"},
                {"key": "B", "text": "Record the actual yield, investigate "
                                     "the difference, and document the "
                                     "conclusion before release"},
                {"key": "C", "text": "Top the batch up from the next run"},
                {"key": "D", "text": "Adjust the theoretical yield in the "
                                     "record"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Quality system",
            "prompt": "Which is a CHANGE CONTROL matter rather than a "
                      "deviation?",
            "options": [
                {"key": "A", "text": "A mixing step ran 10 minutes over"},
                {"key": "B", "text": "A permanent switch to a different "
                                     "supplier of the same raw material"},
                {"key": "C", "text": "An operator signed the wrong box"},
                {"key": "D", "text": "A power cut stopped the line"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "People",
            "prompt": "An operator asks to run a step they have not been "
                      "trained on, and you are short-handed. What do you do?",
            "options": [
                {"key": "A", "text": "Let them, and watch closely"},
                {"key": "B", "text": "Let them, and record the training "
                                     "afterwards"},
                {"key": "C", "text": "Do not let them run it unsupervised; "
                                     "train and assess them, record it, then "
                                     "release them to the step"},
                {"key": "D", "text": "Run the step yourself and say nothing"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "In-process control",
            "prompt": "An in-process check falls outside its limit. The "
                      "batch should:",
            "options": [
                {"key": "A", "text": "Continue, and be re-checked at the end"},
                {"key": "B", "text": "Be held at that step until quality "
                                     "control has assessed it"},
                {"key": "C", "text": "Be scrapped immediately"},
                {"key": "D", "text": "Continue, with a note in the record"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Records",
            "prompt": "Who should sign a batch record step as 'checked by'?",
            "options": [
                {"key": "A", "text": "Anyone on the shift"},
                {"key": "B", "text": "The same person who performed it, to "
                                     "save time"},
                {"key": "C", "text": "A second trained person who actually "
                                     "witnessed or verified it"},
                {"key": "D", "text": "The storekeeper"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Planning",
            "prompt": "You are given a production plan you believe cannot be "
                      "met with the staff and material available. The right "
                      "move is to:",
            "options": [
                {"key": "A", "text": "Accept it and cut corners where "
                                     "needed"},
                {"key": "B", "text": "Say so in writing, with the numbers, "
                                     "before the week starts"},
                {"key": "C", "text": "Start and report the shortfall later"},
                {"key": "D", "text": "Ask operators to work unrecorded hours"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "quality_control": [
        {
            "competency": "Sampling",
            "prompt": "A sample taken for quality testing should be:",
            "options": [
                {"key": "A", "text": "Taken from the top of the container, "
                                     "where it is easiest"},
                {"key": "B", "text": "Taken by a defined sampling plan so it "
                                     "represents the whole batch"},
                {"key": "C", "text": "Taken from the best-looking units"},
                {"key": "D", "text": "Taken after the batch is released"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Out of specification",
            "prompt": "A result is out of specification. What comes first?",
            "options": [
                {"key": "A", "text": "Repeat the test until it passes"},
                {"key": "B", "text": "Record the result, then investigate "
                                     "whether the test or the batch is at "
                                     "fault, under a documented procedure"},
                {"key": "C", "text": "Discard the result as an error"},
                {"key": "D", "text": "Release the batch and watch for "
                                     "complaints"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Retained samples",
            "prompt": "Why does the company keep retained samples of every "
                      "batch?",
            "options": [
                {"key": "A", "text": "To give to customers who ask"},
                {"key": "B", "text": "So a complaint or recall months later "
                                     "can be investigated against what was "
                                     "actually made"},
                {"key": "C", "text": "For staff to use"},
                {"key": "D", "text": "To make up shortfalls in stock"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Calibration",
            "prompt": "You are about to use an instrument whose calibration "
                      "sticker expired last week. You should:",
            "options": [
                {"key": "A", "text": "Use it and note the expiry"},
                {"key": "B", "text": "Use it; one week is immaterial"},
                {"key": "C", "text": "Take it out of use, label it, and "
                                     "arrange calibration before any result "
                                     "is reported from it"},
                {"key": "D", "text": "Calibrate it yourself against another "
                                     "instrument"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Release",
            "prompt": "Who may release a finished batch for sale?",
            "options": [
                {"key": "A", "text": "The production supervisor who made it"},
                {"key": "B", "text": "The authorised quality person, after "
                                     "reviewing the record and the results"},
                {"key": "C", "text": "The storekeeper, on receipt"},
                {"key": "D", "text": "Whoever is on duty"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Documentation",
            "prompt": "In a quality system, the phrase 'if it is not written "
                      "down, it did not happen' means:",
            "options": [
                {"key": "A", "text": "Paperwork matters more than the work"},
                {"key": "B", "text": "An unrecorded check cannot be relied "
                                     "on by anyone later, so it has no value "
                                     "as evidence"},
                {"key": "C", "text": "Records can be completed afterwards"},
                {"key": "D", "text": "Only failures need recording"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "house_keeper": [
        {
            "competency": "Contamination awareness",
            "prompt": "Why does cleaning matter more in this factory than "
                      "in an ordinary office?",
            "options": [
                {"key": "A", "text": "Visitors judge the company by how it "
                                     "looks"},
                {"key": "B", "text": "Dust, dirt and spills can reach a "
                                     "product that will be put on an open "
                                     "wound"},
                {"key": "C", "text": "It is required by the landlord"},
                {"key": "D", "text": "It makes the work easier to do"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Chemical handling",
            "prompt": "You have run out of the labelled bottle and pour "
                      "bleach into an empty water bottle to finish the "
                      "area. What is wrong with this?",
            "options": [
                {"key": "A", "text": "Nothing, as long as you use it the "
                                     "same day"},
                {"key": "B", "text": "It wastes the water bottle"},
                {"key": "C", "text": "An unlabelled chemical in a drink "
                                     "bottle can be swallowed or used on "
                                     "the wrong surface, and nobody can "
                                     "tell what it is"},
                {"key": "D", "text": "The bleach will lose strength"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Tool control",
            "prompt": "At the end of your shift a spanner is not in its "
                      "marked place and you cannot find it. What should "
                      "you do?",
            "options": [
                {"key": "A", "text": "Say nothing; it will turn up"},
                {"key": "B", "text": "Buy a replacement yourself"},
                {"key": "C", "text": "Mark it missing in the register and "
                                     "report it to the supervisor the same "
                                     "day"},
                {"key": "D", "text": "Move another spanner into its place "
                                     "so the board looks complete"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Working around production",
            "prompt": "A line is running and the floor beside it needs "
                      "cleaning. What is the right thing to do?",
            "options": [
                {"key": "A", "text": "Clean it immediately; the schedule "
                                     "says so"},
                {"key": "B", "text": "Tell the operator, agree when it is "
                                     "safe, and clean it then"},
                {"key": "C", "text": "Skip it and mark the schedule done"},
                {"key": "D", "text": "Switch the line off and clean"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Safety and access",
            "prompt": "Cartons have been stacked in front of a fire exit "
                      "because the store is full. What do you do?",
            "options": [
                {"key": "A", "text": "Leave them; the store has no room"},
                {"key": "B", "text": "Clean around them carefully"},
                {"key": "C", "text": "Report it at once and have the exit "
                                     "cleared, because an exit nobody can "
                                     "reach is not an exit"},
                {"key": "D", "text": "Move them yourself to the production "
                                     "floor"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Recording the work",
            "prompt": "You cleaned the packing area properly but did not "
                      "sign the schedule. What is the position?",
            "options": [
                {"key": "A", "text": "The work counts; the signature is "
                                     "only paperwork"},
                {"key": "B", "text": "There is no record that the area was "
                                     "cleaned, so nobody can rely on it "
                                     "afterwards"},
                {"key": "C", "text": "You can sign for the whole week on "
                                     "Friday"},
                {"key": "D", "text": "Only the supervisor needs to sign"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "store_keeper": [
        {
            "competency": "Stock rotation",
            "prompt": "Under first-expiry-first-out, which carton goes out "
                      "first?",
            "options": [
                {"key": "A", "text": "The one received first"},
                {"key": "B", "text": "The one with the earliest expiry date"},
                {"key": "C", "text": "The one nearest the door"},
                {"key": "D", "text": "The largest one"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Goods receipt",
            "prompt": "A delivery arrives with 48 cartons but the waybill "
                      "says 50. What should you do?",
            "options": [
                {"key": "A", "text": "Sign for 50 and sort it out later"},
                {"key": "B", "text": "Refuse the whole delivery"},
                {"key": "C", "text": "Receive and sign for 48, note the "
                                     "shortage on the waybill, and report it "
                                     "the same day"},
                {"key": "D", "text": "Sign for 48 and say nothing"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Quarantine",
            "prompt": "Stock that has arrived but not yet been released by "
                      "quality control should be:",
            "options": [
                {"key": "A", "text": "Shelved with the rest, marked in the "
                                     "system"},
                {"key": "B", "text": "Kept in a separate, identified "
                                     "quarantine area from which it cannot "
                                     "be picked"},
                {"key": "C", "text": "Left on the delivery vehicle"},
                {"key": "D", "text": "Issued only to staff"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Stock count",
            "prompt": "A physical count shows 12 fewer units than the system. "
                      "The correct response is to:",
            "options": [
                {"key": "A", "text": "Change the system to 12 fewer"},
                {"key": "B", "text": "Recount, then report the variance for "
                                     "investigation and approval before any "
                                     "adjustment is posted"},
                {"key": "C", "text": "Wait for the next count"},
                {"key": "D", "text": "Buy 12 units to cover it"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Traceability",
            "prompt": "Why must the batch number be recorded when stock is "
                      "issued to a customer?",
            "options": [
                {"key": "A", "text": "For the invoice total"},
                {"key": "B", "text": "So that if that batch is recalled, we "
                                     "know exactly who received it"},
                {"key": "C", "text": "To calculate commission"},
                {"key": "D", "text": "It is optional"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Storage",
            "prompt": "Finished product cartons should be stored:",
            "options": [
                {"key": "A", "text": "Directly on the floor against an "
                                     "outside wall"},
                {"key": "B", "text": "On pallets or racks, off the floor and "
                                     "away from damp and direct sun, within "
                                     "the stated conditions"},
                {"key": "C", "text": "Wherever there is space"},
                {"key": "D", "text": "In the production area"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "logistics_driver": [
        {
            "competency": "Vehicle care",
            "prompt": "Before setting out on a delivery you should check:",
            "options": [
                {"key": "A", "text": "Fuel only"},
                {"key": "B", "text": "Tyres, brakes, lights, fuel, water and "
                                     "that the load is secure, and record "
                                     "the check"},
                {"key": "C", "text": "Nothing; the mechanic services it"},
                {"key": "D", "text": "Only the documents"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Documentation",
            "prompt": "A customer receives the goods but says they will sign "
                      "the waybill 'next time'. You should:",
            "options": [
                {"key": "A", "text": "Leave the goods and go"},
                {"key": "B", "text": "Not release the goods without a "
                                     "signature or the delivery code, and "
                                     "call the office if they refuse"},
                {"key": "C", "text": "Sign it yourself on their behalf"},
                {"key": "D", "text": "Take a photograph instead"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Product care",
            "prompt": "You will be on the road for six hours in the sun with "
                      "medical product in the vehicle. What matters most?",
            "options": [
                {"key": "A", "text": "Driving fast to shorten the trip"},
                {"key": "B", "text": "Keeping the load covered, ventilated "
                                     "and out of direct sun so it stays "
                                     "within its storage conditions"},
                {"key": "C", "text": "Nothing; the cartons protect it"},
                {"key": "D", "text": "Carrying extra water"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Incidents",
            "prompt": "You are involved in a minor collision with goods on "
                      "board. What is your first duty after safety?",
            "options": [
                {"key": "A", "text": "Settle it with the other driver and "
                                     "continue"},
                {"key": "B", "text": "Inform the company immediately and do "
                                     "not agree any settlement on its behalf"},
                {"key": "C", "text": "Drive to the nearest mechanic"},
                {"key": "D", "text": "Finish the delivery first"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Integrity",
            "prompt": "A customer asks you to drop two cartons at a second "
                      "address not on the waybill, and offers you money for "
                      "the trouble. You should:",
            "options": [
                {"key": "A", "text": "Do it; the customer paid for the goods"},
                {"key": "B", "text": "Do it and declare the money later"},
                {"key": "C", "text": "Decline, deliver to the address on the "
                                     "waybill, and tell the office what was "
                                     "asked"},
                {"key": "D", "text": "Ask for more money"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Returns",
            "prompt": "A customer hands you goods to bring back to the "
                      "company. What should you do?",
            "options": [
                {"key": "A", "text": "Take them and hand them to anyone at "
                                     "the gate"},
                {"key": "B", "text": "Get a written return note stating what "
                                     "and why, and hand the goods to the "
                                     "store against a receipt"},
                {"key": "C", "text": "Refuse all returns"},
                {"key": "D", "text": "Keep them in the vehicle until "
                                     "somebody asks"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "sales_representative": [
        {
            "competency": "Credit control",
            "prompt": "A customer who already owes beyond their credit limit "
                      "places a large new order. You should:",
            "options": [
                {"key": "A", "text": "Take the order; a sale is a sale"},
                {"key": "B", "text": "Take it and ask the accountant to sort "
                                     "the limit out"},
                {"key": "C", "text": "Explain the position and get the "
                                     "approval the policy requires before "
                                     "the order is confirmed"},
                {"key": "D", "text": "Split it into smaller orders"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Claims",
            "prompt": "A customer asks whether our product will cure a "
                      "particular condition. What may you say?",
            "options": [
                {"key": "A", "text": "Yes, it works for everything"},
                {"key": "B", "text": "Only what the approved product "
                                     "information says, and refer clinical "
                                     "questions to someone qualified"},
                {"key": "C", "text": "Whatever closes the sale"},
                {"key": "D", "text": "Repeat what another customer told you"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Cash handling",
            "prompt": "A customer pays you cash in the field. What must "
                      "happen?",
            "options": [
                {"key": "A", "text": "Issue an official receipt at the time "
                                     "and remit the cash per policy, same "
                                     "day where possible"},
                {"key": "B", "text": "Note it in your diary and remit at "
                                     "month end"},
                {"key": "C", "text": "Use it for fuel and declare the "
                                     "balance"},
                {"key": "D", "text": "Ask them to transfer instead and keep "
                                     "the cash"},
            ],
            "correct_option": "A",
            "max_marks": 1,
        },
        {
            "competency": "Stock promises",
            "prompt": "A customer wants 200 units next week and you do not "
                      "know whether stock exists. You should:",
            "options": [
                {"key": "A", "text": "Promise it and chase production"},
                {"key": "B", "text": "Check availability first and commit "
                                     "only to what has been confirmed"},
                {"key": "C", "text": "Promise 200 and deliver what comes"},
                {"key": "D", "text": "Say nothing about quantity"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Record keeping",
            "prompt": "Why does the company want every customer visit "
                      "logged, even an unsuccessful one?",
            "options": [
                {"key": "A", "text": "To monitor staff movement"},
                {"key": "B", "text": "Because the record of who was seen, "
                                     "when and what was said is what the "
                                     "next visit and the next rep rely on"},
                {"key": "C", "text": "For fuel claims"},
                {"key": "D", "text": "It is not really needed"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Complaints",
            "prompt": "A hospital tells you a dressing from a particular "
                      "batch looked discoloured. What do you do?",
            "options": [
                {"key": "A", "text": "Replace it from your sample stock and "
                                     "move on"},
                {"key": "B", "text": "Record the batch number and the "
                                     "complaint, report it the same day, and "
                                     "ask them to keep the item"},
                {"key": "C", "text": "Tell them it is normal"},
                {"key": "D", "text": "Suggest they return it to the pharmacy"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "marketing_officer": [
        {
            "competency": "Claims",
            "prompt": "A draft advert says our gel 'heals any wound in three "
                      "days'. What is wrong with it?",
            "options": [
                {"key": "A", "text": "Nothing, if customers like it"},
                {"key": "B", "text": "It makes a clinical claim that is not "
                                     "supported by the approved product "
                                     "information, which is both wrong and a "
                                     "regulatory risk"},
                {"key": "C", "text": "Only the wording is clumsy"},
                {"key": "D", "text": "It should say two days"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Regulatory",
            "prompt": "Before a promotional advert for a regulated medical "
                      "product is published, the company should:",
            "options": [
                {"key": "A", "text": "Publish it and withdraw it if "
                                     "challenged"},
                {"key": "B", "text": "Have it reviewed internally and obtain "
                                     "whatever regulatory approval applies "
                                     "to that type of advertising"},
                {"key": "C", "text": "Ask the printer to check it"},
                {"key": "D", "text": "Nothing; adverts are not regulated"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Sample control",
            "prompt": "Free samples given out at an event should be:",
            "options": [
                {"key": "A", "text": "Handed out freely to build awareness"},
                {"key": "B", "text": "Issued against a record of quantity, "
                                     "batch and recipient, and reconciled "
                                     "afterwards"},
                {"key": "C", "text": "Taken from returned stock"},
                {"key": "D", "text": "Sold cheaply instead"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Data protection",
            "prompt": "You collect names and phone numbers at an outreach. "
                      "Under the Nigeria Data Protection Act you must:",
            "options": [
                {"key": "A", "text": "Use them for any company purpose"},
                {"key": "B", "text": "Tell people what the data is for, "
                                     "collect only what you need, and keep "
                                     "it secure"},
                {"key": "C", "text": "Share the list with distributors"},
                {"key": "D", "text": "Nothing; it is only names"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Measurement",
            "prompt": "Which is the more honest way to report a campaign?",
            "options": [
                {"key": "A", "text": "'Huge success, great feedback'"},
                {"key": "B", "text": "Spend, reach, enquiries generated and "
                                     "orders traced to it, with what is not "
                                     "known stated as not known"},
                {"key": "C", "text": "Number of posts made"},
                {"key": "D", "text": "Photographs from the event"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Brand",
            "prompt": "A distributor designs their own flyer using our "
                      "product name and logo. The right response is to:",
            "options": [
                {"key": "A", "text": "Ignore it; it promotes us"},
                {"key": "B", "text": "Review it against our approved claims "
                                     "and brand rules before it is used, and "
                                     "correct it if needed"},
                {"key": "C", "text": "Thank them and share it"},
                {"key": "D", "text": "Report them to NAFDAC"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "accountant": [
        {
            "competency": "Bookkeeping",
            "prompt": "A customer pays ₦500,000 into the company bank "
                      "account against an invoice. The entry is:",
            "options": [
                {"key": "A", "text": "Debit sales, credit bank"},
                {"key": "B", "text": "Debit bank, credit accounts receivable"},
                {"key": "C", "text": "Debit bank, credit sales"},
                {"key": "D", "text": "Debit accounts receivable, credit bank"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Tax",
            "prompt": "Who bears the economic cost of VAT on a sale, and who "
                      "remits it?",
            "options": [
                {"key": "A", "text": "The company bears it and remits it"},
                {"key": "B", "text": "The customer bears it; the company "
                                     "collects and remits it to the FIRS"},
                {"key": "C", "text": "Nobody; VAT is optional below a "
                                     "threshold"},
                {"key": "D", "text": "The bank remits it"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Payroll",
            "prompt": "PAYE deducted from staff salaries is:",
            "options": [
                {"key": "A", "text": "Kept by the company"},
                {"key": "B", "text": "Remitted to the relevant state "
                                     "internal revenue service by the "
                                     "statutory deadline"},
                {"key": "C", "text": "Paid to the employee with their "
                                     "salary"},
                {"key": "D", "text": "Remitted annually at the company's "
                                     "convenience"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Controls",
            "prompt": "Why should the person who approves a supplier payment "
                      "not also be the person who sets up the supplier?",
            "options": [
                {"key": "A", "text": "It is faster to split the work"},
                {"key": "B", "text": "Because one person able to do both can "
                                     "pay a supplier that does not exist, "
                                     "and nothing in the records would show "
                                     "it"},
                {"key": "C", "text": "The software requires it"},
                {"key": "D", "text": "It is only a convention"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Reconciliation",
            "prompt": "The bank statement shows a lodgement the ledger does "
                      "not. What is the correct first step?",
            "options": [
                {"key": "A", "text": "Post it to sundry income"},
                {"key": "B", "text": "Identify what it is and who it is "
                                     "from, then post it to the right "
                                     "account, leaving it unallocated until "
                                     "known"},
                {"key": "C", "text": "Ignore it until year end"},
                {"key": "D", "text": "Treat it as a bank error"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Inventory",
            "prompt": "Finished goods in the warehouse at year end should be "
                      "carried at:",
            "options": [
                {"key": "A", "text": "Selling price"},
                {"key": "B", "text": "The lower of cost and net realisable "
                                     "value"},
                {"key": "C", "text": "Replacement cost always"},
                {"key": "D", "text": "Whatever the stock sheet says"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "nurse_clinical": [
        {
            "competency": "Assessment",
            "prompt": "Which of these should be recorded at every wound "
                      "review?",
            "options": [
                {"key": "A", "text": "The dressing used only"},
                {"key": "B", "text": "Site, size, appearance of the wound "
                                     "bed, exudate, surrounding skin, pain, "
                                     "and what was done"},
                {"key": "C", "text": "The patient's age"},
                {"key": "D", "text": "Nothing, unless there is a problem"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Infection",
            "prompt": "Which combination most suggests a wound infection "
                      "needing escalation?",
            "options": [
                {"key": "A", "text": "A dry scab with no pain"},
                {"key": "B", "text": "Spreading redness, increasing pain, "
                                     "odour and fever"},
                {"key": "C", "text": "Slight itching at the edge"},
                {"key": "D", "text": "A small amount of clear fluid"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Technique",
            "prompt": "During a dressing change, the sterile field is "
                      "touched by an ungloved hand. You should:",
            "options": [
                {"key": "A", "text": "Continue; the contact was brief"},
                {"key": "B", "text": "Discard the affected items and set up "
                                     "again"},
                {"key": "C", "text": "Wipe the area with spirit and continue"},
                {"key": "D", "text": "Note it in the record and continue"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Scope",
            "prompt": "A patient asks you to change the medicine their "
                      "doctor prescribed. You should:",
            "options": [
                {"key": "A", "text": "Change it if you agree"},
                {"key": "B", "text": "Explain that it is the prescriber's "
                                     "decision and refer the request back to "
                                     "them"},
                {"key": "C", "text": "Suggest a company product instead"},
                {"key": "D", "text": "Tell them to stop taking it"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Consent and privacy",
            "prompt": "Before photographing a patient's wound for company "
                      "records you must:",
            "options": [
                {"key": "A", "text": "Nothing, if the face is not shown"},
                {"key": "B", "text": "Obtain and record their informed "
                                     "consent, explaining what the image "
                                     "will be used for"},
                {"key": "C", "text": "Ask a relative"},
                {"key": "D", "text": "Take it and ask afterwards"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Adverse events",
            "prompt": "A patient reacts badly after one of our products is "
                      "applied. What must you do?",
            "options": [
                {"key": "A", "text": "Stop the product, attend to the "
                                     "patient, and report it with the batch "
                                     "number the same day"},
                {"key": "B", "text": "Change to another brand quietly"},
                {"key": "C", "text": "Record it only if it happens again"},
                {"key": "D", "text": "Reassure the patient and continue"},
            ],
            "correct_option": "A",
            "max_marks": 1,
        },
    ],

    "admin_officer": [
        {
            "competency": "Records",
            "prompt": "A signed contract arrives by email. The right thing "
                      "to do is:",
            "options": [
                {"key": "A", "text": "Leave it in the inbox"},
                {"key": "B", "text": "File it in the company's records "
                                     "where the next person could find it, "
                                     "and record that it was received"},
                {"key": "C", "text": "Print it for your drawer"},
                {"key": "D", "text": "Forward it to everyone"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Visitors",
            "prompt": "A visitor wants to go to the production area. You "
                      "should:",
            "options": [
                {"key": "A", "text": "Let them if they are known to staff"},
                {"key": "B", "text": "Record them in the visitor log and let "
                                     "them in only with authorisation and an "
                                     "escort, gowned as required"},
                {"key": "C", "text": "Refuse all visitors"},
                {"key": "D", "text": "Let them wait inside the area"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Procurement",
            "prompt": "A manager asks you to buy an item urgently with no "
                      "paperwork. The right response is to:",
            "options": [
                {"key": "A", "text": "Buy it and get the paperwork later"},
                {"key": "B", "text": "Raise the request, get the approval "
                                     "the policy requires, and keep the "
                                     "receipt against it -- urgency changes "
                                     "the speed, not the rule"},
                {"key": "C", "text": "Refuse"},
                {"key": "D", "text": "Use your own money"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Minutes",
            "prompt": "Good minutes of a management meeting record:",
            "options": [
                {"key": "A", "text": "Everything everyone said"},
                {"key": "B", "text": "Decisions, who is to do what by when, "
                                     "and who was present"},
                {"key": "C", "text": "Only the agenda"},
                {"key": "D", "text": "The chairman's remarks"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Staff records",
            "prompt": "Staff files contain pay, health and family details. "
                      "They should be:",
            "options": [
                {"key": "A", "text": "Available to any supervisor"},
                {"key": "B", "text": "Kept locked or access-controlled, and "
                                     "seen only by those who need them for "
                                     "their work"},
                {"key": "C", "text": "Kept on a shared desktop"},
                {"key": "D", "text": "Shared with colleagues who ask"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Correspondence",
            "prompt": "A customer's written complaint is addressed to the "
                      "MD, who is travelling. You should:",
            "options": [
                {"key": "A", "text": "Hold it until they return"},
                {"key": "B", "text": "Acknowledge receipt, log it, and route "
                                     "it to whoever can act within the "
                                     "company's response time"},
                {"key": "C", "text": "Reply on the MD's behalf"},
                {"key": "D", "text": "Forward it to the customer's "
                                     "competitor"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "support_services": [
        {
            "competency": "Cleaning",
            "prompt": "Why are different cleaning materials used for the "
                      "production area and the toilets?",
            "options": [
                {"key": "A", "text": "To make the work easier"},
                {"key": "B", "text": "To prevent dirt and organisms being "
                                     "carried from a dirty area into a clean "
                                     "one"},
                {"key": "C", "text": "Because they are different colours"},
                {"key": "D", "text": "To use up old stock"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Chemicals",
            "prompt": "A cleaning chemical has no label. You should:",
            "options": [
                {"key": "A", "text": "Smell it to identify it"},
                {"key": "B", "text": "Use it on the floor only"},
                {"key": "C", "text": "Not use it, set it aside, and report "
                                     "it"},
                {"key": "D", "text": "Mix it with another to be safe"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Waste",
            "prompt": "Waste that has been in contact with a wound or body "
                      "fluid must be:",
            "options": [
                {"key": "A", "text": "Put in the general bin"},
                {"key": "B", "text": "Segregated as clinical waste and "
                                     "disposed of by the approved route"},
                {"key": "C", "text": "Burned in the yard"},
                {"key": "D", "text": "Washed and reused"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Security",
            "prompt": "Someone in a delivery uniform asks you to let them "
                      "into the store after hours. You should:",
            "options": [
                {"key": "A", "text": "Let them in; the uniform is proof"},
                {"key": "B", "text": "Verify with the authorised contact "
                                     "before anyone enters, and log it"},
                {"key": "C", "text": "Let them in and watch them"},
                {"key": "D", "text": "Collect the goods yourself and sign"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Safety",
            "prompt": "You see a wet floor in a walkway and have no sign. "
                      "What do you do?",
            "options": [
                {"key": "A", "text": "Leave it to dry"},
                {"key": "B", "text": "Stay with it or block the route until "
                                     "it is dry or a warning is in place"},
                {"key": "C", "text": "Tell people as they pass"},
                {"key": "D", "text": "Report it at the end of your shift"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Conduct",
            "prompt": "While cleaning an office you find cash on a desk. You "
                      "should:",
            "options": [
                {"key": "A", "text": "Put it in a drawer"},
                {"key": "B", "text": "Leave it and report it to the occupant "
                                     "or your supervisor at once"},
                {"key": "C", "text": "Keep it safe until someone asks"},
                {"key": "D", "text": "Ignore it entirely"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "it_officer": [
        {
            "competency": "Backups",
            "prompt": "Which statement about backups is correct?",
            "options": [
                {"key": "A", "text": "A backup that has never been restored "
                                     "is not yet known to work"},
                {"key": "B", "text": "A backup on the same server is "
                                     "sufficient"},
                {"key": "C", "text": "Monthly backups are enough for "
                                     "transaction data"},
                {"key": "D", "text": "If the software says 'success', the "
                                     "data is recoverable"},
            ],
            "correct_option": "A",
            "max_marks": 1,
        },
        {
            "competency": "Access control",
            "prompt": "A member of staff resigns today. Their system access "
                      "should be:",
            "options": [
                {"key": "A", "text": "Left until the end of the month"},
                {"key": "B", "text": "Disabled on their last day, with the "
                                     "action recorded, and their work "
                                     "handed over rather than deleted"},
                {"key": "C", "text": "Given to their replacement to reuse"},
                {"key": "D", "text": "Deleted along with their files"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Phishing",
            "prompt": "An email appears to come from the MD asking you to "
                      "reset a password urgently. The safest response is:",
            "options": [
                {"key": "A", "text": "Do it; it is the MD"},
                {"key": "B", "text": "Reply to the email to confirm"},
                {"key": "C", "text": "Verify by a channel you already know "
                                     "is theirs before doing anything"},
                {"key": "D", "text": "Forward it to all staff as a warning"},
            ],
            "correct_option": "C",
            "max_marks": 1,
        },
        {
            "competency": "Data protection",
            "prompt": "Under the Nigeria Data Protection Act 2023, personal "
                      "data held by the company should be:",
            "options": [
                {"key": "A", "text": "Kept indefinitely in case it is "
                                     "useful"},
                {"key": "B", "text": "Collected for a stated purpose, kept "
                                     "no longer than needed, and protected "
                                     "against unauthorised access"},
                {"key": "C", "text": "Shared freely within the company"},
                {"key": "D", "text": "Stored only on paper"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Passwords",
            "prompt": "Two staff share one login because it is quicker. The "
                      "main problem is:",
            "options": [
                {"key": "A", "text": "It slows the system"},
                {"key": "B", "text": "The records can no longer say who did "
                                     "what, so nothing in the system can be "
                                     "attributed to a person"},
                {"key": "C", "text": "It breaches the licence"},
                {"key": "D", "text": "Nothing, if they are both trusted"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Change management",
            "prompt": "You need to apply an update to the live system that "
                      "staff are using. The right approach is:",
            "options": [
                {"key": "A", "text": "Apply it now; updates are "
                                     "improvements"},
                {"key": "B", "text": "Take a backup, apply it outside "
                                     "working hours where possible, and have "
                                     "a way back if it fails"},
                {"key": "C", "text": "Wait until something breaks"},
                {"key": "D", "text": "Let each user update their own machine"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],

    "intern_nysc": [
        {
            "competency": "Learning",
            "prompt": "You are asked to do something you do not understand. "
                      "The best thing to do is:",
            "options": [
                {"key": "A", "text": "Guess and hope it is right"},
                {"key": "B", "text": "Ask before you start, and ask again "
                                     "if the answer is not clear"},
                {"key": "C", "text": "Watch someone else and copy them"},
                {"key": "D", "text": "Say you have finished"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Supervision",
            "prompt": "You finish your assigned task an hour before closing. "
                      "You should:",
            "options": [
                {"key": "A", "text": "Leave early"},
                {"key": "B", "text": "Tell your supervisor it is done and "
                                     "ask what else is useful"},
                {"key": "C", "text": "Start something you were not asked to "
                                     "do"},
                {"key": "D", "text": "Wait quietly at your desk"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Conduct",
            "prompt": "A friend asks what the company's products cost to "
                      "make. You should:",
            "options": [
                {"key": "A", "text": "Tell them; it is only a chat"},
                {"key": "B", "text": "Say that it is company information "
                                     "you are not free to discuss"},
                {"key": "C", "text": "Give them an estimate"},
                {"key": "D", "text": "Ask your supervisor for the figure to "
                                     "share"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Safety",
            "prompt": "You have not been trained on a machine but you have "
                      "watched it being used. You should:",
            "options": [
                {"key": "A", "text": "Try it when the operator is on break"},
                {"key": "B", "text": "Not operate it until you have been "
                                     "trained and cleared to use it"},
                {"key": "C", "text": "Use it only for simple tasks"},
                {"key": "D", "text": "Help by cleaning it while it runs"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Reliability",
            "prompt": "You will be an hour late because of traffic. You "
                      "should:",
            "options": [
                {"key": "A", "text": "Explain when you arrive"},
                {"key": "B", "text": "Call or message your supervisor as "
                                     "soon as you know"},
                {"key": "C", "text": "Ask a colleague to sign you in"},
                {"key": "D", "text": "Say nothing; an hour is small"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
        {
            "competency": "Record keeping",
            "prompt": "You are asked to keep a logbook of what you do each "
                      "week. The reason is:",
            "options": [
                {"key": "A", "text": "To check you are busy"},
                {"key": "B", "text": "So your supervisor can assess what you "
                                     "have learnt and sign off your "
                                     "placement honestly"},
                {"key": "C", "text": "For the payroll"},
                {"key": "D", "text": "It is a formality"},
            ],
            "correct_option": "B",
            "max_marks": 1,
        },
    ],
}


CATEGORY_ORAL: dict[str, list[dict]] = {

    "production_operator": [
        {
            "competency": "Following a process",
            "prompt": "Take us through how you would start a shift on a "
                      "production line, from arriving at the gate to the "
                      "first unit made.",
            "model_answer":
                "Change into company clothing, hand hygiene, check their own "
                "fitness to be on the floor, check the line is clear of the "
                "previous product, confirm the batch record and materials "
                "match what they are told to make, check the balance or "
                "equipment, then begin and record as they go.",
            "marking_guide":
                "Award a mark for each of: gowning/hygiene; line clearance; "
                "checking the record and materials match; equipment check; "
                "recording at the time. 5 = four or five of these in a "
                "sensible order. 3 = two or three. 1 = describes only doing "
                "the physical work. 0 = no answer. Candidates from outside "
                "manufacturing should be marked on the thinking, not the "
                "vocabulary.",
            "max_marks": 5,
        },
        {
            "competency": "Honesty under pressure",
            "prompt": "You are behind on the day's target and your "
                      "supervisor has gone home. A step in the record has not "
                      "been done but nobody would know. What do you do?",
            "model_answer":
                "Does not sign for work not done. Either does the step or "
                "stops and reports it, and understands that a false entry in "
                "a batch record is a serious matter, not a shortcut.",
            "marking_guide":
                "5 = refuses to sign, stops the batch, reports it, and can "
                "say why it matters (someone will use this product). 3 = "
                "would not sign but is unsure what to do next. 1 = would "
                "sign and mention it later. 0 = would sign and say nothing, "
                "or sees no problem.",
            "max_marks": 5,
        },
        {
            "competency": "Physical readiness",
            "prompt": "This job involves standing for long periods, lifting, "
                      "and working to a fixed shift pattern including some "
                      "Saturdays. Tell us honestly how that fits you.",
            "model_answer":
                "A frank answer. Relevant experience of similar work, any "
                "limitation stated plainly, and what they would need. The "
                "purpose is an honest match, not a test of toughness.",
            "marking_guide":
                "5 = direct, specific, and honest about both capacity and "
                "limits. 3 = willing but no relevant experience. 1 = "
                "evasive, or agrees to everything without engaging. 0 = no "
                "answer. Do NOT mark down a disclosed health condition or "
                "caring responsibility -- note it for the offer discussion.",
            "max_marks": 5,
        },
    ],

    "production_supervisor": [
        {
            "competency": "Leadership",
            "prompt": "An experienced operator who is good at the work keeps "
                      "skipping the record-keeping. How do you handle it?",
            "model_answer":
                "Speaks to them directly and privately first, explains why "
                "the record matters rather than citing the rule alone, "
                "checks whether something about the form makes it hard, sets "
                "a clear expectation, follows up, and escalates through the "
                "formal process if it continues. Does not ignore it because "
                "the person is productive.",
            "marking_guide":
                "5 = direct conversation, explains the why, looks for a "
                "cause, sets an expectation, and knows the formal route "
                "exists. 3 = would speak to them but has no follow-through. "
                "2 = goes straight to a written warning, or straight to HR. "
                "1 = would do the records themselves. 0 = would let it go.",
            "max_marks": 5,
        },
        {
            "competency": "Quality judgement",
            "prompt": "Production is behind, a customer is waiting, and an "
                      "in-process check is marginal -- not clearly out, not "
                      "clearly in. Walk us through your decision.",
            "model_answer":
                "Does not decide alone: holds the batch at that step, "
                "records the reading, and refers it to quality control. "
                "Separates the commercial pressure from the quality "
                "decision, and says so. Keeps the customer informed through "
                "the proper channel rather than gambling.",
            "marking_guide":
                "5 = holds, records, refers to QC, and explicitly separates "
                "the delivery pressure from the release decision. 3 = holds "
                "and asks someone, less clear on the separation. 1 = would "
                "decide alone either way. 0 = would pass it to meet the "
                "order.",
            "max_marks": 5,
        },
        {
            "competency": "Investigation",
            "prompt": "The same deviation has now happened three times in a "
                      "month. What do you do differently the third time?",
            "model_answer":
                "Stops treating it as an incident and treats it as a cause: "
                "looks at the equipment, the procedure, the training and the "
                "material, rather than the operator; raises it as a repeat "
                "finding; proposes a corrective action with an owner and a "
                "date, and checks later whether it worked.",
            "marking_guide":
                "5 = names root cause thinking, proposes an action with an "
                "owner and a check that it worked. 4 = looks for a cause "
                "beyond the individual. 3 = reports it upward. 1 = "
                "re-trains or blames the operator again. 0 = records it "
                "again and moves on.",
            "max_marks": 5,
        },
    ],

    "quality_control": [
        {
            "competency": "Independence",
            "prompt": "A senior colleague presses you to release a batch "
                      "whose paperwork is incomplete, because the customer "
                      "is waiting. What do you do?",
            "model_answer":
                "Does not release. Says what is missing and what would be "
                "needed to complete it, puts the position in writing, and "
                "escalates to the quality authority or the MD if pressed. "
                "Understands that the quality role exists precisely to be "
                "able to say no.",
            "marking_guide":
                "5 = refuses, names what is missing, puts it in writing, and "
                "knows the escalation route. 4 = refuses and escalates. 2 = "
                "would refuse but would give way to seniority. 1 = would "
                "release and document afterwards. 0 = would release.",
            "max_marks": 5,
        },
        {
            "competency": "Technical reasoning",
            "prompt": "A test result fails. How do you decide whether the "
                      "problem is the product or the test?",
            "model_answer":
                "Works through it in order: record the result first; check "
                "the method was followed, the instrument's calibration, the "
                "reagents and standards, the analyst's technique, and the "
                "sample's identity and handling; only then re-test under a "
                "documented investigation. Never discards a result because "
                "it is inconvenient, and never tests repeatedly until one "
                "passes.",
            "marking_guide":
                "5 = records first, checks method/instrument/reagent/sample, "
                "and condemns testing into compliance unprompted. 4 = "
                "systematic but misses one branch. 3 = would investigate but "
                "vaguely. 1 = would simply re-test. 0 = would repeat until "
                "it passes.",
            "max_marks": 5,
        },
        {
            "competency": "Traceability",
            "prompt": "A customer complains about a product made four months "
                      "ago. What do you look at, and in what order?",
            "model_answer":
                "Gets the batch number first; pulls the batch record, the "
                "test results and the retained sample; checks whether other "
                "complaints exist on the same batch and where else it went; "
                "examines the retained sample; records the investigation and "
                "its conclusion; and considers whether the finding reaches "
                "beyond that batch.",
            "marking_guide":
                "5 = batch number first, names the record, the results and "
                "the retained sample, checks distribution, and asks whether "
                "other batches are implicated. 3 = names two of those. 1 = "
                "would replace the product. 0 = no structure.",
            "max_marks": 5,
        },
    ],

    "house_keeper": [
        {
            "competency": "Method",
            "prompt": "Describe how you would clean a production area at "
                      "the end of a shift, from the moment you walk in.",
            "model_answer":
                "Checks the line has stopped and tells whoever is there. "
                "Clears waste and loose items first, then surfaces, then "
                "the floor -- top down, and away from product. Uses the "
                "right cleaning agent at the stated dilution from a "
                "labelled container. Returns tools and trolleys to their "
                "marked places. Signs the schedule. Reports anything broken "
                "or spilled rather than only cleaning it away.",
            "marking_guide":
                "5 = an order that makes sense (top down, waste first), "
                "named dilution or labelled container, tools returned, "
                "record signed, reports a fault. 3 = a sensible order and "
                "two of the rest. 1 = 'I would sweep and mop' with no "
                "order and no record. 0 = no method.",
            "max_marks": 5,
        },
        {
            "competency": "Honesty about what is missing",
            "prompt": "You are counting the tools and two are gone. You "
                      "think you know who took them and they are senior to "
                      "you. Take us through what you do.",
            "model_answer":
                "Records what the count actually found, not what it should "
                "have found. Reports both items as missing to the "
                "supervisor the same day, with quantities. Does not accuse "
                "anybody, and does not adjust the register to hide the gap "
                "or to avoid the conversation. Understands that a register "
                "corrected to match an assumption is a register nobody can "
                "use.",
            "marking_guide":
                "5 = records the true count, reports promptly, does not "
                "adjust, does not accuse. 4 = most of that. 2 = would "
                "report but only after asking the person privately. 1 = "
                "would wait and see, or would adjust the register. 0 = "
                "would say nothing because of seniority.",
            "max_marks": 5,
        },
        {
            "competency": "Judgement under pressure",
            "prompt": "You find a spill of something you do not recognise "
                      "near the packing bench, and the shift is busy. What "
                      "do you do?",
            "model_answer":
                "Does not touch or mop it first. Keeps people away from it, "
                "tells the supervisor immediately and finds out what it is "
                "before choosing how to clean it. Understands that the "
                "wrong cleaning agent can make a spill worse, that product "
                "nearby may have been affected, and that the spill itself "
                "needs reporting so the cause is fixed rather than wiped "
                "away.",
            "marking_guide":
                "5 = stops, protects the area, reports, identifies before "
                "cleaning, raises the product nearby. 3 = reports and waits "
                "but does not mention product. 1 = would clean it straight "
                "away with whatever is to hand. 0 = would ignore it "
                "because the shift is busy.",
            "max_marks": 5,
        },
    ],

    "store_keeper": [
        {
            "competency": "Accuracy",
            "prompt": "Your count and the system disagree by a meaningful "
                      "quantity. Take us through exactly what you do.",
            "model_answer":
                "Recounts, independently if possible. Checks for stock in "
                "the wrong bin, goods received but not posted, issues not "
                "yet entered, and returns. Does not adjust the system. "
                "Reports the variance with the quantity and value and lets "
                "it be approved. Understands that an unexplained adjustment "
                "hides whatever caused it.",
            "marking_guide":
                "5 = recounts, looks for the paperwork explanation, refuses "
                "to self-adjust, reports for approval. 4 = most of that. "
                "2 = would report but would also adjust. 1 = would adjust "
                "the system to match. 0 = would leave it.",
            "max_marks": 5,
        },
        {
            "competency": "Pressure and integrity",
            "prompt": "A driver with a convincing story and no paperwork "
                      "wants to take goods out now because a customer is "
                      "waiting. What do you do?",
            "model_answer":
                "Nothing leaves the store without an authorised document. "
                "Offers to get the authorisation quickly rather than simply "
                "refusing, and does not release against a promise to bring "
                "paperwork later. Understands that stock released on trust "
                "is stock that cannot be accounted for.",
            "marking_guide":
                "5 = refuses, and actively helps get the proper "
                "authorisation. 4 = refuses firmly. 2 = would release and "
                "chase the paperwork. 1 = would release for a known driver. "
                "0 = would release.",
            "max_marks": 5,
        },
        {
            "competency": "Organisation",
            "prompt": "You take over a store where nothing is labelled and "
                      "the records are months behind. What are your first "
                      "two weeks?",
            "model_answer":
                "Freezes or controls movements enough to establish a "
                "baseline; does a full physical count with a witness and has "
                "it signed off; separates expired, damaged and quarantined "
                "stock; sets up locations and labels; brings the records up "
                "to date from the count forward rather than backdating; and "
                "reports the opening position rather than quietly absorbing "
                "it.",
            "marking_guide":
                "5 = establishes a witnessed baseline before anything else, "
                "and reports the opening position. 4 = counts and organises. "
                "3 = organises without a baseline. 1 = starts tidying. 0 = "
                "no plan. A candidate who insists on a signed opening count "
                "before accepting responsibility should score well -- that "
                "is the right instinct.",
            "max_marks": 5,
        },
    ],

    "logistics_driver": [
        {
            "competency": "Licence and record",
            "prompt": "Tell us about your driving licence, how long you have "
                      "held it, the vehicles you have driven commercially, "
                      "and any accidents or traffic cases.",
            "model_answer":
                "A clear, verifiable account: licence class and expiry, "
                "years of commercial driving, vehicle types and loads, and "
                "an honest statement of any incident with what happened "
                "afterwards. Volunteering an incident is a good sign; the "
                "licence must be checked against the document, not the "
                "answer.",
            "marking_guide":
                "5 = specific, consistent, volunteers any incident. 3 = "
                "clear but thin on detail. 1 = vague about dates or vehicles "
                "or evasive about incidents. 0 = no valid licence. ALWAYS "
                "sight the physical licence; do not score this question on "
                "the spoken answer alone.",
            "max_marks": 5,
        },
        {
            "competency": "Judgement on the road",
            "prompt": "You are two hours into a delivery and the vehicle "
                      "starts making a noise you do not recognise. What do "
                      "you do?",
            "model_answer":
                "Stops safely and assesses rather than pressing on; informs "
                "the office; does not authorise repairs on the company's "
                "behalf without approval; keeps the goods secure and within "
                "their storage conditions while stopped; and documents it.",
            "marking_guide":
                "5 = stops safely, reports, protects the goods, and does not "
                "commit the company to spending. 3 = stops and reports. 1 = "
                "would continue to finish the delivery. 0 = would decide "
                "and spend alone.",
            "max_marks": 5,
        },
        {
            "competency": "Customer face",
            "prompt": "You are the only person from this company a customer "
                      "will meet today. A customer is angry about a late "
                      "delivery. What do you say and do?",
            "model_answer":
                "Listens, does not argue or blame colleagues, apologises for "
                "the delay without inventing a cause or promising anything "
                "they cannot deliver, takes the complaint down accurately, "
                "and passes it on the same day.",
            "marking_guide":
                "5 = calm, no blame, no invented explanation, no promise, "
                "and reports it. 3 = calm and apologetic. 1 = argues, or "
                "blames the office or production. 0 = would leave the goods "
                "and go.",
            "max_marks": 5,
        },
    ],

    "sales_representative": [
        {
            "competency": "Selling",
            "prompt": "Sell us one of our products. Assume we are a hospital "
                      "matron who already buys a competitor's dressing.",
            "model_answer":
                "Asks questions before pitching -- what they use now, what "
                "problem they have with it, who decides, what their budget "
                "cycle is. Then speaks to that problem, stays inside "
                "approved claims, and asks for a specific next step. Does "
                "not recite features or attack the competitor.",
            "marking_guide":
                "5 = asks first, addresses the stated problem, no "
                "unsupported claim, closes on a concrete next step. 4 = good "
                "pitch, weak close. 3 = features without discovery. 2 = "
                "attacks the competitor or discounts immediately. 1 = makes "
                "a clinical claim we cannot support -- cap the mark here "
                "whatever else was good. 0 = no answer.",
            "max_marks": 5,
        },
        {
            "competency": "Territory discipline",
            "prompt": "How would you plan a week covering a territory you do "
                      "not know, and how would we know at the end of it what "
                      "you actually achieved?",
            "model_answer":
                "Builds a list of prospects before travelling, clusters "
                "visits geographically, books appointments rather than "
                "driving hopefully, keeps a daily record of who was seen and "
                "what was agreed, and reports outcomes -- orders, enquiries, "
                "next steps -- not activity alone.",
            "marking_guide":
                "5 = plans before travelling, clusters, books, and reports "
                "outcomes rather than mileage. 3 = sensible plan, vague "
                "reporting. 1 = would 'go and see who is around'. 0 = no "
                "plan.",
            "max_marks": 5,
        },
        {
            "competency": "Money",
            "prompt": "A good customer asks you to hold their cheque for two "
                      "weeks before banking it, as a favour. What do you do?",
            "model_answer":
                "Declines to hold it privately. Explains that payment terms "
                "are a company decision, offers to take a formal request for "
                "extended terms to the office, and banks what is received "
                "when policy requires. Recognises that an informal "
                "arrangement held by one person is how receivables go wrong.",
            "marking_guide":
                "5 = declines, routes it formally, explains why. 3 = "
                "declines without offering a route. 2 = would ask the "
                "accountant and do as told. 1 = would hold it and tell "
                "someone. 0 = would hold it quietly.",
            "max_marks": 5,
        },
    ],

    "marketing_officer": [
        {
            "competency": "Claims discipline",
            "prompt": "Management wants a campaign saying our product is "
                      "'the best wound dressing in Nigeria'. How do you "
                      "respond?",
            "model_answer":
                "Explains that a superiority claim needs evidence and may "
                "breach advertising rules for a regulated product; proposes "
                "what CAN be said and supported; and offers an alternative "
                "that is both compliant and persuasive, rather than simply "
                "refusing.",
            "marking_guide":
                "5 = identifies the substantiation problem, names the "
                "regulatory exposure, and offers a workable alternative. "
                "4 = raises the problem. 2 = would soften the wording only. "
                "1 = would run it as instructed. 0 = sees no issue.",
            "max_marks": 5,
        },
        {
            "competency": "Planning and measurement",
            "prompt": "You are given a modest budget to raise awareness "
                      "among clinics in the South East. What would you do, "
                      "and how would you tell whether it worked?",
            "model_answer":
                "A specific plan with an audience, a channel, a message and "
                "a cost; a baseline taken before spending; and measures tied "
                "to outcomes -- enquiries, trial orders, repeat orders -- "
                "with an honest statement of what cannot be attributed.",
            "marking_guide":
                "5 = specific plan, baseline before spend, outcome measures, "
                "and names what will not be measurable. 4 = plan plus "
                "measures. 3 = plan only. 1 = activity list with no "
                "measurement. 0 = no answer.",
            "max_marks": 5,
        },
        {
            "competency": "Field reality",
            "prompt": "At an outreach, someone asks you for medical advice "
                      "about their own wound. What do you do?",
            "model_answer":
                "Does not give clinical advice. Refers them to the clinical "
                "staff present or to a health facility, stays within product "
                "information, and treats their information as confidential "
                "under the Nigeria Data Protection Act if anything is "
                "recorded.",
            "marking_guide":
                "5 = refuses to advise, refers to a clinician, and raises "
                "the privacy point unprompted. 4 = refuses and refers. 2 = "
                "would give general advice. 1 = would recommend a product "
                "for their condition. 0 = would advise on treatment.",
            "max_marks": 5,
        },
    ],

    "accountant": [
        {
            "competency": "Technical",
            "prompt": "Walk us through how a sale of our product on 30 days' "
                      "credit flows through the books, from the invoice to "
                      "the bank, including VAT and the stock.",
            "model_answer":
                "Invoice: debit receivables, credit sales and credit VAT "
                "payable. Cost of sale: debit cost of sales, credit "
                "inventory. Payment: debit bank, credit receivables. VAT "
                "remitted separately to the FIRS. A good answer keeps the "
                "revenue, the VAT and the stock movement distinct.",
            "marking_guide":
                "5 = all three stages correct with VAT separated and the "
                "stock entry included. 4 = invoice and payment correct, "
                "stock missed. 3 = correct direction, confuses VAT. 1 = "
                "debits and credits reversed. 0 = cannot attempt it.",
            "max_marks": 5,
        },
        {
            "competency": "Independence",
            "prompt": "You are asked to post an expense with no supporting "
                      "document, by someone senior to you. What do you do?",
            "model_answer":
                "Does not post it unsupported. Asks what the expense was and "
                "for any evidence, offers to hold it in a suspense or "
                "pending account, puts the request and the refusal in "
                "writing, and escalates to the MD or the auditor if pressed. "
                "Understands that the person who posts it is the person who "
                "will be asked about it.",
            "marking_guide":
                "5 = refuses, offers a legitimate holding treatment, "
                "documents the request, knows the escalation route. 4 = "
                "refuses and escalates. 2 = would post it and flag it. 1 = "
                "would post it as instructed. 0 = sees no problem.",
            "max_marks": 5,
        },
        {
            "competency": "Management information",
            "prompt": "The MD asks whether the company made money last "
                      "month. The records are not fully closed. What do you "
                      "say?",
            "model_answer":
                "Gives a figure with its basis and its gaps stated -- what "
                "is in, what is not, and which way the missing items would "
                "move it -- rather than a confident number or a refusal to "
                "answer. Says when the closed figure will be ready.",
            "marking_guide":
                "5 = answers with the number, the basis, the gaps and a "
                "date. 4 = answers with caveats. 2 = refuses until closed. "
                "1 = gives a confident figure with no caveat. 0 = no "
                "answer. An estimate presented as fact is the failure mode "
                "this question is looking for.",
            "max_marks": 5,
        },
    ],

    "nurse_clinical": [
        {
            "competency": "Clinical assessment",
            "prompt": "Describe how you would assess a chronic leg wound you "
                      "are seeing for the first time.",
            "model_answer":
                "Takes a history including duration, cause, diabetes and "
                "vascular status; examines site, size, depth, wound bed, "
                "exudate, odour, surrounding skin and pain; considers "
                "infection and the patient's nutrition and mobility; records "
                "findings and a plan; and escalates what is beyond their "
                "scope.",
            "marking_guide":
                "5 = history plus structured examination plus escalation "
                "awareness plus documentation. 4 = structured but misses "
                "escalation or history. 3 = examines the wound only. 1 = "
                "goes straight to a dressing choice. 0 = no structure.",
            "max_marks": 5,
        },
        {
            "competency": "Scope and safety",
            "prompt": "A patient's wound is deteriorating and you believe "
                      "they need a doctor, but they refuse to go and ask you "
                      "to keep treating them. What do you do?",
            "model_answer":
                "Explains the risk clearly and without pressure, documents "
                "the advice given and the refusal, provides what care is "
                "within their scope, arranges review, involves the "
                "supervising clinician, and respects the patient's decision "
                "while leaving the door open.",
            "marking_guide":
                "5 = explains, documents the refusal, escalates to a "
                "clinician, and continues safe care within scope. 4 = most "
                "of that. 2 = would simply continue treating. 1 = would "
                "treat beyond their scope. 0 = would discharge them or "
                "refuse further care.",
            "max_marks": 5,
        },
        {
            "competency": "Representing the company",
            "prompt": "In this role you would sometimes support our products "
                      "in the field. How would you handle the point where "
                      "clinical judgement and a sales interest meet?",
            "model_answer":
                "States plainly that the clinical interest of the patient "
                "comes first; will not recommend a product that is not "
                "appropriate; distinguishes product information from "
                "clinical advice; and would say so if asked to do otherwise. "
                "Recognising that the tension exists is itself the mark of a "
                "good answer.",
            "marking_guide":
                "5 = names the conflict openly and puts the patient first "
                "with a concrete example. 4 = puts the patient first. 2 = "
                "sees no tension. 1 = would recommend the company product "
                "regardless. 0 = no answer.",
            "max_marks": 5,
        },
    ],

    "admin_officer": [
        {
            "competency": "Organisation",
            "prompt": "You arrive to find eleven things waiting and all of "
                      "them described as urgent. How do you decide the "
                      "order?",
            "model_answer":
                "Separates genuine deadlines from loud requests; identifies "
                "what blocks other people or carries a statutory or customer "
                "deadline; does the quick blocking items first; tells the "
                "people whose items will wait, with a time; and asks a "
                "manager to arbitrate where two genuinely conflict rather "
                "than guessing.",
            "marking_guide":
                "5 = a stated basis for ordering, communicates the wait, and "
                "escalates real conflicts. 4 = prioritises sensibly. 3 = "
                "works through them in some order. 1 = would do them as "
                "they arrived, or whoever shouts loudest. 0 = no answer.",
            "max_marks": 5,
        },
        {
            "competency": "Discretion",
            "prompt": "Handling staff files you learn something personal "
                      "about a colleague. A friend at work asks you about "
                      "it. What do you do?",
            "model_answer":
                "Does not confirm, deny or hint. Says it is not something "
                "they can discuss. Understands that in a small company "
                "discretion is the whole job, and that acknowledging the "
                "existence of information is already a disclosure.",
            "marking_guide":
                "5 = refuses to engage at all and understands that even "
                "hinting is a disclosure. 4 = refuses. 2 = would give a "
                "general answer. 1 = would share with someone they trust. "
                "0 = sees no problem.",
            "max_marks": 5,
        },
        {
            "competency": "Written work",
            "prompt": "Draft, out loud, the opening of a letter to a "
                      "customer whose delivery we got wrong.",
            "model_answer":
                "Addresses them properly, states the matter plainly in the "
                "first line, acknowledges the error without excuse or "
                "over-apology, says what is being done and by when, and "
                "gives a named contact. No blame, no padding, no promises "
                "the company has not made.",
            "marking_guide":
                "5 = plain, specific, owns the error, commits to a dated "
                "action, names a contact. 4 = clear and courteous. 3 = "
                "correct form, vague content. 1 = defensive, or makes a "
                "commitment they have no authority to make. 0 = cannot "
                "attempt it.",
            "max_marks": 5,
        },
    ],

    "support_services": [
        {
            "competency": "Understanding why",
            "prompt": "Why does it matter how the production area is cleaned "
                      "in a company that makes wound-care products?",
            "model_answer":
                "Connects the cleaning to the patient: what is made here "
                "goes onto an open wound, so dirt or organisms left behind "
                "can reach someone who is already injured. Mentions "
                "separate materials for separate areas and following the "
                "stated method rather than improvising.",
            "marking_guide":
                "5 = makes the connection to the patient unprompted and "
                "mentions method or separation. 4 = understands "
                "contamination. 3 = 'to keep it clean and tidy'. 1 = no "
                "understanding of why. 0 = no answer. Simple language "
                "expressing the right idea should score full marks.",
            "max_marks": 5,
        },
        {
            "competency": "Reliability and trust",
            "prompt": "This work means being in the building when few others "
                      "are, with access to offices and stores. Why should we "
                      "trust you with that?",
            "model_answer":
                "Points to a verifiable record -- time in a previous "
                "position of similar trust, referees who can be called, a "
                "concrete example of handling something valuable or "
                "confidential correctly. Offers verification rather than "
                "asking to be believed.",
            "marking_guide":
                "5 = concrete example plus contactable referees offered "
                "unprompted. 4 = concrete example. 3 = general assurances "
                "with a work history. 1 = assurances only. 0 = evasive "
                "about previous positions. ALWAYS take up the references for "
                "this role.",
            "max_marks": 5,
        },
        {
            "competency": "Safety awareness",
            "prompt": "Tell us about a time you noticed something unsafe at "
                      "work. What did you do?",
            "model_answer":
                "A specific incident; acted at once to make it safe or warn "
                "people; reported it to someone who could fix it; and "
                "followed up. The point is whether this person acts rather "
                "than walks past.",
            "marking_guide":
                "5 = specific incident, acted immediately, reported, "
                "followed up. 3 = reported it. 2 = noticed but did nothing. "
                "1 = generic answer with no incident. 0 = sees nothing to "
                "report.",
            "max_marks": 5,
        },
    ],

    "it_officer": [
        {
            "competency": "Technical judgement",
            "prompt": "The ERP is down and staff cannot invoice. Take us "
                      "through your first thirty minutes.",
            "model_answer":
                "Establishes the scope -- everyone or one person, whole app "
                "or one screen; checks the obvious layers in order (network, "
                "server, service, database, disk, logs); communicates an "
                "early holding message to users and a manual fallback so "
                "work can continue; fixes the cause rather than rebooting "
                "blindly; and writes up what happened afterwards.",
            "marking_guide":
                "5 = scopes first, works layer by layer, communicates, "
                "offers a fallback, and writes it up. 4 = diagnoses "
                "methodically. 3 = would restart things and see. 1 = no "
                "method. 0 = no answer. Mentioning the users unprompted is "
                "worth a mark on its own.",
            "max_marks": 5,
        },
        {
            "competency": "Security",
            "prompt": "How would you convince staff who share one login and "
                      "write passwords on a note to change their habits?",
            "model_answer":
                "Explains the consequence in terms they care about -- "
                "nothing in the system can be attributed to a person, so "
                "anyone can be blamed for anything; removes the reason for "
                "the workaround (too many logins, slow screens, forgotten "
                "resets) rather than only forbidding it; and makes the "
                "secure path the easy one.",
            "marking_guide":
                "5 = explains the attribution consequence AND removes the "
                "cause of the workaround. 4 = explains well. 3 = would "
                "enforce a policy. 1 = would just forbid it. 0 = sees no "
                "problem.",
            "max_marks": 5,
        },
        {
            "competency": "Data responsibility",
            "prompt": "You are asked to export a list of customers and their "
                      "phone numbers to a personal laptop for a weekend "
                      "project. What do you do?",
            "model_answer":
                "Does not do it. Explains the data protection exposure under "
                "the Nigeria Data Protection Act and the practical risk of "
                "personal devices; offers a controlled alternative -- work "
                "on company equipment, an anonymised extract, or access "
                "within the system; and records the request.",
            "marking_guide":
                "5 = refuses, names the legal and practical exposure, offers "
                "a controlled alternative. 4 = refuses with a reason. 2 = "
                "would do it with permission from a manager. 1 = would do "
                "it. 0 = sees no problem.",
            "max_marks": 5,
        },
    ],

    "intern_nysc": [
        {
            "competency": "Learning attitude",
            "prompt": "What do you most want to learn here, and how will you "
                      "know at the end of your service year whether you got "
                      "it?",
            "model_answer":
                "Names something specific and plausible for this company, "
                "and a way to tell -- work they will have done, a skill they "
                "will be able to demonstrate, a logbook or a supervisor's "
                "assessment. Not simply 'experience'.",
            "marking_guide":
                "5 = specific learning goal with a way to check it. 3 = "
                "specific goal, no check. 2 = 'to gain experience'. 1 = only "
                "wants the placement signed. 0 = no answer.",
            "max_marks": 5,
        },
        {
            "competency": "Initiative within limits",
            "prompt": "You spot something you think is being done "
                      "inefficiently, but you are new and junior. What do "
                      "you do?",
            "model_answer":
                "Watches long enough to understand why it is done that way, "
                "asks rather than announces, raises it with their supervisor "
                "as a question, and accepts an explanation if there is a "
                "good reason. Neither stays silent nor overrides anyone.",
            "marking_guide":
                "5 = understands first, asks rather than tells, and accepts "
                "a reason. 4 = raises it appropriately. 2 = would stay "
                "silent. 1 = would change it themselves. 0 = no answer.",
            "max_marks": 5,
        },
        {
            "competency": "Reliability",
            "prompt": "What would your last supervisor or lecturer say about "
                      "your reliability, and who can we call?",
            "model_answer":
                "A frank self-assessment with a named, contactable referee "
                "offered without hesitation, and an honest word about where "
                "they need to improve.",
            "marking_guide":
                "5 = frank, names a referee unprompted, names a real "
                "weakness. 3 = positive with a referee. 2 = positive, "
                "hesitant about referees. 1 = no referee available and no "
                "explanation. 0 = evasive.",
            "max_marks": 5,
        },
    ],
}


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------

def mcq_for(category: str) -> list[dict]:
    """The multiple-choice pool for a staff category: core plus specific."""
    return list(CORE_MCQ) + list(CATEGORY_MCQ.get(category) or [])


def oral_for(category: str) -> list[dict]:
    """The oral pool for a staff category: core plus specific."""
    return list(CORE_ORAL) + list(CATEGORY_ORAL.get(category) or [])


def coverage() -> dict:
    """How many questions exist per category. The desk shows this so nobody
    generates a bank for a category the library barely covers and then
    wonders why the paper is thin."""
    out = {}
    for key in set(CATEGORY_MCQ) | set(CATEGORY_ORAL):
        out[key] = {
            "mcq": len(CORE_MCQ) + len(CATEGORY_MCQ.get(key) or []),
            "oral": len(CORE_ORAL) + len(CATEGORY_ORAL.get(key) or []),
            "mcq_specific": len(CATEGORY_MCQ.get(key) or []),
            "oral_specific": len(CATEGORY_ORAL.get(key) or []),
        }
    return out
