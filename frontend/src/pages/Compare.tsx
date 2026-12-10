import { useEffect, useMemo, useState } from "react";
import { api, pct, usd } from "../api";
import { marginOption, revenueMultiOption } from "../charts";
import { Chart } from "../components/Chart";
import { ErrorState, Loading, PageHeader, Section } from "../components/UI";
import { useCompany } from "../company";
import type { Company } from "../types";

interface CompareSeries {
  company_id: number;
  ticker: string;
  name: string;
  revenue: Record<string, number>;
  gross_margin: Record<string, number>;
  operating_margin: Record<string, number>;
  first_year: number | null;
  last_year: number | null;
}

interface CompareData {
  companies: Company[];
  years: number[];
  series: CompareSeries[];
}

const COLORS = ["#a8863f", "#6d8f7b", "#6b7f93", "#a26a5b", "#8a8456", "#5f7a8a"];

const FAMILIES = [
  { key: "revenue", label: "Revenue", format: (value: number) => usd(value) },
  { key: "gross_margin", label: "Gross margin", format: (value: number) => pct(value) },
  { key: "operating_margin", label: "Operating margin", format: (value: number) => pct(value) },
] as const;

type FamilyKey = (typeof FAMILIES)[number]["key"];

function latestMetric(values: Record<string, number> | undefined): { year: number; value: number } | null {
  if (!values) return null;
  let latest: { year: number; value: number } | null = null;
  for (const [key, value] of Object.entries(values)) {
    const year = Number(key);
    if (!Number.isFinite(year) || typeof value !== "number" || !Number.isFinite(value)) continue;
    if (!latest || year > latest.year) latest = { year, value };
  }
  return latest;
}

function divergenceRows(seriesList: CompareSeries[], family: FamilyKey) {
  const rows = seriesList.flatMap((series, index) => {
    const latest = latestMetric(series[family]);
    if (!latest) return [];
    return [{
      ...latest,
      companyId: series.company_id,
      ticker: series.ticker,
      color: COLORS[index % COLORS.length],
    }];
  });
  rows.sort((a, b) => b.value - a.value);
  const scale = Math.max(...rows.map((row) => Math.abs(row.value)), Number.EPSILON);
  return rows.map((row) => ({ ...row, width: Math.min(100, (Math.abs(row.value) / scale) * 100) }));
}

function cagr(series: CompareSeries): number | null {
  if (!series.first_year || !series.last_year || series.last_year <= series.first_year) return null;
  const start = series.revenue[series.first_year];
  const end = series.revenue[series.last_year];
  if (!start || !end || start <= 0) return null;
  return Math.pow(end / start, 1 / (series.last_year - series.first_year)) - 1;
}

