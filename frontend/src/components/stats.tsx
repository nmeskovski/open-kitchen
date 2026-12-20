"use client";

// Numbers and charts shared by the team stats page and each person's stats page.

import type { ReactNode } from "react";
import Link from "next/link";
import type { LucideIcon } from "lucide-react";
import type { Run, RunStatus, ScoreResult, ScorerName } from "@/lib/contract";
import { SCORERS } from "@/lib/format";
import { useFactory } from "@/lib/useFactory";
import { Avatar } from "./ui";

export const STATUS_LABEL: Record<RunStatus, string> = {
  running: "Working now",
  needs_input: "Needs your decision",
  done: "Finished",
  failed: "Failed",
};

export const personHref = (id: string) => `/stats/person?id=${encodeURIComponent(id)}`;

// ---------- numbers ----------

/** A missing or malformed number from the server shows as 0, never NaN. */
export const finite = (n: number | null | undefined) => (typeof n === "number" && Number.isFinite(n) ? n : 0);
export const spend = (runs: Run[]) => runs.reduce((a, r) => a + finite(r.cost_usd), 0);
export const plural = (n: number, noun: string, many = `${noun}s`) => `${n} ${n === 1 ? noun : many}`;

/** `value` sets the bar length, `text` is what the reader sees next to it. */
export interface Row {
  key: string;
  label: string;
  value: number;
  text: string;
}

export function failuresByScorer(scores: ScoreResult[]): Row[] {
  return (Object.keys(SCORERS) as ScorerName[])
    .map((name) => {
      const results = scores.filter((s) => s.scorer === name);
      const failed = results.filter((s) => !s.passed).length;
      // The bar is the share that failed, so a full bar means every checked session did.
      const value = results.length ? failed / results.length : 0;
      return { key: name, label: SCORERS[name].label, value, text: results.length ? `${failed} of ${results.length}` : "Not checked" };
    })
    .sort((a, b) => b.value - a.value);
}

export function countBy(runs: Run[], label: (r: Run) => string): Row[] {
  const counts = new Map<string, number>();
  for (const r of runs) counts.set(label(r), (counts.get(label(r)) ?? 0) + 1);
  return [...counts].map(([key, value]) => ({ key, label: key, value, text: String(value) })).sort((a, b) => b.value - a.value);
}

export function runsByStatus(runs: Run[]): Row[] {
  return (Object.keys(STATUS_LABEL) as RunStatus[]).map((status) => {
    const value = runs.filter((r) => r.status === status).length;
    return { key: status, label: STATUS_LABEL[status], value, text: String(value) };
  });
}

// ---------- pieces ----------

export function Tile({ label, value, hint, icon: Icon, alarm, good }: { label: string; value: number | string; hint?: string; icon: LucideIcon; alarm?: boolean; good?: boolean }) {
  return (
    <div className="card px-6 py-5">
      <div className="flex items-center justify-between gap-3 text-ink-2">
        <p className="text-base font-medium">{label}</p>
        <Icon size={20} className={`shrink-0 ${alarm ? "text-red" : good ? "text-green" : "text-ink-3"}`} aria-hidden />
      </div>
      <p className={`mt-2 text-4xl font-semibold tracking-tight tabular-nums ${alarm ? "text-red" : good ? "text-green" : "text-ink"}`}>{value}</p>
      {hint && <p className="mt-2 text-[15px] text-ink-2">{hint}</p>}
    </div>
  );
}

export function Panel({ title, sub, children }: { title: string; sub: string; children: ReactNode }) {
  return (
    <section className="card flex min-w-0 flex-col px-6 py-5">
      <h3 className="text-lg font-semibold">{title}</h3>
      <p className="mb-4 text-[15px] text-ink-3">{sub}</p>
      {children}
    </section>
  );
}

export function NoData({ children }: { children: ReactNode }) {
  return <p className="grid min-h-28 flex-1 place-items-center text-base text-ink-3">{children}</p>;
}

