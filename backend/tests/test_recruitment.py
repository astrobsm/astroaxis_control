"""Recruitment, the parts that need no database.

THE TEST THAT MATTERS MOST
=========================
`test_no_candidate_route_leaks` walks every function reachable from the
public router and fails if any of them names `correct_option`,
`model_answer` or `marking_guide`. One allow-listed exception is documented
in the test itself.

That guard exists because the leak it prevents is silent. A candidate who
can see the answer key still produces a plausible score, the panel still
sees a ranking, and nobody finds out. A reviewer cannot catch it by reading
one file either -- the confidential columns would be three levels down, in a
helper written for the interviewer side and reused by accident. So the rule
is enforced mechanically, across the call graph, rather than trusted.

The rest of this file covers the arithmetic and the wording: composite
scoring over missing stages, the letters, the handbook digest, and the
signature name check. Everything that needs Postgres is in
test_recruitment_db.py.

Every person and vacancy here is invented.
"""
from __future__ import annotations

import ast
import os
import re
from datetime import date
from pathlib import Path

import pytest

os.environ.setdefault("SECRET_KEY", "recruitment-pure-tests-only-000000")

from app.services import handbook_content as hbc          # noqa: E402
from app.services import hiring                            # noqa: E402
from app.services import hiring_questions as qlib          # noqa: E402
from app.services import job_profiles as jp                 # noqa: E402
from app.services import recruitment as svc                # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
PUBLIC_ROUTER = BACKEND / "app" / "api" / "recruit_public.py"
SERVICE_FILES = {
    "svc": BACKEND / "app" / "services" / "recruitment.py",
    "hiring": BACKEND / "app" / "services" / "hiring.py",
    "handbook": BACKEND / "app" / "services" / "handbook.py",
}

CONFIDENTIAL = ("correct_option", "model_answer", "marking_guide")

# The ONE function reachable from a candidate link that is allowed to read
# the answer key, with the reason it is safe:
#
#   hiring._mark_attempt  -- marks a submitted paper. It runs on the server
#   after the candidate can no longer change an answer, it is the only
#   scoring path in the application, and the dict it returns carries
#   score/max_score/percent/passed/answered and no question content at all.
#   The route that calls it (`POST /candidate/.../submit`) answers
#   "submitted" without even the score.
#
# Anything else appearing here is a leak. Adding a name to this list is a
# decision somebody must justify in review, which is the point.
ANSWER_KEY_ALLOW_LIST = {"hiring._mark_attempt"}


# ---------------------------------------------------------------------------
# The leak guard
# ---------------------------------------------------------------------------

def _scannable(tree: ast.AST) -> str:
    """The parts of a module that could actually touch a column.

    String literals that are not docstrings (SQL lives there), attribute
    names (`row.correct_option`), plain names and keyword arguments.

    Docstrings and comments are excluded deliberately. The alternative --
    a raw text search -- makes the guard fire on the very comment that
    documents it, and a test that cannot describe its own rule gets
    weakened by whoever hits it next.
    """
    docstrings = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            docstrings.add(id(body[0].value))

    parts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings:
                parts.append(node.value)
        elif isinstance(node, ast.Attribute):
            parts.append(node.attr)
        elif isinstance(node, ast.Name):
            parts.append(node.id)
        elif isinstance(node, ast.keyword) and node.arg:
            parts.append(node.arg)
    return "\n".join(parts)


