"""What a production run needs, as one calculation and three renderings.

ONE CALCULATION, NOT THREE
==========================
The figures on screen, in the spreadsheet and on the printed sheet must be
the same figures. The only way to guarantee that is for all three to come
from one function, so `calculate()` is the single source and the renderers
only format what it returns.

The alternative -- a download endpoint that redoes the sums -- drifts the
moment either copy is touched, and the failure is silent and expensive: a
store issues materials against a printed sheet that no longer matches what
the system reserved, and nobody notices until a stock count.

ON THE NAIRA SIGN
=================
ReportLab's Helvetica is a Latin-1 font with no glyph for the naira sign, so
a bare symbol prints as a black box. These documents use the ISO code, which
is also what a bank statement shows. Same decision as `payroll_pdf.py`.

WHY THE PRINTED SHEET CARRIES SIGNATURES
========================================
This is the document somebody walks into the store with. It names who issued
the materials and who received them, because "the system said to take 20kg"
is not a record of who actually took it.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.models import BOM, BOMLine, Product, RawMaterial, StockLevel, Warehouse


async def calculate(
    session: AsyncSession, *, product_id: str, quantity: float,
    warehouse_id: Optional[str] = None,
) -> dict:
    """Raw material requirements for producing `quantity` of a product.

    `available_stock` is net of reservations: stock promised to another order
    is not stock this run can have, and showing gross is how two runs are both
    told they can proceed.
    """
    bom = (await session.execute(
        select(BOM).where(BOM.product_id == UUID(product_id)))).scalars().first()
    if not bom:
        raise HTTPException(status_code=404,
                            detail="No BOM defined for this product")

    lines = await session.execute(
        select(BOMLine, RawMaterial)
        .join(RawMaterial, BOMLine.raw_material_id == RawMaterial.id)
        .where(BOMLine.bom_id == bom.id))

    requirements = []
    total_cost = Decimal('0')
    can_produce = True
    shortages = []

    for line, raw_material in lines:
        required_qty = Decimal(str(quantity)) * line.qty_per_unit
        line_cost = required_qty * raw_material.unit_cost
        total_cost += line_cost

        available_stock = None
        if warehouse_id:
            stock_level = (await session.execute(
                select(StockLevel).where(and_(
                    StockLevel.warehouse_id == UUID(warehouse_id),
                    StockLevel.raw_material_id == raw_material.id)))
            ).scalars().first()
            available_stock = (
                float(stock_level.current_stock - (stock_level.reserved_stock or 0))
                if stock_level else 0.0)

            if available_stock < float(required_qty):
                can_produce = False
                shortages.append({
                    "raw_material_name": raw_material.name,
                    "required": float(required_qty),
                    "available": available_stock,
                    "shortage": float(required_qty) - available_stock,
                })

        requirements.append({
            "raw_material_id": str(raw_material.id),
            "raw_material_name": raw_material.name,
            "raw_material_sku": raw_material.sku,
            "qty_per_unit": float(line.qty_per_unit),
            "required_quantity": float(required_qty),
            "unit": raw_material.unit,
            "unit_cost": float(raw_material.unit_cost),
            "line_cost": float(line_cost),
            "available_stock": available_stock,
            "sufficient_stock": (available_stock >= float(required_qty)
                                 if available_stock is not None else None),
        })

    product = (await session.execute(
        select(Product).where(Product.id == UUID(product_id)))).scalars().first()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    warehouse_name = None
    if warehouse_id:
        warehouse_name = (await session.execute(
            select(Warehouse.name).where(Warehouse.id == UUID(warehouse_id)))
        ).scalar()

    # Heaviest first. Somebody picking from this sheet wants the drums before
    # the pinches, and a line ordered by database id helps nobody.
    requirements.sort(key=lambda r: r["required_quantity"], reverse=True)

    return {
        "product_id": str(product.id),
        "product_name": product.name,
        "product_sku": product.sku,
        "quantity_to_produce": quantity,
        "requirements": requirements,
        "total_material_cost": float(total_cost),
        "cost_per_unit": (float(total_cost / Decimal(str(quantity)))
                          if quantity else 0.0),
        "can_produce": can_produce,
        "shortages": shortages,
        "warehouse_id": warehouse_id,
        "warehouse_name": warehouse_name,
        "calculated_at": datetime.now(timezone.utc).isoformat(),
    }


def filename(data: dict, extension: str) -> str:
    """A name that says what it is without being opened."""
    product = "".join(c if c.isalnum() else "-"
                      for c in (data.get("product_name") or "product"))
    product = "-".join(p for p in product.split("-") if p)[:40]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    qty = data.get("quantity_to_produce")
    qty = int(qty) if float(qty or 0).is_integer() else qty
    return f"requirements-{product}-{qty}-units-{stamp}.{extension}"


def to_csv(data: dict) -> str:
    """The sheet as a spreadsheet.

    Header rows carry the context -- which product, how many, which store,
    when. A column of numbers with no statement of what was being made is a
    file nobody can check six months later.
    """
    out = io.StringIO()
    w = csv.writer(out)

    w.writerow(["Material requirements"])
    w.writerow(["Product", data.get("product_name")])
    w.writerow(["SKU", data.get("product_sku") or ""])
    w.writerow(["Quantity to produce", data.get("quantity_to_produce")])
    w.writerow(["Store", data.get("warehouse_name") or "(not specified)"])
    w.writerow(["Calculated", data.get("calculated_at")])
    w.writerow(["Status", "CAN PRODUCE" if data.get("can_produce")
                else "INSUFFICIENT STOCK"])
    w.writerow([])

    stocked = data.get("warehouse_id") is not None
    head = ["Material", "SKU", "Unit", "Qty per unit", "Required"]
    if stocked:
        head += ["Available", "Shortage"]
    head += ["Unit cost (NGN)", "Line cost (NGN)"]
    w.writerow(head)

    for r in data.get("requirements", []):
        row = [r["raw_material_name"], r.get("raw_material_sku") or "",
               r.get("unit") or "", r["qty_per_unit"], r["required_quantity"]]
        if stocked:
            available = r.get("available_stock")
            short = (max(0.0, r["required_quantity"] - available)
                     if available is not None else "")
            row += [available if available is not None else "",
                    short if short else ""]
        row += [r["unit_cost"], r["line_cost"]]
        w.writerow(row)

    w.writerow([])
    w.writerow(["Total material cost (NGN)", data.get("total_material_cost")])
    w.writerow(["Cost per unit (NGN)", data.get("cost_per_unit")])

    if data.get("shortages"):
        w.writerow([])
        w.writerow(["SHORTAGES"])
        w.writerow(["Material", "Required", "Available", "Short by"])
        for s in data["shortages"]:
            w.writerow([s["raw_material_name"], s["required"],
                        s["available"], s["shortage"]])

    return out.getvalue()


def to_pdf(data: dict) -> bytes:
    """The sheet somebody carries into the store."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4),
        leftMargin=12 * mm, rightMargin=12 * mm,
        topMargin=12 * mm, bottomMargin=12 * mm,
        title=f"Material requirements - {data.get('product_name')}")

    styles = getSampleStyleSheet()
    h1 = ParagraphStyle('h1', parent=styles['Heading1'], fontSize=15,
                        spaceAfter=2)
    small = ParagraphStyle('small', parent=styles['Normal'], fontSize=8.5,
                           textColor=colors.HexColor('#444444'))
    cell = ParagraphStyle('cell', parent=styles['Normal'], fontSize=8.5)

    story = [Paragraph("Material Requirements", h1)]

    qty = data.get("quantity_to_produce")
    qty = int(qty) if float(qty or 0).is_integer() else qty
    story.append(Paragraph(
        f"<b>{data.get('product_name')}</b> &nbsp;&ndash;&nbsp; {qty} units"
        + (f" &nbsp;&ndash;&nbsp; {data['warehouse_name']}"
           if data.get("warehouse_name") else ""), styles['Normal']))
    story.append(Paragraph(
        "Calculated " + datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")
        + (f" &nbsp;|&nbsp; SKU {data['product_sku']}"
           if data.get("product_sku") else ""), small))
    story.append(Spacer(1, 5 * mm))

    if not data.get("can_produce") and data.get("warehouse_id"):
        story.append(Paragraph(
            "<b>INSUFFICIENT STOCK.</b> The shortages are listed at the "
            "bottom of this sheet. Do not issue a partial run against it "
            "without saying so.",
            ParagraphStyle('warn', parent=styles['Normal'], fontSize=9.5,
                           textColor=colors.HexColor('#B91C1C'))))
        story.append(Spacer(1, 4 * mm))

    # ACTUAL ADDED is written on the sheet by hand, by whoever weighs the
    # material, and typed back in afterwards. It is wide and blank because a
    # cramped box gets a scribble nobody can read, and the whole point of the
    # column is that the figure survives the walk back to a keyboard.
    stocked = data.get("warehouse_id") is not None
    head = ["Material", "Unit", "Per unit", "REQUIRED"]
    if stocked:
        head += ["Available", "Short by"]
    head += ["ACTUAL ADDED", "Initials"]
    rows = [head]

    for r in data.get("requirements", []):
        row = [Paragraph(r["raw_material_name"], cell),
               r.get("unit") or "",
               f"{r['qty_per_unit']:,.6f}".rstrip("0").rstrip("."),
               f"{r['required_quantity']:,.3f}"]
        if stocked:
            available = r.get("available_stock")
            short = max(0.0, r["required_quantity"] - (available or 0.0))
            row += [f"{available:,.3f}" if available is not None else "-",
                    f"{short:,.3f}" if short > 0 else ""]
        row += ["", ""]
        rows.append(row)

    widths = ([64 * mm, 14 * mm, 22 * mm, 26 * mm]
              + ([24 * mm, 22 * mm] if stocked else [])
              + [38 * mm, 22 * mm])
    table = Table(rows, colWidths=widths, repeatRows=1,
                  rowHeights=[7 * mm] + [9 * mm] * (len(rows) - 1))

    style = [
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0B1F4A')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (2, 0), (-2, -1), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1),
         [colors.white, colors.HexColor('#F6F8FC')]),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        # The quantity to pick is the point of the sheet.
        ('FONTNAME', (3, 1), (3, -1), 'Helvetica-Bold'),
        # The write-in columns get a tinted ground so it is obvious at a
        # glance which boxes are the operator's to fill and which are the
        # system's to state.
        ('BACKGROUND', (-2, 1), (-1, -1), colors.HexColor('#FFFBEB')),
    ]
    if stocked:
        for i, r in enumerate(data.get("requirements", []), start=1):
            available = r.get("available_stock")
            if available is not None and available < r["required_quantity"]:
                style.append(('TEXTCOLOR', (4, i), (5, i),
                              colors.HexColor('#B91C1C')))
    table.setStyle(TableStyle(style))
    story.append(table)
    story.append(Spacer(1, 4 * mm))

    story.append(Paragraph(
        f"Total material cost &nbsp; <b>NGN {data.get('total_material_cost', 0):,.2f}</b>"
        f" &nbsp;&nbsp;|&nbsp;&nbsp; Cost per unit &nbsp; "
        f"<b>NGN {data.get('cost_per_unit', 0):,.2f}</b>", styles['Normal']))

    if data.get("shortages"):
        story.append(Spacer(1, 5 * mm))
        story.append(Paragraph("Shortages", styles['Heading3']))
        srows = [["Material", "Required", "Available", "Short by"]]
        for s in data["shortages"]:
            srows.append([Paragraph(s["raw_material_name"], cell),
                          f"{s['required']:,.3f}",
                          f"{s['available']:,.3f}",
                          f"{s['shortage']:,.3f}"])
        st = Table(srows, colWidths=[80 * mm, 30 * mm, 30 * mm, 30 * mm])
        st.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8.5),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#B91C1C')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ]))
        story.append(st)

    # Who took what, and who handed it over. The system records an intention;
    # this records the event.
    story.append(Spacer(1, 10 * mm))
    sign = Table([["Issued by", "", "Received by", "", "Date"],
                  ["", "", "", "", ""]],
                 colWidths=[24 * mm, 56 * mm, 26 * mm, 56 * mm, 36 * mm],
                 rowHeights=[5 * mm, 10 * mm])
    sign.setStyle(TableStyle([
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
        ('LINEBELOW', (1, 1), (1, 1), 0.6, colors.black),
        ('LINEBELOW', (3, 1), (3, 1), 0.6, colors.black),
        ('LINEBELOW', (4, 1), (4, 1), 0.6, colors.black),
    ]))
    story.append(sign)

    doc.build(story)
    return buf.getvalue()
