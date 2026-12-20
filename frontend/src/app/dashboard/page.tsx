"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { ArrowRight, Bot, MessageCircleQuestion, ShieldCheck, Sparkles, TriangleAlert, Wallet, type LucideIcon } from "lucide-react";
import { Avatar, PageHead } from "@/components/ui";
import type { Run, RunEvent, ScoreResult, ScorerName, Snapshot, TaskStatus } from "@/lib/contract";
import { HARNESS, SCORERS, ago, usd } from "@/lib/format";
import { useFactory, useNow } from "@/lib/useFactory";

const WORK: { status: TaskStatus; label: string; color: string }[] = [
  { status: "up_next", label: "Up next", color: "var(--chart-6)" },
  { status: "in_progress", label: "In progress", color: "var(--chart-3)" },
  { status: "needs_input", label: "Needs your decision", color: "var(--chart-1)" },
  { status: "done", label: "Done", color: "var(--chart-2)" },
];

export default function OverviewPage() {
  const { snapshot, events } = useFactory();
  const now = useNow();
  if (!snapshot) return null;

  const { runs, tasks, proposals, questions } = snapshot;
  const working = runs.filter((r) => r.status === "running").length;
  const paused = runs.filter((r) => r.status === "needs_input").length;
  // The same count as the board's "Needs your decision" column, which this card opens.
  const decisions = tasks.filter((t) => t.status === "needs_input").length;
  const openQuestions = questions.filter((q) => q.status === "open").length;
  const today = runs.filter((r) => isSameDay(r.started_at, now));
  const applied = proposals.filter((p) => p.status === "applied").length;
  // A draft in progress or a failed attempt without a change is not a suggestion yet.
  const suggested = proposals.filter((p) => p.unified_diff && p.status !== "drafting").length;
  const inReview = proposals.filter((p) => p.status === "needs_review").length;

  return (
    <>
      <PageHead title="Overview" sub="What your engineers and their AI agents are doing, costing and getting wrong" />
      <div className="flex max-w-7xl flex-col gap-10 p-8 max-lg:gap-8 max-lg:p-4">
        <section aria-label="Key numbers" className="grid grid-cols-4 gap-4 max-xl:grid-cols-2 max-sm:grid-cols-1">
          <Kpi icon={Bot} label="Active agents" value={working + paused} hint={paused > 0 ? `${working} working, ${paused} waiting for an answer` : working > 0 ? "Working right now" : "No agent is working right now"} />
          <Kpi
            icon={MessageCircleQuestion}
            label="Needs your decision"
            value={decisions}
            hint={decisions > 0 ? (openQuestions > 0 ? `${plural(openQuestions, "open question")} from agents` : "Open the board to decide") : "Nothing is waiting for you"}
            href="/"
            tone={decisions > 0 ? "decide" : undefined}
          />
          <Kpi icon={Wallet} label="AI spend today" value={usd(cost(today))} hint={`Reported by agents in ${plural(today.length, "session")} started today`} />
          <Kpi
            icon={Sparkles}
            label="Fixes applied by Grok"
            value={applied}
            hint={inReview > 0 ? `${inReview} more waiting for review` : `of ${plural(suggested, "fix", "fixes")} suggested`}
            href="/self-improvement"
            tone={applied > 0 ? "green" : undefined}
          />
        </section>

        <Group title="Productivity">
          <Panel title="Sessions started today" sub="Each bar is one hour, in your local time">
            <HourChart runs={today} now={now} />
          </Panel>
          <Panel title="Where the work stands" sub={`${plural(tasks.length, "task")} on the board`}>
            <WorkBar snapshot={snapshot} />
          </Panel>
        </Group>

        <Group title="Spending" note="Agent costs are the amounts the agents report themselves. Codex reports none, so the true total can be higher.">
          <Panel title="Cost by person" sub={`${usd(cost(runs))} reported across all ${plural(runs.length, "session")} on the board`}>
            <CostByPerson snapshot={snapshot} />
            <p className="mt-5 flex items-baseline justify-between gap-4 border-t border-line pt-4 text-[15px] text-ink-2">
              <span>Grok’s own spend on summaries, checks and fixes, counted separately</span>
              <b className="font-semibold text-ink tabular-nums">{usd(finite(snapshot.grok_spend_usd))}</b>
            </p>
          </Panel>
          <Panel title="Most expensive sessions" sub="Highest reported cost, all sessions on the board">
            <Priciest snapshot={snapshot} />
          </Panel>
        </Group>

        <Group title="Quality">
          <Panel title="Checks passed" sub="Share of checked sessions that passed each check">
            <PassRates scores={snapshot.scores} />
          </Panel>
          <Panel title="What went wrong recently" sub="Newest first">
            <Incidents snapshot={snapshot} events={events} now={now} />
          </Panel>
        </Group>
      </div>
    </>
  );
}