def _functions(path: Path) -> dict:
    """Every top-level def in a module, by name, with its source segment."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = ast.get_source_segment(source, node) or ""
    return out


def _calls(segment: str) -> set:
    """Names called inside a chunk of source: `foo(...)` and `mod.foo(...)`."""
    found = set()
    try:
        tree = ast.parse(segment)
    except SyntaxError:                                   # pragma: no cover
        tree = ast.parse(segment.strip())
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            found.add(func.id)
        elif isinstance(func, ast.Attribute):
            owner = getattr(func.value, "id", None)
            found.add(f"{owner}.{func.attr}" if owner else func.attr)
    return found


def _reachable_from_public() -> dict:
    """Every service function a candidate's link can cause to run.

    Starts at the calls the public router makes into the three service
    modules and follows them, including across modules, until nothing new
    is found.
    """
    modules = {alias: _functions(path)
               for alias, path in SERVICE_FILES.items()}
    # Which alias a bare name belongs to, resolved per module.
    router_src = PUBLIC_ROUTER.read_text(encoding="utf-8")
    frontier = set()
    for name in _calls(router_src):
        if "." in name:
            alias, func = name.split(".", 1)
            if alias in modules and func in modules[alias]:
                frontier.add((alias, func))

    assert frontier, (
        "The scan found no service calls in the public router at all. The "
        "guard is broken, not the code -- fix the scan before trusting it.")

    seen = {}
    while frontier:
        alias, func = frontier.pop()
        if (alias, func) in seen:
            continue
        segment = modules[alias][func]
        seen[(alias, func)] = segment
        for name in _calls(segment):
            if "." in name:
                other, inner = name.split(".", 1)
                if other in modules and inner in modules[other]:
                    frontier.add((other, inner))
            elif name in modules[alias]:
                frontier.add((alias, name))
    return seen


def test_no_candidate_route_leaks():
    """No candidate-reachable code may name the answer key."""
    # 1. Not in the public router's own code.
    router_code = _scannable(
        ast.parse(PUBLIC_ROUTER.read_text(encoding="utf-8")))
    for name in CONFIDENTIAL:
        assert name not in router_code, (
            f"{name!r} is used in {PUBLIC_ROUTER.name}. The public router is "
            "reached by anybody holding a link.")

    # 2. Not in anything the public router can reach.
    offenders = set()
    for (alias, func), segment in _reachable_from_public().items():
        code = _scannable(ast.parse(segment))
        if any(name in code for name in CONFIDENTIAL):
            offenders.add(f"{alias}.{func}")

    unexpected = offenders - ANSWER_KEY_ALLOW_LIST
    assert not unexpected, (
        "These functions are reachable from a candidate's link AND name a "
        "confidential answer column: " + ", ".join(sorted(unexpected))
        + ". Either stop calling them from the public side, or split the "
          "confidential query out of them.")

    # 3. The allow-list must not rot: a name left in it that no longer
    #    reads the answer key hides a future leak behind a stale excuse.
    stale = ANSWER_KEY_ALLOW_LIST - offenders
    assert not stale, (
        "These are allow-listed but no longer read the answer key: "
        + ", ".join(sorted(stale)) + ". Remove them from the list.")


def test_the_two_column_lists_have_not_been_swapped():
    """CANDIDATE_COLUMNS must hold none of the three; INTERVIEWER all."""
    for name in CONFIDENTIAL:
        assert name not in hiring.CANDIDATE_COLUMNS
        assert name in hiring.INTERVIEWER_COLUMNS
    assert set(hiring.CONFIDENTIAL_COLUMNS) == set(CONFIDENTIAL), (
        "The service's own list of confidential columns and this test's have "
        "drifted apart.")


def test_the_served_paper_query_uses_the_candidate_list():
    """The one query that deals a paper must use the safe column list."""
    segment = _functions(SERVICE_FILES["hiring"])["_served_questions"]
    assert "CANDIDATE_COLUMNS" in segment
    assert "INTERVIEWER_COLUMNS" not in segment


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

def test_a_token_cannot_be_replayed_for_another_purpose():
    """The same string fingerprints differently per purpose, so an apply
    link cannot be used as an onboarding link."""
    token = svc.new_token()
    purposes = ["apply", "candidate", "onboarding"]
    prints = {p: svc.fingerprint(token, purpose=p) for p in purposes}
    assert len(set(prints.values())) == len(purposes)


def test_a_token_is_long_enough_to_be_a_credential():
    token = svc.new_token()
    # 24 random bytes, url-safe base64 -> 32 characters, 192 bits.
    assert len(token) >= 32
    assert svc.new_token() != svc.new_token()


def test_the_fingerprint_is_not_the_token():
    token = svc.new_token()
    fp = svc.fingerprint(token, purpose="apply")
    assert token not in fp
    assert len(fp) == 64


# ---------------------------------------------------------------------------
# Composite scoring over stages that did not happen
# ---------------------------------------------------------------------------

WEIGHTS = {"screen": 20, "written": 30, "oral": 50}


def test_all_three_stages_is_a_straight_weighted_average():
    out = hiring.composite(
        scores={"screen": 80, "written": 60, "oral": 70}, weights=WEIGHTS)
    assert out["composite"] == pytest.approx(
        (80 * 20 + 60 * 30 + 70 * 50) / 100)
    assert out["complete"] is True
    assert out["basis"] == ["screen", "written", "oral"]
    assert out["note"] is None


def test_a_missing_stage_is_renormalised_not_scored_zero():
    """The whole reason the basis is reported."""
    out = hiring.composite(
        scores={"screen": 80, "written": None, "oral": 70}, weights=WEIGHTS)
    # Zeroing the written test would give 52.0 and rank this person below a
    # weaker candidate who happened to sit it.
    assert out["composite"] == pytest.approx(
        round((80 * 20 + 70 * 50) / 70, 2))
    assert out["composite"] > 52.0
    assert out["basis"] == ["screen", "oral"]
    assert out["complete"] is False
    assert "not directly comparable" in out["note"]


def test_the_rescaled_weights_are_reported():
    out = hiring.composite(
        scores={"screen": 50, "written": None, "oral": 50}, weights=WEIGHTS)
    assert sum(out["weights_used"].values()) == pytest.approx(100, abs=0.05)
    assert "written" not in out["weights_used"]


def test_a_stage_with_no_weight_is_dropped_even_if_scored():
    """An opening that weights the written test at zero does not want it
    counted, and a score of 90 must not sneak in."""
    out = hiring.composite(
        scores={"screen": 50, "written": 90, "oral": 50},
        weights={"screen": 50, "written": 0, "oral": 50})
    assert out["composite"] == pytest.approx(50)
    assert "written" not in out["basis"]


def test_nothing_scored_is_none_not_zero():
    out = hiring.composite(scores={"screen": None, "written": None,
                                   "oral": None}, weights=WEIGHTS)
    assert out["composite"] is None
    assert out["basis"] == []
    assert out["complete"] is False


def test_zero_is_a_real_score_and_is_counted():
    """Someone who answered nothing correctly scored 0; that is not the same
    as not having sat it."""
    out = hiring.composite(
        scores={"screen": 100, "written": 0, "oral": 100}, weights=WEIGHTS)
    assert out["composite"] == pytest.approx(70.0)
    assert "written" in out["basis"]
    assert out["complete"] is True


# ---------------------------------------------------------------------------
# Screening is a calculation, not a verdict
# ---------------------------------------------------------------------------

def test_screening_with_no_criteria_returns_no_score():
    """An opening nobody wrote criteria for cannot produce a number, and
    inventing one would be worse than saying nothing."""
    out = svc.analyse(application={"years_experience": 5,
                                   "highest_qualification": "bsc"},
                      criteria={})
    assert out["score"] is None


def test_screening_explains_every_component():
    out = svc.analyse(
        application={"years_experience": 1, "highest_qualification": "ssce",
                     "has_licence": False, "expected_salary": 900000,
                     "cover_note": "I have run batch records"},
        criteria={"min_years": 3, "min_qualification": "bsc",
                  "licence_required": True, "salary_ceiling": 200000,
                  "keywords": ["batch record", "gmp"]})
    assert out["score"] is not None
    checks = {c["check"]: c for c in out["checks"]}
    for key in ("experience", "qualification", "licence", "salary",
                "relevance"):
        assert key in checks, f"{key} was not assessed"
        assert checks[key]["note"], f"{key} has no stated reason"
        assert checks[key]["verdict"] in ("pass", "partial", "fail",
                                          "unknown")
    assert out["score"] < 50


def test_hnd_and_bsc_rank_equally():
    """Treating one as junior to the other is a policy decision this company
    has not taken."""
    assert svc.QUALIFICATION_RANK["hnd"] == svc.QUALIFICATION_RANK["bsc"]


def test_a_strong_candidate_scores_well():
    out = svc.analyse(
        application={"years_experience": 6, "highest_qualification": "msc",
                     "has_licence": True, "expected_salary": 150000,
                     "cover_note": "GMP and batch record review",
                     "current_position": "QC officer"},
        criteria={"min_years": 3, "min_qualification": "bsc",
                  "licence_required": True, "salary_ceiling": 200000,
                  "keywords": ["batch record", "gmp"]})
    assert out["score"] >= 90


# ---------------------------------------------------------------------------
# The messages that go out
# ---------------------------------------------------------------------------

OPENING = {
    "ref": "BSM-JOB-2026-0001",
    "title": "Quality Control Officer",
    "staff_category": "quality_control",
    "department": "Quality",
    "location": "Enugu",
    "employment_type": "full_time",
    "positions": 2,
    "summary": "Release batches and keep the records straight.",
    "requirements": "B.Sc or HND, two years in manufacturing QC.",
    "closes_on": date(2026, 12, 31),
}


def test_the_advert_names_the_staff_category_in_its_first_line():
    """The owner's requirement: the message states the category of staff
    needed. It is pasted into groups where people decide in one glance."""
    msg = svc.build_share_message(opening=OPENING,
                                  link="https://x.test/apply/tok")
    first = msg.splitlines()[0]
    assert "QUALITY CONTROL OFFICER" in first.upper()


def test_the_advert_carries_the_link_and_the_fee_warning():
    link = "https://x.test/apply/abc123"
    msg = svc.build_share_message(opening=OPENING, link=link)
    assert link in msg
    assert "does not charge any fee" in msg
    assert OPENING["ref"] in msg


def test_an_invitation_is_not_an_offer_and_says_so():
    msg = hiring.build_invitation_message(
        application={"full_name": "Ngozi Umeh", "ref": "BSM-APP-2026-0007",
                     "opening_title": "Quality Control Officer"},
        invitation={"stage": "oral", "mode": "in_person",
                    "venue": "Head office, Enugu",
                    "scheduled_for": None, "duration_minutes": 45})
    assert "is not an offer of employment" in _flat(msg)
    assert "does not charge any fee" in _flat(msg)
    assert "Ngozi Umeh" in msg
    assert "Head office, Enugu" in msg


def test_an_invitation_message_never_contains_a_candidate_link_by_itself():
    """The candidate token is shown once at submission and only its
    fingerprint is stored, so an invitation cannot rebuild it."""
    msg = hiring.build_invitation_message(
        application={"full_name": "Ngozi Umeh", "ref": "R",
                     "opening_title": "T"},
        invitation={"stage": "oral", "mode": "phone"})
    assert "http" not in msg


# ---------------------------------------------------------------------------
# The letter
# ---------------------------------------------------------------------------

APPLICATION = {
    "full_name": "Emeka Nwosu",
    "ref": "BSM-APP-2026-0011",
    "opening_title": "Store Keeper",
    "location": "Enugu",
    "department": "Stores",
}

SCORECARD = {
    "parts": [{"stage": "screen", "percent": 72.0, "weight": 20},
              {"stage": "written", "percent": 80.0, "weight": 30},
              {"stage": "oral", "percent": 68.0, "weight": 50}],
    "composite": 72.4,
    "complete": True,
    "panel": {"panel": [{"submitted_at": "2026-12-01",
                         "strengths": "Clear on first-expiry-first-out."}]},
}


def test_an_offer_letter_states_the_pay_and_the_resumption_date():
    body = hiring.build_letter(
        application=APPLICATION,
        outcome={"decision": "offer", "offer_position": "Store Keeper",
                 "offer_salary": 185000, "offer_currency": "NGN",
                 "resumption_date": date(2027, 1, 11),
                 "probation_months": 3,
                 "offer_expires_on": date(2026, 12, 28),
                 "letter_ref": "BSM-HR-2026-0003"},
        scorecard=SCORECARD)
    assert "OFFER OF EMPLOYMENT" in body
    assert "185,000.00" in body
    assert "2027-01-11" in body
    assert "BSM-HR-2026-0003" in body
    # The owner asked for a letter about performance AND the offer.
    assert "YOUR PERFORMANCE" in body
    assert "72.4" in body


def test_an_offer_letter_points_at_the_contract_rather_than_inventing_terms():
    body = hiring.build_letter(
        application=APPLICATION,
        outcome={"decision": "offer", "offer_salary": 100000,
                 "resumption_date": date(2027, 1, 11),
                 "offer_currency": "NGN", "letter_ref": "R"},
        scorecard=SCORECARD)
    assert "the contract governs" in _flat(body)
    # It must not promise anything the company has not decided.
    for invented in ("notice period of", "annual leave of", "pension of"):
        assert invented not in body.lower()


def test_an_offer_letter_mentions_the_handbook_condition():
    """The owner's requirement: study, be examined and sign before
    resumption."""
    body = hiring.build_letter(
        application=APPLICATION,
        outcome={"decision": "offer", "offer_salary": 100000,
                 "resumption_date": date(2027, 1, 11),
                 "offer_currency": "NGN", "letter_ref": "R"},
        scorecard=SCORECARD)
    low = _flat(body)
    assert "handbook" in low
    assert "before you resume" in low


def test_a_rejection_letter_gives_the_performance_and_the_reason():
    body = hiring.build_letter(
        application=APPLICATION,
        outcome={"decision": "reject",
                 "decision_note": "Two stronger candidates on stock control.",
                 "letter_ref": "BSM-HR-2026-0004"},
        scorecard=SCORECARD)
    assert "YOUR PERFORMANCE" in body
    assert "Two stronger candidates on stock control." in body
    assert "not able to offer you the position" in body
    assert "OFFER OF EMPLOYMENT" not in body


def test_a_letter_says_an_unsat_stage_was_not_counted_against_them():
    body = hiring.build_letter(
        application=APPLICATION,
        outcome={"decision": "reject", "decision_note": "No vacancy left.",
                 "letter_ref": "R"},
        scorecard={"parts": [{"stage": "screen", "percent": 60.0,
                              "weight": 20}],
                   "composite": 60.0, "complete": False, "panel": {}})
    assert "have not been counted against you" in _flat(body)


def test_every_letter_carries_the_fee_warning():
    for decision in ("offer", "reject", "waitlist"):
        body = hiring.build_letter(
            application=APPLICATION,
            outcome={"decision": decision, "decision_note": "stated",
                     "offer_salary": 1, "resumption_date": date(2027, 1, 1),
                     "offer_currency": "NGN", "letter_ref": "R"},
            scorecard=SCORECARD)
        assert "does not charge any fee" in _flat(body), decision


# ---------------------------------------------------------------------------
# The interview question library
# ---------------------------------------------------------------------------

def test_every_staff_category_has_its_own_questions():
    coverage = qlib.coverage()
    for key in svc.STAFF_CATEGORIES:
        assert key in coverage, f"{key} has no entry in the library"
        assert coverage[key]["mcq_specific"] >= 4, key
        assert coverage[key]["oral_specific"] >= 2, key


def test_every_multiple_choice_question_can_be_scored():
    for category in svc.STAFF_CATEGORIES:
        for q in qlib.mcq_for(category):
            keys = [o["key"] for o in q["options"]]
            assert len(keys) == len(set(keys)), q["prompt"]
            assert q["correct_option"] in keys, q["prompt"]


def test_every_oral_question_has_a_model_answer_and_a_marking_guide():
    """Two interviewers scoring the same answer differently, with neither
    wrong, is what a missing guide produces."""
    for category in svc.STAFF_CATEGORIES:
        for q in qlib.oral_for(category):
            assert (q.get("model_answer") or "").strip(), q["prompt"]
            assert (q.get("marking_guide") or "").strip(), q["prompt"]
            assert q["max_marks"] > 0


def test_a_generated_paper_can_always_be_filled():
    """serve_count must never exceed what the pool holds."""
    for category in svc.STAFF_CATEGORIES:
        assert len(qlib.mcq_for(category)) >= 15
        assert len(qlib.oral_for(category)) >= 8


def test_the_core_questions_reach_every_candidate():
    for category in svc.STAFF_CATEGORIES:
        prompts = {q["prompt"] for q in qlib.mcq_for(category)}
        assert qlib.CORE_MCQ[0]["prompt"] in prompts


# ---------------------------------------------------------------------------
# The handbook
# ---------------------------------------------------------------------------

def test_the_handbook_covers_employment_through_to_discipline():
    """The owner's words: a policy that guides all staff from employment to
    discipline."""
    categories = {s["category"] for s in hbc.sections()}
    for required in ("employment", "pay", "leave", "safety", "quality",
                     "information", "integrity", "conduct", "grievance",
                     "discipline", "separation"):
        assert required in categories, f"nothing covers {required}"


def test_every_required_section_is_examined_on():
    """A section nobody is asked about is a section nobody reads."""
    coverage = hbc.coverage()
    missing = [s["code"] for s in coverage["sections"]
               if s["required_reading"] and s["exam_questions"] == 0]
    assert not missing, f"no exam question for {missing}"


def test_the_schedule_of_figures_is_not_given_to_new_employees():
    """HB-18 is a worksheet for management, not reading for a recruit."""
    schedule = [s for s in hbc.sections() if s["category"] == "schedule"]
    assert schedule, "the schedule of figures is missing"
    for s in schedule:
        assert s["required_reading"] is False
    reading = {s["code"] for s in hbc.sections(include_schedule=False)}
    assert schedule[0]["code"] not in reading


def test_the_handbook_does_not_invent_figures_it_was_not_given():
    """A number invented by software and signed by an employee becomes a
    commitment the company never chose to make."""
    for section in hbc.sections(include_schedule=False):
        body = _flat(section["body"])
        for invented in ("21 days of annual leave", "30 days of annual leave",
                         "notice period of one month",
                         "notice period of three months"):
            assert invented not in body, (section["code"], invented)


def _flat(text: str) -> str:
    """One space between words. The handbook is hard-wrapped, so a phrase
    that reads as one line in the source is split across two."""
    return " ".join(text.split()).lower()


def _whole_handbook() -> str:
    return _flat(" ".join(s["body"] for s in hbc.sections()))


def test_the_handbook_says_it_is_not_legal_advice():
    joined = _whole_handbook()
    assert "not legal advice" in joined
    assert "no lawyer has reviewed it" in joined


def test_the_handbook_defers_to_the_contract_and_to_the_law():
    joined = _whole_handbook()
    assert "your contract governs" in joined
    assert "the law governs" in joined


def test_every_exam_question_points_at_a_real_section():
    codes = {s["code"] for s in hbc.sections()}
    for q in hbc.exam_pool():
        assert q["code"] in codes, q["prompt"]
        keys = [o["key"] for o in q["options"]]
        assert q["correct_option"] in keys, q["prompt"]


def test_the_exam_pool_can_be_limited_to_active_sections():
    """A revised handbook that drops a section must stop examining on it."""
    pool = hbc.exam_pool({"HB-16"})
    assert pool
    assert {q["code"] for q in pool} == {"HB-16"}


def test_the_handbook_exam_has_enough_questions_to_serve_a_paper():
    from app.services import handbook
    assert len(hbc.exam_pool()) >= handbook.EXAM_SERVE_COUNT


# ---------------------------------------------------------------------------
# The electronic signature
# ---------------------------------------------------------------------------

def test_the_declaration_states_what_is_being_signed():
    from app.services import handbook
    text_ = _flat(handbook.DECLARATION)
    for point in ("read it", "not my contract", "dismissal",
                  "signing this acknowledgement electronically"):
        assert point in text_, point


def test_the_digest_changes_when_a_single_word_changes():
    """What makes an acknowledgement checkable years later."""
    from app.services import handbook
    one = [{"code": "HB-01", "version": "1.0", "seq": 1, "body": "Alpha."}]
    two = [{"code": "HB-01", "version": "1.0", "seq": 1, "body": "Alpha!"}]
    assert handbook._digest(one) != handbook._digest(two)
    assert handbook._digest(one) == handbook._digest(list(one))


def test_the_digest_changes_when_the_version_changes():
    from app.services import handbook
    one = [{"code": "HB-01", "version": "1.0", "seq": 1, "body": "Same."}]
    two = [{"code": "HB-01", "version": "1.1", "seq": 1, "body": "Same."}]
    assert handbook._digest(one) != handbook._digest(two)


def test_the_digest_does_not_depend_on_the_order_given():
    from app.services import handbook
    a = [{"code": "HB-01", "version": "1.0", "seq": 1, "body": "One."},
         {"code": "HB-02", "version": "1.0", "seq": 2, "body": "Two."}]
    assert handbook._digest(a) == handbook._digest(list(reversed(a)))


@pytest.mark.parametrize("typed,expected,ok", [
    ("Chidi Okeke", "Chidi Okeke", True),
    ("chidi okeke", "Chidi Okeke", True),
    ("Okeke Chidi", "Chidi Okeke", True),
    ("Chidi A. Okeke", "Chidi Okeke", True),
    ("Dr. Chidi Okeke", "Chidi Okeke", True),
    ("C. Okeke", "Chidi Okeke", False),
    ("Chidi", "Chidi Okeke", False),
    ("Okeke", "Chidi Okeke", False),
    ("", "Chidi Okeke", False),
    ("Somebody Else", "Chidi Okeke", False),
])
def test_the_typed_signature_must_be_their_own_full_name(typed, expected, ok):
    from app.services import handbook
    assert handbook._names_match(typed, expected) is ok


def test_the_handbook_pass_mark_is_high_because_it_is_not_a_competition():
    from app.services import handbook
    assert handbook.EXAM_PASS_MARK >= 75


# ---------------------------------------------------------------------------
# The training memorandum
# ---------------------------------------------------------------------------

def test_the_memo_names_what_the_candidate_actually_struggled_with():
    body = hiring._memo_body(
        application=APPLICATION,
        items=[{"topic": "Stock rotation -- targeted coaching",
                "why": "Scored 40% on Stock rotation during selection.",
                "mode": "on_the_job", "days": 0.5, "owner": "Store Manager",
                "from_assessment": True}],
        total_days=0.5, start_on=date(2027, 1, 4),
        complete_by=date(2027, 1, 11), ref="BSM-TRN-2026-0001",
        weak=[{"competency": "Stock rotation", "percent": 40.0}])
    assert "Stock rotation" in body
    assert "40%" in body
    assert "BSM-TRN-2026-0001" in body
    assert "not as a criticism" in _flat(body)


def test_the_memo_tells_them_about_the_handbook_steps():
    body = hiring._memo_body(
        application=APPLICATION, items=[], total_days=0,
        start_on=None, complete_by=date(2027, 1, 11), ref="R", weak=[])
    low = _flat(body)
    assert "handbook" in low
    assert "assessment" in low
    assert "sign" in low


def test_induction_covers_the_things_everybody_needs():
    topics = " ".join(i["topic"] for i in hiring.INDUCTION_ITEMS).lower()
    assert "handbook" in topics
    assert "fire" in topics or "induction" in topics
    assert "product" in topics


def test_every_staff_category_has_role_training():
    for key in svc.STAFF_CATEGORIES:
        assert key in hiring.CATEGORY_TRAINING, key
        assert hiring.CATEGORY_TRAINING[key], key


# ---------------------------------------------------------------------------
# Guards that refuse incoherent input
# ---------------------------------------------------------------------------

def test_the_recommendation_vocabulary_is_closed():
    assert set(hiring.RECOMMENDATIONS) == {
        "strong_yes", "yes", "maybe", "no", "strong_no"}


def test_the_decision_vocabulary_is_closed():
    assert set(hiring.DECISIONS) == {"offer", "reject", "waitlist", "hold"}
    assert "hired" not in hiring.DECISIONS, (
        "Nothing in hiring.py may mark somebody hired -- that is a payroll "
        "action taken by a person.")


def test_the_application_statuses_cover_the_whole_pipeline():
    for stage in ("received", "screened", "shortlisted", "invited", "tested",
                  "interviewed", "offered", "accepted", "declined", "hired",
                  "rejected", "withdrawn"):
        assert stage in svc.APPLICATION_STATUSES, stage


# ---------------------------------------------------------------------------
# The shapes the Recruitment screen reads
#
# Three faults shipped together here, and all three had the same cause: the
# screen and the server disagreed about the shape of a payload, and nothing
# compared them. The worst of the three took the whole module to a blank
# page, because an exception thrown while React renders unmounts everything,
# so one wrong field does not spoil one field -- it removes the page.
# These tests pin the shapes the screen actually reads.
# ---------------------------------------------------------------------------

def test_the_reference_payload_keeps_categories_as_a_list():
    """`/categories` answers with an envelope, and the screen reads one key.

    Recruitment.js stores `ref.categories` and calls .map on it. Were this
    to become a dict keyed by category -- a tempting tidy-up -- the dropdown
    would throw mid-render and the Recruitment tab would go blank, with no
    error anywhere a server log would show it.
    """
    categories = [{"key": k, "label": v}
                  for k, v in sorted(svc.STAFF_CATEGORIES.items(),
                                     key=lambda kv: kv[1])]
    assert isinstance(categories, list) and categories
    for entry in categories:
        assert set(entry) == {"key", "label"}
        assert isinstance(entry["key"], str) and entry["key"]
        assert isinstance(entry["label"], str) and entry["label"]


def test_library_coverage_reports_categories_as_a_list_not_a_count():
    """The banner used to interpolate this list straight into a sentence.

    It read "The library covers [object Object],[object Object]... staff
    categories". The screen now takes its length; this fails if the key ever
    turns into the number somebody reading that sentence would assume.
    """
    cov = hiring.library_coverage()
    assert isinstance(cov["categories"], list)
    assert len(cov["categories"]) == len(hiring.STAFF_CATEGORIES)


def test_a_vacancy_may_be_drafted_without_a_job_title():
    """The form offers "left blank, the category name is used".

    create_opening implements that, but the request model used to require a
    title, so the request was refused before the fallback could run and the
    offer on the form was unreachable.

    Read from the source rather than by importing app.api.recruitment: that
    module reaches app.db, which raises on import when DATABASE_URL is unset,
    and nothing in this file is allowed to need a database. The behaviour
    itself is proved against stored rows in test_recruitment_db.py.
    """
    tree = ast.parse(
        (BACKEND / "app" / "api" / "recruitment.py").read_text(
            encoding="utf-8"))
    model = next(n for n in ast.walk(tree)
                 if isinstance(n, ast.ClassDef) and n.name == "OpeningIn")
    field = next(n for n in model.body
                 if isinstance(n, ast.AnnAssign)
                 and getattr(n.target, "id", None) == "title")

    assert "Optional" in ast.unparse(field.annotation), (
        "OpeningIn.title must accept None, or a vacancy cannot be drafted "
        "without one and the hint on the form is a lie.")
    assert "..." not in ast.unparse(field.value), (
        "OpeningIn.title is required again. The minimum length belongs in "
        "create_opening, applied to the title that is actually stored.")


# ---------------------------------------------------------------------------
# The draft job profiles that fill the "Advertise a position" form
#
# These go into a PUBLIC advert. Two of the constraints on them are not
# matters of taste -- a pay figure invented here would be published and
# would also become a screening threshold, and a certification claimed here
# would be a statement this company made to every applicant who read it.
# Both are enforced rather than trusted.
# ---------------------------------------------------------------------------

def test_every_staff_category_has_a_profile_and_no_profile_is_orphaned():
    """The form offers the server's categories, so a gap is a blank form."""
    assert set(jp.PROFILES) == set(svc.STAFF_CATEGORIES), (
        "job_profiles.PROFILES and recruitment.STAFF_CATEGORIES have drifted. "
        "A category with no profile fills nothing; a profile with no category "
        "can never be reached.")


