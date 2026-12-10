import { FormEvent, useEffect, useState } from "react";
import { api } from "../api";
import { useCompany } from "../company";
import { btn, ErrorState, Loading, PageHeader, Section } from "../components/UI";
import type { SettingsData } from "../types";

interface NewCompany {
  name: string;
  ticker: string;
  cik: string;
  exchange: string;
}

const EMPTY_COMPANY: NewCompany = { name: "", ticker: "", cik: "", exchange: "NASDAQ" };

// Measured with scripts/evaluate_accuracy.py (open-book mode, subq-savant-1.4):
// the same 30 XBRL-derived questions at three context budgets. These are
// evaluation results, not company financial data.
const EVALUATION = [
  { budget: "20k", within: 33.3, exact: 26.7, questions: 30 },
  { budget: "100k", within: 60.0, exact: 53.3, questions: 30 },
  { budget: "400k", within: 83.3, exact: 70.0, questions: 30 },
];

export function Settings() {
  const { companies, refresh } = useCompany();
  const [settings, setSettings] = useState<SettingsData | null>(null);
  const [health, setHealth] = useState<{ status: string; database: string } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [form, setForm] = useState<NewCompany>(EMPTY_COMPANY);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [pendingCompany, setPendingCompany] = useState<number | null>(null);

  useEffect(() => {
    api<SettingsData>("/settings").then(setSettings).catch(setError);
    api<{ status: string; database: string }>("/health").then(setHealth).catch(() => undefined);
  }, []);

  // While SEC EDGAR loading runs in the background, refresh the company list
  // until the new company reports documents (or give up quietly).
  useEffect(() => {
    if (pendingCompany === null) return;
    const row = companies.find((c) => c.id === pendingCompany);
    if (row && row.document_count > 0) {
      setPendingCompany(null);
      setNotice(`${row.ticker}: ${row.document_count} documents imported from SEC EDGAR`);
      return;
    }
    const timer = setTimeout(() => refresh(), 4000);
    return () => clearTimeout(timer);
  }, [companies, pendingCompany, refresh]);

  async function addCompany(event: FormEvent) {
    event.preventDefault();
    if (!form.name.trim() || !form.ticker.trim()) return;
    setSaving(true);
    setNotice("");
    setError(null);
    try {
      const created = await api<{ id: number; ticker: string }>("/companies", {
        method: "POST",
        body: JSON.stringify({ ...form, acquire: Boolean(form.cik.trim()) }),
      });
      setNotice(form.cik.trim()
        ? `${created.ticker} added - importing filings from SEC EDGAR…`
        : `${created.ticker} added (no CIK, so nothing was downloaded)`);
      setPendingCompany(created.id);
      setForm(EMPTY_COMPANY);
      refresh();
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  }

  if (error && !settings) return <ErrorState error={error} />;
  if (!settings) return <Loading />;

  const rows: [string, string][] = [
    ["Reasoning model", settings.model],
    ["API base URL", settings.api_base_url],
    ["API key", settings.api_key_configured ? "configured (kept on the backend, never sent to the browser)" : "NOT configured"],
    ["Context budget", `${settings.context_budget.toLocaleString()} tokens`],
    ["Database", health?.database ?? "–"],
  ];

  return (
    <div>
      <PageHeader title="Settings" sub="Runtime configuration and the companies in this workspace." />

      <Section title="Companies" aside={`${companies.length} registered`}>
        <table className="w-full max-w-4xl border-collapse text-[13px]">
          <thead>
            <tr className="text-left text-xs text-faint">
              <th className="py-2 pr-4 font-normal">Ticker</th>
              <th className="py-2 pr-4 font-normal">Company</th>
              <th className="py-2 pr-4 font-normal">CIK</th>
              <th className="py-2 pr-4 text-right font-normal">Documents</th>
              <th className="py-2 pr-4 text-right font-normal">Metrics</th>
              <th className="py-2 text-right font-normal">Coverage</th>
            </tr>
          </thead>
          <tbody>
            {companies.map((row) => (
              <tr key={row.id} className="border-t border-line/70">
                <td className="num py-2 pr-4 font-medium text-ink">{row.ticker}</td>
                <td className="py-2 pr-4 text-muted">{row.name}</td>
                <td className="num py-2 pr-4 text-muted">{row.cik || "–"}</td>
                <td className="num py-2 pr-4 text-right text-muted">{row.document_count}</td>
                <td className="num py-2 pr-4 text-right text-muted">{row.metric_count}</td>
                <td className="num py-2 text-right text-muted">
                  {row.first_year ? `FY${row.first_year}–FY${row.last_year}` : "–"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        <form onSubmit={addCompany} className="mt-5 flex max-w-4xl flex-wrap items-end gap-3">
          <div>
            <label htmlFor="c-ticker" className="mb-1 block text-xs text-faint">Ticker</label>
            <input id="c-ticker" value={form.ticker}
              onChange={(e) => setForm({ ...form, ticker: e.target.value.toUpperCase() })}
              placeholder="ACME" className="w-24 rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-ink" />
          </div>
          <div>
            <label htmlFor="c-name" className="mb-1 block text-xs text-faint">Company name</label>
            <input id="c-name" value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="Acme Corporation" className="w-56 rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-ink" />
          </div>
          <div>
            <label htmlFor="c-cik" className="mb-1 block text-xs text-faint">SEC CIK (optional)</label>
            <input id="c-cik" value={form.cik}
              onChange={(e) => setForm({ ...form, cik: e.target.value.replace(/[^0-9]/g, "") })}
              placeholder="0000000000" className="w-32 rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-ink" />
          </div>
          <button type="submit" disabled={saving || !form.name.trim() || !form.ticker.trim()} className={btn}>
            {saving ? "Adding…" : "Add company"}
          </button>
          {notice && <span className="text-xs text-up">{notice}</span>}
        </form>
        <p className="mt-2 text-xs text-faint">
          A CIK lets you load the company's filings from SEC EDGAR with
          <span className="num"> scripts/acquire_sec.py --ticker {form.ticker || "TICKER"}</span>.
          You can also upload PDFs for any company on the Documents page.
        </p>
        {error != null && <ErrorState error={error} />}
      </Section>

      <Section title="Model evaluation" aside="open-book accuracy, measured">
        <table className="w-full max-w-2xl border-collapse text-[13px]">
          <thead>
            <tr className="text-left text-xs text-faint">
              <th className="py-2 pr-4 font-normal">Context budget</th>
              <th className="py-2 pr-4 font-normal">Questions</th>
              <th className="py-2 pr-4 font-normal">Within 1%</th>
              <th className="py-2 font-normal">Exact match</th>
            </tr>
          </thead>
          <tbody>
            {EVALUATION.map((row) => (
              <tr key={row.budget} className="border-t border-line/70">
                <td className="num py-2 pr-4 text-ink">{row.budget} tokens</td>
                <td className="num py-2 pr-4 text-muted">{row.questions}</td>
                <td className="num py-2 pr-4">
                  <span className="inline-flex items-center gap-2">
                    <span className="h-1 w-16 overflow-hidden rounded-sm bg-panel2">
                      <span className="block h-full bg-brass" style={{ width: `${row.within}%` }} />
                    </span>
                    {row.within.toFixed(1)}%
                  </span>
                </td>
                <td className="num py-2 text-muted">{row.exact.toFixed(1)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-3 max-w-3xl text-xs leading-5 text-faint">
          Same 30 questions, raw filing pages only, model subq-savant-1.4. More context measurably improves
          accuracy (2.5× from 20k to 400k) - but even 400k is not perfect. The oracle mode (metric digest in
          the prompt) scores much higher and is reported separately; it is an upper bound, not real
          accuracy. Full methodology: <span className="num">docs/ACCURACY.md</span>.
        </p>
      </Section>

      <Section title="Runtime configuration">
        <table className="w-full max-w-3xl border-collapse text-[13px]">
          <tbody>
            {rows.map(([label, value]) => (
              <tr key={label} className="border-b border-line">
                <td className="w-48 py-2.5 text-muted">{label}</td>
                <td className="num py-2.5 text-ink">{value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>

      <Section title="Environment variables">
        <dl className="max-w-3xl space-y-2 text-[13px]">
          {[
            ["SUBQ_API_KEY", "SubQ API key (required for investigations)."],
            ["SUBQ_MODEL", "Model id, default subq-savant-1.4."],
            ["SUBQ_BASE_URL", "API base URL, default https://api.subq.ai/v1."],
            ["FINSIGHT_CONTEXT_BUDGET", "Default context budget in tokens (3,872,000 - the documented max input)."],
            ["FINSIGHT_DB_PATH", "SQLite database location."],
            ["SEC_USER_AGENT", "Contact string sent to SEC EDGAR when acquiring filings."],
          ].map(([name, description]) => (
            <div key={name} className="flex gap-4 border-b border-line/60 py-1.5">
              <dt className="num w-56 shrink-0 text-brass">{name}</dt>
              <dd className="text-muted">{description}</dd>
            </div>
          ))}
        </dl>
      </Section>
    </div>
  );
}
