# Company Calendar — administrator's guide

**AstroBSM — BonneSante Medicals.** All times are Africa/Lagos (UTC+1, no daylight saving).

This covers what is built and working today. Where something is not built yet, it says
so rather than describing an intention.

---

## 1. What is in the calendar

The 2027 calendar was supplied as a seed file and imported. It holds:

| | |
| --- | --- |
| Dated events | **565** (4 Jan to 23 Dec 2027) |
| Daily routines | **9**, held as rules, not as entries |
| Public holidays and election days | **21**, of which **10 are not confirmed** |
| Blackout periods | **5** |
| Roles named as event leads | **13** |

Event ids are permanent — `BSM27-0001` and so on. Minutes and output records refer to
events by id, so an id is never reissued and never changes, including when an event
moves.

### The nine daily routines are not events

They are templates. Writing them out as entries would be about 2,340 rows a year and
would bury the 565 events that are actually scheduled. The week view shows them once,
in a block that starts collapsed. They are not held on a public holiday or during the
Christmas closure.

### The financial year

21 December to 20 December. **FY2027 runs 21 Dec 2026 to 20 Dec 2027**, so it opens in
the previous calendar year — the year view marks the boundary with a heavy rule and the
calendar screens reach back to 21 December to show it.

### Closures

The company closes on **24 December** and resumes on the first working day after New
Year. For the 2027/28 break that is **Tuesday 4 January 2028**. The year itself opens on
the first working day of January — **Monday 4 January 2027**.

### Saturdays

Monday to Friday are working days. A Saturday carries an event only when it is flagged
for the weekend. In 2027 that is **four events, all community outreaches** — and nothing
is scheduled on any Sunday.

---

## 2. The first thing to do: assign people to roles

**This is the one piece of setup the calendar cannot do for you, and nothing works
properly until it is done.**

The seed names roles, not people, because that is how the company wrote it. Of the 13
roles, the heaviest are:

| Role | Events it leads |
| --- | --- |
| Managing Director | 120 |
| Production Supervisor | 119 |
| Store Keeper | 76 |
| Marketing lead | 55 |
| Logistics lead | 51 |
| Sales lead | 51 |
| QC Officer | 38 |

Until somebody holds a role, every event led by it reaches nobody. A calendar that
reminds nobody looks exactly like one that works, which is why the count of affected
events is in red at the top of the module and not buried in a settings page.

**To assign:** Company Calendar → **Roles** → choose a person → **Add**.

Three things to know:

- **A role is held by a login, not by a staff record.** Anything that has to reach a
  person goes through this page. A member of staff with no account cannot hold a role,
  which is why the list of candidates is shorter than the staff list. There are
  currently **5 accounts** against **12 active staff**, so most roles will have to be
  given to one of those five until more logins exist.
- **A role can have more than one holder.** The first one added is marked primary. Adding
  another primary demotes the first, deliberately: two primaries mean two people each
  assume the other was reminded.
- **Removing somebody closes the assignment; it does not delete it.** A log written in
  June must still be able to show who held the role in June. You will be asked why, and
  the answer is kept.

**Outside parties** — a contractor, an external auditor, a calibration provider — are
listed separately and cannot be given an account. That is what stops them sitting in
the list of unfilled vacancies for the rest of the year.

Only an administrator can change who holds a role.

---

## 3. The nine screens

**Year** — twelve mini-months. A dot per event, coloured by category and larger for a
major event. Shaded days are public holidays or election days; hatched days are inside
a blackout. The heavy rule marks the financial-year boundary. Click a day to open its
month.

**Month** — up to three events per day in full, with "+n more" opening that week.

**Week** — Monday to Saturday as columns, each event with its time, id and lead, plus
the collapsible daily-routines block.

**List** — every event, filterable by category, department and status, with a search
box. **Export CSV** writes the seed's own columns, under the seed's own names, so the
file can be read back. Note that the export applies the dropdown filters but *not* the
search box; the screen says so when the search box is in use.

**Needs attention** — the whole of the reminder system. What is due inside the next
week (or 14, 30, 60, 90 days), what is over and still unlogged with how many days late
it is, which of those have passed the three-day mark where the rules say the Managing
Director is told, and which logs are waiting to be approved. Every figure on it is
worked out from the events at the moment you open it. Nothing is stored and nothing
runs on a timetable, so none of it can be out of date — and equally, nothing sends
anybody a message. Somebody has to open the screen.

**Action items** — everything arising from a logged event, filterable to open, done,
dropped or all, and to yours or everybody's. "Yours" means items assigned to you by
name or to a role you hold, which is why section 2 matters. The count of items nobody
owns is shown on purpose: an action with no owner is a note.

