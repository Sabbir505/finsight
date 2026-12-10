import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { btn, Chip, ErrorState, Loading } from "../components/UI";
import type { DocumentDetail, PageDetail } from "../types";

export function DocumentViewer() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [page, setPage] = useState<PageDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [jump, setJump] = useState("");
  const textRef = useRef<HTMLPreElement>(null);
  const pageNumber = Number(params.get("page") ?? "1");

  useEffect(() => {
    api<DocumentDetail>(`/documents/${id}`).then(setDoc).catch(setError);
  }, [id]);

  useEffect(() => {
    api<PageDetail>(`/documents/${id}/pages/${pageNumber}`).then(setPage).catch(setError);
    textRef.current?.scrollTo({ top: 0 });
  }, [id, pageNumber]);

  function go(next: number) {
    if (!doc) return;
    const clamped = Math.min(Math.max(1, next), doc.pages.length);
    setParams({ page: String(clamped) });
  }

  if (error) return <ErrorState error={error} />;
  if (!doc) return <Loading />;

  return (
    <div>
      <div className="mb-3 flex items-center gap-3 text-xs text-faint">
        <Link to="/documents" className="hover:text-brass">Documents</Link>
        <span>/</span>
        <span>#{doc.id}</span>
      </div>
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h1 className="text-lg font-semibold text-ink">{doc.title}</h1>
        <div className="flex items-center gap-2 text-xs text-faint">
          <Chip>{doc.document_type}</Chip>
          <span className="num">{doc.page_count} pages</span>
          {doc.source_url && (
            <a href={doc.source_url} target="_blank" rel="noreferrer" className="text-brass hover:underline">SEC original</a>
          )}
          <a href={`/api/documents/${doc.id}/file`} target="_blank" rel="noreferrer" className="text-brass hover:underline">Open PDF</a>
        </div>
      </div>

      <div className="mt-4 flex gap-5">
        <nav aria-label="Pages" className="hidden w-52 shrink-0 md:block">
          <div className="mb-2 text-xs text-faint">Pages</div>
          <ol className="max-h-[70vh] overflow-y-auto border-r border-line pr-2">
            {doc.pages.map((p) => (
              <li key={p.page_number}>
                <button onClick={() => go(p.page_number)}
                  title={p.section_heading ?? `Page ${p.page_number}`}
                  className={`flex h-6 w-full items-center gap-2 rounded-sm px-2 text-left text-[11px] leading-none ${
                    p.page_number === pageNumber ? "bg-panel2 text-brass" : "text-muted hover:text-ink"
                  }`}>
                  <span className="num w-7 shrink-0 text-right">{p.page_number}</span>
                  <span className="truncate">{p.section_heading ?? `Page ${p.page_number} · ${(p.text_length / 1000).toFixed(1)}k chars`}</span>
                </button>
              </li>
            ))}
          </ol>
        </nav>

        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 border-y border-line py-2 text-xs">
            <button onClick={() => go(pageNumber - 1)} disabled={pageNumber <= 1} className={btn}>Previous</button>
            <span className="num text-muted">page {pageNumber} / {doc.pages.length}</span>
            <button onClick={() => go(pageNumber + 1)} disabled={pageNumber >= doc.pages.length} className={btn}>Next</button>
            <form onSubmit={(e) => { e.preventDefault(); go(Number(jump) || 1); }} className="ml-auto flex items-center gap-1">
              <input value={jump} onChange={(e) => setJump(e.target.value.replace(/[^0-9]/g, ""))}
                placeholder="jump to" aria-label="Jump to page"
                className="w-20 rounded-sm border border-line2 bg-panel px-2 py-1 text-xs text-ink" />
              <button type="submit" className={btn}>Go</button>
            </form>
          </div>

          {!page ? <Loading /> : (
            <div className="mt-3">
              {page.section_heading && (
                <div className="mb-2 text-xs text-brass">{page.section_heading}</div>
              )}
              <pre ref={textRef}
                className="max-h-[70vh] overflow-y-auto whitespace-pre-wrap break-words border border-line bg-panel p-4 font-sans text-[12.5px] leading-5 text-muted">
                {page.extracted_text || "(empty page)"}
              </pre>
              <div className="mt-2 flex justify-between text-[11px] text-faint">
                <button onClick={() => navigate(-1)} className="hover:text-brass">Back</button>
                <span>Page text extracted from the filing · rendered PDF is the normalized rendition</span>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
