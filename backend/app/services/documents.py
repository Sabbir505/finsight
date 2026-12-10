"""Document ingestion.

SEC filings arrive as HTML and have no page numbers. To preserve page-level
evidence we produce a *normalized PDF rendition* of each filing (same text,
stable pagination) and store every page's text with the section heading that
was active on that page. Page references in evidence therefore always point
at a real page of a real local file, and ``source_url`` points at the
original SEC document.

Manual PDF uploads keep their original pagination.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

import pymupdf
from lxml import html as lxml_html

PAGE_W, PAGE_H = 612, 792  # US Letter, points
MARGIN = 54
FONT = "helv"
FONT_SIZE = 9.5
LINE_H = 11.5
PARA_GAP = 5

HEADING_RE = re.compile(
    r"^\s*(PART\s+[IVX]+|ITEM\s+\d+[A-Z]?\b|NOTE\s+\d+\b|Table of Contents)",
    re.IGNORECASE,
)


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# HTML -> text blocks
# ---------------------------------------------------------------------------

SKIP_TAGS = {"script", "style", "noscript", "head", "meta", "link"}


def html_to_blocks(data: bytes) -> list[str]:
    """Flatten an SEC HTML filing into ordered text blocks.

    Tables become one block per row (cells joined with `` | ``) so financial
    statement rows stay on a single line.
    """
    try:
        doc = lxml_html.fromstring(data)
    except Exception:  # noqa: BLE001 - fall back to raw text
        return [normalize_ws(data.decode("utf-8", "replace"))]
    body = doc.body if doc.body is not None else doc
    blocks: list[str] = []

    def walk(node) -> None:
        tag = node.tag.lower() if isinstance(node.tag, str) else ""
        if tag in SKIP_TAGS:
            return
        if tag == "table":
            for tr in node.iter("tr"):
                cells = []
                for cell in tr:
                    if isinstance(cell.tag, str) and cell.tag.lower() in ("td", "th"):
                        text = normalize_ws("".join(cell.itertext()))
                        if text:
                            cells.append(text)
                if cells:
                    blocks.append(" | ".join(cells))
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = normalize_ws(node.text_content())
            if text:
                blocks.append(text)
            return
        children = [c for c in node if isinstance(c.tag, str)]
        if not children:
            text = normalize_ws(node.text_content())
            if text:
                blocks.append(text)
            return
        if node.text and node.text.strip():
            blocks.append(normalize_ws(node.text))
        for child in children:
            walk(child)

    walk(body)
    out: list[str] = []
    for block in blocks:
        if not out or out[-1] != block:
            out.append(block)
    return out


# ---------------------------------------------------------------------------
# Blocks -> paginated PDF rendition
# ---------------------------------------------------------------------------

def _wrap_lines(text: str, width: float) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if pymupdf.get_text_length(trial, fontname=FONT, fontsize=FONT_SIZE) <= width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def layout_pdf(blocks: list[str], dest: Path) -> list[dict]:
    """Render blocks into a paginated PDF.

    Returns ``[{"page_number", "text", "section_heading"}]`` exactly matching
    what was written to the file.
    """
    doc = pymupdf.open()
    pages: list[dict] = []
    state = {"page": None, "lines": [], "section": "", "y": MARGIN, "number": 0}

    def new_page() -> None:
        state["page"] = doc.new_page(width=PAGE_W, height=PAGE_H)
        state["number"] += 1
        lines: list[str] = []
        state["lines"] = lines
        state["y"] = MARGIN
        pages.append({
            "page_number": state["number"],
            "lines": lines,  # same list object write_line appends to
            "section_heading": state["section"],
        })

    def write_line(line: str) -> None:
        if state["y"] + LINE_H > PAGE_H - MARGIN:
            new_page()
        state["page"].insert_text(
            (MARGIN, state["y"]), line, fontsize=FONT_SIZE, fontname=FONT
        )
        state["lines"].append(line)
        state["y"] += LINE_H

    new_page()
    width = PAGE_W - 2 * MARGIN
    for block in blocks:
        if HEADING_RE.match(block) and len(block) < 200:
            state["section"] = block[:200]
            pages[-1]["section_heading"] = state["section"]
        for line in _wrap_lines(block, width):
            write_line(line)
        state["y"] += PARA_GAP

    for record in pages:
        record["text"] = "\n".join(record.pop("lines", []))
    dest.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dest))
    doc.close()
    return pages


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

def _existing_document(conn: sqlite3.Connection, content_hash: str) -> int | None:
    row = conn.execute(
        "SELECT id FROM documents WHERE content_hash = ?", (content_hash,)
    ).fetchone()
    return int(row["id"]) if row else None


def store_document(
    conn: sqlite3.Connection,
    company_id: int,
    *,
    title: str,
    document_type: str,
    fiscal_year: int | None,
    fiscal_period: str | None,
    publication_date: str | None,
    source_url: str | None,
    local_path: str,
    pages: list[dict],
    content_hash: str,
    accession_number: str | None = None,
    amendment: bool = False,
) -> int:
    existing = _existing_document(conn, content_hash)
    if existing is not None:
        return existing
    cur = conn.execute(
        """
        INSERT INTO documents(company_id, title, document_type, fiscal_year,
            fiscal_period, publication_date, source_url, local_path, page_count,
            content_hash, accession_number, amendment, extraction_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'parsed')
        """,
        (company_id, title, document_type, fiscal_year, fiscal_period,
         publication_date, source_url, local_path, len(pages), content_hash,
         accession_number, 1 if amendment else 0),
    )
    doc_id = int(cur.lastrowid)
    conn.executemany(
        "INSERT INTO document_pages(document_id, page_number, extracted_text, section_heading) "
        "VALUES (?, ?, ?, ?)",
        [(doc_id, p["page_number"], p["text"], p.get("section_heading")) for p in pages],
    )
    conn.commit()
    return doc_id


def ingest_manifest_entry(conn: sqlite3.Connection, company_id: int, entry: dict) -> tuple[int | None, str]:
    """Ingest one filing from the acquisition manifest. Returns (document_id, status)."""
    path = Path(entry["local_path"])
    if not path.exists():
        return None, "missing_file"
    data = path.read_bytes()
    content_hash = sha256_bytes(data)
    existing = _existing_document(conn, content_hash)
    if existing is not None:
        return existing, "duplicate"
    blocks = html_to_blocks(data)
    if not blocks:
        return None, "empty_document"
    pdf_path = path.with_suffix(".pdf")
    pages = layout_pdf(blocks, pdf_path)
    fiscal_year = entry.get("fiscal_year")
    doc_type = entry.get("form", "filing").replace("/A", "")
    company_row = conn.execute(
        "SELECT name FROM companies WHERE id = ?", (company_id,)).fetchone()
    company_name = company_row["name"] if company_row else "Company"
    title = f"{company_name} {doc_type}" + (f" (FY{fiscal_year})" if fiscal_year else "")
    doc_id = store_document(
        conn,
        company_id,
        title=title,
        document_type=doc_type,
        fiscal_year=fiscal_year,
        fiscal_period=entry.get("fiscal_period") or ("FY" if doc_type == "10-K" else None),
        publication_date=entry.get("filing_date"),
        source_url=entry.get("source_url"),
        local_path=str(pdf_path),
        pages=pages,
        content_hash=content_hash,
        accession_number=entry.get("accession"),
        amendment=bool(entry.get("amendment")),
    )
    return doc_id, "ingested"


def ingest_pdf(
    conn: sqlite3.Connection,
    company_id: int,
    path: Path,
    *,
    title: str,
    document_type: str = "upload",
    fiscal_year: int | None = None,
    fiscal_period: str | None = None,
    publication_date: str | None = None,
    source_url: str | None = None,
) -> tuple[int | None, str]:
    """Ingest a user-supplied PDF, preserving its original pagination."""
    if path.suffix.lower() != ".pdf":
        return None, "not_a_pdf"
    data = path.read_bytes()
    content_hash = sha256_bytes(data)
    existing = _existing_document(conn, content_hash)
    if existing is not None:
        return existing, "duplicate"
    try:
        pdf = pymupdf.open(str(path))
    except Exception:  # noqa: BLE001 - a corrupt upload is a client error, not a crash
        return None, "invalid_pdf"
    pages = []
    section = ""
    for index, page in enumerate(pdf, 1):
        text = page.get_text()
        for line in text.splitlines():
            line = line.strip()
            if HEADING_RE.match(line) and len(line) < 200:
                section = line[:200]
        pages.append({"page_number": index, "text": text, "section_heading": section})
    pdf.close()
    doc_id = store_document(
        conn, company_id, title=title, document_type=document_type,
        fiscal_year=fiscal_year, fiscal_period=fiscal_period,
        publication_date=publication_date, source_url=source_url,
        local_path=str(path), pages=pages, content_hash=content_hash,
    )
    return doc_id, "ingested"


def find_page(document_id: int, page_number: int, conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM document_pages WHERE document_id = ? AND page_number = ?",
        (document_id, page_number),
    ).fetchone()


def search_pages(conn: sqlite3.Connection, query: str, limit: int = 20) -> list[sqlite3.Row]:
    """FTS5 search across document pages, with document context."""
    return conn.execute(
        """
        SELECT p.id, p.document_id, p.page_number, p.section_heading,
               snippet(document_pages_fts, 0, '[', ']', ' ... ', 12) AS snippet,
               d.title, d.fiscal_year, d.document_type
        FROM document_pages_fts
        JOIN document_pages p ON p.id = document_pages_fts.rowid
        JOIN documents d ON d.id = p.document_id
        WHERE document_pages_fts MATCH ?
        ORDER BY rank
        LIMIT ?
        """,
        (query, limit),
    ).fetchall()
