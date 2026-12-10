import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, num } from "../api";
import { useCompany, withCompany } from "../company";
import { Chip, Empty, ErrorState, Loading, PageHeader } from "../components/UI";
import type { InvestigationRow } from "../types";

export function Reports() {
  const { companyId } = useCompany();
  const [rows, setRows] = useState<InvestigationRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    setRows(null);
    setError(null);
    api<InvestigationRow[]>(withCompany("/investigations", companyId)).then(setRows).catch(setError);
  }, [companyId]);

  if (error) return <ErrorState error={error} />;
  if (!rows) return <Loading />;

  const completed = rows.filter((r) => r.status === "completed");

  return (
    <div>
      <PageHeader
        title="Research reports"
        sub="Completed investigations, exportable as PDF with evidence, calculations and methodology."
      />
      {completed.length === 0 ? (
        <Empty>
          No completed investigations yet. Run one from the{" "}
          <Link to="/investigations" className="text-brass hover:underline">investigations workspace</Link>.
        </Empty>
      ) : (
        <ul>
          {completed.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center gap-3 border-b border-line py-3">
              <div className="min-w-0 flex-1">
                <Link to={`/investigations/${row.id}`} className="line-clamp-1 text-[13px] text-ink hover:text-brass">
                  {row.title}
                </Link>
                <div className="mt-1 flex items-center gap-2 text-[11px] text-faint">
                  <Chip tone={row.status}>{row.status}</Chip>
                  <span className="num">{num(row.context_tokens)} in / {num(row.output_tokens)} out tokens</span>
                  <span>{row.updated_at} UTC</span>
                </div>
              </div>
              <a href={`/api/investigations/${row.id}/report.pdf`}
                className="shrink-0 rounded-sm border border-line2 px-2.5 py-1 text-xs text-brass hover:border-brass/60">
                Export PDF
              </a>
            </li>
          ))}
        </ul>
      )}
      {rows.some((r) => r.status === "failed") && (
        <p className="mt-4 text-xs text-down">
          {rows.filter((r) => r.status === "failed").length} investigation(s) failed - open them for the recorded error.
        </p>
      )}
    </div>
  );
}
