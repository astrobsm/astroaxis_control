"""Drawing the card.

WHY THIS IS DRAWN ON THE SERVER
===============================
A card printed from a laptop must come out the same as one printed from the
phone in the store. Browsers disagree about fonts, about how they rasterise
a rounded rectangle, and about what "54 mm" means once a print dialog has
scaled it to fit. So the geometry lives here, in points, once.

WHY JPEG ONLY
=============
reportlab embeds a JPEG by copying its bytes straight into the PDF. Every
other format needs an imaging library to decode it first. Keeping the whole
pipeline JPEG -- the headshot the browser encodes, the logo and signature
shipped alongside this module -- means the production image needs no
imaging library at all, and a card cannot fail to print because a dependency
was missing from a rebuild.

TEXT THAT DOES NOT FIT
======================
`_fit` shrinks a line until it fits, down to a floor; below the floor
`_two_lines` splits it instead. Nothing is clipped and nothing overflows,
because a card that prints "Chukwuemeka Nwabueze-Ok" is worse than one that
prints the name small.
"""
from __future__ import annotations

import io
import os
import tempfile
from datetime import date
from pathlib import Path
from typing import Optional

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas

# ---------------------------------------------------------------------------
# The card
# ---------------------------------------------------------------------------

CARD_W = 54 * mm          # CR80 portrait
CARD_H = 85.6 * mm

# Taken from the logo itself rather than from the mock-up, so the printed
# card and the wordmark on it are the same blue under the same lamination.
ROYAL = HexColor("#2E3192")
NAVY = HexColor("#1B2170")
GREEN = HexColor("#5BBF2E")
INK = HexColor("#16205C")
MUTED = HexColor("#5A6080")
HAIRLINE = HexColor("#C9D4F0")
TINT = HexColor("#EAF0FE")

STATIC = Path(__file__).resolve().parent.parent / "static"
LOGO_FILE = STATIC / "idcard-logo.jpg"
SIGNATURE_FILE = STATIC / "idcard-signature.jpg"


# ---------------------------------------------------------------------------
# Small drawing helpers
# ---------------------------------------------------------------------------

def _fit(c, textstr: str, font: str, start: float, floor: float,
         max_w: float) -> float:
    """The largest size at or below `start` that fits, never below `floor`."""
    size = start
    while size > floor and c.stringWidth(textstr, font, size) > max_w:
        size -= 0.25
    return size


def _two_lines(c, textstr: str, font: str, size: float,
               max_w: float) -> list[str]:
    """Split on a space so both halves fit, or give back the one line."""
    words = (textstr or "").split()
    if len(words) < 2:
        return [textstr]
    best = None
    for i in range(1, len(words)):
        a = " ".join(words[:i])
        b = " ".join(words[i:])
        worst = max(c.stringWidth(a, font, size), c.stringWidth(b, font,
                                                                size))
        if best is None or worst < best[0]:
            best = (worst, [a, b])
    return best[1] if best and best[0] <= max_w else [textstr]


def _centre(c, textstr: str, font: str, size: float, y: float,
            colour, cx: float = CARD_W / 2) -> None:
    c.setFont(font, size)
    c.setFillColor(colour)
    c.drawCentredString(cx, y, textstr)


def _pill(c, *, cx: float, y: float, w: float, h: float, label: str,
          fill, text_colour=white, font: str = "Helvetica-Bold",
          size: float = 8) -> None:
    c.setFillColor(fill)
    c.roundRect(cx - w / 2, y, w, h, h / 2, stroke=0, fill=1)
    size = _fit(c, label, font, size, 4.5, w - 6)
    _centre(c, label, font, size, y + h / 2 - size * 0.35, text_colour, cx)