**Roles** — section 2 above.

**Holidays & rules** — the holiday list with its confirmation status, the blackout
periods and what each one actually blocks, and the working rules written out.

**Next year** — generating FY2028 and the years after it. Section 8c. Only an
administrator can open it; anybody else is told so by the screen rather than having the
tab hidden, so there is no doubt about whether it exists.

**Printing** — the Print button produces A4 landscape with the AstroBSM letterhead. The
year fits one sheet.

**Download .ics** — the calendar for a phone. It is offered as a download and is never
imported from: an `.ics` carries no event ids, no leads and no output records, so
reading the calendar back out of one would discard most of what each event means.

---

## 4. Dates that are not confirmed

**10 of the 21 holidays are marked "not declared".**

- **Islamic holidays** are computed from a Hijri conversion. In Nigeria they are not
  official until the Federal Government declares them, and the declared date can differ
  from the computed one by a day.
- **Weekend substitutes** ("observed, if declared") are a convention, not a law.

Events placed around an unconfirmed date may still have to move. Nothing in the module
treats an unconfirmed date as settled, and the warning stays on screen until it is.

**Election days** are entered by hand. Nobody can compute them.

---

## 5. Blackout periods

A blackout restricts what may be scheduled; it does not necessarily close the company.

| Period | Effect | Enforced? |
| --- | --- | --- |
| New Year break (1–3 Jan 2027) | Blocks everything | Yes |
| Christmas and New Year (24 Dec 2027 – 3 Jan 2028) | Blocks everything | Yes |
| Holy Week (Thu before Easter to Easter Monday) | No major events | Yes |
| Ramadan | Avoid late-evening events and meals at meetings | **No — advisory only** |
| Ash Wednesday | Advisory | No |

**Ramadan is advice, not a rule, and the calendar now says so.** The earlier version
marked it "no major events" for the whole five weeks, which the brief never said — its
note is about evening events and catering at meetings. There is no time-of-day field on
a blackout, so "no events after 17:00" is not something the module can check; it is
something the person scheduling has to honour.

Easter is computed, not looked up. Easter 2027 is Sunday 28 March, so Good Friday is
26 March and Easter Monday is 29 March. Easter 2028 is Sunday 16 April.

---

## 5a. Where next year's holidays come from

Nothing is typed in by hand except the two things nobody can compute.

| Kind | How it is worked out | Printed as |
| --- | --- | --- |
| New Year, Workers', Democracy, Independence, Christmas, Boxing | Fixed dates in the Public Holidays Act | Confirmed |
| Good Friday, Easter Sunday, Easter Monday | Computed from Easter, exactly | Confirmed |
| Eid-el-Fitr, Eid-el-Kabir, Id-el-Maulud | Computed from the arithmetic Islamic calendar | **"(estimated)"**, never confirmed |
| Weekend substitutes | The next weekday not already a holiday | **"(observed, if declared)"** |
| Election days | **Entered by hand.** INEC sets them | Confirmed, kind "election" |

The engine was checked by making it reproduce 2027. Given only the year number and the
two election dates, it produces the brief's twenty-one holiday rows, two closures, three
observances and seventeen non-working weekdays — the same dates, the same names, the same
"not declared" flags. Its Islamic dates land on 10 March, 17 May and 15 August 2027,
which are the brief's three exactly.

**When the Federal Government declares an Eid, the declared date wins.** Record it and
the estimate is replaced, the "(estimated)" wording disappears, and the holiday becomes
confirmed. The calendar also reports how many days out the computation was.

Two things it refuses to decide:

- **Election days.** A year generated with none says so in its warnings. If an election
  falls in that year and nobody enters it, the calendar will schedule work on a day
  movement is restricted. A weekday election blocks the day in full; it is not a holiday
  and nobody is owed time for it.
- **Two holidays on one day.** A drifting Eid eventually meets a fixed date — 2039 puts
  Eid-el-Kabir on Boxing Day, 2072 puts it on New Year's Day. Whether the company takes
  an extra day for the overlap is a decision, so the year reports the clash rather than
  inventing an answer. The days off stay correct either way: no two holidays are ever
  given the same substitute day.

---

## 6. The dashboard widget

"Upcoming company events" appears on the dashboard: the next events within 14 days,
with how soon each one is and who leads it. It also reports how many past events have
**no outcome logged**.

That figure is counted from the events every time the widget is opened, not stored. This
application has **no scheduler** — nothing runs on a timetable — so a stored count would
be whatever it was when it was last written. Computing it on demand is the only way it
can be true.