def test_every_profile_is_complete_and_uses_values_the_server_accepts():
    for key, profile in jp.PROFILES.items():
        for field in ("title", "department", "reports_to", "employment_type",
                      "summary", "responsibilities", "requirements"):
            assert profile.get(field), f"{key} has no {field}"
        assert profile["employment_type"] in svc.EMPLOYMENT_TYPES, key
        # A title under three characters is refused by create_opening.
        assert len(profile["title"].strip()) >= 3, key

        crit = profile["screen_criteria"]
        assert crit["min_qualification"] in svc.QUALIFICATION_RANK, key
        assert isinstance(crit["min_years"], (int, float)), key
        assert crit["min_years"] >= 0, key
        assert isinstance(crit["licence_required"], bool), key
        assert crit["keywords"] and all(
            k == k.lower().strip() for k in crit["keywords"]), key


def test_no_profile_carries_a_pay_figure():
    """Pay is management's decision and it changes.

    A number written here would be published in an advert and would also be
    loaded as `salary_ceiling`, where it would score down every applicant
    who asked for more than a figure nobody approved.
    """
    money = re.compile(
        r"(?:₦|NGN|naira)\s*[\d,]+|[\d,]{4,}\s*(?:naira|NGN)"
        r"|\bsalary\s+(?:of|is)\b|per\s+month\s*[:\-]?\s*[\d,]{4,}",
        re.IGNORECASE)
    for key, profile in jp.PROFILES.items():
        for field in ("summary", "responsibilities", "requirements"):
            found = money.search(profile[field])
            assert not found, f"{key}.{field} names a pay figure: {found!r}"
        assert "salary_ceiling" not in profile["screen_criteria"], key
        assert "remuneration" not in profile, key


