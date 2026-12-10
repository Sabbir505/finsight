import { createContext, useContext } from "react";

export interface CompanySummary {
  id: number;
  name: string;
  ticker: string;
  exchange: string | null;
  industry: string | null;
  cik: string | null;
  document_count: number;
  metric_count: number;
  event_count: number;
  first_year: number | null;
  last_year: number | null;
}

interface CompanyState {
  companies: CompanySummary[];
  companyId: number | null;
  company: CompanySummary | null;
  setCompanyId: (id: number) => void;
  refresh: () => void;
}

export const CompanyContext = createContext<CompanyState>({
  companies: [],
  companyId: null,
  company: null,
  setCompanyId: () => undefined,
  refresh: () => undefined,
});

export function useCompany(): CompanyState {
  return useContext(CompanyContext);
}

export function withCompany(path: string, companyId: number | null): string {
  if (!companyId) return path;
  const separator = path.includes("?") ? "&" : "?";
  return `${path}${separator}company_id=${companyId}`;
}
