import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useCompany, withCompany } from "../company";
import { btnPrimary, Chip, Empty, ErrorState, input, Loading, PageHeader } from "../components/UI";
import type { InvestigationRow } from "../types";

const EXAMPLES = [
  "Analyze NVIDIA's revenue growth across the available 15-year period. Identify the most significant turning points and explain the factors behind them.",
  "Revenue has grown significantly. How has profitability evolved? Identify periods of major margin expansion and compression.",
  "Identify important management expectations from historical reports and compare them with subsequent reported financial results.",
  "Explain how NVIDIA's business model and revenue composition evolved over the historical period.",
  "Which risks repeatedly appeared in NVIDIA's disclosures, which became more significant, and how did the company's exposure change?",
];

export function Investigations() {
  const navigate = useNavigate();
  const { companies, companyId } = useCompany();
  const [rows, setRows] = useState<InvestigationRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [question, setQuestion] = useState("");
  const [budget, setBudget] = useState("");
  const [selectedCompanies, setSelectedCompanies] = useState<number[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    if (companyId) setSelectedCompanies([companyId]);
  }, [companyId]);

  function toggleCompany(id: number) {
    setSelectedCompanies((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  }

  const load = useCallback(
    () => api<InvestigationRow[]>(withCompany("/investigations", companyId))
      .then(setRows).catch(setError),
    [companyId],
  );

  useEffect(() => {
    setRows(null);
    load();
  }, [load]);

  useEffect(() => {
    const active = rows?.some((r) => r.status === "pending" || r.status === "running");
    if (timer.current) clearInterval(timer.current);
    if (active) timer.current = setInterval(load, 5000);
    return () => {
      if (timer.current) clearInterval(timer.current);
    };
  }, [rows, load]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (question.trim().length < 5) return;
    setSubmitting(true);
    setError(null);
    try {
      const body: Record<string, unknown> = { question: question.trim() };
      if (budget) body.context_budget = Number(budget);
      if (selectedCompanies.length > 0) body.company_ids = selectedCompanies;
      const result = await api<{ investigation_id: number }>("/investigations", {
        method: "POST",
        body: JSON.stringify(body),
      });
      navigate(`/investigations/${result.investigation_id}`);
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div>
      <PageHeader
        title="Investigations"
        sub="Multi-year questions answered by SubQ Savant over assembled filing context, with claim-level evidence."
      />

      <form onSubmit={submit} className="border-y border-line py-4">
        <label htmlFor="question" className="text-xs text-muted">Research question</label>
        <textarea id="question" value={question} onChange={(e) => setQuestion(e.target.value)}
          rows={3} placeholder="Ask something that spans multiple years, e.g. how did gross margin evolve and why?"
          className={`${input} mt-1.5 resize-y text-[14px] leading-6`} />
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <span className="text-xs text-faint">Companies in context</span>
          {companies.map((row) => {
            const active = selectedCompanies.includes(row.id);
            return (
              <button key={row.id} type="button" onClick={() => toggleCompany(row.id)}
                aria-pressed={active}
                className={`rounded-sm border px-2 py-0.5 text-[11px] transition-colors ${
                  active ? "border-line2 bg-panel2 text-ink" : "border-line text-muted hover:text-ink"
                }`}>
                {row.ticker}
              </button>
            );
          })}
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <label htmlFor="budget" className="text-xs text-faint">Context budget (tokens, optional)</label>
          <input id="budget" value={budget} onChange={(e) => setBudget(e.target.value.replace(/[^0-9]/g, ""))}
            placeholder="400000" className="w-28 rounded-sm border border-line2 bg-panel px-2 py-1 text-xs text-ink" />
          <button type="submit" disabled={submitting || question.trim().length < 5} className={`${btnPrimary} ml-auto`}>
            {submitting ? "Starting…" : "Run investigation"}
          </button>
        </div>
        <div className="mt-3 flex flex-wrap gap-1.5">
          {EXAMPLES.map((example, index) => (
            <button key={index} type="button" onClick={() => setQuestion(example)}
              className="max-w-full truncate rounded-sm border border-line2 px-2 py-1 text-left text-[11px] text-muted transition-colors hover:border-brass/50 hover:text-brass"
              title={example}>
              {example}
            </button>
          ))}
        </div>
      </form>

      {error != null && <ErrorState error={error} />}

      <div className="mt-6">
        {!rows ? (
          <Loading />
        ) : rows.length === 0 ? (
          <Empty>No investigations yet. Ask the first question above.</Empty>
        ) : (
          <ul>
            {rows.map((row) => (
              <li key={row.id} className="border-b border-line py-3">
                <div className="flex items-baseline justify-between gap-4">
                  <Link to={`/investigations/${row.id}`} className="min-w-0 text-[13px] text-ink hover:text-brass">
                    <span className="line-clamp-1">{row.title}</span>
                  </Link>
                  <span className="shrink-0 text-[11px] text-faint">{row.created_at} UTC</span>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-faint">
                  <Chip tone={row.status}>{row.status}</Chip>
                  {row.context_tokens != null && (
                    <span className="num">{row.context_tokens.toLocaleString()} in · {row.output_tokens?.toLocaleString() ?? "–"} out</span>
                  )}
                  {row.error && <span className="truncate text-down">{row.error}</span>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