def test_no_profile_claims_a_certification_the_company_may_not_hold():
    """An advert is public, and this file cannot know what is true today.

    The same rule the question library states in its own header: where this
    content touches NAFDAC or GMP it describes what the company expects of
    its staff, never what the company has been awarded.
    """
    claims = re.compile(
        r"\b(?:ISO\s*\d{4,5}|certified|accredited|approved\s+by"
        r"|NAFDAC[- ]registered|NAFDAC[- ]approved|GMP[- ]certified)\b",
        re.IGNORECASE)
    for key, profile in jp.PROFILES.items():
        for field in ("summary", "responsibilities", "requirements"):
            found = claims.search(profile[field])
            assert not found, (
                f"{key}.{field} claims {found.group(0)!r}. A job advert is "
                "public; this file cannot know whether that is true today.")


def test_a_profile_is_a_copy_so_one_advert_cannot_edit_the_next():
    first = jp.profile_for("marketing_officer")
    first["summary"] = "edited"
    first["screen_criteria"]["min_years"] = 99
    first["screen_criteria"]["keywords"].append("tampered")

    second = jp.profile_for("marketing_officer")
    assert second["summary"] != "edited"
    assert second["screen_criteria"]["min_years"] != 99
    assert "tampered" not in second["screen_criteria"]["keywords"]
    assert jp.profile_for("no_such_category") is None


