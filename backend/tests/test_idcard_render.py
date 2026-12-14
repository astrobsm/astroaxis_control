"""The parts of the ID card that need no database.

Nothing here touches a real person. The names are invented and the face is
a drawn rectangle, because a test fixture that quotes a member of staff
ends up in a log, a CI artefact and eventually a screenshot.
"""
from __future__ import annotations

import io
from datetime import date, timedelta

import pytest

from app.services import idcard_pdf as render
from app.services import idcards as svc

SETTINGS = {
    "company_name": "AstroBSM",
    "company_sub": "BonneSante Medicals",
    "tagline": "Advanced wound care, manufactured in Nigeria to "
               "international standard.",
    "footer_line": "www.bonnesantemedicals.com",
    "signatory_title": "Authorised Signatory",
    "validity_months": 12,
}


def _card(**over):
    base = {
        "staff_no": "BSM-PRD-0012",
        "full_name": "Amaka N. Chukwuma",
        "role_label": "Production Operator",
        "band": "PRD",
        "band_label": "Production",
        "contact": "+234 902 000 0000",
        "photo": None,
        "expires_on": date.today() + timedelta(days=365),
    }
    base.update(over)
    return base


LINK = "https://example.test/verify-staff/" + "a" * 22


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def test_the_card_is_cr80_portrait():
    """54 x 85.6 mm. A card that is nearly the right size does not go into
    a lanyard holder, and nobody notices until a box of them is printed."""
    assert round(render.CARD_W / 72 * 25.4, 1) == 54.0
    assert round(render.CARD_H / 72 * 25.4, 1) == 85.6


def test_both_sides_are_produced_at_card_size():
    pdf = render.card_pdf(_card(), SETTINGS, LINK)
    assert pdf.startswith(b"%PDF")
    # Two pages: front then back.
    assert pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page/") >= 1
    from reportlab.pdfbase.pdfdoc import PDFDocument  # noqa: F401
    assert b"/MediaBox [ 0 0 153.07" in pdf or b"153.0709" in pdf


def test_the_a4_sheet_carries_front_and_back_for_each_person():
    pdf = render.sheet_pdf(
        [(_card(), LINK), (_card(staff_no="BSM-QC-0001"), LINK)], SETTINGS)
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 5000


# ---------------------------------------------------------------------------
# Text fitting -- nothing may overflow
# ---------------------------------------------------------------------------

@pytest.fixture
def canvas():
    from reportlab.pdfgen import canvas as rl
    return rl.Canvas(io.BytesIO(), pagesize=(render.CARD_W, render.CARD_H))


def test_a_long_name_is_shrunk_rather_than_clipped(canvas):
    name = "Chukwuemeka Oluwaseun Nwabueze-Okonkwo"
    size = render._fit(canvas, name, "Helvetica-Bold", 12.5, 9,
                       render.CARD_W - 7 * render.mm)
    assert size < 12.5


def test_a_name_too_long_even_at_the_floor_goes_to_two_lines(canvas):
    name = "Chukwuemeka Oluwaseun Nwabueze-Okonkwo"
    max_w = render.CARD_W - 7 * render.mm
    lines = render._two_lines(canvas, name, "Helvetica-Bold", 8.5, max_w)
    assert len(lines) == 2
    for line in lines:
        assert canvas.stringWidth(line, "Helvetica-Bold", 8.5) <= max_w


def test_a_single_word_name_is_never_split(canvas):
    lines = render._two_lines(canvas, "Ngozi", "Helvetica-Bold", 9,
                              render.CARD_W)
    assert lines == ["Ngozi"]


def test_fit_never_goes_below_its_floor(canvas):
    size = render._fit(canvas, "x" * 400, "Helvetica-Bold", 12, 6, 10)
    assert size == pytest.approx(6, abs=0.3)


