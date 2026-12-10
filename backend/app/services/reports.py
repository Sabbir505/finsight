"""Research report export (PDF) built from a completed investigation."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (PageBreak, Paragraph, SimpleDocTemplate, Spacer,
                                Table, TableStyle)

from .. import config

INK = colors.HexColor("#1a1d21")
MUTED = colors.HexColor("#5c6570")
ACCENT = colors.HexColor("#2f6f4f")
RULE = colors.HexColor("#d5dade")


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("T", parent=base["Title"], fontName="Helvetica-Bold",
                                fontSize=22, leading=26, textColor=INK, alignment=TA_LEFT,
                                spaceAfter=4),
        "kicker": ParagraphStyle("K", fontName="Helvetica", fontSize=9, leading=12,
                                 textColor=ACCENT, spaceAfter=10),
        "question": ParagraphStyle("Q", fontName="Helvetica-Oblique", fontSize=12, leading=16,
                                   textColor=INK, spaceAfter=14),
        "h1": ParagraphStyle("H1", fontName="Helvetica-Bold", fontSize=13, leading=16,
                             textColor=INK, spaceBefore=14, spaceAfter=6),
        "body": ParagraphStyle("B", fontName="Helvetica", fontSize=9.5, leading=13.5,
                               textColor=INK, spaceAfter=6),
        "small": ParagraphStyle("S", fontName="Helvetica", fontSize=8, leading=11,
                                textColor=MUTED, spaceAfter=4),
        "bullet": ParagraphStyle("BU", fontName="Helvetica", fontSize=9.5, leading=13.5,
                                 textColor=INK, leftIndent=12, bulletIndent=2, spaceAfter=3),
    }


def _bullets(items: list[str], style: ParagraphStyle) -> list:
    return [Paragraph(f"&bull;&nbsp; {escape(str(item))}", style) for item in items] or [
        Paragraph("None reported.", style)]


def _table(rows: list[list], widths: list[float], header: bool = True) -> Table:
    table = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if header:
        style += [
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1ee")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.75, ACCENT),
        ]
    table.setStyle(TableStyle(style))
    return table


def generate_report_pdf(conn: sqlite3.Connection, investigation_id: int) -> Path:
    investigation = conn.execute(
        "SELECT * FROM investigations WHERE id = ?", (investigation_id,)).fetchone()
    if investigation is None:
        raise ValueError("investigation not found")
    assistant = conn.execute(
        "SELECT structured_response FROM investigation_messages WHERE investigation_id = ? "
        "AND role = 'assistant' ORDER BY id DESC LIMIT 1", (investigation_id,)).fetchone()
    if assistant is None or not assistant["structured_response"]:
        raise ValueError("investigation has no structured response yet")
    response = json.loads(assistant["structured_response"])
    evidence = conn.execute(
        "SELECT e.*, d.title AS document_title FROM evidence_references e "
        "LEFT JOIN documents d ON d.id = e.document_id WHERE e.investigation_id = ? "
        "ORDER BY e.claim_id, e.id", (investigation_id,)).fetchall()
    context_run = conn.execute(
        "SELECT * FROM context_runs WHERE investigation_id = ? ORDER BY id DESC LIMIT 1",
        (investigation_id,)).fetchone()
    company = conn.execute(
        "SELECT * FROM companies WHERE id = ?", (investigation["company_id"],)).fetchone()
    company_ids = json.loads(investigation["company_ids"]) if investigation["company_ids"] else [investigation["company_id"]]
    company_names = [row["name"] for row in conn.execute(
        f"SELECT name FROM companies WHERE id IN ({','.join('?' for _ in company_ids)})",
        company_ids)]

    config.ensure_dirs()
    dest = config.REPORTS_DIR / f"investigation_{investigation_id}.pdf"
    styles = _styles()
    story: list = []
    story.append(Paragraph("FINSIGHT RESEARCH REPORT", styles["kicker"]))
    story.append(Paragraph(escape(company["name"] if company else "FinSight"), styles["title"]))
    story.append(Paragraph(
        f"Report generated {date.today().isoformat()} &nbsp;&middot;&nbsp; "
        f"Model: {escape(config.SUBQ_MODEL)} &nbsp;&middot;&nbsp; "
        f"Investigation #{investigation_id}", styles["small"]))
    story.append(Spacer(1, 10))
    story.append(Paragraph(escape(response.get("research_question") or investigation["research_question"]),
                           styles["question"]))

    story.append(Paragraph("Executive Summary", styles["h1"]))
    story.append(Paragraph(escape(response.get("executive_summary") or "No summary produced."), styles["body"]))

    story.append(Paragraph("Key Findings", styles["h1"]))
    story.extend(_bullets(response.get("key_findings") or [], styles["bullet"]))

    events = response.get("historical_events") or []
    if events:
        story.append(Paragraph("Historical Timeline", styles["h1"]))
        rows = [["Date", "Category", "Event"]]
        for event in events[:30]:
            rows.append([escape(str(event.get("date") or "")), escape(str(event.get("category") or "")),
                         Paragraph(escape(str(event.get("title") or "")), styles["small"])])
        story.append(_table(rows, [0.9 * inch, 1.0 * inch, 4.6 * inch]))

    for title, key in (("Financial Analysis", "financial_analysis"),
                       ("Management Expectations vs Results", "management_analysis")):
        if response.get(key):
            story.append(Paragraph(title, styles["h1"]))
            story.append(Paragraph(escape(response[key]), styles["body"]))

    for title, key in (("Risks and Uncertainties", "risks"),
                       ("Contradictions", "contradictions"),
                       ("Limitations", "limitations")):
        if response.get(key):
            story.append(Paragraph(title, styles["h1"]))
            story.extend(_bullets(response[key], styles["bullet"]))

    story.append(Paragraph("Conclusion", styles["h1"]))
    story.append(Paragraph(escape(response.get("conclusion") or ""), styles["body"]))

    claims = response.get("claims") or []
    if claims:
        story.append(PageBreak())
        story.append(Paragraph("Claims and Evidence Validation", styles["h1"]))
        status_by_claim: dict[str, str] = {}
        for row in evidence:
            status_by_claim.setdefault(row["claim_id"], row["validation_status"])
        rows = [["ID", "Type", "Validation", "Claim"]]
        for claim in claims[:60]:
            rows.append([
                escape(str(claim.get("claim_id"))), escape(str(claim.get("claim_type"))),
                escape(status_by_claim.get(claim.get("claim_id"), "unverified")),
                Paragraph(escape(str(claim.get("text"))[:400]), styles["small"]),
            ])
        story.append(_table(rows, [0.45 * inch, 0.75 * inch, 0.85 * inch, 4.45 * inch]))

    story.append(Paragraph("Supporting Evidence", styles["h1"]))
    seen: set[tuple] = set()
    rows = [["Claim", "Document", "Page", "Section"]]
    for row in evidence:
        key = (row["claim_id"], row["document_id"], row["page_number"])
        if key in seen:
            continue
        seen.add(key)
        rows.append([escape(row["claim_id"]), escape(row["document_title"] or "-"),
                     str(row["page_number"] or "-"), escape((row["section_heading"] or "")[:60])])
    if len(rows) > 1:
        story.append(_table(rows, [0.55 * inch, 2.4 * inch, 0.5 * inch, 3.05 * inch]))
    else:
        story.append(Paragraph("No evidence references were resolved.", styles["small"]))

    story.append(Paragraph("Methodology", styles["h1"]))
    methodology = [
        f"Documents: annual 10-K filings from SEC EDGAR for {', '.join(company_names) or 'the company'}, stored with page-level text.",
        "Financial figures: SEC XBRL company facts; calculations performed by application code.",
        "Reasoning: SubQ Savant over assembled long-context sources with [S#] evidence ids.",
        "Claim validation: each claim's figures are matched against its cited sources.",
    ]
    if context_run:
        methodology.append(
            f"Context run: {context_run['document_count']} documents, "
            f"{context_run['input_tokens']:,} input tokens ({context_run['token_source']}), "
            f"{context_run['output_tokens']:,} output tokens, budget {context_run['context_budget']:,}."
        )
    story.extend(_bullets(methodology, styles["bullet"]))

    doc = SimpleDocTemplate(str(dest), pagesize=letter,
                            leftMargin=0.9 * inch, rightMargin=0.9 * inch,
                            topMargin=0.8 * inch, bottomMargin=0.8 * inch,
                            title=f"FinSight Research Report {investigation_id}")
    doc.build(story)
    return dest