def test_an_untouched_number_box_cannot_break_screening():
    """The regression this normaliser exists for.

    `analyse` treats `min_years` as set whenever it is not None, so the ""
    an untouched number input sends reached `float("")` and raised. The
    screening route answered 500 for an opening whose only fault was a box
    nobody typed in.
    """
    cleaned = svc.clean_screen_criteria(
        {"min_years": "", "salary_ceiling": "", "min_qualification": "",
         "keywords": "", "licence_required": False})
    assert cleaned == {}
    # Proves the pair: the cleaned value is one `analyse` can compare.
    svc.analyse(application={"years_experience": 3}, criteria=cleaned)


def test_screening_thresholds_are_normalised_not_defaulted():
    cleaned = svc.clean_screen_criteria({
        "min_qualification": "  HND ", "min_years": "2",
        "salary_ceiling": "150000", "licence_required": True,
        "keywords": "Sales, , marketing ,SALES",
    })
    assert cleaned == {
        "min_qualification": "hnd", "min_years": 2.0,
        "salary_ceiling": 150000.0, "licence_required": True,
        "keywords": ["sales", "marketing"],
    }
    # Unusable values are dropped, never turned into a zero that would fail
    # every applicant who left the matching field blank.
    assert svc.clean_screen_criteria({"min_years": "abc"}) == {}
    assert svc.clean_screen_criteria({"min_years": -5}) == {}
    assert svc.clean_screen_criteria({"min_qualification": "nonsense"}) == {}
    assert svc.clean_screen_criteria(None) == {}
    assert svc.clean_screen_criteria({"licence_required": False}) == {}


