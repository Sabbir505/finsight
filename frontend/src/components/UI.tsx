import type { ReactNode } from "react";
import { Link } from "react-router-dom";

export function Section({
  title,
  children,
  aside,
  className = "",
}: {
  title: string;
  children: ReactNode;
  aside?: ReactNode;
  className?: string;
}) {
  return (
    <section className={`border-t border-line mt-7 pt-5 ${className}`}>
      <div className="mb-3 flex items-baseline justify-between gap-4">
        <h2 className="text-[13px] font-medium text-muted">{title}</h2>
        {aside && <div className="text-xs text-faint">{aside}</div>}
      </div>
      {children}
    </section>
  );
}

export function Stat({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="border-l border-line px-5 first:border-l-0 first:pl-0">
      <div className="text-xs text-muted">{label}</div>
      <div className="num mt-1 text-[22px] leading-7 text-ink">{value}</div>
      {sub && <div className="mt-0.5 text-xs text-faint">{sub}</div>}
    </div>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center gap-3 py-10 text-sm text-muted" role="status">
      <span className="inline-block h-3 w-3 animate-pulse rounded-full bg-brass" />
      {label}
    </div>
  );
}

export function ErrorState({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="mt-4 border border-down/40 bg-down/5 px-4 py-3 text-sm" role="alert">
      <div className="font-medium text-down">Something went wrong</div>
      <div className="mt-1 text-muted">{message}</div>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="py-8 text-sm text-faint">{children}</div>;
}

const CHIP_TONES: Record<string, { text: string; dot: string }> = {
  completed: { text: "text-up", dot: "bg-up" },
  verified: { text: "text-up", dot: "bg-up" },
  running: { text: "text-brass", dot: "bg-brass" },
  pending: { text: "text-brass", dot: "bg-brass" },
  unverified: { text: "text-muted", dot: "bg-faint" },
  unverifiable: { text: "text-brass", dot: "bg-brass" },
  unsupported: { text: "text-down", dot: "bg-down" },
  contradictory: { text: "text-down", dot: "bg-down" },
  failed: { text: "text-down", dot: "bg-down" },
};

export function Chip({ children, tone, title }: { children: ReactNode; tone?: string; title?: string }) {
  const style = (tone && CHIP_TONES[tone]) || { text: "text-muted", dot: "bg-faint" };
  return (
    <span title={title}
      className={`inline-flex items-center gap-1.5 text-[11px] leading-4 ${style.text}`}>
      <span className={`h-1 w-1 shrink-0 rounded-full ${style.dot}`} aria-hidden="true" />
      {children}
    </span>
  );
}

export function SourceLink({
  documentId,
  page,
  label,
}: {
  documentId: number | null | undefined;
  page: number | null | undefined;
  label?: string;
}) {
  if (!documentId || !page) return <span className="text-xs text-faint">no page reference</span>;
  return (
    <Link
      to={`/documents/${documentId}?page=${page}`}
      className="num text-xs text-brass underline-offset-2 hover:underline"
      title={`Open source document ${documentId}, page ${page}`}
    >
      {label ?? `p.${page}`}
    </Link>
  );
}

export function Delta({ value, children }: { value: number | null | undefined; children: ReactNode }) {
  const tone = value === null || value === undefined ? "text-faint" : value >= 0 ? "text-up" : "text-down";
  return <span className={`num ${tone}`}>{children}</span>;
}

export function PageHeader({ title, sub }: { title: string; sub?: ReactNode }) {
  return (
    <div className="mb-6">
      <h1 className="text-xl font-semibold tracking-tight text-ink">{title}</h1>
      {sub && <div className="mt-1 text-sm text-muted">{sub}</div>}
    </div>
  );
}

export const btn =
  "inline-flex items-center justify-center rounded-sm border border-line2 bg-panel2 px-3 py-1.5 text-[13px] text-ink transition-colors hover:border-brass/60 hover:text-brass disabled:cursor-not-allowed disabled:opacity-50";
export const btnPrimary =
  "inline-flex items-center justify-center rounded-sm bg-brass px-3.5 py-1.5 text-[13px] font-medium text-[#11140f] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50";
export const input =
  "w-full rounded-sm border border-line2 bg-panel px-3 py-2 text-[13px] text-ink placeholder:text-faint focus:border-brass/60 focus:outline-none";
