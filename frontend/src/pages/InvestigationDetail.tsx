import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, num, pct } from "../api";
import { useCompany } from "../company";
import { Chip, Empty, ErrorState, Loading, SourceLink } from "../components/UI";
import type { EvidenceRow, InvestigationDetail as Detail } from "../types";

const TABS = ["Report", "Evidence", "Calculations", "Context"] as const;
type Tab = (typeof TABS)[number];

function ClaimTypeChip({ type }: { type: string }) {
  const tone = type === "FACT" ? "completed" : type === "CALCULATION" ? "running" : type === "CHECK" ? "unsupported" : "unverified";
  return <Chip tone={tone}>{type}</Chip>;
}

function EvidenceLine({ row }: { row: EvidenceRow }) {
  return (
    <li className="flex flex-wrap items-center gap-2 border-b border-line/60 py-1.5 text-xs last:border-b-0">
      <span className="num w-8 text-faint">{row.claim_id}</span>
      <Chip tone={row.validation_status}>{row.validation_status}</Chip>
      <span className="text-muted">{row.document_title ?? "no document"}</span>
      <SourceLink documentId={row.document_id} page={row.page_number}
        label={row.page_number ? `p.${row.page_number}` : undefined} />
      {row.section_heading && <span className="truncate text-faint">{row.section_heading}</span>}
      {row.validation_notes && <span className="w-full pl-10 text-[11px] text-faint">{row.validation_notes}</span>}
    </li>
  );
}

