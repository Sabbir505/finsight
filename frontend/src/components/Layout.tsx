import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api";
import { useCompany, withCompany } from "../company";
import type { OverviewData, SettingsData } from "../types";

const NAV = [
  { to: "/", label: "Overview", end: true },
  { to: "/financials", label: "Financial history" },
  { to: "/compare", label: "Compare" },
  { to: "/events", label: "Events" },
  { to: "/investigations", label: "Investigations" },
  { to: "/documents", label: "Documents" },
  { to: "/reports", label: "Research reports" },
  { to: "/settings", label: "Settings" },
];

function Icon({ name }: { name: string }) {
  const paths: Record<string, string> = {
    "/": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    "/financials": "M3 17l5-6 4 3 6-8M3 21h18",
    "/compare": "M4 20V10M10 20V4M16 20v-7M2 20h18",
    "/events": "M12 3v18M12 7h6M12 12h9M12 17h4",
    "/investigations": "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM15.5 15.5 21 21",
    "/documents": "M6 2h8l5 5v15H6zM14 2v6h5M9 13h7M9 17h7",
    "/reports": "M5 3h14v18H5zM9 8h6M9 12h6M9 16h4",
    "/settings": "M4 6h16M4 12h16M4 18h16M8 4v4M16 10v4M10 16v4",
  };
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
      className="shrink-0">
      <path d={paths[name] ?? paths["/"]} />
    </svg>
  );
}

export function Layout() {
  const location = useLocation();
  const { companies, companyId, setCompanyId } = useCompany();
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [settings, setSettings] = useState<SettingsData | null>(null);
  const [navOpen, setNavOpen] = useState(false);

  useEffect(() => {
    api<SettingsData>("/settings").then(setSettings).catch(() => setSettings(null));
  }, []);

  useEffect(() => {
    setOverview(null);
    api<OverviewData>(withCompany("/overview", companyId))
      .then(setOverview)
      .catch(() => setOverview(null));
  }, [companyId]);

  const active = [...NAV].reverse().find((item) =>
    item.end ? location.pathname === item.to : location.pathname.startsWith(item.to) && item.to !== "/"
  ) ?? NAV[0];

  const current = companies.find((row) => row.id === companyId);

  return (
    <div className="flex h-full">
      <aside className="hidden w-60 shrink-0 flex-col border-r border-line bg-panel md:flex">
        <div className="px-4 pt-5 pb-4">
          <div className="text-[17px] font-semibold tracking-tight text-ink">FinSight</div>
          <select
            value={companyId ?? ""}
            onChange={(event) => setCompanyId(Number(event.target.value))}
            aria-label="Active company"
            className="mt-2 w-full cursor-pointer truncate rounded-sm border border-line2 bg-panel px-2 py-1 text-[11px] text-muted hover:text-ink focus:border-brass/60 focus:outline-none"
          >
            {companies.length === 0 && <option value="">No companies</option>}
            {companies.map((row) => (
              <option key={row.id} value={row.id}>
                {row.ticker} · {row.name}
              </option>
            ))}
          </select>
          <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-faint">
            <span className="truncate">
              {current
                ? `${current.exchange ?? ""}${current.first_year ? ` · FY${current.first_year}–FY${current.last_year}` : ""}`
                : "Add a company to begin"}
            </span>
            <Link to="/settings" className="shrink-0 hover:text-brass" title="Add or manage companies">
              Add
            </Link>
          </div>
        </div>
        <nav className="flex-1 px-2" aria-label="Main navigation">
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end}
              className={({ isActive }) =>
                `mb-0.5 flex h-9 items-center gap-2.5 rounded-sm px-3 text-[13px] transition-colors ${
                  isActive
                    ? "bg-panel2 font-medium text-ink"
                    : "text-muted hover:bg-panel2/60 hover:text-ink"
                }`}>
              <Icon name={item.to} />
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-line px-4 py-3 text-[11px] leading-5 text-faint">
          <div>{settings?.model ?? "subq-savant-1.4"}</div>
          <div>{(settings?.context_budget ?? 3872000).toLocaleString()} token budget</div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-line px-4 md:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button type="button" onClick={() => setNavOpen((open) => !open)}
              aria-label="Toggle navigation" aria-expanded={navOpen}
              className="flex h-9 w-9 items-center justify-center rounded-sm text-muted hover:bg-panel2 hover:text-ink md:hidden">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
                <path d={navOpen ? "M6 6l12 12M18 6L6 18" : "M4 7h16M4 12h16M4 17h16"} />
              </svg>
            </button>
            <div className="truncate text-[13px] text-muted">{active.label}</div>
          </div>
          <div className="flex items-center gap-4 text-[11px] text-faint">
            {overview && (
              <span className="num hidden sm:inline">
                FY{overview.coverage.first_year}–FY{overview.coverage.last_year}
                {overview.coverage.missing_periods.length > 0 &&
                  ` · ${overview.coverage.missing_periods.length} missing`}
              </span>
            )}
            <span className="inline-flex items-center gap-1.5">
              <span className={`h-1.5 w-1.5 rounded-full ${settings?.api_key_configured ? "bg-up" : "bg-down"}`} aria-hidden="true" />
              {settings ? (settings.api_key_configured ? "Savant ready" : "Savant key missing") : "SubQ Savant"}
            </span>
          </div>
        </header>

        {navOpen && (
          <nav aria-label="Mobile navigation"
            className="border-b border-line bg-panel px-2 py-2 md:hidden">
            <select
              value={companyId ?? ""}
              onChange={(event) => setCompanyId(Number(event.target.value))}
              aria-label="Active company"
              className="mb-2 w-full rounded-sm border border-line2 bg-panel px-2 py-1.5 text-xs text-muted"
            >
              {companies.length === 0 && <option value="">No companies</option>}
              {companies.map((row) => (
                <option key={row.id} value={row.id}>{row.ticker} · {row.name}</option>
              ))}
            </select>
            {NAV.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.end} onClick={() => setNavOpen(false)}
                className={({ isActive }) =>
                  `flex h-9 items-center gap-2.5 rounded-sm px-3 text-[13px] ${
                    isActive ? "bg-panel2 font-medium text-ink" : "text-muted"
                  }`}>
                <Icon name={item.to} />
                {item.label}
              </NavLink>
            ))}
          </nav>
        )}
        <main className="min-h-0 flex-1 overflow-y-auto">
          <div key={location.pathname} className="page-in mx-auto max-w-[1400px] px-6 py-6 pb-16">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
