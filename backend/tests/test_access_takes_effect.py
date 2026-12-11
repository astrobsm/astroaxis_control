"""Granting a module takes effect on reload, not on next login.

Okoye Ijeoma had `paymentReconciliation` granted. The grant was stored
correctly -- 65 rows, that one set to true -- and she still could not see the
screen, because the app read her access from the LOGIN response and only
re-fetched it when it was absent, which it never is. Her menu was frozen at
whatever was true when she signed in, and nothing told her or the admin why.

The obvious fix was impossible until now: the only endpoint returning a user's
access required admin, so a member of staff could not ask what they themselves
were allowed to open.

Static checks on the two files. No database, no running app.
"""
import re
from pathlib import Path

import pytest

AUTH = Path(__file__).resolve().parents[1] / "app" / "api" / "auth.py"


def _find_ui():
    for base in Path(__file__).resolve().parents:
        candidate = base / "frontend" / "src" / "AppMain.js"
        if candidate.exists():
            return candidate
    return None


UI = _find_ui()
needs_ui = pytest.mark.skipif(
    UI is None,
    reason="frontend/src/AppMain.js is not present here (backend-only tree)")


def test_a_user_can_ask_what_they_may_open():
    src = AUTH.read_text(encoding="utf-8")
    assert '@router.get("/modules/access/me")' in src, (
        "there is no endpoint a non-admin can call for their own access, so "
        "their menu can only ever come from the login response")

    block = src[src.index('@router.get("/modules/access/me")'):]
    block = block[:block.index("@router.", 10)]
    assert "require_authenticated_user" in block, (
        "asking what you yourself may open must not require admin")
    assert "require_admin" not in block


def test_the_literal_route_is_declared_before_the_pattern():
    """/me must not be parsed as a UUID.

    FastAPI matches in declaration order, so /modules/access/{user_id}
    declared first would swallow "me" and reject it as a malformed UUID.
    """
    src = AUTH.read_text(encoding="utf-8")
    me = src.index('@router.get("/modules/access/me")')
    pattern = src.index('@router.get("/modules/access/{user_id}")')
    assert me < pattern, (
        "/modules/access/me is declared after /modules/access/{user_id}; it "
        "will be matched as a user id and 422")


def test_absence_is_not_permission():
    """A module with no stored row must not default to granted."""
    src = AUTH.read_text(encoding="utf-8")
    block = src[src.index("async def get_my_module_access"):]
    block = block[:block.index("@router.", 10)]
    assert 'm == "dashboard"' in block or "m == 'dashboard'" in block, (
        "the default for a non-admin must be the dashboard only")
    assert "is_admin" in block, "an admin still sees everything"


@needs_ui
def test_the_client_asks_the_server_rather_than_trusting_the_login():
    src = UI.read_text(encoding="utf-8")
    assert "'/api/auth/modules/access/me'" in src, (
        "the app no longer re-fetches module access, so a grant will not take "
        "effect until the user signs in again")

    # The old shape: fetch ONLY when the login response had nothing.
    stale = re.search(
        r"if \(currentUser\.module_access\) \{\s*setMyModuleAccess\("
        r"currentUser\.module_access\);\s*\} else \{", src)
    assert stale is None, (
        "the login snapshot is being used INSTEAD of asking the server; an "
        "access change made while somebody is signed in will be invisible "
        "to them")


def _ui_file(name):
    for base in Path(__file__).resolve().parents:
        candidate = base / "frontend" / "src" / name
        if candidate.exists():
            return candidate
    return None


@pytest.mark.skipif(_ui_file("PaymentReconciliation.js") is None,
                    reason="frontend sources are not present here")
def test_the_reconciliation_buttons_are_not_gated_on_a_role():
    """The screen and its actions must obey ONE rule.

    Okoye Ijeoma was granted Payment Reconciliation, the menu appeared, the
    API was changed to honour the grant -- and she still could do nothing,
    because the screen hid both buttons behind a client-side isAdmin() check.
    A second rule in the client that contradicts the server does not make
    anything safer; it makes a granted feature look broken.

    The server still decides. A refusal arrives as a message you can read,
    which beats a button that is not there.
    """
    src = _ui_file("PaymentReconciliation.js").read_text(encoding="utf-8")
    assert "const admin = isAdmin()" not in src, (
        "PaymentReconciliation hides its actions behind a role check again; "
        "a user granted the module will see a screen that does nothing")
    assert ", isAdmin }" not in src, "the role helper is imported again"
    assert "{admin &&" not in src, "an action is gated on the role flag"
    # The actions must still exist.
    for label in ("The money arrived", "It never arrived"):
        assert label in src, f"the '{label}' action has gone"


@pytest.mark.skipif(_ui_file("TakePaymentDialog.js") is None,
                    reason="frontend sources are not present here")
def test_the_payment_dialog_is_not_gated_on_a_role():
    src = _ui_file("TakePaymentDialog.js").read_text(encoding="utf-8")
    assert "isAdmin" not in src, (
        "the payment dialog gates on a role; whoever may open it may use it")


@pytest.mark.skipif(_ui_file("AppMain.js") is None,
                    reason="frontend sources are not present here")
def test_both_customer_forms_handle_the_duplicate_check():
    """Two forms add a customer. Both must open the dialog, not throw.

    The duplicate check answers 409 with `detail` as an OBJECT. The second
    form saves through the shared `saveItem` helper, which did
    `new Error(detail)` -- so a salesperson was shown "Error saving customer:
    [object Object]" and could not add the customer at all.
    """
    src = _ui_file("AppMain.js").read_text(encoding="utf-8")

    assert src.count("setDupeCheck({ entered:") >= 2, (
        "only one customer form opens the duplicate dialog; the other will "
        "throw the raw 409 body at the user")

    # The helper must never hand an object to new Error().
    assert "function detailText(" in src, (
        "saveItem has no way to turn a non-string detail into a message")
    assert "throw new Error((await res.json()).detail || 'Save failed')" not in src, (
        "saveItem stringifies `detail` directly again; a validation error or "
        "the duplicate check will print [object Object]")


@pytest.mark.skipif(_ui_file("AppMain.js") is None,
                    reason="frontend sources are not present here")
def test_a_validation_error_names_the_field():
    """FastAPI sends a LIST of objects for a validation failure.

    Printing that as-is tells a user nothing about which field was wrong.
    """
    src = _ui_file("AppMain.js").read_text(encoding="utf-8")
    block = src[src.index("function detailText("):]
    block = block[:block.index("async function saveItem")]
    assert "Array.isArray(detail)" in block, (
        "detailText does not handle the list form, which is what every "
        "validation failure returns")
    assert "d.loc" in block, "the field name is what makes the message useful"
