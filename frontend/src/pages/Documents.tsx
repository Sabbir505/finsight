import { FormEvent, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useCompany, withCompany } from "../company";
import { btn, Chip, Empty, ErrorState, input, Loading, PageHeader, Section } from "../components/UI";
import type { DocumentRow, SearchHit } from "../types";

function Snippet({ text }: { text: string }) {
  const parts = text.split(/(\[[^\]]*\])/g);
  return (
    <span>
      {parts.map((part, i) =>
        part.startsWith("[") && part.endsWith("]")
          ? <mark key={i} className="bg-brass/20 text-brass">{part.slice(1, -1)}</mark>
          : <span key={i}>{part}</span>,
      )}
    </span>
  );
}

export function Documents() {
  const { companies, companyId, refresh } = useCompany();
  const [docs, setDocs] = useState<DocumentRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [searchError, setSearchError] = useState<unknown>(null);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [fiscalYear, setFiscalYear] = useState("");
  const [uploadCompanyId, setUploadCompanyId] = useState<number | "new">(companyId ?? "new");
  const [newCompany, setNewCompany] = useState("");
  const [newTicker, setNewTicker] = useState("");
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState("");
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);

  const load = () => api<DocumentRow[]>(withCompany("/documents", companyId)).then(setDocs).catch(setError);

  useEffect(() => {
    setDocs(null);
    load();
  }, [companyId]);

  useEffect(() => {
    if (debounce.current) clearTimeout(debounce.current);
    if (!query.trim()) {
      setHits(null);
      setSearchError(null);
      return;
    }
    debounce.current = setTimeout(() => {
      api<SearchHit[]>(`/documents/search?q=${encodeURIComponent(query.trim())}`)
        .then((h) => { setHits(h); setSearchError(null); })
        .catch(setSearchError);
    }, 300);
    return () => {
      if (debounce.current) clearTimeout(debounce.current);
    };
  }, [query]);

  async function upload(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    setUploading(true);
    setNotice("");
    setError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("title", title || file.name);
      if (fiscalYear) form.append("fiscal_year", fiscalYear);
      if (uploadCompanyId === "new") {
        if (newCompany && newTicker) {
          form.append("new_company_name", newCompany);
          form.append("new_company_ticker", newTicker);
        }
      } else {
        form.append("company_id", String(uploadCompanyId));
      }
      const result = await fetch("/api/documents/upload", { method: "POST", body: form });
      if (!result.ok) {
        const body = await result.json().catch(() => ({}));
        throw new Error(body.detail ?? `upload failed (${result.status})`);
      }
      const data = await result.json();
      setNotice(`Uploaded as document #${data.document_id} (${data.status})`);
      setFile(null);
      setTitle("");
      setFiscalYear("");
      refresh();
      load();
    } catch (err) {
      setError(err);
    } finally {
      setUploading(false);
    }
  }

  return (
    <div>
      <PageHeader
        title="Documents"
        sub="NVIDIA SEC filings with page-level text, full-text search and PDF upload."
      />

      <div className="border-y border-line py-4">
        <label htmlFor="search" className="text-xs text-muted">Search across all pages (SQLite FTS5)</label>
        <input id="search" value={query} onChange={(e) => setQuery(e.target.value)}
          placeholder="e.g. data center revenue, supply chain, repurchase"
          className={`${input} mt-1.5`} />
        {searchError != null && <ErrorState error={searchError} />}
        {hits !== null && (
          <div className="mt-3 max-h-80 overflow-y-auto">
            {hits.length === 0 ? (
              <Empty>No page matches.</Empty>
            ) : hits.map((hit) => (
              <Link key={hit.id} to={`/documents/${hit.document_id}?page=${hit.page_number}`}
                className="block border-b border-line/60 py-2 hover:bg-panel2/50">
                <div className="flex items-center gap-2 text-[11px] text-faint">
                  <span className="text-brass">{hit.title}</span>
                  <span className="num">p.{hit.page_number}</span>
                  {hit.section_heading && <span className="truncate">{hit.section_heading}</span>}
                </div>
                <div className="mt-0.5 text-xs leading-5 text-muted"><Snippet text={hit.snippet} /></div>
              </Link>
            ))}
          </div>
        )}
      </div>

      <Section title="Ingested documents" aside={docs ? `${docs.length} documents` : undefined}>
        {!docs ? <Loading /> : docs.length === 0 ? <Empty>No documents ingested.</Empty> : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] border-collapse text-[13px]">
              <thead>
                <tr className="text-left text-xs text-faint">
                  <th className="py-2 pr-4 font-normal">Document</th>
                  <th className="py-2 pr-4 font-normal">Type</th>
                  <th className="py-2 pr-4 font-normal">Fiscal year</th>
                  <th className="py-2 pr-4 font-normal">Filed</th>
                  <th className="py-2 pr-4 text-right font-normal">Pages</th>
                  <th className="py-2 pr-4 font-normal">Status</th>
                  <th className="py-2 font-normal">Source</th>
                </tr>
              </thead>
              <tbody>
                {docs.map((doc) => (
                  <tr key={doc.id} className="border-t border-line/70 hover:bg-panel2/40">
                    <td className="py-2 pr-4">
                      <Link to={`/documents/${doc.id}`} className="text-ink hover:text-brass">{doc.title}</Link>
                      {doc.amendment === 1 && <Chip tone="pending">amended</Chip>}
                    </td>
                    <td className="py-2 pr-4 text-muted">{doc.document_type}</td>
                    <td className="num py-2 pr-4 text-muted">{doc.fiscal_year ?? "–"}</td>
                    <td className="num py-2 pr-4 text-muted">{doc.publication_date ?? "–"}</td>
                    <td className="num py-2 pr-4 text-right text-muted">{doc.page_count ?? "–"}</td>
                    <td className="py-2 pr-4"><Chip tone={doc.extraction_status === "extracted" ? "verified" : "unverified"}>{doc.extraction_status}</Chip></td>
                    <td className="py-2">
                      {doc.source_url
                        ? <a href={doc.source_url} target="_blank" rel="noreferrer" className="text-xs text-brass hover:underline">SEC EDGAR</a>
                        : <span className="text-xs text-faint">local</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Section title="Upload a PDF" aside="stored locally, pages preserved">
        <form onSubmit={upload} className="flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor="company" className="mb-1 block text-xs text-faint">Company</label>
            <select id="company" value={String(uploadCompanyId)}
              onChange={(e) => setUploadCompanyId(e.target.value === "new" ? "new" : Number(e.target.value))}
              className="w-48 rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-ink">
              {companies.map((row) => <option key={row.id} value={row.id}>{row.ticker} · {row.name}</option>)}
              <option value="new">New company…</option>
            </select>
          </div>
          {uploadCompanyId === "new" && (
            <>
              <div>
                <label htmlFor="newticker" className="mb-1 block text-xs text-faint">Ticker</label>
                <input id="newticker" value={newTicker} onChange={(e) => setNewTicker(e.target.value.toUpperCase())}
                  placeholder="ACME" className="w-24 rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-ink" />
              </div>
              <div>
                <label htmlFor="newname" className="mb-1 block text-xs text-faint">Company name</label>
                <input id="newname" value={newCompany} onChange={(e) => setNewCompany(e.target.value)}
                  placeholder="Acme Corp" className="w-48 rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-ink" />
              </div>
            </>
          )}
          <div>
            <label htmlFor="file" className="mb-1 block text-xs text-faint">PDF file</label>
            <input id="file" type="file" accept="application/pdf"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="text-xs text-muted file:mr-2 file:rounded-sm file:border file:border-line2 file:bg-panel2 file:px-2 file:py-1 file:text-xs file:text-ink" />
          </div>
          <div>
            <label htmlFor="title" className="mb-1 block text-xs text-faint">Title</label>
            <input id="title" value={title} onChange={(e) => setTitle(e.target.value)}
              placeholder="Earnings call transcript Q3" className="w-56 rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-ink" />
          </div>
          <div>
            <label htmlFor="fy" className="mb-1 block text-xs text-faint">Fiscal year</label>
            <input id="fy" value={fiscalYear} onChange={(e) => setFiscalYear(e.target.value.replace(/[^0-9]/g, ""))}
              placeholder="2026" className="w-20 rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-ink" />
          </div>
          <button type="submit" disabled={!file || uploading} className={btn}>
            {uploading ? "Uploading…" : "Upload"}
          </button>
        </form>
        {notice && <p className="mt-2 text-xs text-up">{notice}</p>}
        {error != null && <ErrorState error={error} />}
      </Section>
    </div>
  );
}