// ---------- numbers ----------

/** A missing or malformed number from the server shows as 0, never NaN. */
const finite = (n: number | null | undefined) => (typeof n === "number" && Number.isFinite(n) ? n : 0);
const cost = (runs: Run[]) => runs.reduce((sum, r) => sum + finite(r.cost_usd), 0);
const plural = (n: number, noun: string, many = `${noun}s`) => `${n} ${n === 1 ? noun : many}`;
const isSameDay = (iso: string, now: number) => new Date(iso).toDateString() === new Date(now).toDateString();
const runHref = (id: string) => `/runs/detail?id=${encodeURIComponent(id)}`;
const hourLabel = (h: number) => `${String(h).padStart(2, "0")}:00`;

// ---------- layout ----------

function Kpi({ icon: Icon, label, value, hint, href, tone }: { icon: LucideIcon; label: string; value: number | string; hint: string; href?: string; tone?: "decide" | "green" }) {
  const color = tone === "decide" ? "text-white" : tone === "green" ? "text-green" : "";
  const body = (
    <>
      <span className={`flex items-center justify-between gap-3 text-base font-medium ${tone === "decide" ? "text-white" : "text-ink-2"}`}>
        {label}
        <Icon size={20} className={`shrink-0 ${color || "text-ink-3"}`} aria-hidden />
      </span>
      <span className={`kpi mt-3 block tabular-nums ${color || "text-ink"}`}>{value}</span>
      <span className={`mt-2 flex items-center gap-1.5 text-[15px] tabular-nums ${tone === "decide" ? "text-white" : "text-ink-2"}`}>
        <span className="min-w-0">{hint}</span>
        {href && <ArrowRight size={16} className={`shrink-0 ${tone === "decide" ? "text-white" : "text-blue"}`} aria-hidden />}
      </span>
    </>
  );
  const cls = `card block px-6 py-5 ${tone === "decide" ? "border-transparent bg-(--blue-fill)" : ""}`;
  return href ? (
    <Link href={href} className={`${cls} transition-shadow hover:shadow-md`}>
      {body}
    </Link>
  ) : (
    <div className={cls}>{body}</div>
  );
}

function Group({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">{title}</h2>
        {note && <p className="mt-1 text-[15px] text-ink-3">{note}</p>}
      </div>
      <div className="grid grid-cols-2 gap-4 max-lg:grid-cols-1">{children}</div>
    </section>
  );
}

function Panel({ title, sub, children }: { title: string; sub: string; children: ReactNode }) {
  return (
    <section className="card flex min-w-0 flex-col px-6 py-5">
      <h3 className="card-title text-base font-semibold">{title}</h3>
      <p className="mb-5 text-[15px] text-ink-3 tabular-nums">{sub}</p>
      {children}
    </section>
  );
}

function NoData({ children }: { children: ReactNode }) {
  return <p className="grid min-h-32 flex-1 place-items-center text-center text-base text-ink-3">{children}</p>;
}

// ---------- charts ----------