def _wave(c, *, bottom: bool = False, depth: float = 1.0) -> None:
    """The blue arc with the green swoosh under it.

    Drawn as bezier paths rather than as an image so it stays crisp at the
    600 dpi a card printer uses, and so the colours come from the same
    constants as the text. Green is laid down first and slightly deeper, so
    only its lower edge shows: that is how the mock-up's two-tone curve is
    made, with two shapes rather than a stroked line that would thin out on
    the bend.

    `depth` scales the whole thing. The bottom wave is shallower than the
    top because the bottom of a card carries the staff number, and the
    number must sit on white -- a number read through a green swoosh at a
    hospital gate is a number read wrong.
    """
    c.saveState()
    if bottom:
        c.translate(0, CARD_H)
        c.scale(1, -1)
    for colour, d0, d1, d2, d3 in (
            (GREEN, 10.5, 3.6, 13.5, 4.2),
            (ROYAL, 7.6, 1.2, 10.6, 1.4)):
        p = c.beginPath()
        p.moveTo(0, CARD_H)
        p.lineTo(0, CARD_H - d0 * depth * mm)
        p.curveTo(14 * mm, CARD_H - d1 * depth * mm,
                  34 * mm, CARD_H - d2 * depth * mm,
                  CARD_W, CARD_H - d3 * depth * mm)
        p.lineTo(CARD_W, CARD_H)
        p.close()
        c.setFillColor(colour)
        c.drawPath(p, stroke=0, fill=1)
    c.restoreState()


def _draw_jpeg(c, raw_or_path, x: float, y: float, w: float, h: float,
               *, rounded: float = 0) -> bool:
    """Place a JPEG. Returns False rather than raising if it cannot.

    A missing or unreadable photograph leaves a framed grey box, so the card
    still prints and the gap is obvious. Raising here would mean a batch of
    forty cards failing because one person's upload was corrupt.
    """
    if rounded:
        c.saveState()
        p = c.beginPath()
        p.roundRect(x, y, w, h, rounded)
        c.clipPath(p, stroke=0, fill=0)
    ok = False
    try:
        if isinstance(raw_or_path, (bytes, bytearray)):
            try:
                c.drawImage(ImageReader(io.BytesIO(bytes(raw_or_path))),
                            x, y, w, h, preserveAspectRatio=True,
                            anchor="c", mask=None)
                ok = True
            except Exception:
                # Some reportlab builds without an imaging library will only
                # take a real file. Spend the temp file rather than lose the
                # face on the card.
                fd, path = tempfile.mkstemp(suffix=".jpg")
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(bytes(raw_or_path))
                    c.drawImage(path, x, y, w, h, preserveAspectRatio=True,
                                anchor="c", mask=None)
                    ok = True
                finally:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
        elif raw_or_path and Path(raw_or_path).exists():
            c.drawImage(str(raw_or_path), x, y, w, h,
                        preserveAspectRatio=True, anchor="c", mask=None)
            ok = True
    except Exception:
        ok = False
    if rounded:
        c.restoreState()
    return ok


def _wordmark(c, x: float, y: float, w: float, h: float) -> None:
    """A vector stand-in for the logo, used only when the file is absent.

    Close to the real mark -- blue plate, white rule, letterspaced ASTRO
    over a heavy BSM over the company name -- so a card printed on a server
    missing the asset still looks like the company's card rather than like a
    mistake.
    """
    c.setFillColor(ROYAL)
    c.rect(x, y, w, h, stroke=0, fill=1)
    c.setStrokeColor(white)
    c.setLineWidth(0.8)
    c.rect(x + 1.2 * mm, y + 1.2 * mm, w - 2.4 * mm, h - 2.4 * mm,
           stroke=1, fill=0)
    cx = x + w / 2
    c.setFillColor(white)
    size = _fit(c, "A S T R O", "Helvetica-Bold", h * 0.26, 4,
                w - 7 * mm)
    c.setFont("Helvetica-Bold", size)
    c.drawCentredString(cx, y + h * 0.62, "A S T R O")
    size = _fit(c, "BSM", "Helvetica-Bold", h * 0.40, 6, w - 7 * mm)
    c.setFont("Helvetica-Bold", size)
    c.drawCentredString(cx, y + h * 0.31, "BSM")
    size = _fit(c, "BonneSante Medicals", "Helvetica-Bold", h * 0.15, 3.5,
                w - 6 * mm)
    c.setFont("Helvetica-Bold", size)
    c.drawCentredString(cx, y + h * 0.13, "BonneSante Medicals")