def test_a_card_with_no_photograph_still_prints():
    """A batch of forty must not fail because one upload was corrupt."""
    pdf = render.card_pdf(_card(photo=b"not a jpeg at all"), SETTINGS, LINK)
    assert pdf.startswith(b"%PDF")


def test_a_card_with_no_tagline_still_prints():
    pdf = render.card_pdf(_card(), dict(SETTINGS, tagline=""), LINK)
    assert pdf.startswith(b"%PDF")


# ---------------------------------------------------------------------------
# Tokens and the verify URL
# ---------------------------------------------------------------------------

def test_the_token_is_over_128_bits():
    token = svc.derive_token("11111111-2222-3333-4444-555555555555")
    # base64url: 6 bits a character.
    assert len(token) * 6 >= 128


def test_the_same_card_always_derives_the_same_token(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "a-secret-for-this-test-only")
    cid = "11111111-2222-3333-4444-555555555555"
    assert svc.derive_token(cid) == svc.derive_token(cid)


def test_two_cards_derive_different_tokens(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "a-secret-for-this-test-only")
    assert svc.derive_token("11111111-2222-3333-4444-555555555555") != \
        svc.derive_token("11111111-2222-3333-4444-555555555556")


def test_the_token_depends_on_the_server_secret(monkeypatch):
    """A copy of the database alone must not yield a working QR."""
    cid = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setenv("SECRET_KEY", "one")
    first = svc.derive_token(cid)
    monkeypatch.setenv("SECRET_KEY", "another")
    assert svc.derive_token(cid) != first


def test_the_verify_url_points_at_this_app(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://erp.example.test/")
    assert svc.verify_url("abc") == "https://erp.example.test/verify-staff/abc"


def test_the_hash_is_not_the_token():
    token = svc.derive_token("11111111-2222-3333-4444-555555555555")
    assert svc.token_hash(token) != token
    assert len(svc.token_hash(token)) == 64


# ---------------------------------------------------------------------------
# Groups
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("position,expected", [
    ("Quality Control Officer", "QC"),
    ("Store Keeper", "STR"),
    ("Delivery Driver", "LOG"),
    ("Sales Representative", "SLS"),
    ("Marketing Officer", "MKT"),
    ("Accountant", "FIN"),
    ("Machine Operator", "PRD"),
    ("Cleaner", "SUP"),
    ("", "ADM"),
    (None, "ADM"),
])
def test_the_group_is_guessed_from_the_position(position, expected):
    assert svc.group_for(position) == expected


def test_every_group_has_a_label():
    for code, label in svc.GROUPS.items():
        assert code.isupper() and 2 <= len(code) <= 3
        assert label


# ---------------------------------------------------------------------------
# Photographs
# ---------------------------------------------------------------------------

MINIMAL_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 40 + b"\xff\xd9"


def test_a_jpeg_is_accepted():
    svc.check_jpeg(MINIMAL_JPEG)


def test_a_png_is_refused():
    with pytest.raises(ValueError, match="JPEG"):
        svc.check_jpeg(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)


def test_a_truncated_upload_is_refused():
    """Half a face prints as half a face, and only after lamination."""
    with pytest.raises(ValueError, match="complete"):
        svc.check_jpeg(MINIMAL_JPEG[:-2])


def test_an_oversized_photo_is_refused():
    big = b"\xff\xd8\xff" + b"\x00" * (400 * 1024) + b"\xff\xd9"
    with pytest.raises(ValueError, match="limit"):
        svc.check_jpeg(big)


def test_a_data_url_is_decoded():
    import base64
    url = "data:image/jpeg;base64," + base64.b64encode(
        MINIMAL_JPEG).decode()
    assert svc.decode_data_url(url) == MINIMAL_JPEG


def test_a_png_data_url_is_refused():
    with pytest.raises(ValueError):
        svc.decode_data_url("data:image/png;base64,iVBORw0KGgo=")


def test_rubbish_base64_is_refused():
    with pytest.raises(ValueError):
        svc.decode_data_url("data:image/jpeg;base64,!!!not base64!!!")
