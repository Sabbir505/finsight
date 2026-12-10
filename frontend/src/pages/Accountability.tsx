import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, pct } from "../api";
import { useCompany, withCompany } from "../company";
import { Chip, Empty, ErrorState, Loading, PageHeader, Section, input } from "../components/UI";
import type {
  DocumentRow,
  ManagementScorecard,
  MetricChange,
  RiskChangePair,
  WhatChanged,
} from "../types";

type StatusKey = keyof ManagementScorecard["by_status"];

const STATUS_ROWS: { key: StatusKey; label: string; dot: string }[] = [
  { key: "realized", label: "Realized", dot: "bg-up" },
  { key: "partially", label: "Partially", dot: "bg-brass" },
  { key: "missed", label: "Missed", dot: "bg-down" },
  { key: "reversed", label: "Reversed", dot: "bg-down/60" },
  { key: "not_evaluable", label: "Not evaluable", dot: "bg-faint" },
  { key: "pending", label: "Pending", dot: "bg-line2" },
];

const MAX_SENTENCES = 5;

function signedCount(value: number): string {
  if (value === 0) return "0";
  return `${value > 0 ? "+" : "−"}${Math.abs(value)}`;
}

function changePct(value: number | null): string {
  if (value === null || value === undefined) return "–";
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value).toFixed(1)}%`;
}

function compact(value: number | null): string {
  if (value === null || value === undefined) return "–";
  const abs = Math.abs(value);
  const sign = value < 0 ? "−" : "";
  if (abs >= 1e12) return `${sign}${(abs / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `${sign}${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}${(abs / 1e3).toFixed(1)}K`;
  if (abs >= 1) return `${sign}${abs.toFixed(2)}`;
  return `${sign}${abs.toPrecision(2)}`;
}

function documentsPath(companyId: number | null, before: string): string {
  const path = withCompany("/documents", companyId);
  if (!before) return path;
  return `${path}${path.includes("?") ? "&" : "?"}before=${before}`;
}

function Chevron({ open }: { open: boolean }) {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
      className={`shrink-0 text-faint transition-transform ${open ? "rotate-90" : ""}`}>
      <path d="M9 6l6 6-6 6" />
    </svg>
  );
}

function MetricDeltaRow({ row }: { row: MetricChange }) {
  const tone = row.change_pct === null ? "text-faint" : row.change_pct >= 0 ? "text-up" : "text-down";
  return (
    <tr className="border-t border-line/70 hover:bg-panel2/40">
      <td className="py-2 pr-4 text-ink">{row.metric.replaceAll("_", " ")}</td>
      <td className="num py-2 pr-4 text-right text-muted">FY{row.latest_year}</td>
      <td className="num py-2 pr-4 text-right text-muted">
        {compact(row.previous_value)} → <span className="text-ink">{compact(row.latest_value)}</span>
      </td>
      <td className={`num py-2 text-right ${tone}`}>{changePct(row.change_pct)}</td>
    </tr>
  );
}

