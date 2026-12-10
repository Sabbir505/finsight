import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, compactNum, num, pct } from "../api";
import { useCompany } from "../company";
import { Chip, Empty, ErrorState, Loading, SourceLink } from "../components/UI";
import type { Claim, Contradiction, EvidenceRow, InvestigationDetail as Detail, InvestigationRow } from "../types";

const TABS = ["Report", "Evidence", "Calculations", "Context"] as const;
type Tab = (typeof TABS)[number];

function ClaimTypeChip({ type }: { type: string }) {
  const tone = type === "FACT" ? "completed" : type === "CALCULATION" ? "running" : type === "CHECK" ? "unsupported" : "unverified";
  return <Chip tone={tone}>{type}</Chip>;
}

function formatClaimValue(claim: Claim): string | null {
  if (claim.value === undefined || claim.value === null || claim.value === "") return null;
  const value = typeof claim.value === "number"
    ? claim.value.toLocaleString("en-US", { maximumFractionDigits: 4 })
    : claim.value;
  return claim.unit ? `${value} ${claim.unit}` : value;
}

function parseCompanyIds(investigation: InvestigationRow): number[] {
  if (investigation.company_ids) {
    try {
      const parsed: unknown = JSON.parse(investigation.company_ids);
      if (Array.isArray(parsed)) return parsed.filter((id): id is number => typeof id === "number");
    } catch {
      // fall back to the primary company below
    }
  }
  return investigation.company_id ? [investigation.company_id] : [];
}

