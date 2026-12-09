import { useEffect, useState } from "react";
import { api } from "../api";
import { ErrorState, Loading, PageHeader, Section } from "../components/UI";
import type { SettingsData } from "../types";

export function Settings() {
  const [settings, setSettings] = useState<SettingsData | null>(null);
  const [health, setHealth] = useState<{ status: string; database: string } | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    api<SettingsData>("/settings").then(setSettings).catch(setError);
    api<{ status: string; database: string }>("/health").then(setHealth).catch(() => undefined);
  }, []);

  if (error) return <ErrorState error={error} />;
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
      <PageHeader title="Settings" sub="Runtime configuration is read from environment variables on the backend." />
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

      <Section title="Environment variables">
        <dl className="max-w-3xl space-y-2 text-[13px]">
          {[
            ["SUBQ_API_KEY", "SubQ API key (required for investigations)."],
            ["SUBQ_MODEL", "Model id, default subq-savant-1.4."],
            ["SUBQ_BASE_URL", "API base URL, default https://api.subq.ai/v1."],
            ["FINSIGHT_CONTEXT_BUDGET", "Default context budget in tokens (400000)."],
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