The widget returns nothing at all for anybody who has not been granted the calendar,
rather than showing them an error on a dashboard it is only a corner of.

---

## 7. Who can see it

Access is granted per user under **Settings → Module Access Control**, module
**Company Calendar**. An administrator sees it without a grant; nobody else does —
absence of a grant is a refusal, not a default.

Assigning somebody to a role requires administrator rights even with the module grant,
because that choice decides who is reminded of every event for the rest of the year.

Every role assignment and every change to an event is recorded with who, what and when,
and the record cannot be edited or deleted — the database refuses it.

---

## 8. Logging what happened

Open an event and the drawer has three tabs: **Details**, **Log the outcome** and
**Move or cancel**.

**The form depends on the event.** A board meeting is asked for directors expected and
present, whether quorum was met and how many resolutions were passed, and it will not
submit as held without the minutes attached. A monthly quality review is asked for
batches made, released and rejected, deviations and overdue CAPAs. An internal GMP
audit is asked for findings by grade. A mock recall is asked what percentage was traced
and in how many hours. A community outreach is asked for patients screened, wounds
dressed, referrals made, products used by batch and whether written consent was obtained
for any photograph. There are fourteen such forms; every one of the 565 events in 2027
resolves to one of them, and most resolve to the plain form, which asks only what any
event is asked.

**Draft, then submit, then approve.**

1. A **draft** is yours alone — one per person per event. Save it as often as you like,
   half-finished, and discard it if it was a false start. Somebody else's draft of the
   same event is theirs and you will not see it.
2. **Submitting** writes the record permanently. It cannot be edited afterwards by
   anybody, including an administrator. The screen says so above the button. A log needs
   a date it was actually held, an outcome, and a summary in words — figures without a
   sentence are not a record anybody can read in a year's time.
3. **Approving** is for an administrator or whoever holds Managing Director, and never
   for the person who wrote it. That is the same separation this application applies to
   a payment.

If the outcome is *postponed* or *did not happen*, the figures are not demanded — but the
reason is, and it has to be a sentence.

**Actions arising** become rows of their own, so they can be found by who owes them
rather than only by reading the log they came out of. Each can be given an owner by role
or by name and a due date, and appears on the Action items screen until it is closed as
done or dropped. Dropping one needs a reason.

**Overdue.** An event that is over and not logged becomes overdue 24 hours after it
ends, and appears on Needs attention with how many days late it is. Nothing writes that
into the event — it is worked out when the screen is opened, so it is right at the
moment you read it and it cannot be left behind by a job that failed to run.

**Patient data.** The outreach form counts people. There is no field anywhere for a
patient's name, age, phone number or diagnosis, and the "staff present" list says on
the screen that it is for the staff who went. That is the Nigeria Data Protection Act
2023 position the module was built to: counts by default, and no quiet box a name fits
in. If individual records ever have to be captured, that is a separate decision with a
separate restriction by role, and it is not in this version.

## 8a. Moving and cancelling

Both need a reason, both keep the event's id, and both are written into the event's
history where the drawer shows them.

A **move** remembers the date it came from, and keeps remembering the *first* date if the
event is moved twice. Moving onto a public holiday, into a blackout period, onto a
Sunday, or onto a Saturday for an event that is not one of the weekend ones is pointed
out but **not refused** — sometimes a thing really does have to happen then, and a rule
that refuses gets worked around.

A **cancellation** lists the people who should be told: the holders of the lead role and
of each participant role. Read that list and tell them. This application has no
per-person notification service, so nobody is messaged automatically and the screen says
so rather than implying otherwise.

Only an administrator or the event's lead can move or cancel it.

## 8b. What is not built yet

Stated plainly so nobody waits for it:

- **Anything that sends a message.** Needs attention and Action items are lists to be
  opened, not alerts that arrive. There is deliberately no notifications table and no
  scheduler, so there is nothing to go stale and nothing to re-run after a deploy — but
  equally, nobody is told anything unless they look.

---

## 8c. Generating next year

Built and working. **Nothing is published until an administrator publishes it**, and the
whole point of the three steps is that a person looks in between.

**Preview** builds the whole year in memory and shows you the verdict. It writes nothing,
so you can preview the same year three times and leave no draft behind.

**Save as draft** stores it. The year appears in the year dropdown marked *draft*, and
every other screen can be used on it — so this is where you correct the dates the rules
got wrong, using the ordinary move and cancel actions.