function severityDot(severity: string): string {
  const normalized = severity.toLowerCase();
  if (normalized === "high" || normalized === "critical" || normalized === "severe") return "bg-down";
  if (normalized === "medium" || normalized === "moderate") return "bg-brass";
  return "bg-faint";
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
  const [expandedClaims, setExpandedClaims] = useState<Record<string, boolean>>({});
  const [contradictions, setContradictions] = useState<Contradiction[]>([]);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const companyId = data?.investigation.company_id ?? null;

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

  useEffect(() => {
    if (companyId == null) return;
    let cancelled = false;
    setContradictions([]);
    api<Contradiction[] | { contradictions?: Contradiction[] }>(`/contradictions?company_id=${companyId}`)
      .then((result) => {
        if (cancelled) return;
        if (Array.isArray(result)) {
          setContradictions(result);
        } else {
          setContradictions(Array.isArray(result?.contradictions) ? result.contradictions : []);
        }
      })
      .catch(() => {
        // The contradictions endpoint may not exist yet - render nothing.
      });
    return () => {
      cancelled = true;
    };
  }, [companyId]);

  if (error) return <ErrorState error={error} />;
  if (!data) return <Loading label="Loading investigation…" />;

  const { investigation, response, evidence, calculations, context_run } = data;
  const running = investigation.status === "pending" || investigation.status === "running";
  const companyIds = parseCompanyIds(investigation);
  const coverageReceipt = context_run?.sources_meta?.coverage_receipt ?? null;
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
        {companyIds.map((cid) => {
          const company = companies.find((c) => c.id === cid);
          return <Chip key={cid}>{company ? company.ticker : `#${cid}`}</Chip>;
        })}
        {running && <span className="animate-pulse text-brass">Savant is investigating…</span>}
        {investigation.context_tokens != null && (
          <span className="num" title={`${investigation.context_tokens.toLocaleString()} input / ${investigation.output_tokens?.toLocaleString() ?? "–"} output tokens`}>
            {compactNum(investigation.context_tokens)} input · {compactNum(investigation.output_tokens)} output tokens
          </span>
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
              {(response.contradictions.length > 0 || contradictions.length > 0) && (
                <>
                  <h2 className="mt-6 mb-2 text-[13px] font-medium text-muted">Contradictions</h2>
                  {response.contradictions.length > 0 && (
                    <ul className="list-disc pl-5">{response.contradictions.map((r, i) => <li key={i} className="mb-1">{r}</li>)}</ul>
                  )}
                  {contradictions.length > 0 && (
                    <div className="mt-2 overflow-x-auto">
                      <table className="w-full min-w-[720px] border-collapse text-[13px]">
                        <thead>
                          <tr className="text-left text-xs text-faint">
                            <th className="py-2 pr-3 font-normal">Type / severity</th>
                            <th className="py-2 pr-3 font-normal">Claim A vs claim B</th>
                            <th className="py-2 pr-3 font-normal">Explanation</th>
                            <th className="py-2 pr-3 font-normal">Assessment</th>
                            <th className="py-2 font-normal">Source</th>
                          </tr>
                        </thead>
                        <tbody>
                          {contradictions.map((row) => (
                            <tr key={row.id} className="border-t border-line/70 align-top">
                              <td className="py-2 pr-3">
                                <span className="flex items-center gap-1.5 text-xs text-muted">
                                  <span className={`h-1 w-1 shrink-0 rounded-full ${severityDot(row.severity)}`} aria-hidden="true" />
                                  {row.contradiction_type.replaceAll("_", " ")}
                                  <span className="text-[11px] text-faint">{row.severity}</span>
                                </span>
                              </td>
                              <td className="max-w-sm py-2 pr-3 text-xs">
                                <div className="text-muted"><span className="num mr-1.5 text-[11px] text-brass">A</span>{row.claim_a}</div>
                                <div className="mt-1 text-faint"><span className="num mr-1.5 text-[11px] text-brass">B</span>{row.claim_b}</div>
                              </td>
                              <td className="max-w-sm py-2 pr-3 text-xs text-muted">{row.explanation ?? "–"}</td>
                              <td className="py-2 pr-3">
                                <Chip tone={row.could_be_legitimate ? "unverifiable" : "contradictory"}>
                                  {row.could_be_legitimate ? "could be legitimate" : "conflict"}
                                </Chip>
                              </td>
                              <td className="py-2"><SourceLink documentId={row.source_document_id} page={row.source_page} /></td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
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
                <table className="w-full min-w-[920px] border-collapse text-[13px]">
                  <thead>
                    <tr className="text-left text-xs text-faint">
                      <th className="py-2 pr-3 font-normal">ID</th>
                      <th className="py-2 pr-3 font-normal">Type</th>
                      <th className="py-2 pr-3 font-normal">Claim</th>
                      <th className="py-2 pr-3 font-normal">Entity / Period</th>
                      <th className="py-2 pr-3 text-right font-normal">Value</th>
                      <th className="py-2 pr-3 font-normal">Evidence</th>
                      <th className="py-2 font-normal">Validation</th>
                    </tr>
                  </thead>
                  <tbody>
                    {response.claims.map((claim) => {
                      const matching = evidence.filter((row) => row.claim_id === claim.claim_id);
                      const status = matching[0]?.validation_status ?? "unverified";
                      const open = expandedClaims[claim.claim_id] ?? false;
                      const detailId = `claim-detail-${claim.claim_id}`;
                      const value = formatClaimValue(claim);
                      const entityPeriod = [claim.entity, claim.period].filter(Boolean).join(" · ");
                      const notes = matching.filter((row) => row.validation_notes);
                      const toggle = () => setExpandedClaims((current) => ({ ...current, [claim.claim_id]: !current[claim.claim_id] }));
                      return (
                        <Fragment key={claim.claim_id}>
                          <tr className="cursor-pointer border-t border-line/70 align-top transition-colors hover:bg-panel2/40"
                            onClick={toggle}>
                            <td className="num py-2 pr-3">
                              <button type="button" aria-expanded={open} aria-controls={detailId}
                                onClick={(event) => { event.stopPropagation(); toggle(); }}
                                className="flex items-center gap-1.5 text-left text-faint transition-colors hover:text-ink">
                                <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                                  strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
                                  className={`shrink-0 transition-transform ${open ? "rotate-90" : ""}`}>
                                  <path d="M9 6l6 6-6 6" />
                                </svg>
                                {claim.claim_id}
                              </button>
                            </td>
                            <td className="py-2 pr-3"><ClaimTypeChip type={claim.claim_type} /></td>
                            <td className="max-w-md py-2 pr-3 text-muted">{claim.text}</td>
                            <td className="py-2 pr-3 text-xs text-faint">{entityPeriod || "–"}</td>
                            <td className="num py-2 pr-3 text-right text-muted">{value ?? "–"}</td>
                            <td className="py-2 pr-3">
                              <div className="flex flex-wrap gap-1">{claim.evidence_ids.map((e) => <Chip key={e}>{e}</Chip>)}</div>
                            </td>
                            <td className="py-2"><Chip tone={status}>{status}</Chip></td>
                          </tr>
                          {open && (
                            <tr id={detailId} className="border-t border-line/50 bg-panel2/30">
                              <td colSpan={7} className="px-3 py-3">
                                <div className="grid gap-4 text-xs md:grid-cols-2">
                                  <div>
                                    <div className="text-[11px] text-faint">Supporting quote</div>
                                    <p className="mt-1 whitespace-pre-wrap text-muted">
                                      {claim.supporting_quote ?? "No supporting quote recorded."}
                                    </p>
                                  </div>
                                  <div>
                                    <div className="text-[11px] text-faint">Validation notes</div>
                                    {notes.length === 0 ? (
                                      <p className="mt-1 text-muted">No validation notes recorded.</p>
                                    ) : (
                                      <ul className="mt-1 space-y-1">
                                        {notes.map((row) => (
                                          <li key={row.id} className="flex flex-wrap items-baseline gap-2">
                                            <Chip tone={row.validation_status}>{row.validation_status}</Chip>
                                            <span className="text-muted">{row.validation_notes}</span>
                                          </li>
                                        ))}
                                      </ul>
                                    )}
                                  </div>
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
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
              {coverageReceipt && (
                <section className="mb-5 border border-line bg-panel px-4 py-3">
                  <div className="flex items-baseline justify-between gap-4">
                    <h3 className="text-[13px] font-medium text-muted">Coverage receipt</h3>
                    <span className="num text-xs text-faint">{coverageReceipt.mode}</span>
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-x-8 gap-y-3 text-[13px] md:grid-cols-4">
                    <div>
                      <div className="text-xs text-faint">Pages supplied</div>
                      <div className="num mt-0.5">{coverageReceipt.pages_supplied.toLocaleString()} / {coverageReceipt.pages_total.toLocaleString()}</div>
                    </div>
                    <div>
                      <div className="text-xs text-faint">Documents supplied</div>
                      <div className="num mt-0.5">{coverageReceipt.documents_supplied}</div>
                    </div>
                    <div>
                      <div className="text-xs text-faint">Estimated tokens</div>
                      <div className="num mt-0.5">{coverageReceipt.estimated_tokens.toLocaleString()} / {coverageReceipt.budget.toLocaleString()}</div>
                    </div>
                    <div>
                      <div className="text-xs text-faint">Exhaustive</div>
                      <div className="mt-0.5 text-muted">{coverageReceipt.exhaustive ? "yes" : "no"}</div>
                    </div>
                  </div>
                  <div className="mt-3 h-1 w-full overflow-hidden rounded-sm bg-panel2">
                    <div className="h-full bg-brass"
                      style={{ width: `${coverageReceipt.pages_total > 0 ? Math.min(100, (coverageReceipt.pages_supplied / coverageReceipt.pages_total) * 100) : 0}%` }} />
                  </div>
                  {coverageReceipt.documents_excluded.length > 0 && (
                    <div className="mt-3 text-xs text-faint">
                      Excluded documents: <span className="text-muted">{coverageReceipt.documents_excluded.join(", ")}</span>
                    </div>
                  )}
                </section>
              )}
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
                <div><div className="text-xs text-faint">Input tokens</div><div className="num mt-0.5" title={context_run.input_tokens?.toLocaleString()}>{compactNum(context_run.input_tokens)} <span className="text-[11px] text-faint">({context_run.token_source})</span></div></div>
                <div><div className="text-xs text-faint">Output tokens</div><div className="num mt-0.5" title={context_run.output_tokens?.toLocaleString()}>{compactNum(context_run.output_tokens)}</div></div>
                <div><div className="text-xs text-faint">Documents supplied</div><div className="num mt-0.5">{context_run.document_count}</div></div>
                <div><div className="text-xs text-faint">Assembly</div><div className="num mt-0.5">{context_run.assembly_ms?.toLocaleString() ?? "–"} ms</div></div>
                <div><div className="text-xs text-faint">Response</div><div className="num mt-0.5">{compactNum(context_run.response_ms)}ms</div></div>
                <div><div className="text-xs text-faint">Budget</div><div className="num mt-0.5" title={context_run.context_budget.toLocaleString()}>{compactNum(context_run.context_budget)}</div></div>
                <div><div className="text-xs text-faint">Context utilization</div><div className="num mt-0.5">{context_run.sources_meta ? pct(context_run.sources_meta.context_utilization) : "–"}</div></div>
              </div>

              <div className="mt-4">
                <div className="mb-1 flex justify-between text-xs text-faint">
                  <span>Context budget usage</span>
                  <span className="num">{compactNum(context_run.sources_meta?.estimated_context_tokens)} / {compactNum(context_run.context_budget)} est. tokens</span>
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
