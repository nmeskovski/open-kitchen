"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { ArrowRight, Gauge, ListChecks, Sparkles } from "lucide-react";
import { Avatar, Empty, PageHead, ScoreRing, Spinner } from "@/components/ui";
import type { ScorerName } from "@/lib/contract";
import { SCORERS, usd } from "@/lib/format";
import { useFactory } from "@/lib/useFactory";

export default function ScorersPage() {
  const { snapshot, runOptimizer } = useFactory();
  const router = useRouter();
  const [only, setOnly] = useState<ScorerName | null>(null);
  const [starting, setStarting] = useState(false);
  const busy = useRef(false);
  if (!snapshot) return null;

  const names = Object.keys(SCORERS) as ScorerName[];
  const groups = [
    {
      title: "Code checks",
      icon: <ListChecks size={20} aria-hidden />,
      text: "Fixed rules written in code. They run instantly and give the same answer every time.",
      names: names.filter((n) => !SCORERS[n].judge),
    },
    {
      title: "Grok AI reviews",
      icon: <Sparkles size={20} aria-hidden />,
      text: "Grok reads the whole session and judges how the agent worked. Used where a fixed rule can't decide.",
      names: names.filter((n) => SCORERS[n].judge),
    },
  ];
  const scoredRuns = snapshot.runs.filter((r) => snapshot.scores.some((s) => s.run_id === r.id));
  const failCount = (runId: string) => snapshot.scores.filter((s) => s.run_id === runId && !s.passed).length;
  // Failing runs first, so the red rows are on screen without scrolling.
  const shown = scoredRuns
    .filter((r) => !only || snapshot.scores.some((s) => s.run_id === r.id && s.scorer === only && !s.passed))
    .sort((a, b) => failCount(b.id) - failCount(a.id));
  const optimize = async () => {
    if (busy.current) return;
    busy.current = true;
    setStarting(true);
    try {
      await runOptimizer();
    } finally {
      busy.current = false;
      setStarting(false);
    }
    router.push("/self-improvement");
  };

  return (
    <>
      <PageHead title="Quality Checks" sub={`Finished agent sessions are checked for risky or careless work · ${scoredRuns.length} ${scoredRuns.length === 1 ? "session" : "sessions"} checked so far`}>
        <button className="btn btn-primary" disabled={starting} onClick={optimize}>
          {starting ? <Spinner /> : <Sparkles size={17} />} {starting ? "Asking Grok…" : "Ask Grok for a fix"}
        </button>
      </PageHead>

      <div className="flex flex-col gap-7 p-7 max-lg:gap-6 max-lg:p-4">
        {snapshot.clusters.length > 0 && (
          <section className="flex flex-col gap-3">
            <div>
              <h2 className="text-lg font-semibold tracking-tight">Recurring problems</h2>
              <p className="text-[15px] text-ink-3">Sessions that failed the same check, grouped together.</p>
            </div>
            {snapshot.clusters.map((c) => (
              <div key={c.id} className="flex flex-wrap items-center gap-4 rounded-2xl border border-red-line bg-red-bg px-5 py-4 max-md:gap-3 max-md:px-4">
                <span className="size-3 shrink-0 rounded-full bg-red max-md:mt-2 max-md:self-start" />
                <div className="min-w-0 flex-1 max-md:basis-[calc(100%-1.5rem)]">
                  <p className="text-lg font-semibold text-red">{c.title}</p>
                  <p className="text-[15px] text-ink-2 tabular-nums">
                    {c.run_ids.length} {c.run_ids.length === 1 ? "session" : "sessions"} · {c.teammate_ids.length}{" "}
                    {c.teammate_ids.length === 1 ? "developer" : "developers"} · <b>{usd(c.wasted_usd)} spent on these sessions</b> · {SCORERS[c.scorer as ScorerName]?.label ?? c.scorer}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {c.run_ids.map((id) => {
                    const r = snapshot.runs.find((x) => x.id === id);
                    const t = snapshot.teammates.find((x) => x.id === r?.teammate_id);
                    return (
                      <Link
                        key={id}
                        href={`/runs/detail?id=${encodeURIComponent(id)}`}
                        className="badge h-9 border-red-line bg-card pl-1 text-red hover:bg-red-bg max-lg:h-11 max-lg:pl-1.5"
                        title={r?.title}
                      >
                        <Avatar teammate={t} size={26} /> {t?.name ?? "Session"}
                        <ArrowRight size={14} />
                      </Link>
                    );
                  })}
                </div>
              </div>
            ))}
          </section>
        )}

        {groups.map((group) => (
          <section key={group.title} className="flex flex-col gap-3">
            <div className="flex items-start gap-3">
              <span className="mt-0.5 text-ink-3">{group.icon}</span>
              <div className="min-w-0 flex-1">
                <h2 className="flex items-center gap-2.5 text-lg font-semibold tracking-tight">
                  {group.title}
                  <span className="badge tabular-nums" aria-label={`${group.names.length} checks of this type`}>
                    {group.names.length}
                  </span>
                </h2>
                <p className="text-[15px] text-ink-3">{group.text}</p>
              </div>
            </div>
            <div className="grid grid-cols-3 gap-3 max-lg:grid-cols-2 max-sm:grid-cols-1">
              {group.names.map((name) => {
                const results = snapshot.scores.filter((s) => s.scorer === name);
                const failing = results.filter((s) => !s.passed).length;
                const rate = results.length ? Math.round(((results.length - failing) / results.length) * 100) : null;
                const meta = SCORERS[name];
                const active = only === name;
                return (
                  <button
                    key={name}
                    onClick={() => setOnly(active ? null : name)}
                    aria-pressed={active}
                    title={active ? "Show all checked sessions" : "Show only sessions that failed this check"}
                    className={`card flex flex-col gap-2 p-4 text-left transition-shadow hover:shadow-md ${
                      active ? "ring-2 ring-blue" : ""
                    }`}
                  >
                    <span className="font-semibold">{meta.label}</span>
                    <p className={`text-4xl font-bold tracking-tight tabular-nums ${rate === null ? "text-ink-3" : failing ? "text-ink" : "text-green"}`}>
                      {rate === null ? "–" : `${rate}%`}
                    </p>
                    <div className={`h-2 overflow-hidden rounded-full ${failing ? "bg-red" : "bg-line"}`}>
                      {rate !== null && <div className="h-full bg-green" style={{ width: `${rate}%` }} />}
                    </div>
                    <p className={`text-[15px] tabular-nums ${failing ? "font-semibold text-red" : "text-ink-3"}`}>
                      {results.length === 0 ? "No sessions checked yet" : failing ? `${failing} of ${results.length} ${results.length === 1 ? "session" : "sessions"} failed` : `Passed in all ${results.length}`}
                    </p>
                    <p className="text-[15px] text-ink-3">Fails if the agent {meta.fails[0].toLowerCase() + meta.fails.slice(1)}</p>
                  </button>
                );
              })}
            </div>
          </section>
        ))}

        <section className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="flex-1 text-lg font-semibold tracking-tight">{only ? `Sessions that failed “${SCORERS[only].label}”` : "Checked sessions"}</h2>
            {only && (
              <button type="button" className="btn btn-sm" onClick={() => setOnly(null)}>
                Show all
              </button>
            )}
          </div>
          {shown.length === 0 ? (
            <div className="card">
              <Empty title={only ? "No session failed this check" : "No sessions checked yet"} hint={only ? undefined : "Checks run when an agent finishes its session."} icon={<Gauge size={28} />} />
            </div>
          ) : (
            <ul className="card divide-y divide-line">
              {shown.map((r) => {
                const rs = snapshot.scores.filter((s) => s.run_id === r.id);
                const fails = rs.filter((s) => !s.passed && (!only || s.scorer === only));
                const owner = snapshot.teammates.find((t) => t.id === r.teammate_id);
                return (
                  <li key={r.id} className={`flex items-start gap-4 px-5 py-4 max-md:gap-3 max-md:px-4 ${fails.length ? "border-l-4 border-l-red" : "border-l-4 border-l-transparent"}`}>
                    <ScoreRing scores={rs} size={40} />
                    <div className="min-w-0 flex-1">
                      <Link
                        href={`/runs/detail?id=${encodeURIComponent(r.id)}`}
                        className="flex items-center gap-1.5 text-base font-semibold hover:underline max-lg:min-h-11"
                      >
                        <span className="truncate max-md:line-clamp-2 max-md:whitespace-normal">{r.title}</span>
                        <ArrowRight size={16} className="shrink-0 text-ink-3" />
                      </Link>
                      {fails.length === 0 ? (
                        <p className="text-[15px] font-medium text-green">All {rs.length} checks passed</p>
                      ) : (
                        <div className="mt-2 flex flex-col gap-2">
                          {fails.map((s) => (
                            <div key={s.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                              <span className="badge badge-red font-semibold">Failed · {SCORERS[s.scorer].label}</span>
                              <span className="text-[15px] font-medium">{s.classification}</span>
                              {s.evidence[0] && (
                                <Link href={`/runs/detail?id=${encodeURIComponent(r.id)}#step-${s.evidence[0].event_id}`} className="rounded-md bg-hover px-2 py-0.5 font-mono text-[15px] text-ink-2 hover:bg-line max-lg:inline-flex max-lg:min-h-11 max-lg:items-center max-md:[overflow-wrap:anywhere]" title="Show the moment it happened">
                                  {s.evidence[0].excerpt}
                                </Link>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                    <Avatar teammate={owner} size={32} />
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>
    </>
  );
}
