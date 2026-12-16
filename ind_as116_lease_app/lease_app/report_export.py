"""Export a DisclosurePack to Excel and PDF (offline - openpyxl / reportlab)."""
from __future__ import annotations

from decimal import Decimal

from .engine.decimal_utils import fmt_inr


def money(v) -> str:
    """Indian grouping, negatives in brackets."""
    if not isinstance(v, Decimal):
        return "" if v is None else str(v)
    if v < 0:
        return f"({fmt_inr(-v)})"
    return fmt_inr(v)


def _cell(t, i, v):
    if isinstance(v, Decimal) and i >= t.money_from:
        return money(v)
    txt = "" if v is None else str(v)
    stripped = txt.lstrip(" ")
    return "&nbsp;" * 4 * ((len(txt) - len(stripped)) // 2) + stripped   # keep 'of which' indentation


# =============================================================== Excel
def export_excel(pack, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    head_fill = PatternFill("solid", fgColor="1F4E78")
    num = '#,##,##0.00;(#,##,##0.00)'
    wb = Workbook()
    cover = wb.active
    cover.title = "Cover"
    cover["A1"] = pack.company or "Company"
    cover["A1"].font = Font(bold=True, size=14)
    cover["A2"] = "Ind AS 116 lease disclosures"
    cover["A2"].font = Font(bold=True, size=12)
    cover["A4"] = f"Period: {pack.start:%B %Y} to {pack.end:%B %Y}"
    cover["A5"] = f"Entity: {pack.entity or 'All entities'}"
    cover["A6"] = f"Generated: {pack.generated}"
    cover["A8"] = "Internal checks"
    cover["A8"].font = Font(bold=True)
    for i, (desc, ok, detail) in enumerate(pack.checks, 9):
        cover.cell(row=i, column=1, value=desc)
        cover.cell(row=i, column=2, value="OK" if ok else f"CHECK - {detail}")
    cover.column_dimensions["A"].width = 60
    cover.column_dimensions["B"].width = 30
    for t in pack.tables:
        ws = wb.create_sheet(t.title.split(".")[0] + ". " + t.key.capitalize()[:24])
        ws["A1"] = t.title
        ws["A1"].font = Font(bold=True, size=12)
        for c, h in enumerate(t.headers, 1):
            cell = ws.cell(row=3, column=c, value=h)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = head_fill
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        for r, row in enumerate(t.rows, 4):
            for c, v in enumerate(row, 1):
                if isinstance(v, Decimal):
                    cell = ws.cell(row=r, column=c, value=float(v))
                    if c - 1 >= t.money_from:
                        cell.number_format = num
                else:
                    cell = ws.cell(row=r, column=c, value=v)
                if (r - 4) in t.total_rows:
                    cell.font = Font(bold=True)
        if t.note:
            ws.cell(row=len(t.rows) + 5, column=1, value=t.note).font = Font(italic=True, color="555555")
        ws.column_dimensions["A"].width = 58 if t.money_from == 1 else 12
        for c in range(2, len(t.headers) + 1):
            ws.column_dimensions[get_column_letter(c)].width = 20
        ws.freeze_panes = "B4"
    wb.save(path)
    return path


# =============================================================== PDF
def export_pdf(pack, path):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)
    navy = colors.HexColor("#1F4E78")
    light = colors.HexColor("#DDEBF7")
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=styles["Title"], fontSize=20, textColor=navy, alignment=0, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=12.5, textColor=navy, spaceBefore=4, spaceAfter=6)
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=9, leading=12)
    note = ParagraphStyle("note", parent=body, fontSize=8, textColor=colors.HexColor("#555555"), spaceBefore=3)
    cellp = ParagraphStyle("cell", parent=body, fontSize=8, leading=10)
    cellb = ParagraphStyle("cellb", parent=cellp, fontName="Helvetica-Bold")
    headp = ParagraphStyle("head", parent=cellp, textColor=colors.white, fontName="Helvetica-Bold")
    page_w = landscape(A4)[0] - 30 * mm

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(15 * mm, 9 * mm, f"{pack.company} - Ind AS 116 lease disclosures - "
                                            f"{pack.start:%b-%Y} to {pack.end:%b-%Y}")
        canvas.drawRightString(landscape(A4)[0] - 15 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    story = [Paragraph(pack.company or "Company", h1),
             Paragraph("Ind AS 116 lease disclosures", h2),
             Paragraph(f"Period: {pack.start:%B %Y} to {pack.end:%B %Y}<br/>Entity: {pack.entity or 'All entities'}"
                       f"<br/>Generated: {pack.generated} (offline, from the lease schedules)<br/>"
                       "Amounts in Rs. Negative amounts in brackets.", body), Spacer(1, 8)]
    chk = [[Paragraph("Internal check", headp), Paragraph("Result", headp)]] + [
        [Paragraph(d, cellp), Paragraph("OK" if ok else f"CHECK - {det}", cellb if not ok else cellp)]
        for d, ok, det in pack.checks]
    ct = Table(chk, colWidths=[page_w * 0.55, page_w * 0.2], hAlign="LEFT")
    ct.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy), ("GRID", (0, 0), (-1, -1), 0.25,
                                                                     colors.HexColor("#BFBFBF")),
                            ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story += [Paragraph("Internal checks", h2), ct, PageBreak()]
    for t in pack.tables:
        ncol = len(t.headers)
        first = 0.42 if t.money_from == 1 else 0.09
        if ncol == 2:
            widths = [page_w * 0.5, page_w * 0.2]
        elif t.money_from == 1:
            widths = [page_w * first] + [page_w * (1 - first) / max(1, ncol - 1)] * (ncol - 1)
            widths = [min(w, page_w * 0.42) for w in widths]
        else:
            widths = [page_w / ncol] * ncol
        data = [[Paragraph(h, headp) for h in t.headers]]
        for i, row in enumerate(t.rows):
            st = cellb if i in t.total_rows else cellp
            data.append([Paragraph(_cell(t, j, v), st) if j < t.money_from else _cell(t, j, v)
                         for j, v in enumerate(row)])
        if len(data) == 1:
            data.append([Paragraph("None in the period", cellp)] + [""] * (ncol - 1))
        tbl = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
        style = [("BACKGROUND", (0, 0), (-1, 0), navy),
                 ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#BFBFBF")),
                 ("ALIGN", (t.money_from, 1), (-1, -1), "RIGHT"),
                 ("FONTSIZE", (0, 1), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                 ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")])]
        for i in t.total_rows:
            style += [("BACKGROUND", (0, i + 1), (-1, i + 1), light),
                      ("FONTNAME", (t.money_from, i + 1), (-1, i + 1), "Helvetica-Bold")]
        tbl.setStyle(TableStyle(style))
        block = [Paragraph(t.title, h2), tbl]
        if t.note:
            block.append(Paragraph(t.note, note))
        if len(data) < 28:
            story.append(KeepTogether(block))      # short table: keep title and table on one page
        else:
            story += block
        story.append(Spacer(1, 10))
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4), leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=13 * mm, bottomMargin=15 * mm, title="Ind AS 116 lease disclosures",
                            author=pack.company or "Lease accounting")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path