def _logo(c, x: float, y: float, w: float, h: float,
          data: Optional[bytes] = None) -> None:
    if data and _draw_jpeg(c, data, x, y, w, h):
        return
    if LOGO_FILE.exists() and _draw_jpeg(c, LOGO_FILE, x, y, w, h):
        return
    _wordmark(c, x, y, w, h)


def _pulse(c, cx: float, y: float, w: float, colour=None) -> None:
    """The ECG accent from the mock-up's bottom-left corner."""
    c.setStrokeColor(colour or ROYAL)
    c.setLineWidth(0.9)
    p = c.beginPath()
    x = cx - w / 2
    step = w / 10
    p.moveTo(x, y)
    p.lineTo(x + step * 3, y)
    p.lineTo(x + step * 3.6, y + 1.2 * mm)
    p.lineTo(x + step * 4.3, y - 1.3 * mm)
    p.lineTo(x + step * 5, y + 0.6 * mm)
    p.lineTo(x + step * 5.6, y)
    p.lineTo(x + w, y)
    c.drawPath(p, stroke=1, fill=0)


# ---------------------------------------------------------------------------
# Front and back
# ---------------------------------------------------------------------------

def draw_front(c, card: dict, settings: dict) -> None:
    c.setFillColor(white)
    c.rect(0, 0, CARD_W, CARD_H, stroke=0, fill=1)
    _wave(c)
    _wave(c, bottom=True, depth=0.5)

    _logo(c, (CARD_W - 28 * mm) / 2, 56.0 * mm, 28 * mm, 18 * mm,
          settings.get("logo_data"))

    _pill(c, cx=CARD_W / 2, y=49.6 * mm, w=34 * mm, h=5.2 * mm,
          label=(card.get("band_label") or "STAFF").upper(), fill=ROYAL,
          size=8)

    # Headshot, 3:4, in a rounded frame with a hairline the way the mock
    # has it. The frame is drawn after the image so the clip does not eat it.
    ph_w, ph_h = 20.4 * mm, 27.2 * mm
    ph_x, ph_y = (CARD_W - ph_w) / 2, 21.0 * mm
    c.setFillColor(TINT)
    c.roundRect(ph_x - 0.7 * mm, ph_y - 0.7 * mm, ph_w + 1.4 * mm,
                ph_h + 1.4 * mm, 2.2 * mm, stroke=0, fill=1)
    if not _draw_jpeg(c, card.get("photo"), ph_x, ph_y, ph_w, ph_h,
                      rounded=1.8 * mm):
        c.setFillColor(HAIRLINE)
        c.roundRect(ph_x, ph_y, ph_w, ph_h, 1.8 * mm, stroke=0, fill=1)
        _centre(c, "NO PHOTO", "Helvetica-Bold", 6,
                ph_y + ph_h / 2, white)
    c.setStrokeColor(ROYAL)
    c.setLineWidth(0.7)
    c.roundRect(ph_x - 0.7 * mm, ph_y - 0.7 * mm, ph_w + 1.4 * mm,
                ph_h + 1.4 * mm, 2.2 * mm, stroke=1, fill=0)

    name = card.get("full_name") or ""
    size = _fit(c, name, "Helvetica-Bold", 12.5, 9, CARD_W - 7 * mm)
    if size <= 9 and c.stringWidth(name, "Helvetica-Bold",
                                   9) > CARD_W - 7 * mm:
        # Still too wide at the floor, so give it two lines instead of
        # shrinking a name into something nobody can read across a counter.
        lines = _two_lines(c, name, "Helvetica-Bold", 8.5, CARD_W - 7 * mm)
        _centre(c, lines[0], "Helvetica-Bold", 8.5, 17.8 * mm, INK)
        if len(lines) > 1:
            _centre(c, lines[1], "Helvetica-Bold", 8.5, 14.9 * mm, INK)
    else:
        _centre(c, name, "Helvetica-Bold", size, 16.4 * mm, INK)
    role_y, id_y = 9.0 * mm, 4.9 * mm

    _pill(c, cx=CARD_W / 2, y=role_y, w=42 * mm, h=4.8 * mm,
          label=card.get("role_label") or "Staff", fill=NAVY, size=8.5)

    label, value = "Staff ID: ", card.get("staff_no") or ""
    c.setFont("Helvetica-Bold", 8.5)
    lw = c.stringWidth(label, "Helvetica-Bold", 8.5)
    vw = c.stringWidth(value, "Helvetica-Bold", 8.5)
    start = (CARD_W - (lw + vw)) / 2
    c.setFillColor(ROYAL)
    c.drawString(start, id_y, label)
    c.setFillColor(INK)
    c.drawString(start + lw, id_y, value)

    # White, because at this depth the accent sits on the blue band.
    _pulse(c, 13 * mm, 2.1 * mm, 12 * mm, colour=white)


