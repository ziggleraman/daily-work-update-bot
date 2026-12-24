"""PDF report (ReportLab). Returns bytes so the web app can stream it or Slack can upload it."""
from __future__ import annotations

import io
from datetime import datetime
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, HRFlowable, Image, KeepTogether, PageTemplate,
                                Paragraph, Spacer, Table, TableStyle)

from . import mpl_charts as C
from .analytics import Report

PAGE_W, PAGE_H = A4
LM = RM = 1.8 * cm
CW = PAGE_W - LM - RM
PETROL, DEEP, MUTED, BORDER, BG = (colors.HexColor(c) for c in ("#009999", "#000028", "#5B6B7C", "#D3DCE1", "#F4F7F8"))
ST = {
    "title": ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=21, leading=25, textColor=DEEP),
    "sub": ParagraphStyle("s", fontName="Helvetica", fontSize=9.5, leading=13, textColor=MUTED),
    "h": ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=13, leading=16, textColor=PETROL, spaceBefore=8, spaceAfter=2),
    "body": ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=12.5, textColor=DEEP),
    "small": ParagraphStyle("sm", fontName="Helvetica", fontSize=7.5, leading=10, textColor=MUTED),
    "cell": ParagraphStyle("c", fontName="Helvetica", fontSize=7.8, leading=10, textColor=DEEP),
    "cellr": ParagraphStyle("cr", fontName="Helvetica", fontSize=7.8, leading=10, textColor=DEEP, alignment=TA_RIGHT),
    "kl": ParagraphStyle("kl", fontName="Helvetica", fontSize=6.8, leading=9, textColor=MUTED),
    "kv": ParagraphStyle("kv", fontName="Helvetica-Bold", fontSize=19, leading=23, textColor=DEEP),
}


class _Canvas(canvas.Canvas):
    """Adds the header band and 'Page X of Y' footer."""

    def __init__(self, *a, meta=None, **k):
        super().__init__(*a, **k)
        self._saved, self.meta = [], meta or {}

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self.setFillColor(PETROL)
            self.rect(0, PAGE_H - 1.15 * cm, PAGE_W, 1.15 * cm, stroke=0, fill=1)
            self.setFillColor(colors.white)
            self.setFont("Helvetica-Bold", 9.5)
            self.drawString(LM, PAGE_H - 0.72 * cm, self.meta.get("title", ""))
            self.setFont("Helvetica", 8)
            self.drawRightString(PAGE_W - RM, PAGE_H - 0.72 * cm, self.meta.get("subtitle", ""))
            self.setStrokeColor(BORDER); self.setLineWidth(0.6); self.line(LM, 1.3 * cm, PAGE_W - RM, 1.3 * cm)
            self.setFillColor(MUTED); self.setFont("Helvetica", 7.5)
            self.drawString(LM, 0.85 * cm, "Internal - Confidential")
            self.drawCentredString(PAGE_W / 2, 0.85 * cm, f"Generated {self.meta.get('generated', '')}")
            self.drawRightString(PAGE_W - RM, 0.85 * cm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


def _img(fig, width_cm: float) -> Image:
    w, h = fig.get_size_inches()
    return Image(C.to_png(fig), width=width_cm * cm, height=width_cm * cm * h / w)


def _table(headers, rows, widths, right=()):
    if not rows:
        return Paragraph("No records for this period.", ST["small"])
    head = [Paragraph(f"<b>{escape(h)}</b>", ParagraphStyle("th", parent=ST["cell"], textColor=colors.white,
                                                           alignment=TA_RIGHT if i in right else 0)) for i, h in enumerate(headers)]
    body = [[Paragraph(escape(str(c)), ST["cellr"] if i in right else ST["cell"]) for i, c in enumerate(r)] for r in rows]
    t = Table([head] + body, colWidths=[w * cm for w in widths], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), PETROL), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, BG]),
                           ("LINEBELOW", (0, 0), (-1, -1), 0.3, BORDER), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return t


def _pct(v):
    return "-" if v is None else f"{v:.0f}%"


