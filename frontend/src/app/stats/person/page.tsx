"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { AlertTriangle, KanbanSquare, ListTree, MessageCircle, StickyNote, UserRound, Wallet } from "lucide-react";
import { Bars, Gauge, HourChart, NoData, Panel, PeopleTabs, STATUS_LABEL, Tile, countBy, failuresByScorer, plural, spend } from "@/components/stats";
import { Avatar, Empty, PageHead, ScoreRing } from "@/components/ui";
import { HARNESS, ago, usd } from "@/lib/format";
import { useFactory, useNow } from "@/lib/useFactory";

export default function PersonStatsPage() {
  return (
    <Suspense fallback={null}>
      <PersonStats />
    </Suspense>
  );
}

/** One person: /stats/person?id=<teammate>. Without an id it shows you, or the first person. */
function PersonStats() {
  const wanted = useSearchParams().get("id");
  const { snapshot, me } = useFactory();
  const now = useNow();
  if (!snapshot) return null;

  const id = wanted ?? me ?? snapshot.teammates[0]?.id;
  const person = snapshot.teammates.find((t) => t.id === id);
  if (!person)
    return (
      <>
        <PageHead title="Personal stats" sub="Choose a person to see their work" />
        <div className="flex flex-col gap-8 p-8 max-lg:gap-6 max-lg:p-4">
          <PeopleTabs active={id ?? ""} />
          <Empty title="This person isn't on the team" hint="Choose a name above." icon={<UserRound size={28} />} />
        </div>
      </>
    );

  const runs = snapshot.runs.filter((r) => r.teammate_id === person.id).sort((a, b) => b.started_at.localeCompare(a.started_at));
  const runIds = new Set(runs.map((r) => r.id));
  const scores = snapshot.scores.filter((s) => runIds.has(s.run_id));
  const checked = new Set(scores.map((s) => s.run_id)).size;
  const failedRuns = new Set(scores.filter((s) => !s.passed).map((s) => s.run_id)).size;
  const failures = scores.filter((s) => !s.passed).length;
  const tasks = snapshot.tasks.filter((t) => t.assignee_id === person.id);
  const openTasks = tasks.filter((t) => t.status !== "done").length;
  const active = runs.filter((r) => r.status === "running" || r.status === "needs_input").length;
  const answered = snapshot.questions.filter((q) => q.answered_by === person.id).length;
  const written = snapshot.notes.filter((n) => n.author_id === person.id).length;
  const received = snapshot.notes.filter((n) => n.for_teammate_id === person.id).length;
  const presence = person.online ? "Online now" : person.last_seen ? `Last seen ${ago(person.last_seen, now)}` : "Offline";

  return (
    <>
      <PageHead title={person.name} sub={`${person.role} · ${presence}`}>
        <Avatar teammate={person} size={44} />
      </PageHead>
      <div className="flex max-w-6xl flex-col gap-8 p-8 max-lg:gap-6 max-lg:p-4">
        <PeopleTabs active={person.id} />

        <div className="grid grid-cols-3 gap-4 max-lg:grid-cols-2 max-sm:grid-cols-1">
          <Tile label="Agent sessions" value={runs.length} hint={active > 0 ? `${active} active now` : "None active now"} icon={ListTree} />
          <Tile label="AI cost" value={usd(spend(runs))} hint="Reported by the agents. Codex reports none." icon={Wallet} />
          <Tile label="Problems found" value={failures} hint={checked ? `in ${failedRuns} of ${plural(checked, "checked session")}` : "Nothing checked yet"} icon={AlertTriangle} alarm={failures > 0} />
          <Tile label="Tasks assigned" value={tasks.length} hint={`${openTasks} still open`} icon={KanbanSquare} />
          <Tile label="Agent questions answered" value={answered} hint="From the board, for any teammate's agent" icon={MessageCircle} />
          <Tile label="Private notes written" value={written} hint={`${received} received`} icon={StickyNote} />
        </div>

        <div className="grid grid-cols-2 gap-4 max-lg:grid-cols-1">
          <Panel title="Problem-free sessions" sub="Checked sessions that passed every check">
            <Gauge clean={checked - failedRuns} total={checked} />
          </Panel>
          <Panel title="Problems by check" sub="Problems found, out of all sessions checked">
            <Bars rows={failuresByScorer(scores)} empty={scores.length === 0 && "Nothing checked yet"} color="var(--chart-3)" max={1} />
          </Panel>
          <Panel title="When work starts" sub="Sessions by hour of the day, your local time">
            <HourChart runs={runs} />
          </Panel>
          <Panel title="AI tools used" sub="Sessions per tool">
            <Bars rows={countBy(runs, (r) => HARNESS[r.harness] ?? r.harness)} empty={runs.length === 0 && "No sessions yet"} />
          </Panel>
        </div>

        <Panel title="Latest sessions" sub={runs.length > 8 ? `Newest 8 of ${runs.length}` : "Newest first"}>
          {runs.length === 0 ? (
            <NoData>No sessions yet</NoData>
          ) : (
            <ul className="flex flex-col divide-y divide-line">
              {runs.slice(0, 8).map((r) => (
                <li key={r.id}>
                  <Link href={`/runs/detail?id=${encodeURIComponent(r.id)}`} className="-mx-3 flex items-center gap-4 rounded-xl px-3 py-3 transition-colors hover:bg-hover max-sm:flex-wrap max-sm:gap-y-1">
                    <ScoreRing scores={scores.filter((s) => s.run_id === r.id)} size={32} />
                    <span className="min-w-0 flex-1 max-sm:basis-[calc(100%-3rem)]">
                      <span className="block truncate text-base font-medium max-sm:line-clamp-2 max-sm:whitespace-normal">{r.title}</span>
                      <span className="block truncate text-[15px] text-ink-3">
                        {STATUS_LABEL[r.status]} · {HARNESS[r.harness] ?? r.harness}
                      </span>
                    </span>
                    <span className="font-semibold tabular-nums max-sm:pl-12">{usd(r.cost_usd)}</span>
                    <span className="w-24 text-right text-[15px] text-ink-3 tabular-nums max-sm:ml-auto max-sm:w-auto">{ago(r.started_at, now)}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
    </>
  );
}
