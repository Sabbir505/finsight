import { ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { CompanyContext, CompanySummary } from "./company";

const STORAGE_KEY = "finsight.company";

export function CompanyProvider({ children }: { children: ReactNode }) {
  const [companies, setCompanies] = useState<CompanySummary[]>([]);
  const [companyId, setCompanyIdState] = useState<number | null>(() => {
    const stored = localStorage.getItem(STORAGE_KEY);
    return stored ? Number(stored) : null;
  });

  const refresh = useCallback(() => {
    api<CompanySummary[]>("/companies")
      .then((rows) => {
        setCompanies(rows);
        setCompanyIdState((current) => {
          if (current && rows.some((row) => row.id === current)) return current;
          return rows[0]?.id ?? null;
        });
      })
      .catch(() => setCompanies([]));
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const setCompanyId = useCallback((id: number) => {
    setCompanyIdState(id);
    localStorage.setItem(STORAGE_KEY, String(id));
  }, []);

  const company = useMemo(
    () => companies.find((row) => row.id === companyId) ?? null,
    [companies, companyId],
  );

  return (
    <CompanyContext.Provider value={{ companies, companyId, company, setCompanyId, refresh }}>
      {children}
    </CompanyContext.Provider>
  );
}