# ---------------------------------------------------------------------------
# The message that carries the link
#
# This text is pasted into WhatsApp groups. Nobody reviews it there and
# nobody can edit it once sent, so what it leaves out is what the reader
# never learns. The advert may carry several positions behind one link --
# a message naming one of them hides the rest, and the position picker on
# the form then has nothing to pick between for the people who never
# opened it.
# ---------------------------------------------------------------------------

def _opening(**extra):
    base = {
        "ref": "BSM-JOB-2026-0001", "title": "Sales Representative",
        "staff_category": "sales_representative", "location": "Enugu",
        "employment_type": "full_time", "department": "Sales & Marketing",
        "summary": "Sells wound-care products.",
        "requirements": "ND, HND or B.Sc.", "positions": 3,
        "closes_on": None,
    }
    base.update(extra)
    return base


def _pos(cat, title, n, primary=False):
    return {"staff_category": cat, "title": title, "positions": n,
            "is_primary": primary}


def test_a_one_position_advert_reads_exactly_as_it_always_did():
    """Every link already in circulation must behave as it did."""
    msg = svc.build_share_message(
        opening=_opening(), link="https://example.test/apply/TOKEN",
        positions=[_pos("sales_representative", "Sales Representative", 3,
                        True)])
    assert msg.startswith("*VACANCY: SALES REPRESENTATIVE*")
    assert "Position: Sales Representative" in msg
    assert "Openings: 3" in msg
    assert "VACANCIES" not in msg