export function Accountability() {
  const { company, companyId } = useCompany();
  const [scorecard, setScorecard] = useState<ManagementScorecard | null>(null);
  const [riskPairs, setRiskPairs] = useState<RiskChangePair[] | null>(null);
  const [changed, setChanged] = useState<WhatChanged | null>(null);
  const [documents, setDocuments] = useState<DocumentRow[] | null>(null);
  const [scoreError, setScoreError] = useState<unknown>(null);
  const [riskError, setRiskError] = useState<unknown>(null);
  const [changedError, setChangedError] = useState<unknown>(null);
  const [documentsError, setDocumentsError] = useState<unknown>(null);
  const [asOf, setAsOf] = useState("");
  const [expanded, setExpanded] = useState<number[]>([]);

  useEffect(() => {
    setScorecard(null);
    setRiskPairs(null);
    setChanged(null);
    setScoreError(null);
    setRiskError(null);
    setChangedError(null);
    setExpanded([]);
    api<ManagementScorecard>(withCompany("/management-scorecard", companyId))
      .then(setScorecard).catch(setScoreError);
    api<RiskChangePair[]>(withCompany("/risk-changes", companyId))
      .then(setRiskPairs).catch(setRiskError);
    api<WhatChanged>(withCompany("/what-changed", companyId))
      .then(setChanged).catch(setChangedError);
  }, [companyId]);

  useEffect(() => {
    setDocuments(null);
    setDocumentsError(null);
    api<DocumentRow[]>(documentsPath(companyId, asOf)).then(setDocuments).catch(setDocumentsError);
  }, [companyId, asOf]);

  const toggle = (index: number) =>
    setExpanded((current) =>
      current.includes(index) ? current.filter((item) => item !== index) : [...current, index],
    );

  const companyLabel = company
    ? `${company.ticker} · ${company.name}`
    : scorecard?.company ?? "No company selected";

  return (
    <div>
      <PageHeader
        title="Management accountability"
        sub={
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <span>{companyLabel}</span>
            <label className="flex items-center gap-2 text-xs text-faint">
              As of
              <span className="inline-block w-40 align-middle">
                <input type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)}
                  aria-label="Point-in-time cutoff for the document list" className={input} />
              </span>
            </label>
            {asOf && (
              <button type="button" onClick={() => setAsOf("")} className="text-xs text-brass hover:underline">
                clear
              </button>
            )}
          </div>
        }
      />

      <Section
        title="Promise vs outcome"
        aside={scorecard ? `${scorecard.evaluable} evaluable of ${scorecard.total} statements` : undefined}
      >
        {scoreError != null ? (
          <ErrorState error={scoreError} />
        ) : !scorecard ? (
          <Loading />
        ) : (
          <>
            <div className="flex flex-wrap gap-x-8 gap-y-2">
              {STATUS_ROWS.map((row) => (
                <div key={row.key} className="flex items-center gap-2 text-[13px]">
                  <span className={`h-1.5 w-1.5 rounded-full ${row.dot}`} aria-hidden="true" />
                  <span className="text-muted">{row.label}</span>
                  <span className="num text-ink">{scorecard.by_status[row.key]}</span>
                </div>
              ))}
            </div>

            <div className="mt-5 grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_280px]">
              <div>
                <div className="mb-2 text-xs text-faint">By category</div>
                {scorecard.by_category.length === 0 ? (
                  <Empty>No management statements classified yet.</Empty>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[520px] border-collapse text-[13px]">
                      <thead>
                        <tr className="text-left text-xs text-faint">
                          <th className="py-2 pr-4 font-normal">Category</th>
                          <th className="py-2 pr-4 text-right font-normal">Evaluated</th>
                          <th className="py-2 pr-4 text-right font-normal">Hit rate</th>
                          <th className="py-2 text-right font-normal">Optimism bias</th>
                        </tr>
                      </thead>
                      <tbody>
                        {scorecard.by_category.map((row) => (
                          <tr key={row.category} className="border-t border-line/70 hover:bg-panel2/40">
                            <td className="py-2 pr-4 text-ink">{row.category.replaceAll("_", " ")}</td>
                            <td className="num py-2 pr-4 text-right text-muted">
                              {row.realized + row.partially + row.missed + row.reversed}
                            </td>
                            <td className="num py-2 pr-4 text-right text-ink">{pct(row.hit_rate)}</td>
                            <td className={`num py-2 text-right ${
                              row.optimism_bias > 0 ? "text-down" : row.optimism_bias < 0 ? "text-up" : "text-muted"
                            }`}>
                              {signedCount(row.optimism_bias)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              <div>
                <div className="mb-2 text-xs text-faint">Calibration by fiscal year</div>
                {scorecard.calibration.length === 0 ? (
                  <Empty>No evaluated statements by year.</Empty>
                ) : (
                  <ul>
                    {scorecard.calibration.map((row) => (
                      <li key={row.fiscal_year}
                        className="flex items-baseline justify-between gap-3 border-b border-line/60 py-1.5 text-[13px] last:border-b-0">
                        <span className="num text-brass">FY{row.fiscal_year}</span>
                        <span className="text-xs text-muted">{row.realized} realized · {row.missed} missed</span>
                        <span className="num text-ink">{pct(row.hit_rate)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </>
        )}
      </Section>

      <Section
        title="Risk-factor changes"
        aside={riskPairs ? `${riskPairs.length} year pairs` : undefined}
      >
        {riskError != null ? (
          <ErrorState error={riskError} />
        ) : !riskPairs ? (
          <Loading />
        ) : riskPairs.length === 0 ? (
          <Empty>No Item 1A changes across consecutive 10-Ks.</Empty>
        ) : (
          <div>
            {riskPairs.map((pair, index) => {
              const open = expanded.includes(index);
              const moreAdded = pair.counts.added - Math.min(pair.added.length, MAX_SENTENCES);
              const moreRemoved = pair.counts.removed - Math.min(pair.removed.length, MAX_SENTENCES);
              return (
                <div key={`${pair.from_year}-${pair.to_year}`} className="border-t border-line/70 first:border-t-0">
                  <button type="button" onClick={() => toggle(index)} aria-expanded={open}
                    className="flex w-full items-center gap-3 py-2.5 text-left hover:bg-panel2/40">
                    <Chevron open={open} />
                    <span className="num text-[13px] text-ink">FY{pair.from_year} → FY{pair.to_year}</span>
                    <span className="num ml-auto text-xs text-up">+{pair.counts.added} added</span>
                    <span className="num w-24 text-right text-xs text-down">−{pair.counts.removed} removed</span>
                  </button>
                  {open && (
                    <div className="space-y-4 pb-4 pl-6">
                      {pair.added.length > 0 && (
                        <div>
                          <div className="mb-1 text-[11px] text-up">Added</div>
                          <ul className="space-y-1.5">
                            {pair.added.slice(0, MAX_SENTENCES).map((sentence, sentenceIndex) => (
                              <li key={sentenceIndex} className="max-w-4xl border-l border-line pl-3 text-xs leading-5 text-muted">
                                {sentence}
                              </li>
                            ))}
                          </ul>
                          {moreAdded > 0 && (
                            <div className="mt-1 pl-3 text-[11px] text-faint">{moreAdded} more not shown</div>
                          )}
                        </div>
                      )}
                      {pair.removed.length > 0 && (
                        <div>
                          <div className="mb-1 text-[11px] text-down">Removed</div>
                          <ul className="space-y-1.5">
                            {pair.removed.slice(0, MAX_SENTENCES).map((sentence, sentenceIndex) => (
                              <li key={sentenceIndex} className="max-w-4xl border-l border-line pl-3 text-xs leading-5 text-muted">
                                {sentence}
                              </li>
                            ))}
                          </ul>
                          {moreRemoved > 0 && (
                            <div className="mt-1 pl-3 text-[11px] text-faint">{moreRemoved} more not shown</div>
                          )}
                        </div>
                      )}
                      {pair.added.length === 0 && pair.removed.length === 0 && (
                        <div className="text-xs text-faint">Only unchanged risk factors between these filings.</div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Section>

      <Section title="What changed since the last filing" aside="two most recent 10-Ks">
        {changedError != null ? (
          <ErrorState error={changedError} />
        ) : !changed ? (
          <Loading />
        ) : !changed.latest_document || !changed.previous_document ? (
          <Empty>Need at least two 10-K filings to compare.</Empty>
        ) : (
          <>
            <div className="grid gap-3 md:grid-cols-2">
              <div className="border border-line bg-panel px-4 py-3">
                <div className="text-[11px] text-faint">Latest filing</div>
                <div className="mt-1 text-[13px] leading-5 text-ink">{changed.latest_document.title}</div>
                <div className="num mt-1 text-[11px] text-faint">
                  {changed.latest_document.document_type}
                  {changed.latest_document.fiscal_year ? ` · FY${changed.latest_document.fiscal_year}` : ""}
                  {changed.latest_document.publication_date ? ` · ${changed.latest_document.publication_date}` : ""}
                </div>
              </div>
              <div className="border border-line bg-panel px-4 py-3">
                <div className="text-[11px] text-faint">Previous filing</div>
                <div className="mt-1 text-[13px] leading-5 text-ink">{changed.previous_document.title}</div>
                <div className="num mt-1 text-[11px] text-faint">
                  {changed.previous_document.document_type}
                  {changed.previous_document.fiscal_year ? ` · FY${changed.previous_document.fiscal_year}` : ""}
                  {changed.previous_document.publication_date ? ` · ${changed.previous_document.publication_date}` : ""}
                </div>
              </div>
            </div>

            <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-[13px]">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-up" aria-hidden="true" />
                <span className="num text-ink">{changed.risk.added.length}</span>
                <span className="text-muted">risk factors added</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-down" aria-hidden="true" />
                <span className="num text-ink">{changed.risk.removed.length}</span>
                <span className="text-muted">risk factors removed</span>
              </span>
            </div>

            <div className="mt-5">
              <div className="mb-2 text-xs text-faint">Metric deltas</div>
              {changed.metrics.length === 0 ? (
                <Empty>No metric deltas between the two filings.</Empty>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[620px] border-collapse text-[13px]">
                    <thead>
                      <tr className="text-left text-xs text-faint">
                        <th className="py-2 pr-4 font-normal">Metric</th>
                        <th className="py-2 pr-4 text-right font-normal">Latest year</th>
                        <th className="py-2 pr-4 text-right font-normal">Previous → latest</th>
                        <th className="py-2 text-right font-normal">Change</th>
                      </tr>
                    </thead>
                    <tbody>
                      {changed.metrics.map((row) => (
                        <MetricDeltaRow key={row.metric} row={row} />
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </>
        )}
      </Section>

      <Section
        title="Point-in-time replay"
        aside={documents ? `${documents.length} documents on record` : asOf || undefined}
      >
        {documentsError != null ? (
          <ErrorState error={documentsError} />
        ) : !documents ? (
          <Loading />
        ) : documents.length === 0 ? (
          <Empty>
            No documents {asOf ? `published on or before ${asOf}` : "ingested"}.
          </Empty>
        ) : (
          <ul>
            {documents.map((doc) => (
              <li key={doc.id}
                className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-line/60 py-2 text-[13px] last:border-b-0">
                <span className="num w-24 shrink-0 text-xs text-faint">{doc.publication_date ?? "undated"}</span>
                <span className="num w-12 shrink-0 text-xs text-brass">{doc.fiscal_year ? `FY${doc.fiscal_year}` : "–"}</span>
                <Chip>{doc.document_type}</Chip>
                <Link to={`/documents/${doc.id}`} className="min-w-0 flex-1 truncate text-ink hover:text-brass">
                  {doc.title}
                </Link>
                <span className="num text-xs text-faint">{doc.page_count ?? "–"} pp</span>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  );
}