export function InvestigationDetail() {
  const { id } = useParams();
  const { companies } = useCompany();
  const [data, setData] = useState<Detail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tab, setTab] = useState<Tab>("Report");
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = () => {
      api<Detail>(`/investigations/${id}`).then((d) => {
        if (cancelled) return;
        setData(d);
        if (d.investigation.status === "completed" || d.investigation.status === "failed") {
          if (timer.current) clearInterval(timer.current);
          timer.current = null;
        }
      }).catch(setError);
    };
    load();
    timer.current = setInterval(load, 5000);
    return () => {
      cancelled = true;
      if (timer.current) clearInterval(timer.current);
    };
  }, [id]);

  if (error) return <ErrorState error={error} />;
  if (!data) return <Loading label="Loading investigation…" />;

  const { investigation, response, evidence, calculations, context_run } = data;
  const running = investigation.status === "pending" || investigation.status === "running";
  const companyIds: number[] = (() => {
    const raw = (investigation as { company_ids?: string | null }).company_ids;
    if (!raw) return investigation.company_id ? [investigation.company_id] : [];
    try {
      return JSON.parse(raw) as number[];
    } catch {
      return [investigation.company_id];
    }
  })();
  const byStatus = evidence.reduce<Record<string, number>>((acc, row) => {
    acc[row.validation_status] = (acc[row.validation_status] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <div>
      <div className="mb-4 flex items-center gap-3 text-xs text-faint">
        <Link to="/investigations" className="hover:text-brass">Investigations</Link>
        <span>/</span>
        <span>#{investigation.id}</span>
      </div>
      <h1 className="max-w-4xl text-[18px] font-medium leading-7 text-ink">{investigation.research_question}</h1>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-faint">
        <Chip tone={investigation.status}>{investigation.status}</Chip>
        {running && <span className="animate-pulse text-brass">Savant is investigating…</span>}
        {investigation.context_tokens != null && (
          <span className="num">{investigation.context_tokens.toLocaleString()} input · {investigation.output_tokens?.toLocaleString() ?? "–"} output tokens</span>
        )}
        {investigation.status === "completed" && (
          <a href={`/api/investigations/${investigation.id}/report.pdf`} className="ml-auto text-brass hover:underline">
            Export PDF report
          </a>
        )}
      </div>
      {investigation.error && <ErrorState error={new Error(investigation.error)} />}

      <div className="mt-5 flex gap-0 border-b border-line" role="tablist">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`-mb-px border-b-2 px-4 py-2 text-[13px] transition-colors ${
              tab === t ? "border-brass text-ink" : "border-transparent text-muted hover:text-ink"
            }`}>
            {t}
            {t === "Evidence" && evidence.length > 0 && <span className="num ml-1.5 text-[11px] text-faint">{evidence.length}</span>}
          </button>
        ))}
      </div>

      {tab === "Report" && (
        <div className="mt-5">
          {running && <Loading label="Waiting for the first structured response…" />}
          {!response && !running && <Empty>No structured response was produced.</Empty>}
          {response && (
            <article className="prose-report max-w-4xl text-[13.5px] leading-6 text-ink">
              <h2 className="mb-2 text-[13px] font-medium text-muted">Executive summary</h2>
              <p>{response.executive_summary}</p>

              {response.key_findings.length > 0 && (
                <>
                  <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Key findings</h2>
                  <ul className="list-disc pl-5">
                    {response.key_findings.map((finding, i) => <li key={i} className="mb-1">{finding}</li>)}
                  </ul>
                </>
              )}

              {response.historical_events.length > 0 && (
                <>
                  <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Historical timeline</h2>
                  <ul>
                    {response.historical_events.map((event, i) => (
                      <li key={i} className="border-l border-line py-1 pl-4">
                        <div className="flex items-baseline gap-2">
                          {event.date && <span className="num text-xs text-brass">{event.date}</span>}
                          <span className="font-medium">{event.title}</span>
                        </div>
                        <p className="text-muted">{event.description}</p>
                        {event.evidence_ids.length > 0 && (
                          <div className="mt-0.5 flex gap-1">{event.evidence_ids.map((e) => <Chip key={e}>{e}</Chip>)}</div>
                        )}
                      </li>
                    ))}
                  </ul>
                </>
              )}

              {response.financial_analysis && (
                <>
                  <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Financial analysis</h2>
                  <p>{response.financial_analysis}</p>
                </>
              )}
              {response.management_analysis && (
                <>
                  <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Management expectations vs results</h2>
                  <p>{response.management_analysis}</p>
                </>
              )}
              {response.risks.length > 0 && (
                <>
                  <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Risks and uncertainties</h2>
                  <ul className="list-disc pl-5">{response.risks.map((r, i) => <li key={i} className="mb-1">{r}</li>)}</ul>
                </>
              )}
              {response.contradictions.length > 0 && (
                <>
                  <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Contradictions</h2>
                  <ul className="list-disc pl-5">{response.contradictions.map((r, i) => <li key={i} className="mb-1">{r}</li>)}</ul>
                </>
              )}
              {response.limitations.length > 0 && (
                <>
                  <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Limitations</h2>
                  <ul className="list-disc pl-5 text-muted">{response.limitations.map((r, i) => <li key={i} className="mb-1">{r}</li>)}</ul>
                </>
              )}
              <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Conclusion</h2>
              <p>{response.conclusion}</p>
            </article>
          )}

          {response && response.claims.length > 0 && (
            <section className="mt-8 border-t border-line pt-5">
              <h2 className="mb-3 text-[13px] font-medium text-muted">Claims and validation</h2>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[760px] border-collapse text-[13px]">
                  <thead>
                    <tr className="text-left text-xs text-faint">
                      <th className="py-2 pr-3 font-normal">ID</th>
                      <th className="py-2 pr-3 font-normal">Type</th>
                      <th className="py-2 pr-3 font-normal">Claim</th>
                      <th className="py-2 pr-3 font-normal">Evidence</th>
                      <th className="py-2 font-normal">Validation</th>
                    </tr>
                  </thead>
                  <tbody>
                    {response.claims.map((claim) => {
                      const status = evidence.find((e) => e.claim_id === claim.claim_id)?.validation_status ?? "unverified";
                      return (
                        <tr key={claim.claim_id} className="border-t border-line/70 align-top">
                          <td className="num py-2 pr-3 text-faint">{claim.claim_id}</td>
                          <td className="py-2 pr-3"><ClaimTypeChip type={claim.claim_type} /></td>
                          <td className="max-w-xl py-2 pr-3 text-muted">{claim.text}</td>
                          <td className="py-2 pr-3">
                            <div className="flex flex-wrap gap-1">{claim.evidence_ids.map((e) => <Chip key={e}>{e}</Chip>)}</div>
                          </td>
                          <td className="py-2"><Chip tone={status}>{status}</Chip></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </div>
      )}

      {tab === "Evidence" && (
        <div className="mt-5">
          <div className="mb-3 flex gap-2 text-xs text-faint">
            {Object.entries(byStatus).map(([status, count]) => (
              <span key={status} className="flex items-center gap-1"><Chip tone={status}>{status}</Chip> <span className="num">{count}</span></span>
            ))}
          </div>
          {evidence.length === 0 ? <Empty>No evidence references yet.</Empty> : (
            <ul>{evidence.map((row) => <EvidenceLine key={row.id} row={row} />)}</ul>
          )}
        </div>
      )}

      {tab === "Calculations" && (
        <div className="mt-5">
          <p className="mb-3 text-xs text-faint">
            Every value below was computed by application code from reported XBRL figures, not by the model.
          </p>
          {calculations.length === 0 ? <Empty>No calculations recorded.</Empty> : (
            <div className="max-h-[70vh] overflow-y-auto">
              <table className="w-full border-collapse text-[13px]">
                <thead className="sticky top-0 bg-bg">
                  <tr className="text-left text-xs text-faint">
                    <th className="py-2 pr-3 font-normal">Metric</th>
                    <th className="py-2 pr-3 font-normal">Formula</th>
                    <th className="py-2 pr-3 text-right font-normal">Value</th>
                    <th className="py-2 font-normal">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {calculations.map((row) => (
                    <tr key={row.id} className="border-t border-line/70">
                      <td className="num py-1.5 pr-3 text-muted">{row.metric_name}</td>
                      <td className="py-1.5 pr-3 text-xs text-faint">{row.formula}</td>
                      <td className="num py-1.5 pr-3 text-right">
                        {row.calculated_value === null ? "–" : row.unit === "ratio" ? pct(row.calculated_value) : num(row.calculated_value)}
                      </td>
                      <td className="py-1.5"><Chip tone={row.validation_status === "valid" ? "verified" : "unverifiable"}>{row.validation_status}</Chip></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {tab === "Context" && (
        <div className="mt-5 max-w-4xl">
          {!context_run ? <Empty>No context run recorded.</Empty> : (
            <>
              {companyIds.length > 0 && (
                <div className="mb-4 flex flex-wrap items-center gap-2 text-xs text-faint">
                  Companies in context:
                  {companyIds.map((cid) => {
                    const row = companies.find((c) => c.id === cid);
                    return <Chip key={cid}>{row ? row.ticker : `#${cid}`}</Chip>;
                  })}
                </div>
              )}
              <div className="grid grid-cols-2 gap-x-8 gap-y-3 border-y border-line py-4 text-[13px] md:grid-cols-4">
                <div><div className="text-xs text-faint">Model</div><div className="num mt-0.5">{context_run.model_name}</div></div>
                <div><div className="text-xs text-faint">Input tokens</div><div className="num mt-0.5">{context_run.input_tokens?.toLocaleString()} <span className="text-[11px] text-faint">({context_run.token_source})</span></div></div>
                <div><div className="text-xs text-faint">Output tokens</div><div className="num mt-0.5">{context_run.output_tokens?.toLocaleString()}</div></div>
                <div><div className="text-xs text-faint">Documents supplied</div><div className="num mt-0.5">{context_run.document_count}</div></div>
                <div><div className="text-xs text-faint">Assembly</div><div className="num mt-0.5">{context_run.assembly_ms?.toLocaleString() ?? "–"} ms</div></div>
                <div><div className="text-xs text-faint">Response</div><div className="num mt-0.5">{context_run.response_ms?.toLocaleString() ?? "–"} ms</div></div>
                <div><div className="text-xs text-faint">Budget</div><div className="num mt-0.5">{context_run.context_budget.toLocaleString()}</div></div>
                <div><div className="text-xs text-faint">Context utilization</div><div className="num mt-0.5">{context_run.sources_meta ? pct(context_run.sources_meta.context_utilization) : "–"}</div></div>
              </div>

              <div className="mt-4">
                <div className="mb-1 flex justify-between text-xs text-faint">
                  <span>Context budget usage</span>
                  <span className="num">{context_run.sources_meta?.estimated_context_tokens.toLocaleString()} / {context_run.context_budget.toLocaleString()} est. tokens</span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-sm bg-panel2">
                  <div className="h-full bg-brass" style={{ width: `${Math.min(100, (context_run.sources_meta?.context_utilization ?? 0) * 100)}%` }} />
                </div>
              </div>

              <h3 className="mt-6 mb-2 text-[13px] font-medium text-muted">Reporting periods represented</h3>
              <div className="flex flex-wrap gap-1">
                {(context_run.reporting_periods ?? []).map((y) => <Chip key={y}>FY{y}</Chip>)}
              </div>

              {context_run.sources_meta && context_run.sources_meta.excluded_documents.length > 0 && (
                <>
                  <h3 className="mt-6 mb-2 text-[13px] font-medium text-muted">Excluded by budget</h3>
                  <ul className="list-disc pl-5 text-xs text-muted">
                    {context_run.sources_meta.excluded_documents.map((d) => <li key={d}>{d}</li>)}
                  </ul>
                </>
              )}

              <h3 className="mt-6 mb-2 text-[13px] font-medium text-muted">Supplied sources ({context_run.sources_meta?.sources.length ?? 0})</h3>
              <div className="max-h-96 overflow-y-auto text-xs">
                {(context_run.sources_meta?.sources ?? []).map((source) => (
                  <div key={source.evidence_id} className="flex items-center gap-3 border-b border-line/60 py-1.5">
                    <span className="num w-8 text-brass">{source.evidence_id}</span>
                    <span className="w-24 text-faint">{source.kind.replaceAll("_", " ")}</span>
                    {source.document_id && source.page_number ? (
                      <SourceLink documentId={source.document_id} page={source.page_number}
                        label={`${source.document_title} · p.${source.page_number}`} />
                    ) : (
                      <span className="text-muted">{source.document_title ?? source.kind}</span>
                    )}
                    <span className="num ml-auto text-faint">{source.estimated_tokens.toLocaleString()} tok</span>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