export function Compare() {
  const { companies, companyId } = useCompany();
  const [selected, setSelected] = useState<number[]>([]);
  const [data, setData] = useState<CompareData | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    if (companyId && selected.length === 0) setSelected([companyId]);
  }, [companyId, selected.length]);

  useEffect(() => {
    if (selected.length === 0) {
      setData(null);
      return;
    }
    setError(null);
    api<CompareData>(`/compare?company_ids=${selected.join(",")}`)
      .then(setData)
      .catch(setError);
  }, [selected]);

  const years = useMemo(() => data?.years ?? [], [data]);

  function toggle(id: number) {
    setSelected((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  }

  return (
    <div>
      <PageHeader
        title="Compare companies"
        sub="Same metrics, side by side, across every company in the workspace."
      />

      <div className="flex flex-wrap gap-1.5">
        {companies.map((company, index) => {
          const active = selected.includes(company.id);
          return (
            <button key={company.id} onClick={() => toggle(company.id)}
              className={`flex items-center gap-2 rounded-sm border px-2.5 py-1 text-xs transition-colors ${
                active
                  ? "border-line2 bg-panel2 text-ink"
                  : "border-line text-muted hover:border-line2 hover:text-ink"
              }`}>
              <span className="h-1.5 w-1.5 rounded-full"
                style={{ background: COLORS[index % COLORS.length] }} aria-hidden="true" />
              {company.ticker}
            </button>
          );
        })}
        <span className="self-center text-[11px] text-faint">
          {selected.length === 0 ? "select at least one company" : `${selected.length} selected`}
        </span>
      </div>

      {error != null && <ErrorState error={error} />}
      {selected.length > 0 && !data && <Loading />}

      {data && data.series.length > 0 && (
        <>
          <Section title="Revenue by fiscal year" aside="USD, from SEC XBRL company facts">
            <Chart height={300} ariaLabel="Revenue comparison chart"
              option={revenueMultiOption(years, data.series.map((series, index) => ({
                name: series.ticker,
                color: COLORS[index % COLORS.length],
                values: years.map((year) => series.revenue[year] ?? null),
              })))} />
          </Section>

          <Section title="Gross margin" aside="computed by application code">
            <Chart height={240} ariaLabel="Gross margin comparison chart"
              option={marginOption(years, data.series.map((series, index) => ({
                name: series.ticker,
                color: COLORS[index % COLORS.length],
                values: years.map((year) => series.gross_margin[year] ?? null),
              })))} />
          </Section>

          <Section title="Company summary" aside="latest fiscal year in coverage">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[720px] border-collapse text-[13px]">
                <thead>
                  <tr className="text-left text-xs text-faint">
                    <th className="py-2 pr-4 font-normal">Company</th>
                    <th className="py-2 pr-4 font-normal">Coverage</th>
                    <th className="py-2 pr-4 text-right font-normal">First-year revenue</th>
                    <th className="py-2 pr-4 text-right font-normal">Latest revenue</th>
                    <th className="py-2 pr-4 text-right font-normal">Revenue CAGR</th>
                    <th className="py-2 text-right font-normal">Latest gross margin</th>
                  </tr>
                </thead>
                <tbody>
                  {data.series.map((series, index) => (
                    <tr key={series.company_id} className="border-t border-line/70">
                      <td className="py-2 pr-4">
                        <span className="mr-2 inline-block h-1.5 w-1.5 rounded-full align-middle"
                          style={{ background: COLORS[index % COLORS.length] }} aria-hidden="true" />
                        <span className="font-medium text-ink">{series.ticker}</span>
                        <span className="ml-2 text-muted">{series.name}</span>
                      </td>
                      <td className="num py-2 pr-4 text-muted">
                        {series.first_year ? `FY${series.first_year}–FY${series.last_year}` : "–"}
                      </td>
                      <td className="num py-2 pr-4 text-right text-muted">
                        {series.first_year ? usd(series.revenue[series.first_year]) : "–"}
                      </td>
                      <td className="num py-2 pr-4 text-right">
                        {series.last_year ? usd(series.revenue[series.last_year]) : "–"}
                      </td>
                      <td className="num py-2 pr-4 text-right text-brass">{pct(cagr(series))}</td>
                      <td className="num py-2 text-right text-muted">
                        {series.last_year ? pct(series.gross_margin[series.last_year]) : "–"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Section>

          {data.series.length > 1 && (
            <Section title="Peer divergence" aside="latest value per company · bars scaled within each family">
              <div className="grid gap-x-10 gap-y-6 md:grid-cols-3">
                {FAMILIES.map((family) => {
                  const rows = divergenceRows(data.series, family.key);
                  if (rows.length === 0) return null;
                  return (
                    <div key={family.key}>
                      <div className="mb-1 text-xs text-muted">{family.label}</div>
                      <ul>
                        {rows.map((row) => (
                          <li key={row.companyId} className="border-b border-line/60 py-1.5 last:border-b-0">
                            <div className="flex items-baseline justify-between gap-2 text-xs">
                              <span className="flex items-center gap-1.5 text-muted">
                                <span className="h-1 w-1 rounded-full" style={{ background: row.color }} aria-hidden="true" />
                                {row.ticker}
                                <span className="num text-[10px] text-faint">FY{row.year}</span>
                              </span>
                              <span className="num text-ink">{family.format(row.value)}</span>
                            </div>
                            <div className="mt-1 h-[3px] w-full overflow-hidden bg-panel2" aria-hidden="true">
                              <div className="h-full"
                                style={{ width: `${row.width}%`, background: row.value < 0 ? "var(--color-down)" : "var(--color-brass)" }} />
                            </div>
                          </li>
                        ))}
                      </ul>
                    </div>
                  );
                })}
              </div>
            </Section>
          )}
        </>
      )}

      {data && data.series.length === 0 && selected.length > 0 && (
        <p className="mt-6 text-sm text-faint">
          No financial metrics for the selected companies yet - ingest filings and run extraction first.
        </p>
      )}
    </div>
  );
}