**Review** re-checks the year **as it now stands in the database**, not as it was
generated. This is the step that matters: if it trusted the draft's verdict, the one
thing the review step exists for would be the one thing that broke it.

**Publish** locks the year and records who published it and when. It refuses while any
check is still an error. A published year cannot be re-generated by accident, because
logs and action items reference events by id and re-generating renumbers them; replacing
one is possible but has to be asked for deliberately.

**Discard draft** throws a draft away, events, routines and holidays together. A
published year is refused.

**Election days have to be typed in.** Nothing can compute them — INEC announces them —
so the screen has a small table for them, and they are what the two-working-day rule
after an election is measured from. A year generated without them is not wrong, it just
does not know about the elections.

**Three downloads**, each built from a freshly generated year rather than from the stored
draft, so the file matches what the rules say today: `.ics` for a phone, CSV in the
seed's own columns, and JSON in the seed file's own shape — which means a generated year
can be exported, corrected in a spreadsheet and imported straight back.

### Which years generate cleanly, and which do not

Of 2028 to 2040, **only 2033, 2035 and 2039 come out with no errors.** That is not a
fault in the generator; it is three real defects in rules derived from a single year,
and each needs a decision from whoever owns that piece of work:

| What goes wrong | Years affected | What has to be decided |
| --- | --- | --- |
| The year-end stock count's day one lands **after** the count that completes it | 2028, 2034 | The two come from unrelated rules that happened to fall on consecutive days in 2027. One of them has to change. |
| A month-end stock count is pushed into Holy Week | 2029, 2037, 2038, 2040 | Either the count moves earlier that year, or a stock count is accepted as not a "major" event. |
| A planning meeting drifts outside its 14–28 day band | 2030, 2031, 2032, 2036, 2037 | The gaps in 2027 are 16, 21, 21 and 21 days, then 22, 22, 22 and 23 — no single offset reproduces the approved year, so placing them relative to what they plan would move dates 2027 already fixed. |

**FY2028 is the one that matters now**, and it is the first row: 567 events, 9 daily
routines, 6 titles with the year corrected automatically, and one error — day one of the
year-end count on Thursday 21 December 2028 with the count that completes it on Friday
the 15th, six days earlier. **It will not publish until that is settled.**

### Titles that still need a person

**19 titles carry a date or a year inside the text.** Six name a year and are corrected
automatically — "audited FY2027 accounts" becomes FY2028 — and the correction is listed
in the report so you can check it. The other 13 name a day of the month, and those are
**reported and not touched**, because the rules cannot tell which ones are supposed to
follow the event and which are quoting a policy. Read that list before publishing.

---

### What the generator checks before it will publish a year

Eight checks. Three are the brief's own; the other five were derived by measuring what
the approved 2027 calendar actually satisfies, because a rule that year breaks is a rule
that fires on every generated year and gets switched off.

| Check | Refuses to publish? |
| --- | --- |
| No event on a holiday, election day or closure day (Saturday only for outreaches) | Yes |
| No **major** event in Holy Week | Yes |
| One person may not lead two major events on one day | Yes |
| A board pack goes out exactly 7 days before its board meeting | Yes |
| A planning meeting is 14–28 days before what it plans | Yes |
| An event that continues another is on the next working day | Yes, if it comes first |
| No major event within 2 working days after an election | **No — warning** |
| Two major events on one day, or one lead with more than 3 events | **No — warning** |

The election check is a warning for a specific reason: **the approved 2027 calendar
breaks it.** The internal GMP audit on Tuesday 9 February 2027 is two working days after
the Saturday 6 February election. That may be deliberate — an internal audit is not a
public event and the restriction is on movement — or it may be something nobody caught.
Either way it is put in front of a person rather than decided automatically.

---

### Two things in the 2027 seed that need a decision

1. **Q4's board meeting is on the third Thursday (21 October 2027), not the fourth.**
   The other three quarters are on the fourth. The rules say the fourth. Unless the seed
   is confirmed as correct, next year's generator will place it on the fourth Thursday
   and the date will move.
2. **There are 13 stock counts, where the brief says 12.** The thirteenth is day one of
   the year-end count. That looks right, but it means "12 stock counts a year" is not a
   figure to check the generator against.

---

## 9. Re-importing the seed

Safe at any time. Events are matched on `event_id` and every write is an update of the
matching row, so a second import reports the same totals with **zero created** and
changes nothing. Correcting the seed file and re-importing applies exactly the
corrections.

The four seed files live in `backend/app/data/calendar/` and travel with the deploy. If
they are missing from the server the calendar cannot be imported, so a test asserts they
are present.
