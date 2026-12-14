"""A modal must render wherever the button that opens it lives.

TakePaymentDialog was mounted inside the Returns block. Pressing "Mark Paid"
on the Sales screen set its state and rendered nothing at all, so the button
looked dead -- no error, no console message, nothing to debug. The same was
true of DuplicateCustomerDialog, which could only have appeared while you were
looking at Returns.

A modal mounted inside one screen's block only exists on that screen. These
have to sit above every `activeModule` block, inside the page wrapper.

Reads AppMain.js and checks where they are. No browser, no database.
"""
import re
from pathlib import Path

import pytest


def _find_ui():
    for base in Path(__file__).resolve().parents:
        candidate = base / "frontend" / "src" / "AppMain.js"
        if candidate.exists():
            return candidate
    return None


UI = _find_ui()
pytestmark = pytest.mark.skipif(
    UI is None,
    reason="frontend/src/AppMain.js is not present here (backend-only tree)")

# Modal -> the state that opens it. Each must be mounted above every
# activeModule block.
GLOBAL_MODALS = {
    "TakePaymentDialog": "{receiptFor && (",
    "DuplicateCustomerDialog": "{dupeCheck && (",
}


def _is_above_every_module_block(src: str, needle: str) -> bool:
    """True when nothing gates this mount on a particular screen."""
    pos = src.index(needle)
    before = src[:pos]
    wrapper = before.rfind("main-wrapper")
    guards = list(re.finditer(r"\{activeModule === '([A-Za-z]+)'", before))
    if not guards:
        return True
    # The mount is safe when the last screen-specific guard appears BEFORE the
    # page wrapper -- i.e. it is not inside any of them.
    return guards[-1].start() < wrapper


def _trapping_block(src: str, needle: str) -> str:
    pos = src.index(needle)
    guards = list(re.finditer(r"\{activeModule === '([A-Za-z]+)'", src[:pos]))
    return guards[-1].group(1) if guards else "none"


@pytest.mark.parametrize("modal,needle", sorted(GLOBAL_MODALS.items()))
def test_the_modal_renders_on_every_screen(modal, needle):
    src = UI.read_text(encoding="utf-8")
    assert needle in src, f"{modal} is no longer mounted at all"
    assert _is_above_every_module_block(src, needle), (
        f"{modal} is mounted inside the '{_trapping_block(src, needle)}' "
        f"screen. Every button that opens it from another screen will set "
        f"the state and render nothing, which looks like a dead button.")


@pytest.mark.parametrize("modal,needle", sorted(GLOBAL_MODALS.items()))
def test_the_modal_is_mounted_once(modal, needle):
    """Two mounts means two dialogs stacked on one click."""
    src = UI.read_text(encoding="utf-8")
    assert src.count(needle) == 1, (
        f"{modal} is mounted {src.count(needle)} times")


def test_mark_paid_opens_the_payment_dialog():
    """Not the old flag endpoint, which recorded no money.

    Thirty orders worth 2.65m carry a paid flag with nothing behind them
    because this button used to set one.
    """
    src = UI.read_text(encoding="utf-8")
    # Non-greedy across everything: `[^>]*` breaks on the `=>` inside the
    # onClick handler, which is how this regex silently matched nothing.
    buttons = re.findall(r"<button.*?>Mark Paid</button>", src, re.S)
    assert buttons, "the Mark Paid button has gone"
    for b in buttons:
        assert "setReceiptFor" in b, (
            "a Mark Paid button does not open the payment dialog: " + b[:160])
    assert "markOrderAsPaid(order.id)" not in src, (
        "a Mark Paid button still calls the flag-only path")
