import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, pct, usd } from "../api";
import { useCompany, withCompany } from "../company";
import { marginOption, revenueOption } from "../charts";
import { Chart } from "../components/Chart";
import { Chip, Empty, ErrorState, Loading, PageHeader, Section, SourceLink, Stat } from "../components/UI";
import type { OverviewData } from "../types";

export function Overview() {
  const { companyId } = useCompany();
  const [data, setData] = useState<OverviewData | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    setData(null);
    setError(null);
    api<OverviewData>(withCompany("/overview", companyId)).then(setData).catch(setError);
  }, [companyId]);

  if (error) return <ErrorState error={error} />;
  if (!data) return <Loading />;

  const years = data.revenue_trend.map((p) => p.fiscal_year);
  const last = data.revenue_trend.at(-1);
  const first = data.revenue_trend[0];
  const cagr = first && last && first.revenue > 0 && last.fiscal_year > first.fiscal_year
    ? Math.pow(last.revenue / first.revenue, 1 / (last.fiscal_year - first.fiscal_year)) - 1
    : null;

  return (
    <div>
      <PageHeader
        title={data.company.name}
        sub={
          <span>
            {data.company.ticker} · {data.company.industry}
            {data.company.cik && <span className="num"> · CIK {data.company.cik}</span>}
            {" · "}{data.coverage.years_covered} annual reports, FY{data.coverage.first_year}–FY{data.coverage.last_year}
          </span>
        }
      />

      <div className="flex flex-wrap border-y border-line py-4">
        <Stat label="10-K documents" value={data.counts.documents}
          sub={`${data.coverage.page_count.toLocaleString()} pages`} />
        <Stat label="Financial records" value={data.counts.metrics} sub="XBRL, page-attributed" />
        <Stat label="Events" value={data.counts.events}
          sub={`${data.counts.relationships} relationships`} />
        <Stat label="Management statements" value={data.counts.statements} />
        <Stat label="Revenue CAGR" value={cagr === null ? "–" : pct(cagr)}
          sub={`FY${first?.fiscal_year}–FY${last?.fiscal_year}`} />
      </div>

      {data.coverage.missing_periods.length > 0 && (
        <div className="mt-4 border border-brass/30 bg-brass/5 px-4 py-2 text-xs text-brass">
          Missing reporting periods (no document available): {data.coverage.missing_periods.join(", ")}
        </div>
      )}

      <Section title="Revenue by fiscal year" aside="USD, from SEC XBRL company facts">
        <Chart height={280} ariaLabel="Revenue line chart"
          option={revenueOption(years, data.revenue_trend.map((p) => p.revenue))} />
      </Section>

      <Section title="Margins" aside="computed by application code">
        <Chart height={240} ariaLabel="Gross, operating and net margin chart"
          option={marginOption(years, [
            { name: "Gross margin", color: "#a8863f", values: data.revenue_trend.map((p) => p.gross_margin) },
            { name: "Operating margin", color: "#6d8f7b", values: data.revenue_trend.map((p) => p.operating_margin) },
            { name: "Net margin", color: "#6b7f93", values: data.revenue_trend.map((p) => p.net_margin) },
          ])} />
      </Section>

      <div className="mt-7 grid grid-cols-1 gap-8 border-t border-line pt-5 lg:grid-cols-2">
        <div>
          <h2 className="mb-3 text-[13px] font-medium text-muted">Important events</h2>
          {data.important_events.length === 0 ? (
            <Empty>No events detected yet.</Empty>
          ) : (
            <ul className="space-y-0">
              {data.important_events.map((event) => (
                <li key={event.id} className="border-b border-line/60 py-2.5 last:border-b-0">
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="text-[13px] text-ink">{event.event_title}</span>
                    <span className="num shrink-0 text-xs text-faint">FY{event.fiscal_year}</span>
                  </div>
                  <div className="mt-1 flex items-center gap-2 text-xs text-faint">
                    <Chip>{event.event_category.replaceAll("_", " ")}</Chip>
                    <SourceLink documentId={event.source_document_id} page={event.source_page} />
                  </div>
                </li>
              ))}
            </ul>
          )}
          <Link to="/events" className="mt-2 inline-block text-xs text-brass hover:underline">
            Full event timeline
          </Link>
        </div>

        <div>
          <h2 className="mb-3 text-[13px] font-medium text-muted">Recent investigations</h2>
          {data.recent_investigations.length === 0 ? (
            <Empty>
              No investigations yet. <Link to="/investigations" className="text-brass hover:underline">Ask a question</Link> spanning the filings.
            </Empty>
          ) : (
            <ul>
              {data.recent_investigations.map((investigation) => (
                <li key={investigation.id} className="border-b border-line/60 py-2.5 last:border-b-0">
                  <Link to={`/investigations/${investigation.id}`}
                    className="line-clamp-2 text-[13px] text-ink hover:text-brass">
                    {investigation.title}
                  </Link>
                  <div className="mt-1 flex items-center gap-2 text-xs text-faint">
                    <Chip tone={investigation.status}>{investigation.status}</Chip>
                    {investigation.context_tokens != null && (
                      <span className="num">{investigation.context_tokens.toLocaleString()} in / {investigation.output_tokens?.toLocaleString() ?? "–"} out</span>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <Section title="Data provenance" className="mt-8">
        <p className="max-w-3xl text-[13px] leading-6 text-muted">
          Every figure in this workspace comes from NVIDIA's SEC filings. Documents are
          downloaded from EDGAR, stored with page-level text, and figures are extracted from
          the SEC XBRL company facts. Page badges open the exact page of the source filing.
          Nothing is hardcoded: {usd(last?.revenue)} for FY{last?.fiscal_year} is read from the filing data,
          not written into the application.
        </p>
      </Section>
    </div>
  );
}
