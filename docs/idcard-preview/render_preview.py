"""Render the ID card front and back to PNG so a human can look at them.

Dev-only. Uses a made-up person and a drawn placeholder face -- never a real
staff record, and never a real photograph.
"""
import importlib.util
import io
import sys
from datetime import date, timedelta
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageDraw

REPO = Path(r"C:\Users\HomePC\Documents\GitHub\astroaxis_control")
OUT = Path(__file__).resolve().parent

spec = importlib.util.spec_from_file_location(
    "idcard_pdf", REPO / "backend" / "app" / "services" / "idcard_pdf.py")
idcard_pdf = importlib.util.module_from_spec(spec)
sys.modules["idcard_pdf"] = idcard_pdf
spec.loader.exec_module(idcard_pdf)


def placeholder_face(w=450, h=600):
    img = Image.new("RGB", (w, h), (214, 224, 244))
    d = ImageDraw.Draw(img)
    d.ellipse([w * 0.28, h * 0.14, w * 0.72, h * 0.56], fill=(150, 166, 200))
    d.ellipse([w * 0.08, h * 0.58, w * 0.92, h * 1.35], fill=(150, 166, 200))
    d.text((w * 0.3, h * 0.9), "SAMPLE", fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return buf.getvalue()


CARD = {
    "staff_no": "BSM-PRD-0012",
    "full_name": "Amaka N. Chukwuma",
    "role_label": "Production Operator",
    "band": "PRD",
    "band_label": "Production",
    "contact": "+234 902 872 4839",
    "photo": placeholder_face(),
    "expires_on": date.today() + timedelta(days=365),
}

LONG = dict(CARD, full_name="Chukwuemeka Oluwaseun Nwabueze-Okonkwo",
            role_label="Assistant Quality Control Officer (Microbiology)",
            staff_no="BSM-QC-0004", band_label="Quality Control")

SETTINGS = {
    "company_name": "AstroBSM",
    "company_sub": "BonneSante Medicals",
    "tagline": "Advanced wound care, manufactured in Nigeria to "
               "international standard.",
    "footer_line": "www.bonnesantemedicals.com",
    "signatory_title": "Authorised Signatory",
    "validity_months": 12,
}

LINK = "https://astroaxis-control.com/verify-staff/" + "x" * 22


def render(pdf_bytes, stem, scale=5):
    doc = pdfium.PdfDocument(pdf_bytes)
    paths = []
    for i in range(len(doc)):
        pil = doc[i].render(scale=scale).to_pil()
        p = OUT / f"{stem}-{i + 1}.png"
        pil.save(p)
        paths.append(p)
    return paths


if __name__ == "__main__":
    print(*render(idcard_pdf.card_pdf(CARD, SETTINGS, LINK), "card"),
          sep="\n")
    print(*render(idcard_pdf.card_pdf(LONG, SETTINGS, LINK), "card-long"),
          sep="\n")
    print(*render(idcard_pdf.sheet_pdf(
        [(CARD, LINK), (LONG, LINK)], SETTINGS), "sheet", scale=2),
        sep="\n")
