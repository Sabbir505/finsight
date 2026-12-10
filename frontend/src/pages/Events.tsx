import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useCompany, withCompany } from "../company";
import { eventsByYearOption } from "../charts";
import { Chart } from "../components/Chart";
import { Chip, Empty, ErrorState, Listbox, Loading, PageHeader, Section, SourceLink } from "../components/UI";
import type { EventRow, ManagementStatement } from "../types";

export function Events() {
  const { companyId } = useCompany();
  const [events, setEvents] = useState<EventRow[] | null>(null);
  const [statements, setStatements] = useState<ManagementStatement[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [category, setCategory] = useState<string>("all");
  const [year, setYear] = useState<string>("all");

  useEffect(() => {
    setEvents(null);
    setError(null);
    setCategory("all");
    setYear("all");
    api<EventRow[]>(withCompany("/events", companyId)).then(setEvents).catch(setError);
    api<ManagementStatement[]>(withCompany("/management-statements", companyId))
      .then(setStatements).catch(() => undefined);
  }, [companyId]);

  const categories = useMemo(
    () => [...new Set((events ?? []).map((e) => e.event_category))].sort(),
    [events],
  );
  const years = useMemo(
    () => [...new Set((events ?? []).map((e) => e.fiscal_year).filter((y): y is number => y !== null))].sort(),
    [events],
  );
  const filtered = useMemo(
    () => (events ?? []).filter(
      (e) => (category === "all" || e.event_category === category) && (year === "all" || String(e.fiscal_year) === year),
    ),
    [events, category, year],
  );
  const byYear = useMemo(() => {
    const counts = new Map<number, number>();
    for (const e of events ?? []) if (e.fiscal_year !== null) counts.set(e.fiscal_year, (counts.get(e.fiscal_year) ?? 0) + 1);
    return years.map((y) => counts.get(y) ?? 0);
  }, [events, years]);

  if (error) return <ErrorState error={error} />;
  if (!events) return <Loading />;

  const grouped = new Map<number, EventRow[]>();
  for (const event of filtered) {
    const key = event.fiscal_year ?? 0;
    grouped.set(key, [...(grouped.get(key) ?? []), event]);
  }

  return (
    <div>
      <PageHeader
        title="Financial events"
        sub={`${events.length} events detected from reported metrics · relationships are explicit about causation`}
      />

      <Section title="Events per fiscal year" aside="deterministic detection rules">
        <Chart height={160} ariaLabel="Events per year"
          option={eventsByYearOption(years, byYear)} />
      </Section>

      <div className="mt-6 flex flex-wrap items-center gap-4">
        <div className="flex items-center gap-2">
          <span className="text-xs text-faint">Category</span>
          <Listbox
            className="w-48"
            ariaLabel="Filter by category"
            value={category}
            onChange={setCategory}
            options={[{ value: "all", label: "All categories" },
              ...categories.map((c) => ({ value: c, label: c.replaceAll("_", " ") }))]}
          />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs text-faint">Year</span>
          <Listbox
            className="w-32"
            ariaLabel="Filter by year"
            value={year}
            onChange={setYear}
            options={[{ value: "all", label: "All years" },
              ...years.map((y) => ({ value: String(y), label: `FY${y}` }))]}
          />
        </div>
        <span className="ml-auto text-xs text-faint">{filtered.length} shown</span>
      </div>

      <div className="mt-4">
        {filtered.length === 0 ? (
          <Empty>No events match these filters.</Empty>
        ) : (
          [...grouped.entries()].sort((a, b) => b[0] - a[0]).map(([fy, rows]) => (
            <div key={fy} className="flex gap-5 border-t border-line py-4 first:border-t-0">
              <div className="num w-14 shrink-0 pt-0.5 text-sm text-brass">FY{fy}</div>
              <ul className="min-w-0 flex-1 space-y-3">
                {rows.map((event) => (
                  <li key={event.id} className="border-l border-line pl-4">
                    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                      <span className="text-[13px] font-medium text-ink">{event.event_title}</span>
                      <Chip>{event.event_category.replaceAll("_", " ")}</Chip>
                      {event.confidence < 1 && <span className="num text-[11px] text-faint">confidence {(event.confidence * 100).toFixed(0)}%</span>}
                    </div>
                    {event.description && <p className="mt-1 max-w-3xl text-xs leading-5 text-muted">{event.description}</p>}
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-faint">
                      <SourceLink documentId={event.source_document_id} page={event.source_page} />
                      {event.related_metrics.map((m) => (
                        <span key={m} className="rounded-sm bg-panel2 px-1.5 py-0.5">{m.replaceAll("_", " ")}</span>
                      ))}
                    </div>
                    {event.relationships && event.relationships.length > 0 && (
                      <ul className="mt-1.5 space-y-1">
                        {event.relationships.slice(0, 3).map((rel) => (
                          <li key={rel.id} className="text-[11px] text-faint">
                            <span className="text-info">{rel.relationship_type.replaceAll("_", " ")}</span>
                            {" · "}{rel.source_title} → {rel.target_title}
                            {rel.explanation && <span className="block pl-2 text-faint/80">{rel.explanation}</span>}
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))
        )}
      </div>

      <Section title="Management statements" aside={`${statements.length} forward-looking sentences from MD&A`}>
        {statements.length === 0 ? (
          <Empty>No management statements extracted.</Empty>
        ) : (
          <ul className="space-y-0">
            {statements.slice(0, 40).map((s) => (
              <li key={s.id} className="border-b border-line/60 py-2.5 last:border-b-0">
                <p className="max-w-4xl text-[13px] leading-6 text-ink">{s.statement_text}</p>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-faint">
                  <Chip tone="unverified">{s.statement_category ?? "other"}</Chip>
                  {s.expected_period && <span className="num text-brass">expected {s.expected_period}</span>}
                  <span>FY{s.fiscal_year}</span>
                  <span>{s.document_title}</span>
                  <span className="num">p.{s.source_page}</span>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  );
}
