"""Every screen on the menu can be granted to somebody.

The sidebar grew to 65 entries while `ALL_MODULES` stayed at 21, so 44 screens
-- Accounting, Profits, Wallet, Payroll, Quotations, Batches, Recalls and
everything added since -- could not be granted to anyone.

Nothing was exposed by it: the sidebar's gate ends in `return false`, so a key
the server does not know is hidden from every non-admin. They were simply
invisible with no way to turn them on, and the only sign was somebody asking
why a module they could see in the code never appeared for their staff.

Reads both files and compares. No database, no running app.
"""
import ast
import re
from pathlib import Path

import pytest

AUTH = Path(__file__).resolve().parents[1] / "app" / "api" / "auth.py"


def _find_ui():
    """AppMain.js, wherever this is being run from.

    In the repo it sits beside the backend. The test container mirrors only
    the backend and ships the frontend as a built bundle, so the source is
    genuinely absent there -- and a skip saying so is more honest than a
    failure that looks like drift.
    """
    here = Path(__file__).resolve()
    for base in here.parents:
        candidate = base / "frontend" / "src" / "AppMain.js"
        if candidate.exists():
            return candidate
    return None


UI = _find_ui()
needs_ui = pytest.mark.skipif(
    UI is None,
    reason="frontend/src/AppMain.js is not present here (backend-only tree)")


def _server_modules() -> list:
    """ALL_MODULES, read as a literal rather than imported.

    Importing app.api.auth pulls in the database engine and the whole
    application; this question needs neither.
    """
    tree = ast.parse(AUTH.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "ALL_MODULES":
                    return [e.value for e in node.value.elts
                            if isinstance(e, ast.Constant)]
    raise AssertionError("ALL_MODULES not found in auth.py")


def _server_labels() -> dict:
    tree = ast.parse(AUTH.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "MODULE_LABELS":
                    return {k.value: v.value
                            for k, v in zip(node.value.keys, node.value.values)
                            if isinstance(k, ast.Constant)
                            and isinstance(v, ast.Constant)}
    raise AssertionError("MODULE_LABELS not found in auth.py")


def _menu_modules() -> list:
    """The keys in the sidebar's GROUPS array, in menu order."""
    src = UI.read_text(encoding="utf-8")
    start = src.index("const GROUPS = [")
    end = re.search(r"\n   \];", src[start:])
    block = src[start:start + end.start()]
    out, seen = [], set()
    for key, _label, _icon in re.findall(
            r"\['([A-Za-z]+)','([^']*)','([^']*)'\]", block):
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


@needs_ui
def test_every_menu_entry_can_be_granted():
    menu = _menu_modules()
    server = set(_server_modules())
    assert menu, "no menu entries found -- has GROUPS been renamed?"
    missing = [m for m in menu if m not in server]
    assert not missing, (
        "%d screens are on the menu but not in ALL_MODULES, so they cannot be "
        "granted to anybody and are invisible to every non-admin: %s"
        % (len(missing), ", ".join(missing)))


@needs_ui
def test_every_grantable_module_is_on_the_menu():
    """The other direction: a column nobody can use is noise.

    A checkbox for a screen that does not exist teaches people the grid is
    approximate, which is how a real missing permission goes unnoticed.
    """
    menu = set(_menu_modules())
    # Reachable without a menu entry of its own, deliberately.
    EXEMPT = {
        'customerOrders',   # opened from Sales, and granted with it
        'userManagement',   # lives inside Settings
        'reports',          # reached from several screens
    }
    extra = [m for m in _server_modules() if m not in menu and m not in EXEMPT]
    assert not extra, (
        "ALL_MODULES offers %s, which no menu entry uses. Either add the "
        "screen or drop the key." % ", ".join(extra))


def test_every_module_has_a_label():
    labels = _server_labels()
    unlabelled = [m for m in _server_modules() if m not in labels]
    assert not unlabelled, (
        "these would show as a raw key in the access grid: %s"
        % ", ".join(unlabelled))


@needs_ui
def test_the_grid_does_not_carry_its_own_list():
    """It reads the server's list, because the server is what enforces it.

    The grid used to hold a hardcoded copy. A checkbox for a key the server
    does not know would tick, save, and do nothing at all.
    """
    src = UI.read_text(encoding="utf-8")
    assert "'/api/auth/modules/list'" in src, (
        "the access grid no longer fetches the server's module list")
    hardcoded = re.findall(
        r"\['staff','attendance','products','rawMaterials'[^\]]*\]", src)
    assert not hardcoded, (
        "a hardcoded module list is back in AppMain.js; it will drift from "
        "ALL_MODULES again")