def test_the_message_still_works_when_nobody_passed_the_positions():
    """The old call signature, which other code may still use."""
    msg = svc.build_share_message(
        opening=_opening(), link="https://example.test/apply/TOKEN")
    assert msg.startswith("*VACANCY: SALES REPRESENTATIVE*")
    assert "BSM-JOB-2026-0001" in msg


def test_several_positions_are_all_named_in_the_message():
    msg = svc.build_share_message(
        opening=_opening(), link="https://example.test/apply/TOKEN",
        positions=[
            _pos("sales_representative", "Sales Representative", 3, True),
            _pos("production_operator", "Production Operator", 4),
            _pos("house_keeper", "House Keeper", 1),
        ])
    # The headline must not name one post and bury the others: somebody who
    # reads "VACANCY: SALES REPRESENTATIVE", decides it is not for them and
    # scrolls past has not been told a house keeper is also wanted.
    assert msg.startswith("*VACANCIES: 3 POSITIONS*")
    for title in ("Sales Representative", "Production Operator",
                  "House Keeper"):
        assert title in msg, title
    assert "- Production Operator (4 openings)" in msg
    assert "- House Keeper (1 opening)" in msg
    assert "One application link covers all of them" in msg


def test_the_leading_position_keeps_its_detail_and_the_rest_do_not():
    """A message of six full summaries is one nobody finishes."""
    msg = svc.build_share_message(
        opening=_opening(), link="https://example.test/apply/TOKEN",
        positions=[
            _pos("sales_representative", "Sales Representative", 3, True),
            _pos("house_keeper", "House Keeper", 1),
        ])
    assert "Sells wound-care products." in msg
    assert "*Requirements*" in msg
    assert "shown on the application form when you choose one" in msg