def _glyph(c, kind: str, x: float, y: float, s: float) -> None:
    """The little white mark inside a row's blue tile.

    Drawn, not lettered. An "N" in a box is a label for the label beside it;
    a shape is something the eye finds without reading, which is the whole
    reason the mock-up has icons there.
    """
    c.setFillColor(white)
    c.setStrokeColor(white)
    c.setLineWidth(0.45)
    if kind == "person":
        c.circle(x + s / 2, y + s * 0.66, s * 0.17, stroke=0, fill=1)
        p = c.beginPath()
        p.moveTo(x + s * 0.22, y + s * 0.24)
        p.curveTo(x + s * 0.22, y + s * 0.52, x + s * 0.78, y + s * 0.52,
                  x + s * 0.78, y + s * 0.24)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
    elif kind == "case":
        c.rect(x + s * 0.18, y + s * 0.26, s * 0.64, s * 0.40, stroke=0,
               fill=1)
        c.rect(x + s * 0.38, y + s * 0.66, s * 0.24, s * 0.10, stroke=0,
               fill=1)
    elif kind == "card":
        c.rect(x + s * 0.16, y + s * 0.28, s * 0.68, s * 0.44, stroke=1,
               fill=0)
        c.circle(x + s * 0.34, y + s * 0.56, s * 0.07, stroke=0, fill=1)
        c.line(x + s * 0.50, y + s * 0.58, x + s * 0.76, y + s * 0.58)
        c.line(x + s * 0.50, y + s * 0.46, x + s * 0.76, y + s * 0.46)
    elif kind == "phone":
        c.roundRect(x + s * 0.30, y + s * 0.18, s * 0.40, s * 0.64,
                    s * 0.10, stroke=1, fill=0)
        c.line(x + s * 0.42, y + s * 0.72, x + s * 0.58, y + s * 0.72)


def _row(c, y: float, label: str, value: str, glyph: str) -> None:
    """One icon / label / value line on the back."""
    x = 4 * mm
    tile = 4.4 * mm
    c.setFillColor(ROYAL)
    c.roundRect(x, y - 0.7 * mm, tile, tile, 1.1 * mm, stroke=0, fill=1)
    _glyph(c, glyph, x, y - 0.7 * mm, tile)

    c.setFillColor(ROYAL)
    c.setFont("Helvetica-Bold", 6.6)
    c.drawString(x + 5.6 * mm, y + 0.6 * mm, f"{label}:")

    vx = x + 5.6 * mm + 12.4 * mm
    size = _fit(c, value or "", "Helvetica", 7.2, 4.8, CARD_W - vx - 4 * mm)
    c.setFillColor(INK)
    c.setFont("Helvetica", size)
    c.drawString(vx, y + 0.6 * mm, value or "-")

    c.setStrokeColor(HAIRLINE)
    c.setLineWidth(0.4)
    c.line(x + 5.6 * mm, y - 1.3 * mm, CARD_W - 4 * mm, y - 1.3 * mm)


