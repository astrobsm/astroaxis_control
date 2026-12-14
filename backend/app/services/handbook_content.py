"""The staff handbook: the text itself, and the questions it is examined on.

READ THIS BEFORE THE HANDBOOK IS USED ON ANYBODY
================================================
This is a DRAFT handbook written for Bonnesante Medicals by the
application. It is company policy, not legal advice, and no lawyer has
seen it.

Every section is seeded with status 'draft'. A pack cannot be issued to a
new employee until somebody with authority activates the sections, and the
activation is recorded against a named person. That gate is deliberate: a
handbook a new employee signs is the document the company will be held to,
and it should not reach them because a migration ran.

WHAT NEEDS A DECISION BEFORE YOU ACTIVATE
-----------------------------------------
Section HB-18 lists every figure in the handbook that is the company's own
choice rather than a statutory floor -- leave days, notice periods,
probation length, allowances. The text states the statutory minimum where
one exists and names the Act it comes from. Where the company's own figure
is more generous, management must set it and HB-18 is where to write it
down.

WHERE THE LAW IS NAMED
----------------------
References to the Labour Act, the Pension Reform Act 2014, the Employees'
Compensation Act 2010, the National Housing Fund Act and the Nigeria Data
Protection Act 2023 describe the framework the company works within. They
are stated as the floor, never as the whole of the obligation, and the
handbook says in two places that where it conflicts with Nigerian law or
with a signed contract, the law and the contract govern. Have the company's
adviser confirm the specifics before this is relied on in a dispute.

SHAPES
A section:
    {"code", "title", "category", "seq", "summary", "body",
     "required_reading": bool}

An exam question (policy_mcq, scored exactly like a written test):
    {"code": <section code>, "competency", "prompt", "options",
     "correct_option", "max_marks"}
"""

from __future__ import annotations

from typing import Optional


HANDBOOK_VERSION = "1.0"