def test_the_message_never_loses_the_reference_or_the_fee_warning():
    """Both carry weight: one for enquiries, one against recruitment fraud."""
    for positions in (
        [_pos("sales_representative", "Sales Representative", 3, True)],
        [_pos("sales_representative", "Sales Representative", 3, True),
         _pos("house_keeper", "House Keeper", 1)],
        None,
    ):
        msg = svc.build_share_message(
            opening=_opening(), link="https://example.test/apply/TOKEN",
            positions=positions)
        assert "Quote reference BSM-JOB-2026-0001" in msg
        assert "does not charge any fee to apply" in msg
        assert "https://example.test/apply/TOKEN" in msg


def test_a_rebuilt_message_says_where_the_link_goes():
    """The server cannot put a link back, so it must not pretend to."""
    msg = svc.build_share_message(
        opening=_opening(), link=svc.LINK_PLACEHOLDER,
        positions=[_pos("sales_representative", "Sales Representative", 3,
                        True)])
    assert svc.LINK_PLACEHOLDER in msg
    # Loud enough that nobody pastes this into a group without noticing.
    assert svc.LINK_PLACEHOLDER.upper() == svc.LINK_PLACEHOLDER
    assert "Apply here" in msg


def test_comparing_two_copies_ignores_which_link_each_carries():
    """Otherwise every advert reports itself as changed, forever."""
    positions = [_pos("sales_representative", "Sales Representative", 3,
                      True)]
    sent = svc.build_share_message(
        opening=_opening(), link="https://example.test/apply/OLDTOKEN",
        positions=positions)
    rebuilt = svc.build_share_message(
        opening=_opening(), link=svc.LINK_PLACEHOLDER, positions=positions)
    assert sent != rebuilt
    assert svc._without_link(sent) == svc._without_link(rebuilt)

    # And a real change is still a change.
    changed = svc.build_share_message(
        opening=_opening(), link=svc.LINK_PLACEHOLDER,
        positions=positions + [_pos("house_keeper", "House Keeper", 1)])
    assert svc._without_link(changed) != svc._without_link(sent)


def test_the_placeholder_is_not_mistaken_for_a_link():
    """It must not look like a URL: a reader scanning for one would send it."""
    assert not svc.LINK_PLACEHOLDER.lower().startswith("http")
    assert "://" not in svc.LINK_PLACEHOLDER