def build_pdf(r: Report, title: str = "Daily Update Report") -> bytes:
    k = r.kpis
    cards = [("Submission rate", _pct(k["submission_rate"])), ("Tasks completed", k["completed"]),
             ("Open tasks", k["open_tasks"]), ("Overdue tasks", k["overdue"]),
             ("Open blockers", k["open_blockers"]), ("Stale blockers (3+ days)", k["stale_blockers"]),
             ("Avg. progress (open)", _pct(k["avg_progress"])),
             ("Avg. blocker resolution", "-" if k["avg_blocker_days"] is None else f"{k['avg_blocker_days']:.1f} days")]
    gap = 0.22 * cm
    cw = (CW - 3 * gap) / 4
    grid = [[None] * 7 for _ in range(3)]
    for i, (label, value) in enumerate(cards):
        row, col = (i // 4) * 2, (i % 4) * 2
        grid[row][col] = [Paragraph(escape(label.upper()), ST["kl"]), Paragraph(escape(str(value)), ST["kv"])]
    kt = Table(grid, colWidths=[cw, gap, cw, gap, cw, gap, cw], rowHeights=[1.7 * cm, 0.2 * cm, 1.7 * cm])
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
             ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]
    for i in range(len(cards)):
        row, col = (i // 4) * 2, (i % 4) * 2
        style += [("BACKGROUND", (col, row), (col, row), BG), ("BOX", (col, row), (col, row), 0.5, BORDER),
                  ("LINEABOVE", (col, row), (col, row), 3, PETROL), ("LEFTPADDING", (col, row), (col, row), 8),
                  ("TOPPADDING", (col, row), (col, row), 7)]
    kt.setStyle(TableStyle(style))

    def section(name):
        return [CondPageBreak(6 * cm), Paragraph(escape(name), ST["h"]), HRFlowable(width="100%", thickness=1.2, color=PETROL, spaceAfter=6)]

    half = CW / 2 / cm - 0.15
    pair = Table([[_img(C.completions(r), half), _img(C.status(r), half)]], colWidths=[CW / 2, CW / 2])
    pair.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP")]))

    story = [Paragraph(escape(title), ST["title"]), Spacer(1, 3),
             Paragraph(f"<b>Period:</b> {r.start:%d %b %Y} - {r.end:%d %b %Y} &nbsp; ({len(r.workdays)} workdays, "
                       f"{k['people']} employees)", ST["sub"]), Spacer(1, 10), kt]
    story += section("Key insights") + [Paragraph("<br/>".join("• " + escape(t) for t in r.insights), ST["body"])]
    story += section("Updates and delivery") + [_img(C.submissions(r), CW / cm), Spacer(1, 4), pair]
    story += section("People")
    story += [_table(["Employee", "Updates", "Rate", "Streak", "Done", "Progress +", "Open", "Overdue", "Blockers"],
                     [(a.employee.name, f"{a.updates}/{a.expected}", _pct(a.rate), a.streak, a.completed, a.progress_gained,
                       a.open_tasks, a.overdue, a.open_blockers) for a in r.activity],
                     [4.2, 1.8, 1.5, 1.5, 1.4, 2.0, 1.4, 1.7, 1.9], right=range(1, 9)), Spacer(1, 6), _img(C.workload(r), CW / cm)]
    story += section("Projects")
    story.append(_table(["Project", "Tasks", "Done", "Open", "Blocked", "Overdue", "Avg. progress"],
                        [(p.name, p.total, p.done, p.open, p.blocked, p.overdue, f"{p.avg_progress}%") for p in r.projects],
                        [5.4, 1.6, 1.6, 1.6, 1.8, 1.8, 3.6], right=range(1, 7)))
    story += section("Blockers")
    story.append(_table(["Employee", "Reported", "Severity", "Age (days)", "Blocker"],
                        [(b.employee_name, f"{b.day:%d %b}", b.severity, (r.today - b.day).days, b.text) for b in r.open_blockers[:15]],
                        [3.4, 2.0, 1.8, 1.8, 8.4], right=(3,)))
    meta = {"title": title, "subtitle": f"{r.start:%d %b} - {r.end:%d %b %Y}", "generated": f"{datetime.now():%Y-%m-%d %H:%M}"}
    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, title=f"{title} {r.start}..{r.end}", author="Daily Update Bot")
    doc.addPageTemplates([PageTemplate("p", frames=[Frame(LM, 1.7 * cm, CW, PAGE_H - 2.0 * cm - 1.7 * cm, id="f", leftPadding=0,
                                                         rightPadding=0, topPadding=0, bottomPadding=0)])])
    doc.build(story, canvasmaker=lambda *a, **kw: _Canvas(*a, meta=meta, **kw))
    return buf.getvalue()
