"""The debt screen may only read keys the debt API actually sends.

MALAKI PHARMARCY showed "Outstanding #0.00" against #802,700 genuinely
owed. Nothing was wrong with the money: the screen read
`summary.outstanding_balance` and the API has always sent `total_balance`.
`formatCurrency(undefined)` renders #0.00, so a key that does not exist
looks exactly like a settled account.

That failure is silent in both directions -- no console error, no HTTP
error, no test. This reads the two files and refuses a name that only one
side knows about. It needs no database and no running app.
"""
import ast
import re
from pathlib import Path

import pytest


def _find(*parts):
    """A repo file, wherever this is being run from.

    Counting parent directories broke the moment the suite ran anywhere
    but the repo root: in the test container the backend IS the root, so
    parents[2] pointed at "/" and both files came back missing. A missing
    file then read as a contract failure, which is the one thing this
    guard must never cry wolf about.
    """
    here = Path(__file__).resolve()
    for base in here.parents:
        candidate = base.joinpath(*parts)
        if candidate.exists():
            return candidate
    return None


API = _find("backend", "app", "api", "payment_tracking.py") or _find(
    "app", "api", "payment_tracking.py")
UI = _find("frontend", "src", "AppMain.js")

needs_api = pytest.mark.skipif(
    API is None, reason="payment_tracking.py is not present here")
needs_ui = pytest.mark.skipif(
    UI is None,
    reason="the frontend source is not shipped to the test container")


def _summary_keys_sent() -> set:
    """The literal keys of the `summary` dict in get_customer_debt_detail."""
    tree = ast.parse(API.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        if node.name != "get_customer_debt_detail":
            continue
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Dict):
                continue
            for key, value in zip(sub.keys, sub.values):
                if (isinstance(key, ast.Constant) and key.value == "summary"
                        and isinstance(value, ast.Dict)):
                    return {
                        k.value for k in value.keys
                        if isinstance(k, ast.Constant) and isinstance(k.value, str)
                    }
    raise AssertionError("summary dict not found in get_customer_debt_detail")


def _summary_keys_read() -> set:
    return set(re.findall(r"ptSelectedDebtor\.summary\.([A-Za-z_]+)",
                          UI.read_text(encoding="utf-8")))


@needs_api
@needs_ui
def test_the_debt_screen_reads_only_keys_the_api_sends():
    sent, read = _summary_keys_sent(), _summary_keys_read()
    assert read, "no summary reads found -- has the screen been renamed?"
    missing = read - sent
    assert not missing, (
        "The debt screen reads %s, which /debtors/{id} does not send. "
        "Every one renders as #0.00, which on this screen means 'paid up'. "
        "API sends: %s" % (sorted(missing), sorted(sent)))


@needs_api
@needs_ui
def test_the_outstanding_figure_is_not_formatted_as_a_plain_zero():
    """An absent balance must read as absent, never as zero."""
    ui = UI.read_text(encoding="utf-8")
    assert "const currencyOrUnknown" in ui, \
        "currencyOrUnknown helper is gone; a missing figure would read #0.00"
    for field in ("total_balance", "lifetime_billed", "lifetime_paid"):
        assert "currencyOrUnknown(ptSelectedDebtor.summary.%s)" % field in ui, \
            ("%s is no longer guarded -- if the API drops it the screen will "
             "report #0.00 rather than saying it does not know" % field)