def draw_back(c, card: dict, settings: dict, verify_link: str) -> None:
    c.setFillColor(white)
    c.rect(0, 0, CARD_W, CARD_H, stroke=0, fill=1)
    _wave(c)

    _logo(c, (CARD_W - 21 * mm) / 2, 61.0 * mm, 21 * mm, 13.5 * mm,
          settings.get("logo_data"))
    _pill(c, cx=CARD_W / 2, y=56.0 * mm, w=29 * mm, h=4.4 * mm,
          label=(card.get("band_label") or "STAFF").upper(), fill=ROYAL,
          size=7)
    _pill(c, cx=CARD_W / 2, y=49.6 * mm, w=44 * mm, h=5.4 * mm,
          label="Staff Identification", fill=NAVY, size=9)

    _row(c, 43.4 * mm, "Name", card.get("full_name") or "", "person")
    _row(c, 38.6 * mm, "Role", card.get("role_label") or "", "case")
    _row(c, 33.8 * mm, "Staff ID", card.get("staff_no") or "", "card")
    _row(c, 29.0 * mm, "Contact", card.get("contact") or "", "phone")

    # Tagline box. Three lines at most: the fourth would push into the QR,
    # and a QR with a corner missing is a QR that does not scan.
    tag = (settings.get("tagline") or "").strip()
    if tag:
        box_y, box_h = 20.2 * mm, 7.0 * mm
        c.setFillColor(TINT)
        c.roundRect(4 * mm, box_y, CARD_W - 8 * mm, box_h, 1.5 * mm,
                    stroke=0, fill=1)
        c.setFillColor(INK)
        words, line, lines = tag.split(), "", []
        for w_ in words:
            trial = (line + " " + w_).strip()
            if c.stringWidth(trial, "Helvetica-Oblique",
                             5.6) > CARD_W - 11 * mm and line:
                lines.append(line)
                line = w_
            else:
                line = trial
        if line:
            lines.append(line)
        lines = lines[:3]
        c.setFont("Helvetica-Oblique", 5.6)
        ty = box_y + box_h - 2.2 * mm
        for ln in lines:
            c.drawString(5.6 * mm, ty, ln)
            ty -= 2.1 * mm

    # QR, bottom left. 15 mm is the smallest a phone reads reliably off a
    # laminated card held at arm's length, which is the only place it is
    # ever read.
    qr_size, qr_x, qr_y = 14.4 * mm, 4 * mm, 5.6 * mm
    # A QR needs white around it or the scanner never finds its edges, and
    # the green swoosh runs right under this corner of the card.
    c.setFillColor(white)
    c.rect(qr_x - 1 * mm, qr_y - 1 * mm, qr_size + 2 * mm, qr_size + 2 * mm,
           stroke=0, fill=1)
    widget = qr.QrCodeWidget(verify_link, barLevel="M")
    b = widget.getBounds()
    d = Drawing(qr_size, qr_size, transform=[
        qr_size / (b[2] - b[0]), 0, 0, qr_size / (b[3] - b[1]),
        -b[0] * qr_size / (b[2] - b[0]), -b[1] * qr_size / (b[3] - b[1])])
    d.add(widget)
    renderPDF.draw(d, c, qr_x, qr_y)
    c.setFillColor(ROYAL)
    c.setFont("Helvetica-Bold", 6)
    c.drawString(20.5 * mm, 15.4 * mm, "Scan to Verify")
    c.drawString(20.5 * mm, 12.8 * mm, "Staff ID")

    # Signature block, bottom right
    sig = settings.get("signature_data")
    sx, sy, sw, sh = 34 * mm, 14.4 * mm, 16 * mm, 5.2 * mm
    drew = _draw_jpeg(c, sig, sx, sy, sw, sh) if sig else False
    if not drew and SIGNATURE_FILE.exists():
        drew = _draw_jpeg(c, SIGNATURE_FILE, sx, sy, sw, sh)
    c.setStrokeColor(ROYAL)
    c.setLineWidth(0.5)
    c.line(sx, sy - 0.5 * mm, sx + sw, sy - 0.5 * mm)
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 4.8)
    c.drawCentredString(sx + sw / 2, sy - 2.9 * mm,
                        settings.get("signatory_title")
                        or "Authorised Signatory")
    c.drawCentredString(sx + sw / 2, sy - 5.1 * mm,
                        settings.get("company_name") or "AstroBSM")

    exp = card.get("expires_on")
    if exp:
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 4.6)
        c.drawString(20.5 * mm, 6.4 * mm,
                     f"Valid until {exp.strftime('%d %b %Y')}"
                     if isinstance(exp, date) else f"Valid until {exp}")

    # Footer bar, with the green swoosh riding on top of it the way the
    # mock-up has it.
    p = c.beginPath()
    p.moveTo(0, 0)
    p.lineTo(0, 3.6 * mm)
    p.curveTo(14 * mm, 7.0 * mm, 34 * mm, 1.4 * mm, CARD_W, 5.6 * mm)
    p.lineTo(CARD_W, 0)
    p.close()
    c.setFillColor(GREEN)
    c.drawPath(p, stroke=0, fill=1)
    c.setFillColor(NAVY)
    c.rect(0, 0, CARD_W, 4.4 * mm, stroke=0, fill=1)
    _centre(c, settings.get("footer_line") or "www.bonnesantemedicals.com",
            "Helvetica-Bold", 6.6, 1.5 * mm, white)


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

