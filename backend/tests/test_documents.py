from pathlib import Path

import pymupdf

from app.services import documents as docs


def test_html_to_blocks_keeps_tables_on_one_line():
    html = b"""
    <html><body>
      <h1>PART I</h1>
      <div><p>Revenue was strong.</p></div>
      <table>
        <tr><th>Segment</th><th>FY2024</th></tr>
        <tr><td>Data Center</td><td>47,525</td></tr>
      </table>
      <script>ignore()</script>
    </body></html>
    """
    blocks = docs.html_to_blocks(html)
    assert "PART I" in blocks
    assert "Revenue was strong." in blocks
    assert "Data Center | 47,525" in blocks
    assert not any("ignore()" in b for b in blocks)


def test_layout_pdf_paginates_and_tracks_sections(tmp_path):
    blocks = ["ITEM 8. FINANCIAL STATEMENTS"] + [f"Line {i} " + "word " * 40 for i in range(200)]
    dest = tmp_path / "out.pdf"
    pages = docs.layout_pdf(blocks, dest)
    assert dest.exists()
    assert len(pages) > 1
    assert pages[0]["section_heading"].startswith("ITEM 8")
    # stored text must equal the rendered text of the page
    pdf = pymupdf.open(str(dest))
    assert len(pdf) == len(pages)
    assert "Line 0" in pages[0]["text"]
    first_page_text = pdf[0].get_text()
    assert pages[0]["text"].splitlines()[0][:20] in first_page_text
    pdf.close()


def test_ingest_pdf_preserves_pages_and_deduplicates(conn):
    path = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent / "sample.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "ITEM 1. BUSINESS\nNVIDIA designs GPUs.")
    page2 = pdf.new_page()
    page2.insert_text((72, 72), "ITEM 1A. RISK FACTORS\nSupply chain risk.")
    pdf.save(str(path))
    pdf.close()

    doc_id, status = docs.ingest_pdf(conn, 1, path, title="Sample", fiscal_year=2020)
    assert status == "ingested"
    pages = conn.execute(
        "SELECT page_number, extracted_text, section_heading FROM document_pages "
        "WHERE document_id = ? ORDER BY page_number", (doc_id,)).fetchall()
    assert [p["page_number"] for p in pages] == [1, 2]
    assert "GPUs" in pages[0]["extracted_text"]
    assert pages[0]["section_heading"].startswith("ITEM 1.")
    assert pages[1]["section_heading"].startswith("ITEM 1A")

    doc_id_2, status_2 = docs.ingest_pdf(conn, 1, path, title="Sample again")
    assert status_2 == "duplicate"
    assert doc_id_2 == doc_id


def test_ingest_pdf_rejects_a_corrupt_file(conn, tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a pdf")
    doc_id, status = docs.ingest_pdf(conn, 1, path, title="Broken")
    assert (doc_id, status) == (None, "invalid_pdf")
    assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0


def test_search_pages_uses_fts(conn):
    conn.execute(
        "INSERT INTO documents(company_id, title, document_type, content_hash, extraction_status) "
        "VALUES (1, 'Doc', '10-K', 'hash-1', 'parsed')")
    conn.execute(
        "INSERT INTO document_pages(document_id, page_number, extracted_text) "
        "VALUES (1, 1, 'Data center revenue increased substantially')")
    conn.commit()
    hits = docs.search_pages(conn, "data center")
    assert len(hits) == 1
    assert hits[0]["page_number"] == 1