/** Half-circle share of clean runs. With nothing scored it shows an empty track, not 0%. */
export function Gauge({ clean, total }: { clean: number; total: number }) {
  const share = total > 0 ? clean / total : 0;
  const arc = Math.PI * 80;
  return (
    <div className="relative mx-auto w-full max-w-60 pb-1 text-center">
      <svg viewBox="0 0 200 108" className="w-full" aria-hidden>
        <path d="M20 98 A80 80 0 0 1 180 98" fill="none" stroke="var(--color-line)" strokeWidth="16" />
        {share > 0 && (
          <path d="M20 98 A80 80 0 0 1 180 98" fill="none" stroke="var(--color-green)" strokeWidth="16" strokeDasharray={`${share * arc} ${arc * 2}`} />
        )}
      </svg>
      <p className="-mt-14 text-4xl font-bold tracking-tight tabular-nums">{total > 0 ? `${Math.round(share * 100)}%` : "–"}</p>
      <p className="mt-3 text-base text-ink-2">{total > 0 ? `${clean} of ${plural(total, "checked session")}` : "Nothing checked yet"}</p>
    </div>
  );
}

/** Horizontal bars. Every row carries its label and value as text. */
export function Bars({ rows, empty, color = "var(--chart-1)", max: fullBar }: { rows: Row[]; empty?: string | false; color?: string; max?: number }) {
  if (empty) return <NoData>{empty}</NoData>;
  const max = fullBar ?? Math.max(0, ...rows.map((r) => r.value));
  // Phones: name and value on one line, the bar under them at full width.
  return (
    <ul className="grid grid-cols-[minmax(0,10rem)_minmax(3rem,1fr)_auto] gap-x-4 gap-y-3 text-base max-sm:grid-cols-[minmax(0,1fr)_auto] max-sm:gap-y-4">
      {rows.map((r) => (
        <li key={r.key} className="col-span-3 grid grid-cols-subgrid items-center max-sm:col-span-2 max-sm:gap-y-1.5">
          <span className="truncate font-medium" title={r.label}>
            {r.label}
          </span>
          <span className="h-2.5 overflow-hidden rounded-full bg-hover max-sm:order-last max-sm:col-span-2" aria-hidden>
            {r.value > 0 && <span className="block h-full rounded-full" style={{ background: color, width: `${Math.max(3, (r.value / max) * 100)}%` }} />}
          </span>
          <span className="text-right font-semibold whitespace-nowrap tabular-nums">{r.text}</span>
        </li>
      ))}
    </ul>
  );
}

export function HourChart({ runs }: { runs: Run[] }) {
  const hours = runs.map((r) => new Date(r.started_at).getHours()).filter((h) => !Number.isNaN(h));
  if (hours.length === 0) return <NoData>No sessions yet</NoData>;
  const first = Math.min(...hours);
  const bars = Array.from({ length: Math.max(...hours) - first + 1 }, (_, i) => {
    const hour = first + i;
    return { hour, n: hours.filter((h) => h === hour).length };
  });
  const max = Math.max(...bars.map((b) => b.n));
  return (
    <ol className="flex flex-1 items-end gap-1">
      {bars.map(({ hour, n }) => (
        <li key={hour} className="flex max-w-16 min-w-0 flex-1 flex-col items-center gap-1 tabular-nums" aria-label={`${hour}:00, ${plural(n, "session")}`}>
          <span className="text-[15px] font-semibold">{n > 0 && n}</span>
          <span className={`w-full rounded-t-md ${n > 0 ? "" : "bg-line"}`} style={{ background: n > 0 ? "var(--chart-1)" : undefined, height: n > 0 ? Math.max(8, (n / max) * 120) : 2 }} />
          <span className="text-[15px] text-ink-3">{String(hour).padStart(2, "0")}</span>
        </li>
      ))}
    </ol>
  );
}

/** Team totals or one person's page. Both stats pages show this row at the top. */
export function PeopleTabs({ active }: { active: string | null }) {
  const { snapshot, me } = useFactory();
  return (
    <nav aria-label="Whose stats" className="flex flex-wrap items-center gap-1">
      <Link href="/stats" aria-current={active === null ? "page" : undefined} className={`pill ${active === null ? "pill-active" : ""}`}>
        Whole team
      </Link>
      {snapshot?.teammates.map((t) => (
        <Link key={t.id} href={personHref(t.id)} aria-current={active === t.id ? "page" : undefined} className={`pill pl-1.5 ${active === t.id ? "pill-active" : ""}`}>
          <Avatar teammate={t} size={26} /> {t.name}
          {t.id === me && " (you)"}
        </Link>
      ))}
    </nav>
  );
}