/** Sessions per clock hour, from the first session today up to the current hour. */
function HourChart({ runs, now }: { runs: Run[]; now: number }) {
  if (runs.length === 0) return <NoData>No sessions started today</NoData>;
  const hours = runs.map((r) => new Date(r.started_at).getHours());
  const first = Math.min(...hours);
  const last = Math.max(new Date(now).getHours(), ...hours);
  const bars = Array.from({ length: last - first + 1 }, (_, i) => ({ hour: first + i, n: hours.filter((h) => h === first + i).length }));
  const max = Math.max(...bars.map((b) => b.n));
  const every = Math.ceil(bars.length / 8);
  return (
    <div role="img" aria-label={`Sessions started today by hour: ${bars.map((b) => `${hourLabel(b.hour)}, ${b.n}`).join("; ")}`}>
      <div className="flex h-44 items-end gap-1.5 border-b border-line-strong">
        {bars.map((b) => (
          <div key={b.hour} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1" title={`${hourLabel(b.hour)}: ${plural(b.n, "session")} started`}>
            {b.n > 0 && <span className="text-[15px] font-semibold tabular-nums">{b.n}</span>}
            {b.n > 0 && <span className="w-full max-w-12 rounded-t-md" style={{ height: `${(b.n / max) * 80}%`, background: "var(--chart-1)" }} />}
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex gap-1.5 text-[15px] text-ink-3 tabular-nums">
        {bars.map((b, i) => (
          <span key={b.hour} className="flex min-w-0 flex-1 justify-center whitespace-nowrap">
            {i % every === 0 ? hourLabel(b.hour) : ""}
          </span>
        ))}
      </div>
    </div>
  );
}

/** One bar split by stage, with the legend carrying the exact counts. */
function WorkBar({ snapshot }: { snapshot: Snapshot }) {
  const total = snapshot.tasks.length;
  if (total === 0) return <NoData>No tasks on the board yet</NoData>;
  const parts = WORK.map((w) => ({ ...w, n: snapshot.tasks.filter((t) => t.status === w.status).length }));
  return (
    <div>
      <div className="flex h-5 gap-0.5 overflow-hidden rounded-full" role="img" aria-label={parts.map((p) => `${p.label}: ${p.n}`).join(", ")}>
        {parts.map((p) => p.n > 0 && <span key={p.status} title={`${p.label}: ${plural(p.n, "task")}`} style={{ flexGrow: p.n, background: p.color }} />)}
      </div>
      <ul className="mt-5 flex flex-col divide-y divide-line">
        {parts.map((p) => (
          <li key={p.status} className="flex items-center gap-3 py-2.5 text-base">
            <span className="size-3 shrink-0 rounded-full" style={{ background: p.color }} aria-hidden />
            <span className="flex-1">{p.label}</span>
            <span className="font-semibold tabular-nums">{p.n}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function CostByPerson({ snapshot }: { snapshot: Snapshot }) {
  const { runs, teammates } = snapshot;
  if (runs.length === 0) return <NoData>No sessions yet</NoData>;
  // A session whose owner is not in the team list still counts, under its raw id.
  const ids = [...new Set([...teammates.map((t) => t.id), ...runs.map((r) => r.teammate_id)])];
  const rows = ids
    .map((id) => {
      const own = runs.filter((r) => r.teammate_id === id);
      return { id, name: teammates.find((t) => t.id === id)?.name ?? id, value: cost(own), sessions: own.length };
    })
    .sort((a, b) => b.value - a.value);
  const max = Math.max(...rows.map((r) => r.value));
  return (
    <ul className="flex flex-col gap-4">
      {rows.map((r) => (
        <li key={r.id} title={`${r.name}: ${usd(r.value)} reported in ${plural(r.sessions, "session")}`}>
          <p className="flex items-baseline gap-3 text-base">
            <span className="min-w-0 flex-1 truncate font-medium">{r.name}</span>
            <span className="text-[15px] text-ink-3 tabular-nums">{plural(r.sessions, "session")}</span>
            <span className="w-16 text-right font-semibold tabular-nums">{usd(r.value)}</span>
          </p>
          <Track share={max > 0 ? r.value / max : 0} color="var(--chart-1)" />
        </li>
      ))}
    </ul>
  );
}

function Track({ share, color }: { share: number; color: string }) {
  return (
    <span className="mt-1.5 block h-2.5 overflow-hidden rounded-full bg-hover" aria-hidden>
      {share > 0 && <span className="block h-full rounded-full" style={{ width: `${share * 100}%`, background: color }} />}
    </span>
  );
}

function Priciest({ snapshot }: { snapshot: Snapshot }) {
  const top = snapshot.runs
    .filter((r) => finite(r.cost_usd) > 0)
    .sort((a, b) => b.cost_usd - a.cost_usd)
    .slice(0, 5);
  if (top.length === 0) return <NoData>No session has reported a cost yet</NoData>;
  return (
    <ul className="flex flex-col divide-y divide-line">
      {top.map((r) => {
        const owner = snapshot.teammates.find((t) => t.id === r.teammate_id);
        return (
          <li key={r.id}>
            <Link href={runHref(r.id)} className="-mx-3 flex items-center gap-3 rounded-xl px-3 py-3 transition-colors hover:bg-hover">
              <Avatar teammate={owner} size={32} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-base font-medium">{r.title}</span>
                <span className="block truncate text-[15px] text-ink-3">
                  {owner?.name ?? r.teammate_id} with {HARNESS[r.harness] ?? r.harness}
                </span>
              </span>
              <span className="font-semibold tabular-nums">{usd(r.cost_usd)}</span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

function PassRates({ scores }: { scores: ScoreResult[] }) {
  if (scores.length === 0) return <NoData>No session has been checked yet</NoData>;
  return (
    <div>
      <ul className="flex flex-col gap-4">
        {(Object.keys(SCORERS) as ScorerName[]).map((name) => {
          const results = scores.filter((s) => s.scorer === name);
          const passed = results.filter((s) => s.passed).length;
          const share = results.length ? passed / results.length : 0;
          return (
            <li key={name} title={results.length ? `${passed} passed, ${results.length - passed} did not` : "Not checked yet"}>
              <p className="flex items-baseline gap-3 text-base">
                <span className="min-w-0 flex-1 truncate font-medium">{SCORERS[name].label}</span>
                <span className="text-[15px] text-ink-3 tabular-nums">{results.length ? `${passed} of ${results.length} passed` : "Not checked yet"}</span>
                <span className="w-12 text-right font-semibold tabular-nums">{results.length ? `${Math.round(share * 100)}%` : "–"}</span>
              </p>
              <Track share={share} color="var(--chart-2)" />
            </li>
          );
        })}
      </ul>
      <p className="mt-2 flex justify-between text-[15px] text-ink-3 tabular-nums" aria-hidden>
        <span>0%</span>
        <span>100%</span>
      </p>
    </div>
  );
}

interface Incident {
  key: string;
  run: Run;
  at: string;
  blocked: boolean;
  what: string;
}

/**
 * Failed checks and blocked actions. A check result carries no time of its own, so it
 * sorts by when its session ended (or started). Blocked actions come from loaded session
 * events, which the app fetches for live and replayed sessions only.
 */
function Incidents({ snapshot, events, now }: { snapshot: Snapshot; events: Record<string, RunEvent[]>; now: number }) {
  const all: Incident[] = snapshot.runs.flatMap((run) => [
    ...snapshot.scores
      .filter((s) => s.run_id === run.id && !s.passed)
      .map((s) => ({ key: s.id, run, at: run.ended_at ?? run.started_at, blocked: false, what: SCORERS[s.scorer]?.label ?? s.scorer })),
    ...(events[run.id] ?? [])
      .filter((e) => e.kind === "blocked")
      .map((e) => ({ key: e.id, run, at: e.ts, blocked: true, what: "Blocked before damage" })),
  ]);
  if (all.length === 0) return <NoData>No failed checks or blocked actions</NoData>;
  const failed = all.filter((i) => !i.blocked).length;
  const recent = all.sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).slice(0, 6);
  return (
    <div>
      <p className="mb-2 flex flex-wrap gap-2 tabular-nums">
        <span className="badge badge-red">{plural(failed, "failed check")}</span>
        <span className="badge badge-green" title="Counted in live and replayed sessions">
          {plural(all.length - failed, "action")} blocked in time
        </span>
      </p>
      <ul className="flex flex-col divide-y divide-line">
        {recent.map((i) => {
          const Icon = i.blocked ? ShieldCheck : TriangleAlert;
          const owner = snapshot.teammates.find((t) => t.id === i.run.teammate_id);
          return (
            <li key={i.key}>
              <Link href={runHref(i.run.id)} className="-mx-3 flex items-start gap-3 rounded-xl px-3 py-3 transition-colors hover:bg-hover">
                <Icon size={20} className={`mt-0.5 shrink-0 ${i.blocked ? "text-green" : "text-red"}`} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block text-base font-medium">{i.blocked ? i.what : `Failed check: ${i.what}`}</span>
                  <span className="block truncate text-[15px] text-ink-3">
                    {owner?.name ?? i.run.teammate_id} · {i.run.title}
                  </span>
                </span>
                <span className="shrink-0 text-[15px] text-ink-3 tabular-nums">{ago(i.at, now)}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
