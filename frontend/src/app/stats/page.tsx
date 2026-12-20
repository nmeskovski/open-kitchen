"use client";

import { AlertTriangle, CheckCircle2, ListTree, ShieldCheck, Sparkles, Wallet } from "lucide-react";
import { PageHead } from "@/components/ui";
import { Bars, Gauge, HourChart, Panel, PeopleTabs, Tile, countBy, failuresByScorer, finite, plural, runsByStatus, spend, type Row } from "@/components/stats";
import type { Run, Teammate } from "@/lib/contract";
import { HARNESS, usd } from "@/lib/format";
import { useFactory } from "@/lib/useFactory";

export default function StatsPage() {
  const { snapshot, me } = useFactory();
  if (!snapshot) return null;

  const { runs, scores, teammates } = snapshot;
  const applied = snapshot.proposals.filter((p) => p.status === "applied").length;
  const scoredRuns = new Set(scores.map((s) => s.run_id)).size;
  const failures = scores.filter((s) => !s.passed).length;
  // Each failing run counts once, however many scorers it failed.
  const failedRuns = new Set(scores.filter((s) => !s.passed).map((s) => s.run_id));
  const wasted = spend(runs.filter((r) => failedRuns.has(r.id)));
  const grokSpend = finite(snapshot.grok_spend_usd);

  return (
    <>
      <PageHead title="Spend & Impact" sub="What the team's AI work costs, what went wrong, and who did what" />
      <div className="flex max-w-6xl flex-col gap-8 p-8 max-lg:gap-6 max-lg:p-4">
        <PeopleTabs active={null} />
        <section className="flex flex-col gap-3">
          <h2 className="eyebrow">Team · all work on the board</h2>
          <div className="grid grid-cols-3 gap-4 max-lg:grid-cols-2 max-sm:grid-cols-1">
            <Tile label="Work sessions" value={runs.length} hint={`${usd(spend(runs))} reported cost in total`} icon={ListTree} />
            <Tile label="Sessions checked" value={scoredRuns} hint={scoredRuns ? `${plural(scores.length, "check")} done` : "Nothing checked yet"} icon={ShieldCheck} />
            <Tile label="Problems found" value={failures} hint={`in ${plural(failedRuns.size, "session")}`} icon={AlertTriangle} alarm={failures > 0} />
            <Tile label="Spent on sessions with problems" value={usd(wasted)} hint="Full cost, each session counted once" icon={Wallet} alarm={wasted > 0} />
            <Tile label="Grok's own spend" value={usd(grokSpend)} hint="Summaries, checks and fixes. Separate from agent cost." icon={Sparkles} />
            <Tile label="Fixes applied" value={applied} hint={`of ${plural(snapshot.proposals.filter((p) => p.unified_diff && p.status !== "drafting").length, "fix", "fixes")} Grok suggested`} icon={CheckCircle2} good={applied > 0} />
          </div>

          <div className="grid grid-cols-[20rem_minmax(0,1fr)] gap-4 max-lg:grid-cols-1">
            <Panel title="Problem-free sessions" sub="Checked sessions that passed every check">
              <Gauge clean={scoredRuns - failedRuns.size} total={scoredRuns} />
            </Panel>
            <Panel title="Cost by person" sub="Only the cost agents report. Codex reports none.">
              <Bars rows={costByTeammate(runs, teammates, me)} empty={runs.length === 0 && "No sessions yet"} />
            </Panel>
          </div>

          <div className="grid grid-cols-2 gap-4 max-lg:grid-cols-1">
            <Panel title="When work starts" sub="Sessions by hour of the day, your local time">
              <HourChart runs={runs} />
            </Panel>
            <Panel title="Problems by check" sub="Problems found, out of all sessions checked">
              <Bars rows={failuresByScorer(scores)} empty={scores.length === 0 && "Nothing checked yet"} color="var(--chart-3)" max={1} />
            </Panel>
            <Panel title="AI tools used" sub="Sessions per tool">
              <Bars rows={countBy(runs, (r) => HARNESS[r.harness] ?? r.harness)} empty={runs.length === 0 && "No sessions yet"} />
            </Panel>
            <Panel title="Where work stands" sub="Every session, right now">
              <Bars rows={runsByStatus(runs)} empty={runs.length === 0 && "No sessions yet"} />
            </Panel>
          </div>
        </section>
      </div>
    </>
  );
}

function costByTeammate(runs: Run[], teammates: Teammate[], me: string | null): Row[] {
  const names = new Map(teammates.map((t) => [t.id, t.name]));
  // A run whose owner is not in the teammate list still counts, under its raw id.
  for (const r of runs) if (!names.has(r.teammate_id)) names.set(r.teammate_id, r.teammate_id);
  return [...names]
    .map(([id, name]) => {
      const own = runs.filter((r) => r.teammate_id === id);
      const value = spend(own);
      return { key: id, label: id === me ? `${name} (you)` : name, value, text: `${usd(value)} · ${plural(own.length, "session")}` };
    })
    .sort((a, b) => b.value - a.value);
}