SECTIONS: list[dict] = [

    {
        "code": "HB-01",
        "title": "Welcome, and how this handbook works",
        "category": "introduction",
        "seq": 1,
        "summary": "What the handbook is, what it is not, and the fact that "
                   "the contract and Nigerian law come first.",
        "body": """
Welcome to Bonnesante Medicals.

We manufacture wound-care products -- Hera Gel, Wound Clex and WoundCare
Honey Gauze among them -- in Enugu, for hospitals, clinics, pharmacies and
patients across Nigeria. What leaves this building is applied to broken
skin. That single fact is behind almost every rule in this handbook, and it
is the reason we ask more of our staff than a general trading company would.

WHAT THIS HANDBOOK IS
It is the company's statement of how we work: what we expect of you, what
you can expect of us, and what happens when either side falls short. It
applies to every member of staff -- permanent, contract, intern, NYSC and
locum -- unless a section says otherwise.

WHAT THIS HANDBOOK IS NOT
It is not your contract of employment. Your position, your pay, your notice
period and your specific entitlements are in the contract and the schedule
attached to it. Where this handbook and your contract differ, your contract
governs. Where this handbook and Nigerian law differ, the law governs.

It is also not a complete list of rules. No handbook can anticipate
everything. Where this document is silent, the standard is the one a
reasonable person would apply: act in the company's legitimate interests,
be honest, keep people safe, and ask when you are not sure.

CHANGES
We may revise this handbook. Any revision is issued as a new version,
dated, and you will be asked to read and acknowledge the parts that
changed. A change that reduces a contractual entitlement requires your
agreement; a change to a procedure does not, but we will tell you about it.

QUESTIONS
Ask your line manager first. If the question is about pay, leave, your
record or this handbook itself, ask Human Resources. No question about
these rules is a foolish one, and asking is always better than guessing.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-02",
        "title": "Our standards, and what we ask of you",
        "category": "conduct",
        "seq": 2,
        "summary": "The five commitments every member of staff makes, and "
                   "why the product is the reason for them.",
        "body": """
Everything we make goes onto a wound. A patient cannot inspect it, cannot
test it and has no way of knowing whether the person who made it was
careful. They rely entirely on us. That is the standard this company is
built on, and it does not vary with how busy we are.

We ask every member of staff for five things.

1. HONESTY IN RECORDS
Write down what happened, when it happened, and sign only for what you
personally did or verified. A record that says a check was done when it was
not is not paperwork -- it is a false statement about a product that is
going to a patient. We treat falsifying a record, or signing for somebody
else's work, as gross misconduct.

2. BAD NEWS TRAVELS UPWARD
If you make a mistake, find a mistake, break something, or see something
unsafe, say so at once. Nobody in this company is disciplined for reporting
their own honest error promptly. People are disciplined for hiding one.

3. CARE FOR THE PRODUCT AND THE PREMISES
Follow the hygiene, gowning, cleaning and storage rules in your area
whether or not anybody is watching, and whether or not you can see the
point. If you cannot see the point, ask -- there is one.

4. RESPECT FOR THE PEOPLE AROUND YOU
Colleagues, customers, visitors, drivers, patients. Courtesy is not
optional and neither is restraint when you are frustrated.

5. CONFIDENTIALITY
What you learn here about our products, our processes, our customers, our
prices and your colleagues stays here, during your employment and after it
ends.

WHAT YOU CAN EXPECT OF US
Pay on time. Safe premises and the equipment to work safely. Training
before you are held responsible for a task. A hearing before you are
disciplined. A written reason for any decision that affects your
employment. Your personal information kept private. And managers who are
held to this handbook exactly as you are.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-03",
        "title": "Recruitment and appointment",
        "category": "employment",
        "seq": 3,
        "summary": "How we select, what we verify, and the fact that we "
                   "never charge for a job.",
        "body": """
WE NEVER CHARGE FOR A JOB
Bonnesante Medicals does not charge any fee at any stage of recruitment --
not to apply, not to sit a test, not to be interviewed, and not to be
offered a position. Any member of staff who solicits or accepts money from
a candidate commits gross misconduct and will be dismissed. If anybody asks
a candidate for money in our name, we want to be told.

HOW WE SELECT
Vacancies are advertised with the category of staff required, the position,
the requirements and an application link. Selection is on merit against
criteria written down before the vacancy opens. Candidates are screened
against those criteria, may sit a written test, and are interviewed by a
panel that scores against a marking guide prepared in advance.

Relationship to a member of staff or to a director neither helps nor harms
an application, but it must be disclosed. A member of staff involved in
selecting a relative, a partner or a close friend must declare it and step
out of the decision.

WHAT WE VERIFY
An offer is conditional until we have verified the qualifications and work
history stated in the application, taken up references, and completed our
pre-employment requirements. Bring the originals of your certificates on
your first day.

A material false statement in an application -- an invented qualification,
a concealed dismissal, a fabricated employer -- is a ground for withdrawing
an offer, and for dismissal if it comes to light after you have started. We
would far rather see a gap in a record honestly explained than a gap filled
in.

BEFORE YOU RESUME
Every new employee must, before their first day:
  (a) read this handbook;
  (b) pass the handbook assessment; and
  (c) sign the acknowledgement electronically.
You will be sent a link that carries all three, together with your training
memorandum. If you cannot complete it in time, tell us -- a resumption date
can be moved; an untrained first shift cannot be undone.

APPOINTMENT
Your appointment is confirmed by a written contract of employment stating
your position, remuneration, place of work, hours, notice period and
probation. Nothing said in an interview varies the contract. If the
contract does not say what you were told, ask before you sign it.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-04",
        "title": "Probation and confirmation",
        "category": "employment",
        "seq": 4,
        "summary": "What probation is for, how it is reviewed, and the fact "
                   "that it cannot drift on indefinitely.",
        "body": """
Every appointment begins with a probationary period stated in your
contract. Three months is our usual period; it may be longer for senior or
technical positions. The period that applies to you is the one in your
contract, not the one in this paragraph.

WHAT PROBATION IS FOR
It is a trial on both sides. We are deciding whether you can do the work to
our standard; you are deciding whether this is the right company for you.
It is not a cheaper grade of employment: your pay, your leave accrual, your
safety and your right to be treated fairly are the same as anybody else's.

HOW IT IS REVIEWED
Your line manager will meet you at the halfway point and again before the
end of the period, and will write down what is going well and what must
improve. If something is not good enough, you will be told during the
period and given a real chance to put it right -- not at the end, as a
surprise.

Probation may be extended once, for a stated period and for stated reasons,
in writing. It cannot be extended indefinitely. If the period passes with
no decision recorded, you are confirmed.

CONFIRMATION
Confirmation is in writing. It does not change your contract unless the
letter says so.

ENDING EMPLOYMENT DURING PROBATION
Either side may end the employment during probation on the shorter notice
stated in the contract. We will still tell you the reason in writing, and
you may still raise a grievance about how the decision was reached. A
shorter notice period is not a licence to treat somebody badly.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-05",
        "title": "Hours, attendance and punctuality",
        "category": "employment",
        "seq": 5,
        "summary": "Working hours, clocking, lateness, absence and what to "
                   "do when you cannot come in.",
        "body": """
WORKING HOURS
Normal hours are Monday to Friday as stated in your contract, with
Saturdays worked by roster in production, logistics and for community
outreaches. Your department's roster is published in advance and you will
be told of a change as early as we can.

CLOCKING IN AND OUT
Record your own arrival and departure using your own staff code, at the
time you arrive and the time you leave. Clocking in for somebody else, or
asking somebody to clock in for you, is dishonesty about pay and is treated
as gross misconduct. If the system is down, report your time to your
supervisor and it will be recorded manually.

PUNCTUALITY
Be ready to start at your start time, not arriving at it. Production,
despatch and deliveries all depend on a line being staffed when it is
scheduled to run.

IF YOU WILL BE LATE OR ABSENT
Tell your line manager as early as you know -- by call or message, before
your start time where that is at all possible -- and say when you expect to
arrive. Telling a colleague is not telling the company. On your return,
confirm it in writing so it can be recorded correctly.

Absence of more than two consecutive days for illness needs a medical
certificate from a registered practitioner.

UNAUTHORISED ABSENCE
Absence without permission and without contact is a disciplinary matter.
Absence without contact for a continuous period stated in your contract may
be treated as abandonment of employment, after we have made reasonable
efforts to reach you and the person you gave as your emergency contact.

OVERTIME
Overtime is worked only when authorised in advance by a manager with
authority to approve it. Hours worked without that authorisation cannot be
paid, because there is no record of who approved them or why. Where
overtime is authorised, it is recorded and paid at the rate in your
contract.

LEAVING THE PREMISES
During working hours, tell your supervisor before you leave the premises,
whatever the reason. If something happened to you we would need to know
where you had gone.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-06",
        "title": "Remuneration, deductions and statutory contributions",
        "category": "pay",
        "seq": 6,
        "summary": "When you are paid, what is deducted, what is remitted "
                   "on your behalf, and what to do about an error.",
        "body": """
HOW AND WHEN YOU ARE PAID
Salaries are paid monthly by bank transfer into an account in your own
name, on the date stated in your contract. We do not pay salaries in cash
and we do not pay into somebody else's account.

YOUR PAYSLIP
You are entitled to a payslip for every payment, showing gross pay, each
deduction and the net amount. Read it. If something looks wrong, raise it
with Human Resources or Finance within a reasonable time -- an error found
this month is easy to correct; one found a year later is not.

STATUTORY DEDUCTIONS AND CONTRIBUTIONS
The company deducts from your pay and remits on your behalf the
contributions required by Nigerian law. These include, where they apply to
you:

  - PAYE income tax, deducted and remitted to the relevant State Internal
    Revenue Service;
  - your pension contribution under the Pension Reform Act 2014, remitted
    to your chosen Pension Fund Administrator together with the employer's
    own contribution;
  - National Housing Fund contributions where the National Housing Fund Act
    applies to your earnings.

The company separately pays the employer contributions required of it,
including its pension contribution and its contribution under the
Employees' Compensation Act 2010, which covers staff for injury arising
from work.

The rates applying to you are the statutory rates in force, and the figures
on your payslip are the figures remitted. If you want to know the basis of
a deduction, ask Finance and you will be shown it.

OTHER DEDUCTIONS
We make no other deduction from your pay without either your written
authority or a legal obligation to do so. Specifically, we do not fine
staff, and we do not deduct the cost of a mistake from a salary. Where
company property is lost or damaged through serious negligence or
dishonesty, that is a disciplinary matter and, if recovery is appropriate,
it is agreed in writing with you or pursued properly -- not taken off a
payslip.

SALARY IS CONFIDENTIAL
Your remuneration is between you, your manager and Human Resources. We ask
you not to discuss your pay with colleagues, and we do not disclose yours to
them. This protects you as much as us.

PAY REVIEW
Pay is reviewed at the company's discretion in the light of performance,
the company's position and the market. A review is not a guarantee of an
increase.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-07",
        "title": "Leave and time off",
        "category": "leave",
        "seq": 7,
        "summary": "Annual, sick, maternity, paternity, compassionate and "
                   "public holidays, and how to apply.",
        "body": """
Your specific entitlements are in your contract. This section explains the
kinds of leave and how to apply. Where a figure here is lower than your
contract, your contract governs; where it is lower than the law, the law
governs.

ANNUAL LEAVE
You earn paid annual leave after twelve months of continuous service. The
Labour Act sets a floor of six working days; the company's own entitlement
is stated in your contract and is more generous than the floor for most
positions.

Apply in advance, through your line manager, using the company's leave
form. Leave must be approved before you book travel. Approval balances your
plans against cover in your department: two people from the same production
line cannot normally be away in the same week.

Carry-over of unused leave into the next year is by exception and needs
written approval. We would rather you took your leave.

PUBLIC HOLIDAYS
You are entitled to the public holidays declared by the Federal Government.
Where a holiday falls on a day you were rostered and the business must
operate -- a despatch deadline, a scheduled outreach -- you will be given a
day in lieu or paid at the rate in your contract.

SICK LEAVE
Paid sick leave is available in accordance with your contract and the
Labour Act. Report sickness as set out in HB-05. Absence beyond two
consecutive days needs a medical certificate.

MATERNITY LEAVE
Female employees are entitled to maternity leave of at least the twelve
weeks provided by the Labour Act, on the terms in the contract, with
medical certification of the expected date. We also accommodate reasonable
arrangements for nursing mothers on return, agreed with the line manager.

PATERNITY LEAVE
The company grants paid paternity leave on the birth of a child, for the
period stated in your contract.

COMPASSIONATE LEAVE
Paid leave is granted on the death of a close relative, and in other
serious family emergencies, for the period stated in your contract.
Discretion sits with Human Resources, who will exercise it humanely.

EXAMINATION AND STUDY LEAVE
Where you are studying for a qualification relevant to your work, time off
for examinations may be granted on application. This is at the company's
discretion and depends on cover.

UNPAID LEAVE
Unpaid leave may be granted by exception, in writing, where the reason is
good and cover is possible.

LEAVE IS NOT A RIGHT TO BE ABSENT ON DEMAND
Except in a genuine emergency, taking leave that has not been approved is
unauthorised absence and is a disciplinary matter.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-08",
        "title": "Health, safety and hygiene",
        "category": "safety",
        "seq": 8,
        "summary": "Your duties and the company's, what to report, and the "
                   "right to stop unsafe work.",
        "body": """
THE COMPANY'S DUTIES
We will provide safe premises, safe equipment, the protective equipment
your work requires at our cost, training before you are asked to do a
hazardous task, clean welfare facilities, first-aid provision, and a clear
emergency procedure. Staff are covered for injury arising from work under
the Employees' Compensation Act 2010.

YOUR DUTIES
  - Use the protective equipment provided, properly, every time.
  - Follow the safe method you were trained in. Do not improvise with
    machinery.
  - Do not operate equipment you have not been trained and cleared to use.
  - Keep your area clean and walkways clear.
  - Know where the fire points, exits, muster point and first-aid box are
    before you need them.
  - Report every hazard, every near miss and every injury, however minor,
    on the day it happens.

YOU MAY STOP UNSAFE WORK
If you genuinely believe a task is unsafe, you may stop and raise it with
your supervisor, and if necessary above them, without fear of any
consequence. We would far rather lose an hour of production than have
somebody hurt. Refusing a task you simply dislike is a different matter and
is dealt with under HB-16.

HYGIENE
Because our products touch wounds:
  - Change into company clothing and footwear before entering production.
  - Wash and sanitise your hands as the procedure for your area requires.
  - Report any open cut, skin infection, diarrhoea, vomiting or infectious
    illness to your supervisor BEFORE entering a production or packing
    area. You will not lose pay for being honest about this; you will be
    moved to other work.
  - No eating, drinking, chewing or smoking in production, packing or
    storage areas.
  - No jewellery, nail polish or false nails where the procedure for your
    area prohibits them.

ALCOHOL AND DRUGS
Nobody may work, drive a company vehicle or enter a production area while
under the influence of alcohol or of any substance that impairs judgement.
This includes prescribed medication that causes drowsiness -- tell your
supervisor and you will be given suitable work.

EMERGENCIES
On the fire alarm, stop, make your area safe if you can do so in seconds,
and leave by the nearest exit to the muster point. Do not go back for
belongings. Report to the person taking the roll so we know you are out.

VISITORS AND CONTRACTORS
Anybody who is not staff is signed in, told what they need to know, and
escorted. If you are hosting a visitor, you are responsible for them.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-09",
        "title": "Product quality and regulatory responsibility",
        "category": "quality",
        "seq": 9,
        "summary": "Records, deviations, traceability, complaints, adverse "
                   "events and what we may claim about our products.",
        "body": """
This company's licence to operate rests on being able to show what we made,
how we made it, and where it went. That evidence is created by staff at the
moment of the work, or it does not exist.

RECORDS
Make the entry at the time the step is done, by the person who did it, in
ink, legibly. To correct an error, rule a single line through it, write the
correct entry beside it, and initial and date the change. Never use
correction fluid, never overwrite, never remove a page, and never complete
a record from memory at the end of a shift.

Sign only for what you did or personally verified. "Checked by" means a
second trained person actually looked.

DEVIATIONS
When something does not go to the written procedure -- a step runs long, a
reading is out of limit, a material is not what was expected -- record what
actually happened and report it as a deviation at once. Do not write down
what the record expected. Do not leave the box blank. A deviation honestly
reported is a normal part of manufacturing; a deviation concealed is
falsification.

LINE CLEARANCE AND LABELS
Confirm the line is clear of the previous product before a new batch
starts. Reconcile printed labels and destroy the surplus, recording both.
Labels carrying a batch number are never kept for the next batch.

TRACEABILITY
Record the batch number on every movement -- receipt, issue, transfer,
delivery and return. If a batch has to be recalled, those records are the
only way we can tell which hospital and which pharmacy received it. Stock
whose batch was never recorded cannot be traced, and we will not invent a
number for it.

QUARANTINE AND RELEASE
Stock that has not been released by the authorised quality person may not
be picked, sold, transferred or used. Quarantined, recalled, withdrawn and
expired stock is physically separated and labelled. Only the authorised
quality person releases a batch for sale -- not production, not sales, not
the store.

COMPLAINTS
Any member of staff may receive a complaint. Take it seriously whoever you
are: write down what the person said, the product, the batch number and how
to contact them, ask them to keep the item, and pass it to the person who
handles complaints the same day. Do not tell a customer the product is
fine; you do not yet know.

ADVERSE EVENTS
If anybody reports harm, or possible harm, to a patient in connection with
one of our products, stop use of the product concerned, attend to the
person, and report it the same day with the batch number. A reporting duty
to a regulator may arise and only a prompt, complete internal report makes
it possible to meet it.

WHAT WE MAY CLAIM
Say only what the approved product information says. Do not invent clinical
claims, do not repeat a claim because a customer made it, and refer clinical
questions to someone qualified. An unsupported claim about a medical product
is a regulatory matter, not a sales technique.

REGULATORY VISITS
Receive any regulatory officer courteously, record their identity at the
gate, and inform management immediately. Nobody enters a production area
unescorted. Answer truthfully and within what you actually know; if you do
not know, say so and refer them.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-10",
        "title": "Confidentiality, data protection and intellectual property",
        "category": "information",
        "seq": 10,
        "summary": "What is confidential, how personal data must be handled "
                   "under the NDPA 2023, and who owns what you create here.",
        "body": """
WHAT IS CONFIDENTIAL
Formulations, process parameters, batch and quality records, supplier terms,
price lists, customer and distributor lists, trading history, business
plans, draft products, staff pay and staff personal circumstances. If you
are unsure whether something is confidential, assume it is and ask.

This duty applies to family, to friends, to former colleagues, to WhatsApp
groups and to social media -- not only to competitors. It continues after
your employment ends.

Acknowledging that information exists can itself be a disclosure.
"I can't say" is always a sufficient answer.

PERSONAL DATA
We hold personal data about staff, customers, distributors and -- at
outreaches and in clinical support -- about patients. The Nigeria Data
Protection Act 2023 applies to all of it. In practice:

  - Collect only what you actually need for the task.
  - Tell people what you are collecting it for.
  - Use it only for that purpose.
  - Keep it secure: no customer lists on personal laptops, no patient
    details in a personal phone's gallery, no sharing by convenience.
  - Keep it no longer than it is needed.
  - Report any loss, theft or accidental disclosure to management
    immediately, the same day. A breach reported late is far worse than a
    breach reported at once.

PATIENT INFORMATION
At community outreaches we record counts, not identities, unless there is a
specific reason to record more. Where individual records are taken, they
are taken with the person's informed consent, kept separately, and seen
only by staff who need them for that purpose. Photographs of a patient or a
wound require explicit recorded consent that states what the image will be
used for.

COMPANY RECORDS AND YOUR OWN FILE
You may ask to see your own personnel file and to have an error in it
corrected. Staff files are held securely and seen only by those who need
them for their work.

INTELLECTUAL PROPERTY
Anything you create in the course of your employment -- formulations,
process improvements, documents, designs, drawings, software, training
material, photographs taken for the company -- belongs to Bonnesante
Medicals. You agree to do what is reasonably needed to confirm that
ownership. This does not touch things you create in your own time,
unconnected with the company's business.

ON LEAVING
Return every document, device, sample, key and record, and delete company
information from any personal device. You may not take copies of customer
lists, prices, formulations or records, in any form, for any reason.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-11",
        "title": "Conflict of interest, gifts and anti-bribery",
        "category": "integrity",
        "seq": 11,
        "summary": "Declaring an interest, what gifts may be accepted, and "
                   "the absolute prohibition on bribery and facilitation.",
        "body": """
DECLARE, DO NOT DECIDE
A conflict of interest is not misconduct. Failing to declare one is. Tell
Human Resources in writing if any of these applies to you:

  - you, or a close relative or partner, have an interest in a supplier,
    customer, distributor or competitor of the company;
  - you are involved in selecting, appraising, paying or disciplining a
    close relative, partner or close friend;
  - you hold other paid work or run a business that could affect your work
    here, compete with the company, or use its time, equipment or
    information;
  - you are offered a position, consultancy or shareholding by anybody we
    do business with.

Once declared, we will agree with you how it is managed -- usually by your
stepping out of the particular decision. Declaring costs you nothing.

GIFTS AND HOSPITALITY
A modest, openly given item of no real value -- a diary, a calendar, a
branded pen -- may be accepted and need not be reported.

Anything beyond that must be declined politely, and the offer reported to
your manager. Cash, or anything equivalent to cash, must always be declined
and always reported, whatever the amount and whatever the occasion.

Never accept anything at all from a party whose business with the company
you are in a position to influence at that moment -- a delivery you are
inspecting, a quotation you are evaluating, an assessment you are
conducting.

BRIBERY
The company prohibits bribery absolutely, in every direction. No member of
staff may give, offer, request or accept any payment, gift, favour or
advantage intended to influence a decision improperly -- by or to a
customer, a supplier, a distributor, a public official, a regulator or
anybody else. This applies whatever the local custom, whatever a
competitor is said to do, and whatever business is lost as a result. If
business can only be won that way, we do not want it.

FACILITATION PAYMENTS
Small payments demanded to speed up or permit a routine action are bribes.
Do not pay them. If you are being pressed for one -- at a checkpoint, a
gate, an office counter -- disengage, do not argue, and report it. Where
your personal safety is genuinely at risk, protect yourself first and
report it as soon as you can; nobody will be disciplined for that.

CHARGING FOR A JOB
Soliciting or accepting money from a job applicant is bribery and theft of
the company's reputation together. It is gross misconduct.

RAISING A CONCERN
If you suspect bribery, fraud, theft, falsification of records or a danger
to patients, report it to your manager, to Human Resources or directly to
the Managing Director. A concern raised honestly and in good faith will be
investigated, and nobody will be penalised for raising it -- even if it
turns out to be mistaken. Victimising somebody for raising a concern is
itself a disciplinary offence.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-12",
        "title": "Company property, IT, vehicles and social media",
        "category": "property",
        "seq": 12,
        "summary": "Looking after what you are given, using the company's "
                   "systems properly, and what you may not post.",
        "body": """
COMPANY PROPERTY
Equipment, tools, stock, phones, computers, uniforms, keys and vehicles are
provided for company work. Look after them, report damage or loss at once,
and return everything on leaving. Do not take company property off the
premises without authorisation, and do not use it for private purposes
beyond what is plainly reasonable.

Removing company property, including stock and offcuts, without
authorisation is theft, whatever its value.

IT AND SYSTEMS
  - Your login is yours alone. Do not share it and do not use anybody
    else's. Where two people share a login, nothing in the system can be
    attributed to a person -- which means any of them can be blamed for
    anything.
  - Choose a password you do not use elsewhere, and do not write it down
    where it can be seen.
  - Company systems may be monitored for security and compliance. Do not
    treat anything on them as private.
  - Do not install software on company equipment without ICT approval.
  - Do not export customer, staff or patient data to a personal device,
    account or drive.
  - If you receive an unexpected request to move money, change bank
    details, reset a password or send a file -- however convincing, and
    however senior the sender appears -- verify it through a channel you
    already know belongs to that person before acting.
  - Report a suspected security incident, lost device or opened phishing
    link immediately. We can usually contain it if we know within the hour.

VEHICLES
Only staff authorised in writing may drive a company vehicle, and only with
a current, valid licence for its class. Carry out and record the
pre-journey checks. Obey traffic law; fines arising from your own driving
offences are yours. Report any incident to the company immediately and do
not agree any settlement on the company's behalf. Never carry unauthorised
passengers or goods. Never drive after drinking or while impaired.

PHOTOGRAPHY
Do not photograph or film production areas, equipment, records, documents,
batches or patients without written permission. A picture of a process or a
record can disclose more than a conversation would.

SOCIAL MEDIA
What you post in your own name on your own account is your business, with
three exceptions. Do not post confidential company information. Do not post
anything that could be read as a claim about our products. Do not post
abuse of the company, a colleague, a customer or a patient, or anything that
identifies a patient. Where you can be identified as working here, make it
clear you speak for yourself.

If you are asked online about a complaint, a product problem or a regulatory
matter, do not answer it. Pass it to the person who handles complaints.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-13",
        "title": "Respect at work: harassment, discrimination and bullying",
        "category": "conduct",
        "seq": 13,
        "summary": "What is not tolerated, how to report it, and the "
                   "protection for anybody who does.",
        "body": """
Every member of staff is entitled to work here without being harassed,
bullied, humiliated or discriminated against. This is not a matter of
etiquette; it is a condition of employment, and it applies to managers
exactly as it applies to everybody else.

DISCRIMINATION
Appointment, pay, training, promotion, rostering and discipline are decided
on merit and on the requirements of the work. Decisions are not made on the
basis of sex, ethnic group, state of origin, religion, marital or family
status, pregnancy, disability or age. Where a disability affects how work is
done, we will discuss reasonable adjustments with you.

HARASSMENT
Unwanted conduct that violates a person's dignity or creates an
intimidating, hostile or humiliating environment for them. It includes
unwanted sexual attention, comments or advances; unwelcome physical
contact; sexual or ethnic jokes and slurs; repeated unwanted requests;
displaying or circulating offensive material; and persistent comment on a
person's appearance, religion or background.

Whether conduct is harassment is judged primarily by its effect on the
person on the receiving end, not by whether it was intended as a joke.

SEXUAL HARASSMENT AND ABUSE OF POSITION
Any attempt to make employment, pay, promotion, rostering, training or any
other advantage depend on a sexual or personal relationship is gross
misconduct and will be dismissed for. So is retaliating against somebody
who refuses or who reports it. Nobody in this company has that power, and
anybody who claims to is lying.

BULLYING
Persistent, unreasonable behaviour that undermines or humiliates: shouting
at or belittling staff, singling a person out, setting someone up to fail,
threatening them, isolating them, or deliberately withholding what they
need to do their job. Firm, fair management -- setting standards, giving
honest feedback, following the disciplinary procedure -- is not bullying.

VIOLENCE AND THREATS
Physical violence, fighting on the premises, and threats of violence are
gross misconduct. So is bringing a weapon onto company premises.

IF IT HAPPENS TO YOU
If you can, tell the person the behaviour is unwelcome and ask them to
stop. Many situations end there. If you cannot, or it continues, or it is
serious, report it -- to your line manager, to Human Resources, or directly
to the Managing Director if the person concerned is your manager. You may
bring a colleague with you.

A report will be taken seriously, handled as confidentially as an
investigation allows, and investigated properly. You will be told the
outcome. You will not be moved, rostered differently or penalised for
having reported it, and victimising somebody for making or supporting a
report is itself a disciplinary offence.

MALICIOUS COMPLAINTS
A complaint that turns out to be mistaken is not misconduct. A complaint
somebody knew to be false, made to injure a colleague, is.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-14",
        "title": "Performance, training and development",
        "category": "development",
        "seq": 14,
        "summary": "How performance is managed, the difference between poor "
                   "performance and misconduct, and training obligations.",
        "body": """
HOW PERFORMANCE IS MANAGED
Your line manager is responsible for telling you what is expected, giving
you the training and tools to do it, and telling you honestly how you are
doing -- as it happens, not once a year. Formal review is at least annually
and in writing, and you may record your own comments on it.

POOR PERFORMANCE IS NOT MISCONDUCT
Someone who is trying and falling short needs support, not punishment.
Where performance is below standard we will tell you specifically what the
gap is, agree what will change and by when, provide the training or
supervision needed, and review it with you. Only if the gap persists after
a real opportunity to close it does it become a formal capability matter,
and you will be told clearly when that line is crossed.

Deliberate carelessness, refusing to follow a method, or hiding a problem
are different things. They are misconduct, under HB-16.

TRAINING
You may not perform a task you have not been trained and cleared for.
Training is recorded, and the record is what allows you to work
unsupervised -- so attend when you are rostered, and say so if you have not
understood. "I was never trained on that" must be something you can say
before the task, not after an incident.

Where the company pays for an external qualification, we may ask you to
agree in advance to remain for a stated period afterwards, or to repay part
of the cost if you leave sooner. Any such agreement is in writing, is
proportionate, and is explained before you commit to the course.

PROMOTION AND ACTING APPOINTMENTS
Vacancies are normally advertised internally as well as externally.
Promotion is on merit against the requirements of the position. Acting in a
higher position does not by itself confirm you in it, and an acting
appointment states its period and its allowance in writing.

RAISING YOUR OWN DEVELOPMENT
If you want training, exposure to another department, or a path to a
qualification, say so at your review. We cannot always provide it, but we
cannot consider what we have not been asked.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-15",
        "title": "Grievance procedure",
        "category": "grievance",
        "seq": 15,
        "summary": "How to raise a complaint about your own employment, the "
                   "stages, and the right of appeal.",
        "body": """
A grievance is a complaint about your own employment -- your treatment,
your conditions, a decision affecting you, or the conduct of a colleague or
manager towards you. Raising one properly is expected, not resented.

STAGE 1: INFORMALLY
Raise it with your line manager, in person. Most matters are resolved here
and quickly. If the grievance concerns your line manager, go to Human
Resources or the Managing Director instead.

STAGE 2: FORMALLY
If it is not resolved, or is too serious for an informal approach, put it in
writing to Human Resources, stating what happened, when, who was involved
and what outcome you are seeking.

You will be invited to a meeting, normally within five working days. You may
bring a colleague. The person hearing it will not be the person the
grievance is about. Whatever needs investigating will be investigated, and
you will receive a written decision with reasons.

STAGE 3: APPEAL
If you are not satisfied, you may appeal in writing to the Managing Director
within five working days, saying why. The appeal is heard by somebody not
involved in the original decision wherever that is possible, and the
decision on appeal is final within the company.

HOW WE WILL HANDLE IT
Promptly. Confidentially, as far as an investigation allows -- we cannot
investigate an allegation without putting it to the person concerned.
Fairly: both sides are heard before a conclusion is reached.

YOU WILL NOT BE PENALISED
Raising a grievance in good faith has no consequence for your employment,
your pay, your roster or your prospects, and nothing in this procedure
affects your right to pursue a matter outside the company.

SERIOUS CONCERNS ABOUT THE COMPANY
A grievance is about you. A concern about wrongdoing -- fraud, bribery,
falsified records, a danger to patients or staff -- should be raised under
HB-11, which protects the person who raises it. You may raise such a
concern directly with the Managing Director, and you may do so in writing
without discussing it with your manager first.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-16",
        "title": "Discipline: misconduct, procedure and sanctions",
        "category": "discipline",
        "seq": 16,
        "summary": "What counts as misconduct and gross misconduct, the "
                   "procedure, the sanctions, suspension and appeal.",
        "body": """
This procedure exists to be fair, not to be quick. Nobody is disciplined
without being told what is alleged and being given a real chance to answer
it.

PRINCIPLES
  - You will be told in writing what is alleged, with enough detail to
    answer it, before any hearing.
  - You will be given the chance to state your case, and to be accompanied
    by a colleague.
  - The person deciding will not be the person who investigated, wherever
    the company's size allows.
  - You will be told the decision and the reasons in writing.
  - You have a right of appeal.
  - No sanction is imposed on a first occasion of ordinary misconduct
    without a warning, except where the matter is gross misconduct.

MISCONDUCT
Examples, not an exhaustive list: lateness and unauthorised absence;
failure to follow a reasonable instruction; careless work; failure to wear
protective equipment; poor timekeeping records; discourtesy to a colleague
or customer; minor breaches of the hygiene, IT or property rules; failure
to report an incident.

GROSS MISCONDUCT
Conduct so serious that it may justify dismissal without notice, even on a
first occasion. Examples, not an exhaustive list:

  - theft, fraud, or deliberate falsification of any record, including
    batch records, quality records, time records and expense claims;
  - signing for work not done, or clocking in for another person;
  - concealing a deviation, a contamination, a complaint or an adverse
    event;
  - releasing, despatching or selling quarantined, recalled, expired or
    unreleased stock;
  - bribery, including soliciting or accepting money from a job applicant;
  - serious breach of confidentiality, or taking customer lists,
    formulations or records;
  - physical violence, fighting, or threats of violence; bringing a weapon
    onto the premises;
  - sexual harassment, or making any advantage depend on a sexual or
    personal relationship;
  - serious discrimination, harassment or bullying;
  - being at work, driving or entering production while under the
    influence of alcohol or drugs;
  - deliberate damage to company property;
  - a serious breach of safety that puts somebody at risk;
  - serious insubordination;
  - deliberately false information in an application for employment.

SUSPENSION
We may suspend you on full pay while a serious matter is investigated.
Suspension is a neutral act, not a sanction and not a finding, and we will
keep it as short as we can.

THE PROCEDURE
  1. INVESTIGATION. The facts are established. You may be asked to attend
     an investigation meeting; that is not a disciplinary hearing.
  2. NOTICE. If there is a case to answer, you receive written notice of
     the allegations, the evidence relied on, the time and place of the
     hearing, and your right to be accompanied -- normally at least two
     working days beforehand.
  3. HEARING. The allegations are put. You respond, may ask questions and
     may call relevant evidence.
  4. DECISION. You receive the decision and the reasons in writing.

SANCTIONS
  - Recorded verbal warning -- normally live for six months.
  - First written warning -- normally live for twelve months.
  - Final written warning -- normally live for twelve months.
  - Demotion, transfer, or withholding of a discretionary increase, where
    that is appropriate and agreed to be a proportionate alternative.
  - Dismissal with notice.
  - Summary dismissal, for gross misconduct.

Live warnings are taken into account if there is further misconduct. Expired
warnings stay on your file as a record but are not used as a step toward a
further sanction.

APPEAL
Appeal in writing to the Managing Director within five working days of
receiving the decision, saying what you are appealing and why. The appeal is
heard by somebody not involved in the decision wherever possible. It may
confirm, reduce or set aside the sanction. It will not increase it. The
decision on appeal is final within the company.

NOTHING HERE OVERRIDES THE LAW
This procedure sits within the Labour Act and your contract. Where they
require more of us than this section does, they govern.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-17",
        "title": "Leaving: resignation, termination, retirement and exit",
        "category": "separation",
        "seq": 17,
        "summary": "Notice, final pay, handover, references and what you "
                   "must return.",
        "body": """
RESIGNATION
Resign in writing to your line manager, copying Human Resources, giving the
notice stated in your contract. We may agree a shorter period; we may also
pay in lieu of notice rather than have you work it. Leaving without notice
is a breach of contract.

TERMINATION BY THE COMPANY
We may end your employment on the notice in your contract, or without
notice in a case of gross misconduct under HB-16. You will be given the
reason in writing.

REDUNDANCY
If a position becomes genuinely unnecessary, we will say so, consult the
staff affected, apply objective selection criteria, look for suitable
alternative work within the company, and pay what the contract and the law
require. Redundancy is about the position, not the person.

RETIREMENT
At the retirement age in your contract, or earlier by agreement. Your
pension entitlement is administered by your Pension Fund Administrator
under the Pension Reform Act 2014; Human Resources will help you with the
paperwork.

ABANDONMENT
Absence without permission and without contact for the continuous period
stated in your contract may be treated as abandonment of employment, after
reasonable efforts to reach you and your emergency contact.

HANDOVER
Before your last day: complete a written handover of your work, files and
pending matters; brief whoever is taking over; and give Human Resources
your current address, phone number and bank details for final payments.

WHAT YOU MUST RETURN
Every item of company property -- identity card, keys, uniform, protective
equipment, tools, phone, computer, documents, samples, records and vehicle
-- on or before your last working day. Delete company information from any
personal device. You may not keep copies of customer lists, prices,
formulations, records or any confidential document, in any form.

Your staff identity card is cancelled on your last day and the card is
withdrawn.

FINAL PAY
Final pay includes salary to your last day and payment for accrued unused
leave, less any sum you have authorised in writing or that the law requires
to be deducted, and less the value of company property not returned where
that has been agreed with you. It is paid by the next normal payroll date
after your departure unless your contract says otherwise.

CONTINUING OBLIGATIONS
Confidentiality (HB-10) and the company's ownership of what you created
here continue after your employment ends. Any restriction on competing or
on soliciting customers or staff is only what your signed contract states.

EXIT CONVERSATION
We will offer you an exit conversation. It is voluntary and what you say is
used to improve how the company works, not held against you. If something
went wrong here, that conversation is the most useful thing you can leave
behind.

REFERENCES
We give factual references: position held, dates of employment, and -- if
you ask us to -- duties. We do not give an opinion-based reference unless
the Managing Director approves it. We will not misrepresent your record,
in either direction.
""".strip(),
        "required_reading": True,
    },

    {
        "code": "HB-18",
        "title": "Schedule of figures -- MANAGEMENT MUST COMPLETE",
        "category": "schedule",
        "seq": 18,
        "summary": "Every number in this handbook that is the company's own "
                   "choice. Set each one before the handbook is activated.",
        "body": """
THIS SECTION IS NOT FOR NEW EMPLOYEES. It is a worksheet for management.

The handbook deliberately avoids stating a figure that is the company's own
decision, because a figure invented by software and signed by an employee
becomes a commitment the company did not choose to make. Everything below
must be decided by management, written into the contract template and the
schedule attached to it, and -- where it belongs in the handbook -- written
into the section named.

Set each of these, then mark this section as NOT required reading and
activate the handbook.

  1. Probation period, by grade (HB-04). Statutory floor: none. Our stated
     usual period in the text: 3 months.

  2. Normal weekly hours and the daily start and finish times, by
     department (HB-05).

  3. Saturday roster policy for production, logistics and outreach
     (HB-05).

  4. Overtime rate, and who may authorise it (HB-05).

  5. Period of absence without contact that is treated as abandonment
     (HB-05, HB-17). This must be reasonable and should not be shorter
     than one working week.

  6. Salary payment date each month (HB-06).

  7. Annual leave days by grade and length of service (HB-07). STATUTORY
     FLOOR: 6 working days after 12 months of continuous service, Labour
     Act. Most premium employers in this sector offer considerably more.

  8. Paid sick leave days per year (HB-07), against the Labour Act
     provision.

  9. Maternity leave: duration and pay (HB-07). STATUTORY FLOOR: 12 weeks
     under the Labour Act. Confirm the pay basis.

 10. Paternity leave: duration and pay (HB-07). No federal statutory
     entitlement for private employers -- this is entirely the company's
     choice, so it must be stated or the handbook promises something
     undefined.

 11. Compassionate leave: duration, and which relatives (HB-07).

 12. Notice periods, by grade and by length of service, for each side
     (HB-17). Check against the Labour Act minimums for the categories of
     worker they cover.

 13. Retirement age (HB-17).

 14. Training cost recovery: which courses, what period, what proportion
     repayable (HB-14). Must be proportionate to be enforceable.

 15. Any restrictive covenant -- non-compete, non-solicitation -- and its
     duration and geographic scope (HB-17). Take advice: an unreasonable
     covenant is usually unenforceable and costs goodwill for nothing.

 16. Pension, NHF and Employees' Compensation: confirm the current
     statutory rates and the company's own contribution where it exceeds
     the minimum (HB-06). The handbook refers to the statutory rates in
     force rather than printing numbers, so that it does not go out of
     date silently -- but Finance must be able to show the current rates
     on request.

 17. Who holds the authority to dismiss, and who hears appeals, if not the
     Managing Director (HB-16, HB-15).

BEFORE ACTIVATION, HAVE A LAWYER READ IT
This handbook was drafted by the company's own application. It is not legal
advice and no lawyer has reviewed it. Sections HB-16 (discipline), HB-15
(grievance), HB-17 (separation) and HB-10 (intellectual property and data
protection) are the ones most likely to be tested in a dispute. Have them
reviewed by somebody qualified in Nigerian employment law before a single
employee signs.
""".strip(),
        "required_reading": False,
    },
]


