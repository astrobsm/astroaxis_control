"""Consumption reports as files somebody can file or open in Excel.

THE SAME ARITHMETIC AS THE SCREEN
=================================
Both renderers take what `consumption_analytics` already computed. Nothing
is recalculated here, so an exported report and the dashboard it came from
cannot disagree -- which they would within a month if each did its own sums.

QUANTITIES STILL DO NOT ADD ACROSS UNITS
========================================
A printed report is the most likely place for a misleading total to end up,
because it outlives the screen and gets passed to people who were not there
when it was produced. So the per-unit grouping survives into the PDF, and
the only total in a box is money.

ON THE NAIRA SIGN
=================
ReportLab's Helvetica is a Latin-1 font with no glyph for it, so a bare
symbol prints as a black box. These use the ISO code, which is what a bank
statement shows. Same decision as payroll_pdf and bom_requirements.

A REPORT SAYS WHAT IT DOES NOT KNOW
===================================
If the window holds too few records to mean anything, the file says so on
its face. A thin report that looks confident is worse than no report: the
screen's caveat does not travel with a printout.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Optional


def filename(data: dict, extension: str) -> str:
    start = (data.get("summary") or {}).get("from", "")
    end = (data.get("summary") or {}).get("to", "")
    return f"consumption-{start}-to-{end}.{extension}"


def to_csv(data: dict) -> str:
    """The whole report as one spreadsheet, in labelled blocks.

    Blocks rather than one flat table: used-by-unit, per-item and variances
    are different shapes, and forcing them into shared columns would put
    empty cells everywhere and invite somebody to sum down a column that
    mixes them.
    """
    summary = data.get("summary") or {}
    out = io.StringIO()
    w = csv.writer(out)

    w.writerow(["Factory consumption report"])
    w.writerow(["From", summary.get("from")])
    w.writerow(["To", summary.get("to")])
    w.writerow(["Warehouse", data.get("warehouse_name") or "All stores"])
    w.writerow(["Posted records", summary.get("posted_records")])
    w.writerow(["Generated", datetime.now(timezone.utc)
                .strftime("%Y-%m-%d %H:%M UTC")])
    if summary.get("thin"):
        w.writerow(["NOTE", summary.get("thin_note")])
    w.writerow([])

    w.writerow(["TOTAL COST (NGN)", summary.get("total_cost")])
    w.writerow(["Cost per operating day (NGN)",
                summary.get("cost_per_operating_day")])
    compare = data.get("compare") or {}
    if compare.get("comparable"):
        w.writerow(["Change vs previous period (%)",
                    round(compare.get("cost_change_pct") or 0, 1)])
    else:
        w.writerow(["Change vs previous period", compare.get("note") or "n/a"])
    w.writerow([])

    # Per unit, never combined.
    w.writerow(["USED, BY UNIT"])
    w.writerow(["Quantities do not add across units. Cost is the only total "
                "that spans every item."])
    w.writerow(["Unit", "Consumed", "Spoiled", "Items", "Cost (NGN)"])
    for unit in summary.get("by_unit", []):
        w.writerow([unit["unit"], unit["consumed"], unit["damaged"],
                    unit["items"], unit["cost"]])
    w.writerow([])

    w.writerow(["BY ITEM"])
    w.writerow(["Item", "SKU", "Unit", "Consumed", "Spoiled", "Waste %",
                "Days used", "Average per day used", "Cost (NGN)",
                "Share of cost %"])
    for item in data.get("items", []):
        w.writerow([
            item["name"], item.get("sku") or "", item["unit"],
            item["consumed"], item["damaged"],
            round(item["waste_pct"], 2) if item.get("waste_pct") is not None else "",
            item["days_used"],
            round(item["average_per_day_used"], 3)
            if item.get("average_per_day_used") is not None else "",
            item["cost"], round(item["share_of_cost_pct"], 2)])
    w.writerow([])

    daily = data.get("daily") or {}
    w.writerow(["COST PER DAY"])
    w.writerow([daily.get("note") or ""])
    w.writerow(["Date", "Cost (NGN)"])
    for day in daily.get("days", []):
        w.writerow([day["date"], round(day["cost"], 2)])
    w.writerow([])

    variances = data.get("variances") or []
    w.writerow(["COUNTED DIFFERENTLY FROM THE ARITHMETIC"])
    w.writerow(["An observation for review, not a finding."])
    if variances:
        w.writerow(["Date", "Record", "Item", "Unit", "Expected", "Counted",
                    "Difference", "Times in window", "Reason given"])
        for v in variances:
            w.writerow([v["record_date"], v["record_number"], v["name"],
                        v.get("unit") or "", v["expected"], v["counted"],
                        v["variance"], v["occurrences_in_window"],
                        v.get("reason") or ""])
    else:
        w.writerow(["Every physical count agreed with the ledger."])

    return out.getvalue()


def to_pdf(data: dict) -> bytes:
    """A report somebody files, with room to sign it."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    summary = data.get("summary") or {}
    compare = data.get("compare") or {}
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
        topMargin=14 * mm, bottomMargin=14 * mm,
        title=f"Factory consumption {summary.get('from')} to {summary.get('to')}")

    styles = getSampleStyleSheet()
    h1 = ParagraphStyle('h1', parent=styles['Heading1'], fontSize=15,
                        spaceAfter=2)
    h2 = ParagraphStyle('h2', parent=styles['Heading3'], fontSize=11,
                        spaceBefore=8, spaceAfter=3)
    small = ParagraphStyle('small', parent=styles['Normal'], fontSize=8.5,
                           textColor=colors.HexColor('#444444'))
    cell = ParagraphStyle('cell', parent=styles['Normal'], fontSize=8.5)

    story = [Paragraph("Factory Consumption Report", h1)]
    story.append(Paragraph(
        f"<b>{data.get('warehouse_name') or 'All stores'}</b> &nbsp;&ndash;&nbsp; "
        f"{summary.get('from')} to {summary.get('to')} "
        f"&nbsp;&ndash;&nbsp; {summary.get('posted_records')} posted record(s)",
        styles['Normal']))
    story.append(Paragraph(
        "Generated " + datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC"),
        small))
    story.append(Spacer(1, 4 * mm))

    # The caveat has to travel with the paper. A thin report that looks
    # confident is worse than no report.
    if summary.get("thin"):
        story.append(Paragraph(
            f"<b>Limited data.</b> {summary.get('thin_note')}",
            ParagraphStyle('warn', parent=styles['Normal'], fontSize=9.5,
                           textColor=colors.HexColor('#B45309'))))
        story.append(Spacer(1, 4 * mm))

    change = ("n/a" if not compare.get("comparable")
              else f"{compare.get('cost_change_pct', 0):+.1f}%")
    headline = Table([
        ["Total cost", "Per operating day", "vs previous period"],
        [f"NGN {summary.get('total_cost', 0):,.2f}",
         (f"NGN {summary['cost_per_operating_day']:,.2f}"
          if summary.get("cost_per_operating_day") is not None else "—"),
         change],
    ], colWidths=[60 * mm, 60 * mm, 62 * mm])
    headline.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, 0), 8.5),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor('#64748B')),
        ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 1), (-1, 1), 13),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 1),
        ('TOPPADDING', (0, 1), (-1, 1), 0),
    ]))
    story.append(headline)
    if not compare.get("comparable") and compare.get("note"):
        story.append(Paragraph(compare["note"], small))
    story.append(Spacer(1, 4 * mm))

    # Per unit. This is the block most likely to be misread, so it carries
    # its own explanation.
    story.append(Paragraph("Used, by unit", h2))
    story.append(Paragraph(
        "Quantities do not add across units — pairs of gloves and litres of "
        "disinfectant are not the same thing. Cost is the only total that "
        "spans every item.", small))
    rows = [["Unit", "Consumed", "Spoiled", "Items", "Cost (NGN)"]]
    for unit in summary.get("by_unit", []):
        rows.append([unit["unit"], f"{unit['consumed']:,.2f}",
                     f"{unit['damaged']:,.2f}", str(unit["items"]),
                     f"{unit['cost']:,.2f}"])
    if len(rows) == 1:
        rows.append(["—", "—", "—", "—", "—"])
    story.append(_table(rows, [36 * mm, 34 * mm, 34 * mm, 24 * mm, 34 * mm],
                        colors, TableStyle, Table))

    story.append(Paragraph("By item, ranked by cost", h2))
    rows = [["Item", "Unit", "Used", "Spoiled", "Waste", "Cost (NGN)", "Share"]]
    for item in data.get("items", []):
        rows.append([
            Paragraph(item["name"], cell), item["unit"],
            f"{item['consumed']:,.2f}", f"{item['damaged']:,.2f}",
            (f"{item['waste_pct']:.1f}%"
             if item.get("waste_pct") is not None else "—"),
            f"{item['cost']:,.2f}", f"{item['share_of_cost_pct']:.1f}%"])
    if len(rows) == 1:
        rows.append(["Nothing posted in this window", "", "", "", "", "", ""])
    story.append(_table(rows, [54 * mm, 18 * mm, 24 * mm, 22 * mm, 20 * mm,
                               30 * mm, 18 * mm], colors, TableStyle, Table))

    variances = data.get("variances") or []
    if variances:
        story.append(Paragraph("Counted differently from the arithmetic", h2))
        story.append(Paragraph(
            "An observation for review, not a finding. A one-off is noise; "
            "the same item repeatedly is worth a question.", small))
        rows = [["Date", "Item", "Expected", "Counted", "Difference", "Times"]]
        for v in variances:
            rows.append([
                v["record_date"], Paragraph(v["name"], cell),
                f"{v['expected']:,.2f}", f"{v['counted']:,.2f}",
                f"{v['variance']:+,.2f}", str(v["occurrences_in_window"])])
        story.append(_table(rows, [24 * mm, 56 * mm, 28 * mm, 26 * mm,
                                   28 * mm, 20 * mm], colors, TableStyle,
                            Table))

    story.append(Spacer(1, 10 * mm))
    sign = Table([["Prepared by", "", "Reviewed by", "", "Date"],
                  ["", "", "", "", ""]],
                 colWidths=[26 * mm, 46 * mm, 26 * mm, 46 * mm, 38 * mm],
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


def _table(rows, widths, colors, TableStyle, Table):
    """House style, shared by every block so the report reads as one thing."""
    table = Table(rows, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0B1F4A')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1),
         [colors.white, colors.HexColor('#F6F8FC')]),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    return table
