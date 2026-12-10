import { useEffect, useMemo, useState } from "react";
import { api, num, pct, usd } from "../api";
import { useCompany, withCompany } from "../company";
import { barOption, marginOption, revenueOption, stackedSegmentOption } from "../charts";
import { Chart } from "../components/Chart";
import { Empty, ErrorState, Loading, PageHeader, Section, SourceLink } from "../components/UI";
import type { Financials } from "../types";

const METRIC_LABELS: Record<string, string> = {
  revenue: "Revenue",
  gross_profit: "Gross profit",
  operating_income: "Operating income",
  net_income: "Net income",
  operating_cash_flow: "Operating cash flow",
  capex: "Capital expenditure",
  assets: "Total assets",
  equity: "Shareholders' equity",
  long_term_debt: "Long-term debt",
  inventory: "Inventory",
  receivables: "Receivables",
  research_and_development: "R&D expense",
};

const CHART_METRICS = ["revenue", "gross_profit", "operating_income", "net_income", "operating_cash_flow", "assets"];

export function FinancialHistory() {
  const { companyId } = useCompany();
  const [data, setData] = useState<Financials | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [metric, setMetric] = useState("revenue");

  useEffect(() => {
    setData(null);
    setError(null);
    api<Financials>(withCompany("/financials", companyId)).then(setData).catch(setError);
  }, [companyId]);

  const years = useMemo(
    () => (data?.series.revenue ?? []).map((r) => r.fiscal_year),
    [data],
  );

  if (error) return <ErrorState error={error} />;
  if (!data) return <Loading />;

  const selected = data.series[metric] ?? [];
  const selectedByYear = new Map(selected.map((r) => [r.fiscal_year, r]));
  const revenueByYear = new Map((data.series.revenue ?? []).map((r) => [r.fiscal_year, r]));
  const derivedByYear = new Map(data.derived.map((d) => [d.fiscal_year, d]));

  const tableMetrics = ["gross_profit", "operating_income", "net_income", "operating_cash_flow", "capex"];
  const tableByMetric = Object.fromEntries(
    tableMetrics.map((m) => [m, new Map((data.series[m] ?? []).map((r) => [r.fiscal_year, r]))]),
  );

  const segmentNames = Object.keys(data.series)
    .filter((name) => name.startsWith("segment_revenue:"))
    .map((name) => name.replace("segment_revenue:", ""))
    .sort();
  const segmentYears = [...new Set(
    segmentNames.flatMap((name) => (data.series[`segment_revenue:${name}`] ?? []).map((r) => r.fiscal_year)),
  )].sort();

  return (
    <div>
      <PageHeader
        title="Financial history"
        sub={data.period_range
          ? `Annual figures FY${data.period_range[0]}–FY${data.period_range[1]} · revenue CAGR ${pct(data.revenue_cagr)} · deterministic margins and cash flow`
          : "No financial data extracted yet."}
      />

      <div className="flex flex-wrap gap-1.5">
        {CHART_METRICS.map((m) => (
          <button key={m} onClick={() => setMetric(m)}
            className={`rounded-sm border px-2.5 py-1 text-xs transition-colors ${
              metric === m
                ? "border-brass/60 bg-brass/10 text-brass"
                : "border-line2 text-muted hover:border-line2 hover:text-ink"
            }`}>
            {METRIC_LABELS[m] ?? m}
          </button>
        ))}
      </div>

      <Section title={METRIC_LABELS[metric] ?? metric} aside="annual, USD">
        <Chart height={280} ariaLabel={`${metric} chart`}
          option={revenueOption(years, years.map((y) => selectedByYear.get(y)?.value ?? 0))} />
      </Section>

      <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
        <Section title="Margin structure" aside="gross / operating / net">
          <Chart height={240} ariaLabel="Margin chart"
            option={marginOption(years, [
              { name: "Gross", color: "#a8863f", values: years.map((y) => derivedByYear.get(y)?.gross_margin ?? null) },
              { name: "Operating", color: "#6d8f7b", values: years.map((y) => derivedByYear.get(y)?.operating_margin ?? null) },
              { name: "Net", color: "#6b7f93", values: years.map((y) => derivedByYear.get(y)?.net_margin ?? null) },
            ])} />
        </Section>
        <Section title="Free cash flow" aside="operating cash flow − capex">
          <Chart height={240} ariaLabel="Free cash flow chart"
            option={barOption(years, years.map((y) => derivedByYear.get(y)?.free_cash_flow ?? null), "Free cash flow")} />
        </Section>
      </div>

      {segmentNames.length > 0 && (
        <Section title="Segment revenue" aside="from 10-K segment tables, validated against total revenue">
          <Chart height={260} ariaLabel="Segment revenue chart"
            option={stackedSegmentOption(
              segmentYears,
              segmentNames.map((name) => {
                const byYear = new Map((data.series[`segment_revenue:${name}`] ?? []).map((r) => [r.fiscal_year, r.value]));
                return { name, values: segmentYears.map((y) => byYear.get(y) ?? null) };
              }),
            )} />
          <p className="mt-2 text-xs text-faint">
            Only fiscal years whose segment table sums to the reported total revenue are shown; other years are recorded as missing.
          </p>
        </Section>
      )}

      <Section title="Annual statement" aside="page badges open the source 10-K">
        {years.length === 0 ? (
          <Empty>No metrics extracted yet.</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[860px] border-collapse text-[13px]">
              <thead>
                <tr className="text-left text-xs text-faint">
                  <th className="py-2 pr-4 font-normal">Fiscal year</th>
                  <th className="py-2 pr-4 text-right font-normal">Revenue</th>
                  <th className="py-2 pr-4 text-right font-normal">Gross profit</th>
                  <th className="py-2 pr-4 text-right font-normal">Operating income</th>
                  <th className="py-2 pr-4 text-right font-normal">Net income</th>
                  <th className="py-2 pr-4 text-right font-normal">Operating CF</th>
                  <th className="py-2 pr-4 text-right font-normal">Capex</th>
                  <th className="py-2 pr-4 text-right font-normal">FCF</th>
                  <th className="py-2 text-right font-normal">Source</th>
                </tr>
              </thead>
              <tbody>
                {years.map((year) => {
                  const revenue = revenueByYear.get(year);
                  const row = (m: string) => tableByMetric[m]?.get(year)?.value;
                  return (
                    <tr key={year} className="border-t border-line/70 hover:bg-panel2/40">
                      <td className="num py-2 pr-4 text-ink">FY{year}</td>
                      <td className="num py-2 pr-4 text-right">{usd(revenue?.value)}</td>
                      <td className="num py-2 pr-4 text-right text-muted">{usd(row("gross_profit"))}</td>
                      <td className="num py-2 pr-4 text-right text-muted">{usd(row("operating_income"))}</td>
                      <td className="num py-2 pr-4 text-right text-muted">{usd(row("net_income"))}</td>
                      <td className="num py-2 pr-4 text-right text-muted">{usd(row("operating_cash_flow"))}</td>
                      <td className="num py-2 pr-4 text-right text-muted">{usd(row("capex"))}</td>
                      <td className="num py-2 pr-4 text-right">{usd(derivedByYear.get(year)?.free_cash_flow)}</td>
                      <td className="py-2 text-right">
                        <SourceLink documentId={revenue?.document_id} page={revenue?.source_page} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Section title="All extracted series" aside={`${Object.keys(data.series).length} metric families`}>
        <div className="grid grid-cols-2 gap-x-8 gap-y-1 text-[13px] md:grid-cols-3">
          {Object.entries(data.series).map(([name, rows]) => (
            <div key={name} className="flex items-baseline justify-between border-b border-line/60 py-1.5">
              <span className="text-muted">{METRIC_LABELS[name] ?? name.replaceAll("_", " ")}</span>
              <span className="num text-xs text-faint">{rows.length} yrs · {usd(rows.at(-1)?.value)}</span>
            </div>
          ))}
        </div>
        <p className="mt-3 text-xs text-faint">
          Figures are reported values from SEC XBRL filings. Margins, FCF and CAGR are calculated
          by application code, never by the language model.
        </p>
      </Section>

      {selected.length > 0 && (
        <p className="mt-4 text-xs text-faint">
          {num(selected.length)} observations for {METRIC_LABELS[metric] ?? metric} · latest {usd(selected.at(-1)?.value)} in FY{selected.at(-1)?.fiscal_year}
        </p>
      )}
    </div>
  );
}