# ---------------------------------------------------------------------------
# The exam. Scored exactly like a written test; the pass mark is a company
# decision set on the bank.
# ---------------------------------------------------------------------------

EXAM_QUESTIONS: list[dict] = [
    {
        "code": "HB-01",
        "competency": "Using the handbook",
        "prompt": "Your contract says one thing and this handbook says "
                  "another. Which applies?",
        "options": [
            {"key": "A", "text": "The handbook, because it is the company "
                                 "policy"},
            {"key": "B", "text": "Your contract"},
            {"key": "C", "text": "Whichever is more recent"},
            {"key": "D", "text": "Whichever your manager prefers"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-02",
        "competency": "Our standards",
        "prompt": "You realise you have made a mistake that may affect a "
                  "batch. According to the handbook, what happens if you "
                  "report it at once?",
        "options": [
            {"key": "A", "text": "You will be disciplined for the mistake"},
            {"key": "B", "text": "Nothing is recorded"},
            {"key": "C", "text": "You are not disciplined for reporting your "
                                 "own honest error promptly; concealing it "
                                 "is what is treated seriously"},
            {"key": "D", "text": "It depends on how costly the mistake was"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-02",
        "competency": "Our standards",
        "prompt": "Signing a record for work that a colleague actually did "
                  "is:",
        "options": [
            {"key": "A", "text": "Acceptable if you watched them do it"},
            {"key": "B", "text": "Acceptable if they ask you to"},
            {"key": "C", "text": "Treated as gross misconduct"},
            {"key": "D", "text": "A minor paperwork issue"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-03",
        "competency": "Recruitment",
        "prompt": "How much does Bonnesante Medicals charge a candidate to "
                  "apply or to be interviewed?",
        "options": [
            {"key": "A", "text": "A small administrative fee"},
            {"key": "B", "text": "Nothing at any stage, ever"},
            {"key": "C", "text": "Only for senior positions"},
            {"key": "D", "text": "Only the cost of the test"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-03",
        "competency": "Recruitment",
        "prompt": "You are on a panel and one of the candidates is your "
                  "cousin. What does the handbook require?",
        "options": [
            {"key": "A", "text": "Say nothing; you can be objective"},
            {"key": "B", "text": "Declare it and step out of the decision"},
            {"key": "C", "text": "Mark them down to be safe"},
            {"key": "D", "text": "Ask them to withdraw"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-04",
        "competency": "Probation",
        "prompt": "Your probation period ends and no decision has been "
                  "recorded. According to the handbook, what is your "
                  "position?",
        "options": [
            {"key": "A", "text": "Probation continues indefinitely"},
            {"key": "B", "text": "You are confirmed"},
            {"key": "C", "text": "Your employment ends automatically"},
            {"key": "D", "text": "Probation restarts"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-05",
        "competency": "Attendance",
        "prompt": "You ask a colleague to clock in for you because you will "
                  "be ten minutes late. This is:",
        "options": [
            {"key": "A", "text": "Reasonable for a short delay"},
            {"key": "B", "text": "Acceptable if you make the time up"},
            {"key": "C", "text": "Dishonesty about pay, treated as gross "
                                 "misconduct"},
            {"key": "D", "text": "A matter between you and the colleague"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-05",
        "competency": "Attendance",
        "prompt": "You cannot come to work tomorrow. What does the handbook "
                  "require?",
        "options": [
            {"key": "A", "text": "Tell a colleague to pass the message on"},
            {"key": "B", "text": "Tell your line manager as early as you "
                                 "know, before your start time where "
                                 "possible, and confirm it in writing on "
                                 "your return"},
            {"key": "C", "text": "Explain when you get back"},
            {"key": "D", "text": "Post it in the staff group"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-05",
        "competency": "Attendance",
        "prompt": "You work three extra hours without anybody authorising "
                  "it. What does the handbook say?",
        "options": [
            {"key": "A", "text": "It will be paid as overtime automatically"},
            {"key": "B", "text": "Unauthorised hours cannot be paid, because "
                                 "there is no record of who approved them or "
                                 "why; overtime must be authorised in "
                                 "advance"},
            {"key": "C", "text": "It converts to time off in lieu"},
            {"key": "D", "text": "Your manager decides afterwards"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-06",
        "competency": "Pay",
        "prompt": "You believe your payslip is wrong. What should you do?",
        "options": [
            {"key": "A", "text": "Wait to see whether it corrects itself"},
            {"key": "B", "text": "Raise it with Human Resources or Finance "
                                 "within a reasonable time"},
            {"key": "C", "text": "Discuss it with colleagues to compare"},
            {"key": "D", "text": "Deduct the difference from a float"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-06",
        "competency": "Pay",
        "prompt": "You break a piece of equipment by accident. Can the "
                  "company take the cost out of your salary?",
        "options": [
            {"key": "A", "text": "Yes, automatically"},
            {"key": "B", "text": "No. The company does not fine staff or "
                                 "deduct the cost of a mistake from a "
                                 "salary; recovery, if appropriate, is "
                                 "agreed in writing or pursued properly"},
            {"key": "C", "text": "Yes, up to one month's pay"},
            {"key": "D", "text": "Only if you admit fault"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-07",
        "competency": "Leave",
        "prompt": "Under the Labour Act, paid annual leave is earned after:",
        "options": [
            {"key": "A", "text": "One month of service"},
            {"key": "B", "text": "Six months of service"},
            {"key": "C", "text": "Twelve months of continuous service"},
            {"key": "D", "text": "Confirmation from probation"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-07",
        "competency": "Leave",
        "prompt": "You book a flight for a holiday and then apply for the "
                  "leave. What does the handbook say about this?",
        "options": [
            {"key": "A", "text": "It is fine; the company will accommodate "
                                 "the booking"},
            {"key": "B", "text": "Leave must be approved BEFORE you book "
                                 "travel"},
            {"key": "C", "text": "You may deduct it from sick leave"},
            {"key": "D", "text": "Bookings cannot be refused"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-08",
        "competency": "Safety",
        "prompt": "You genuinely believe a task you have been given is "
                  "unsafe. What are you entitled to do?",
        "options": [
            {"key": "A", "text": "Nothing; follow the instruction and report "
                                 "it later"},
            {"key": "B", "text": "Stop and raise it with your supervisor and, "
                                 "if necessary, above them, without fear of "
                                 "any consequence"},
            {"key": "C", "text": "Leave the premises"},
            {"key": "D", "text": "Ask a colleague to do it instead"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-08",
        "competency": "Hygiene",
        "prompt": "You wake with diarrhoea and you are rostered in packing. "
                  "What does the handbook require?",
        "options": [
            {"key": "A", "text": "Come in; packing is not production"},
            {"key": "B", "text": "Come in and wear gloves"},
            {"key": "C", "text": "Report it to your supervisor BEFORE "
                                 "entering a production or packing area; you "
                                 "will not lose pay for being honest and "
                                 "will be moved to other work"},
            {"key": "D", "text": "Stay at home and say nothing"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-08",
        "competency": "Safety",
        "prompt": "Your doctor has prescribed medication that makes you "
                  "drowsy and you drive a company vehicle. You should:",
        "options": [
            {"key": "A", "text": "Drive carefully and say nothing"},
            {"key": "B", "text": "Tell your supervisor; you will be given "
                                 "suitable work"},
            {"key": "C", "text": "Stop taking the medication on work days"},
            {"key": "D", "text": "Drive only short distances"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-09",
        "competency": "Records",
        "prompt": "You must correct an error in a batch record. The correct "
                  "method is:",
        "options": [
            {"key": "A", "text": "Correction fluid over the error"},
            {"key": "B", "text": "A single line through it, the correct entry "
                                 "beside it, initialled and dated"},
            {"key": "C", "text": "Overwrite the figure clearly"},
            {"key": "D", "text": "Remove the page and rewrite it"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-09",
        "competency": "Quality",
        "prompt": "A step in the batch record took much longer than the "
                  "procedure allows. You should:",
        "options": [
            {"key": "A", "text": "Write the time the procedure expects"},
            {"key": "B", "text": "Leave the box blank"},
            {"key": "C", "text": "Record what actually happened and report it "
                                 "as a deviation at once"},
            {"key": "D", "text": "Tell your supervisor verbally only"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-09",
        "competency": "Quality",
        "prompt": "Who may release a finished batch for sale?",
        "options": [
            {"key": "A", "text": "The production supervisor"},
            {"key": "B", "text": "The storekeeper on receipt"},
            {"key": "C", "text": "The authorised quality person"},
            {"key": "D", "text": "The sales manager, if a customer is "
                                 "waiting"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-09",
        "competency": "Quality",
        "prompt": "A customer tells you a patient was harmed after using one "
                  "of our products. What must happen?",
        "options": [
            {"key": "A", "text": "Offer a replacement and close the matter"},
            {"key": "B", "text": "Stop use of the product concerned, attend "
                                 "to the person, and report it the same day "
                                 "with the batch number"},
            {"key": "C", "text": "Record it only if it happens again"},
            {"key": "D", "text": "Refer them to the pharmacy that sold it"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-10",
        "competency": "Confidentiality",
        "prompt": "How long does your duty of confidentiality last?",
        "options": [
            {"key": "A", "text": "Until the end of your probation"},
            {"key": "B", "text": "While you are employed here"},
            {"key": "C", "text": "During your employment and after it ends"},
            {"key": "D", "text": "Only for formulations"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-10",
        "competency": "Data protection",
        "prompt": "You lose a notebook containing customer names and phone "
                  "numbers. What does the handbook require?",
        "options": [
            {"key": "A", "text": "Replace it and carry on"},
            {"key": "B", "text": "Report the loss to management immediately, "
                                 "the same day"},
            {"key": "C", "text": "Report it at your next review"},
            {"key": "D", "text": "Nothing; names are not sensitive"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-10",
        "competency": "Data protection",
        "prompt": "At a community outreach, what does the company record by "
                  "default?",
        "options": [
            {"key": "A", "text": "Full personal details of everyone seen"},
            {"key": "B", "text": "Counts, not identities, unless there is a "
                                 "specific reason to record more"},
            {"key": "C", "text": "Photographs of every wound"},
            {"key": "D", "text": "Nothing at all"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-11",
        "competency": "Integrity",
        "prompt": "A supplier whose quotation you are evaluating sends you a "
                  "gift. You should:",
        "options": [
            {"key": "A", "text": "Accept it if it is of modest value"},
            {"key": "B", "text": "Accept it and declare it afterwards"},
            {"key": "C", "text": "Decline it and report the offer to your "
                                 "manager -- never accept anything from a "
                                 "party whose business you are in a position "
                                 "to influence"},
            {"key": "D", "text": "Share it with the team"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-11",
        "competency": "Integrity",
        "prompt": "An official demands a small payment to release a routine "
                  "document. What does the handbook say?",
        "options": [
            {"key": "A", "text": "Pay it; it is a normal cost of doing "
                                 "business"},
            {"key": "B", "text": "It is a bribe. Do not pay it, disengage, "
                                 "and report it -- unless your personal "
                                 "safety is genuinely at risk, in which case "
                                 "protect yourself and report it as soon as "
                                 "you can"},
            {"key": "C", "text": "Pay it from petty cash and record it as a "
                                 "fee"},
            {"key": "D", "text": "Negotiate the amount down"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-11",
        "competency": "Integrity",
        "prompt": "You raise a concern in good faith about suspected fraud "
                  "and it turns out you were mistaken. What happens to you?",
        "options": [
            {"key": "A", "text": "You receive a warning for a false "
                                 "allegation"},
            {"key": "B", "text": "Nothing. A concern raised honestly and in "
                                 "good faith carries no penalty even if it "
                                 "proves mistaken"},
            {"key": "C", "text": "You must apologise formally"},
            {"key": "D", "text": "You are moved to another department"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-12",
        "competency": "IT and property",
        "prompt": "Two of you share one system login because it is quicker. "
                  "What is the handbook's objection?",
        "options": [
            {"key": "A", "text": "It breaches the software licence"},
            {"key": "B", "text": "Nothing in the system can then be "
                                 "attributed to a person, so any of you can "
                                 "be blamed for anything"},
            {"key": "C", "text": "It slows the system down"},
            {"key": "D", "text": "There is no objection if you trust each "
                                 "other"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-12",
        "competency": "IT and property",
        "prompt": "An urgent email that appears to be from the Managing "
                  "Director asks you to change a supplier's bank details. "
                  "You should:",
        "options": [
            {"key": "A", "text": "Do it; it is the MD"},
            {"key": "B", "text": "Reply to the email to confirm first"},
            {"key": "C", "text": "Verify through a channel you already know "
                                 "belongs to that person before acting"},
            {"key": "D", "text": "Forward it to the whole finance team"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-12",
        "competency": "Social media",
        "prompt": "A customer asks you on social media about a product "
                  "complaint. You should:",
        "options": [
            {"key": "A", "text": "Answer helpfully to show good service"},
            {"key": "B", "text": "Not answer it; pass it to the person who "
                                 "handles complaints"},
            {"key": "C", "text": "Delete the comment"},
            {"key": "D", "text": "Reply that the product is safe"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-13",
        "competency": "Respect at work",
        "prompt": "Whether conduct amounts to harassment is judged "
                  "primarily by:",
        "options": [
            {"key": "A", "text": "Whether it was intended as a joke"},
            {"key": "B", "text": "Its effect on the person on the receiving "
                                 "end"},
            {"key": "C", "text": "How many people witnessed it"},
            {"key": "D", "text": "The seniority of the person involved"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-13",
        "competency": "Respect at work",
        "prompt": "A manager suggests a promotion depends on a personal "
                  "relationship. What does the handbook say?",
        "options": [
            {"key": "A", "text": "It is a matter between the two people"},
            {"key": "B", "text": "It is gross misconduct and will be "
                                 "dismissed for, and so is retaliating "
                                 "against somebody who refuses or reports "
                                 "it"},
            {"key": "C", "text": "It should be reported only if it is "
                                 "repeated"},
            {"key": "D", "text": "It requires a written warning first"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-13",
        "competency": "Respect at work",
        "prompt": "Which of these is NOT bullying under the handbook?",
        "options": [
            {"key": "A", "text": "Shouting at and belittling a member of "
                                 "staff"},
            {"key": "B", "text": "Deliberately withholding what someone "
                                 "needs to do their job"},
            {"key": "C", "text": "Setting standards, giving honest feedback "
                                 "and following the disciplinary procedure"},
            {"key": "D", "text": "Singling one person out and isolating "
                                 "them"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-14",
        "competency": "Performance",
        "prompt": "A member of staff is trying hard but falling short of "
                  "standard. The handbook treats this as:",
        "options": [
            {"key": "A", "text": "Misconduct, to be dealt with under HB-16"},
            {"key": "B", "text": "A performance matter needing specific "
                                 "feedback, training and a real opportunity "
                                 "to improve"},
            {"key": "C", "text": "Grounds for immediate dismissal"},
            {"key": "D", "text": "Something to raise only at the annual "
                                 "review"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-14",
        "competency": "Training",
        "prompt": "You have not been trained on a machine. May you operate "
                  "it if you are short-handed and have watched it being "
                  "used?",
        "options": [
            {"key": "A", "text": "Yes, if a trained person is nearby"},
            {"key": "B", "text": "Yes, for simple tasks"},
            {"key": "C", "text": "No. You may not perform a task you have "
                                 "not been trained and cleared for"},
            {"key": "D", "text": "Yes, and the training is recorded "
                                 "afterwards"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-15",
        "competency": "Grievance",
        "prompt": "Your grievance is about your own line manager. Where do "
                  "you take it?",
        "options": [
            {"key": "A", "text": "To that manager first, as normal"},
            {"key": "B", "text": "To Human Resources or the Managing "
                                 "Director instead"},
            {"key": "C", "text": "To a colleague to raise on your behalf"},
            {"key": "D", "text": "Nowhere; wait for your review"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-15",
        "competency": "Grievance",
        "prompt": "May you be accompanied at a formal grievance meeting?",
        "options": [
            {"key": "A", "text": "No, it is a private meeting"},
            {"key": "B", "text": "Yes, you may bring a colleague"},
            {"key": "C", "text": "Only with a lawyer"},
            {"key": "D", "text": "Only if Human Resources agrees in "
                                 "advance"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-16",
        "competency": "Discipline",
        "prompt": "Suspension on full pay while a serious matter is "
                  "investigated is:",
        "options": [
            {"key": "A", "text": "A disciplinary sanction"},
            {"key": "B", "text": "A finding that you are guilty"},
            {"key": "C", "text": "A neutral act, neither a sanction nor a "
                                 "finding"},
            {"key": "D", "text": "Unpaid leave"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-16",
        "competency": "Discipline",
        "prompt": "Before a disciplinary hearing you are entitled to:",
        "options": [
            {"key": "A", "text": "Written notice of the allegations and the "
                                 "evidence relied on, the time and place, "
                                 "and the right to be accompanied"},
            {"key": "B", "text": "A verbal summary on the day"},
            {"key": "C", "text": "Nothing; the hearing is where you find "
                                 "out"},
            {"key": "D", "text": "Only the time and place"},
        ],
        "correct_option": "A",
    },
    {
        "code": "HB-16",
        "competency": "Discipline",
        "prompt": "Which of these is listed as GROSS misconduct?",
        "options": [
            {"key": "A", "text": "Arriving late twice in a month"},
            {"key": "B", "text": "Forgetting to wear a hairnet once"},
            {"key": "C", "text": "Despatching quarantined or recalled stock"},
            {"key": "D", "text": "Careless work"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-16",
        "competency": "Discipline",
        "prompt": "On appeal against a disciplinary sanction, the outcome "
                  "may:",
        "options": [
            {"key": "A", "text": "Confirm, reduce or set aside the sanction, "
                                 "but not increase it"},
            {"key": "B", "text": "Increase the sanction if the appeal is "
                                 "weak"},
            {"key": "C", "text": "Only confirm the original decision"},
            {"key": "D", "text": "Restart the whole investigation"},
        ],
        "correct_option": "A",
    },
    {
        "code": "HB-17",
        "competency": "Leaving",
        "prompt": "On your last working day you must return:",
        "options": [
            {"key": "A", "text": "Only your identity card and keys"},
            {"key": "B", "text": "Every item of company property, and delete "
                                 "company information from personal devices"},
            {"key": "C", "text": "Whatever your manager asks for"},
            {"key": "D", "text": "Nothing, until final pay is received"},
        ],
        "correct_option": "B",
    },
    {
        "code": "HB-17",
        "competency": "Leaving",
        "prompt": "May you keep a copy of the customer list you built up, as "
                  "a record of your own work?",
        "options": [
            {"key": "A", "text": "Yes, it is your work"},
            {"key": "B", "text": "Yes, if you do not use it commercially"},
            {"key": "C", "text": "No. You may not keep copies of customer "
                                 "lists, prices, formulations or records, in "
                                 "any form, for any reason"},
            {"key": "D", "text": "Only with your manager's verbal "
                                 "permission"},
        ],
        "correct_option": "C",
    },
    {
        "code": "HB-17",
        "competency": "Leaving",
        "prompt": "What kind of reference does the company normally give?",
        "options": [
            {"key": "A", "text": "A detailed opinion on your performance"},
            {"key": "B", "text": "A factual one: position held, dates of "
                                 "employment and, if you ask, duties"},
            {"key": "C", "text": "None at all"},
            {"key": "D", "text": "Whatever the new employer requests"},
        ],
        "correct_option": "B",
    },
]


def sections(include_schedule: bool = True) -> list[dict]:
    """The handbook, in order. The schedule (HB-18) is a worksheet for
    management, not reading for a new employee."""
    out = [dict(s) for s in SECTIONS]
    if not include_schedule:
        out = [s for s in out if s["category"] != "schedule"]
    return sorted(out, key=lambda s: s["seq"])


def exam_pool(codes: Optional[set] = None) -> list[dict]:
    """Exam questions, optionally limited to the sections given.

    Limiting matters: a revised handbook that drops a section should not go
    on examining people about it.
    """
    pool = [dict(q) for q in EXAM_QUESTIONS]
    if codes is not None:
        pool = [q for q in pool if q["code"] in codes]
    for q in pool:
        q.setdefault("max_marks", 1)
    return pool


def coverage() -> dict:
    """How many exam questions each section carries. The desk shows this so
    a section with no question is visible rather than assumed."""
    counts: dict[str, int] = {}
    for q in EXAM_QUESTIONS:
        counts[q["code"]] = counts.get(q["code"], 0) + 1
    return {
        "version": HANDBOOK_VERSION,
        "sections": [
            {"code": s["code"], "title": s["title"],
             "category": s["category"],
             "required_reading": s["required_reading"],
             "words": len(s["body"].split()),
             "exam_questions": counts.get(s["code"], 0)}
            for s in sections()
        ],
        "total_questions": len(EXAM_QUESTIONS),
    }