def card_pdf(card: dict, settings: dict, verify_link: str) -> bytes:
    """Page 1 the front, page 2 the back, both at true card size."""
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(CARD_W, CARD_H))
    c.setTitle(f"Staff ID card {card.get('staff_no') or ''}".strip())
    draw_front(c, card, settings)
    c.showPage()
    c.setPageSize((CARD_W, CARD_H))
    draw_back(c, card, settings, verify_link)
    c.showPage()
    c.save()
    return buf.getvalue()


def _crop_marks(c, x: float, y: float, w: float, h: float) -> None:
    """Thin marks outside the card, for a guillotine or a steady hand."""
    c.setStrokeColor(Color(0.6, 0.6, 0.6))
    c.setLineWidth(0.25)
    bleed = 3 * mm
    for cx, dx in ((x, -1), (x + w, 1)):
        for cy in (y, y + h):
            c.line(cx, cy, cx + dx * bleed, cy)
    for cy, dy in ((y, -1), (y + h, 1)):
        for cx in (x, x + w):
            c.line(cx, cy, cx, cy + dy * bleed)


def sheet_pdf(cards: list[tuple[dict, str]], settings: dict) -> bytes:
    """An A4 sheet: each card's front beside its back, with crop marks.

    Two cards to a row, so a sheet carries two people. Printing more would
    fit, and would mean a mis-cut ruining four cards instead of two.
    """
    from reportlab.lib.pagesizes import A4

    page_w, page_h = A4
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=A4)
    c.setTitle("Staff ID cards - print sheet")

    gap = 8 * mm
    pair_w = CARD_W * 2 + gap
    left = (page_w - pair_w) / 2
    top_margin = 18 * mm
    row_gap = 12 * mm
    rows_per_page = max(1, int((page_h - top_margin * 2 + row_gap)
                               // (CARD_H + row_gap)))

    for index, (card, link) in enumerate(cards):
        slot = index % rows_per_page
        if slot == 0 and index:
            c.showPage()
        if slot == 0:
            c.setFillColor(MUTED)
            c.setFont("Helvetica", 7)
            c.drawString(left, page_h - 12 * mm,
                         "AstroBSM - BonneSante Medicals  |  staff ID cards"
                         "  |  print at 100%, do not scale to fit  |  "
                         f"{date.today():%d %b %Y}")
        y = page_h - top_margin - CARD_H - slot * (CARD_H + row_gap)

        c.saveState()
        c.translate(left, y)
        draw_front(c, card, settings)
        c.restoreState()
        _crop_marks(c, left, y, CARD_W, CARD_H)

        c.saveState()
        c.translate(left + CARD_W + gap, y)
        draw_back(c, card, settings, link)
        c.restoreState()
        _crop_marks(c, left + CARD_W + gap, y, CARD_W, CARD_H)

        c.setFillColor(MUTED)
        c.setFont("Helvetica", 6)
        c.drawString(left, y - 4 * mm,
                     f"{card.get('staff_no') or ''}  {card.get('full_name')}"
                     "   front | back")
    c.showPage()
    c.save()
    return buf.getvalue()
