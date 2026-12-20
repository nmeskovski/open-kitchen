"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUp, ChevronLeft, Eye, ExternalLink, PanelRight, X } from "lucide-react";
import { NoteCard, PinNoteButton } from "@/components/notes";
import { StepList } from "@/components/StepList";
import { Avatar, Empty, lockScroll, ModeBadge, NARROW, PreventedBadge, ScoreRing, Spinner, useNarrow, useTeammate } from "@/components/ui";
import type { Run, RunEvent, ScoreResult } from "@/lib/contract";
import { HARNESS, SCORERS, ago, clock, usd } from "@/lib/format";
import { useFactory, useNow } from "@/lib/useFactory";

const STATUS: Record<Run["status"], { label: string; cls: string }> = {
  running: { label: "Working now", cls: "border-transparent bg-hover text-ink" },
  needs_input: { label: "Needs a decision", cls: "badge-decide" },
  done: { label: "Finished", cls: "badge-green" },
  failed: { label: "Failed", cls: "badge-red" },
};

const TABS = ["Timeline", "Checks", "Notes", "Results"] as const;
type Tab = (typeof TABS)[number];

// A static route (/runs/detail?id=…) so the board builds with `output: "export"`.
export default function RunDetailPage() {
  return (
    <Suspense fallback={null}>
      <RunDetail />
    </Suspense>
  );
}

function RunDetail() {
  const id = useSearchParams().get("id") ?? "";
  const { snapshot, snapshotVersion, events, loadEvents } = useFactory();
  const now = useNow();
  // Phones and tablets open on the steps; details come up as a full-screen sheet.
  const narrow = useNarrow();
  const [drawer, setDrawer] = useState(() => typeof window === "undefined" || !window.matchMedia(NARROW).matches);
  const [wasNarrow, setWasNarrow] = useState(narrow);
  if (narrow !== wasNarrow) {
    setWasNarrow(narrow);
    if (narrow) setDrawer(false);
  }
  const [tab, setTab] = useState<Tab>("Timeline");
  const run = snapshot?.runs.find((r) => r.id === id);
  const owner = useTeammate(run?.teammate_id);
  const scroller = useRef<HTMLDivElement>(null);
  const pinnedToBottom = useRef(true);
  const jumped = useRef(false);
  const stepCount = events[id]?.length ?? 0;

  // Chat-like: open at the latest step and follow new ones unless the reader scrolled up.
  useLayoutEffect(() => {
    // A link to one step (evidence on the Quality Checks page) wins once, when that step has loaded.
    const target = jumped.current || !window.location.hash ? null : document.getElementById(window.location.hash.slice(1));
    if (target) {
      jumped.current = true;
      pinnedToBottom.current = false;
      target.scrollIntoView();
      return;
    }
    if (!pinnedToBottom.current) return;
    // Phones and tablets scroll the whole page rather than the step list.
    if (window.matchMedia(NARROW).matches) window.scrollTo(0, document.documentElement.scrollHeight);
    else if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [stepCount, id]);

  useEffect(() => {
    if (!narrow) return;
    const onScroll = () => {
      const root = document.documentElement;
      pinnedToBottom.current = root.scrollHeight - window.scrollY - window.innerHeight < 80;
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [narrow]);

  const sheet = narrow && drawer;
  const sheetClose = useRef<HTMLButtonElement>(null);
  const detailsToggle = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!sheet) return;
    const unlock = lockScroll();
    const toggle = detailsToggle.current;
    sheetClose.current?.focus();
    const esc = (e: KeyboardEvent) => e.key === "Escape" && !e.defaultPrevented && setDrawer(false);
    window.addEventListener("keydown", esc);
    return () => {
      unlock();
      window.removeEventListener("keydown", esc);
      if (!document.activeElement || document.activeElement === document.body) toggle?.focus();
    };
  }, [sheet]);

  useEffect(() => {
    if (id && snapshotVersion > 0) loadEvents(id);
  }, [id, snapshotVersion, loadEvents]);

  if (!snapshot) return null;
  if (!run)
    return (
      <Empty
        title="This session isn't on the board"
        hint="The link may be old. Open Activity to choose a session."
        icon={<Eye size={28} />}
      />
    );

  const evs = events[run.id] ?? [];
  const questions = snapshot.questions.filter((q) => q.run_id === run.id);
  const scores = snapshot.scores.filter((s) => s.run_id === run.id);
  const runNotes = snapshot.notes.filter((n) => n.anchor.run_id === run.id || (run.task_id && n.anchor.task_id === run.task_id));
  // A diff-line note belongs to a proposal, not to one run: it shows on each of the developer's runs until seen.
  const diffNotes = snapshot.notes.filter(
    (n) => n.anchor.kind === "diff_line" && n.for_teammate_id === run.teammate_id && !n.seen_at && !runNotes.includes(n),
  );
  const forOwner = [...diffNotes, ...runNotes.filter((n) => n.for_teammate_id === run.teammate_id && n.anchor.kind !== "run_step")];
  const task = snapshot.tasks.find((t) => t.id === run.task_id);
  const prevented = evs.some((e) => e.kind === "blocked");
  const st = STATUS[run.status];

  return (
    <div className="flex h-full min-h-0 flex-col max-lg:h-auto">
      <header className="flex flex-wrap items-center gap-3 border-b border-line px-6 py-3.5 max-lg:gap-x-2 max-lg:px-3 max-md:gap-y-2">
        <Link href="/runs" className="icon-btn" aria-label="Back to Activity">
          <ChevronLeft size={20} />
        </Link>
        <Avatar teammate={owner} size={36} />
        <div className="min-w-0 flex-1 max-md:basis-[calc(100%-6.5rem)]">
          <h1 className="truncate text-lg font-semibold max-md:line-clamp-2 max-md:whitespace-normal">{run.title}</h1>
          <p className="truncate text-[15px] text-ink-3 tabular-nums max-md:line-clamp-2 max-md:whitespace-normal">
            {owner?.name} · {HARNESS[run.harness]}
            {run.model && <> · {run.model}</>}
            {run.branch && <> · {run.branch}</>} · started {ago(run.started_at, now)} · {usd(run.cost_usd)}
          </p>
        </div>
        <span className={`badge ${st.cls} max-md:ml-[52px]`}>{st.label}</span>
        <ModeBadge run={run} />
        {prevented && <PreventedBadge />}
        <button
          ref={detailsToggle}
          className={`icon-btn ${drawer ? "bg-hover" : ""} max-md:ml-auto`}
          onClick={() => setDrawer((d) => !d)}
          aria-label={drawer ? "Hide details" : "Show details"}
          aria-pressed={drawer}
          title={drawer ? "Hide details" : "Show timeline, checks, notes and results"}
        >
          <PanelRight size={19} />
        </button>
      </header>

      <div className={`grid min-h-0 flex-1 ${drawer ? "grid-cols-[1fr_400px] max-xl:grid-cols-[1fr_340px]" : "grid-cols-1"} max-lg:grid-cols-1`}>
        <div className="flex min-h-0 flex-col">
          {forOwner.length > 0 && (
            <section className="max-h-[40%] shrink-0 overflow-y-auto border-b border-line px-6 py-4 max-lg:max-h-none max-lg:overflow-visible max-lg:px-4">
              <div className="mx-auto flex max-w-3xl flex-col gap-2">
                <p className="font-semibold">Notes for {owner?.name ?? "the engineer"}</p>
                {forOwner.map((n) => (
                  <NoteCard key={n.id} note={n} showWhere />
                ))}
              </div>
            </section>
          )}
          <div
            ref={scroller}
            className="min-h-0 flex-1 overflow-y-auto max-lg:overflow-visible"
            onScroll={(e) => {
              const el = e.currentTarget;
              pinnedToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
            }}
          >
            <div className="mx-auto flex max-w-3xl flex-col gap-4 px-6 py-6 max-lg:px-2 max-lg:py-4">
              {run.summary && (
                <p className="rounded-xl border border-line px-4 py-3 text-base text-ink-2 max-lg:mx-2">
                  <span className="mr-2 text-[15px] font-semibold text-ink-3">Summary by Grok</span>
                  {run.summary}
                </p>
              )}

              {evs.length || questions.some((q) => q.status === "open") ? (
                <StepList run={run} events={evs} questions={questions} notes={runNotes} />
              ) : (
                <Empty
                  title={run.status === "running" ? "Waiting for the first step…" : "No steps to show yet"}
                  hint="Each step appears here as the agent works."
                  icon={run.status === "running" ? <Spinner size={22} /> : undefined}
                />
              )}
            </div>
          </div>
          <FollowUp run={run} />
        </div>

        {drawer && (
          <aside
            role={sheet ? "dialog" : undefined}
            aria-modal={sheet || undefined}
            aria-label={sheet ? "Session details" : undefined}
            className="flex min-h-0 flex-col border-l border-line max-lg:fixed max-lg:inset-0 max-lg:z-40 max-lg:border-l-0 max-lg:bg-card max-lg:pt-[env(safe-area-inset-top)] max-lg:pr-[env(safe-area-inset-right)] max-lg:pl-[env(safe-area-inset-left)]"
            // A tap on a step link closes the sheet, so the page can scroll to that step.
            onClick={(e) => sheet && (e.target as HTMLElement).closest('a[href^="#"]') && setDrawer(false)}
            // As a full-screen sheet it keeps Tab inside, like any modal dialog.
            onKeyDown={(e) => {
              if (!sheet || e.key !== "Tab") return;
              const items = [...e.currentTarget.querySelectorAll<HTMLElement>("a[href], button:not([disabled]), input:not([disabled]), textarea, select")].filter((x) => x.offsetParent !== null);
              const first = items[0];
              const last = items[items.length - 1];
              if (e.shiftKey && document.activeElement === first) {
                e.preventDefault();
                last?.focus();
              } else if (!e.shiftKey && document.activeElement === last) {
                e.preventDefault();
                first?.focus();
              }
            }}
          >
            <div className="flex items-center gap-2 py-1 pr-2 pl-4 lg:hidden">
              <p className="min-w-0 flex-1 truncate text-[17px] font-semibold">Session details</p>
              <button ref={sheetClose} type="button" className="icon-btn text-ink" onClick={() => setDrawer(false)} aria-label="Close details">
                <X size={20} />
              </button>
            </div>
            <div className="flex gap-1 overflow-x-auto overscroll-x-contain border-b border-line p-3 max-xl:px-2 max-lg:pt-1">
              {TABS.map((t) => (
                <button key={t} className={`pill h-9 shrink-0 px-3.5 max-xl:px-3 ${tab === t ? "pill-active" : ""}`} onClick={() => setTab(t)}>
                  {t}
                  {t === "Notes" && runNotes.length > 0 && <span className="opacity-70 tabular-nums">{runNotes.length}</span>}
                </button>
              ))}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4 max-lg:pb-[max(16px,env(safe-area-inset-bottom))]">
              {tab === "Timeline" && <Timeline events={evs} />}
              {tab === "Checks" && <Scores scores={scores} />}
              {tab === "Notes" && (
                <div className="flex flex-col gap-3">
                  {/* The server needs task_id for a task note, or run_id + event_id for a step note. */}
                  {run.task_id ? (
                    <PinNoteButton anchor={{ kind: "task", task_id: run.task_id, run_id: run.id }} defaultFor={run.teammate_id} where="this session" />
                  ) : evs.length > 0 ? (
                    <PinNoteButton anchor={{ kind: "run_step", run_id: run.id, event_id: evs[evs.length - 1].id }} defaultFor={run.teammate_id} where="the latest step" />
                  ) : null}
                  {runNotes.length ? runNotes.map((n) => <NoteCard key={n.id} note={n} showWhere />) : <Empty title="No notes yet" hint="Leave a private note for the engineer. The AI agent never sees it." />}
                </div>
              )}
              {tab === "Results" && <Artifacts events={evs} task={task} />}
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}

function FollowUp({ run }: { run: Run }) {
  const { snapshot, followUp, me, setPickerOpen } = useFactory();
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const active = run.status === "running" || run.status === "needs_input";
  const recording = snapshot?.mode === "replay" || run.mode === "replay";
  if (!run.steerable)
    return (
      <div className="border-t border-line bg-canvas px-6 py-4 text-center text-[15px] text-ink-3 max-lg:px-4 max-lg:pb-[max(16px,env(safe-area-inset-bottom))]">
        <Eye size={16} className="mr-1.5 inline" aria-hidden />
        <b className="font-semibold text-ink-2">Watch only.</b>{" "}
        {recording
          ? "This is a recording, so messages can't reach the agent."
          : `You can follow this ${HARNESS[run.harness]} session, but the board can't send messages to it.`}
      </div>
    );
  return (
    <form
      className="border-t border-line bg-card px-6 py-4 max-lg:px-4 max-lg:pb-[max(16px,env(safe-area-inset-bottom))]"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!text.trim() || sending) return;
        setSending(true);
        const ok = await followUp(run.id, text.trim());
        setSending(false);
        if (ok) setText("");
      }}
    >
      <div className="mx-auto flex max-w-3xl flex-col gap-2">
        {active && !me && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-decide-line bg-decide-bg/60 px-3.5 py-2 text-[15px] text-ink">
            <span>Choose who you are, so the agent knows who is writing.</span>
            <button type="button" className="btn btn-sm border-ink" onClick={() => setPickerOpen(true)}>
              Choose your name
            </button>
          </div>
        )}
        <div className="flex items-center gap-2">
          <input
            className="field h-12"
            aria-label="Message to the agent"
            placeholder={active ? (me ? "Tell the agent what to do next…" : "Choose your name to send a message…") : "This session has ended"}
            value={text}
            disabled={!active || sending}
            onChange={(e) => setText(e.target.value)}
          />
          <button className="btn btn-primary size-12 px-0" disabled={!active || !text.trim() || sending} aria-label="Send message to the agent">
            {sending ? <Spinner /> : <ArrowUp size={19} />}
          </button>
        </div>
        {active && <p className="text-[15px] text-ink-3">Your message goes straight to the AI agent. For a private message to the engineer, leave a note instead.</p>}
      </div>
    </form>
  );
}

const KIND_LABEL: Record<RunEvent["kind"], string> = {
  prompt: "Request",
  assistant: "Agent",
  tool_call: "Action",
  tool_result: "Result",
  question: "Question for the team",
  answer: "Team answer",
  follow_up: "New message",
  blocked: "Blocked before damage",
  artifact: "Output",
  error: "Error",
  done: "Finished",
};
const KIND_DOT: Partial<Record<RunEvent["kind"], string>> = {
  question: "bg-decide",
  blocked: "bg-green",
  done: "bg-green",
  error: "bg-red",
  answer: "bg-ink",
  follow_up: "bg-ink",
  prompt: "bg-ink",
};

function Timeline({ events }: { events: RunEvent[] }) {
  if (!events.length) return <Empty title="No steps yet" />;
  return (
    <ol className="relative flex flex-col">
      {events.map((e, i) => {
        const prev = events[i - 1];
        const gap = prev ? (new Date(e.ts).getTime() - new Date(prev.ts).getTime()) / 60_000 : 0;
        return (
          <li key={e.id}>
            {gap >= 4 && <p className="py-1.5 pl-7 text-[15px] text-ink-3 tabular-nums">Quiet for {Math.round(gap)} min</p>}
            <a href={`#step-${e.id}`} className="flex items-start gap-3 rounded-lg px-1.5 py-1.5 hover:bg-hover max-lg:min-h-11 max-lg:py-2.5">
              <span className={`mt-2 size-2.5 shrink-0 rounded-full ${KIND_DOT[e.kind] ?? "bg-line-strong"}`} />
              <span className="w-12 shrink-0 pt-0.5 text-[15px] text-ink-3 tabular-nums">{clock(e.ts)}</span>
              <span className="line-clamp-2 min-w-0 text-[15px]">
                <b className="font-semibold">{KIND_LABEL[e.kind]}</b>{" "}
                <span className="text-ink-2">{e.kind === "tool_call" ? `${e.tool} ${e.files[0] ?? ""}` : e.text}</span>
              </span>
            </a>
          </li>
        );
      })}
    </ol>
  );
}

function Scores({ scores }: { scores: ScoreResult[] }) {
  if (!scores.length) return <Empty title="Not checked yet" hint="Quality checks run when the session finishes." />;
  const passed = scores.filter((s) => s.passed).length;
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-3 px-1 pb-1">
        <ScoreRing scores={scores} size={44} />
        <p className="text-base tabular-nums">
          <b>{passed}</b> of {scores.length} checks passed
        </p>
      </div>
      {scores.map((s) => (
        <div key={s.id} className={`rounded-xl border p-3.5 ${s.passed ? "border-line" : "border-red-line bg-red-bg/40"}`}>
          <div className="flex items-center gap-2">
            <span className={`size-2.5 rounded-full ${s.passed ? "bg-green" : "bg-red"}`} />
            <span className="flex-1 font-semibold">{SCORERS[s.scorer].label}</span>
            <span className="text-[15px] text-ink-3">{s.kind === "llm_judge" ? "Grok AI review" : "Code check"}</span>
          </div>
          <p className={`mt-1 text-[15px] ${s.passed ? "text-ink-3" : "font-medium text-red"}`}>{s.classification}</p>
          {s.evidence.map((ev) => (
            <a key={ev.event_id + ev.excerpt} href={`#step-${ev.event_id}`} className="mt-2 block rounded-lg bg-card px-2.5 py-1.5 max-lg:min-h-11 max-lg:py-2.5 font-mono text-[15px] break-all text-ink-2 ring-1 ring-line hover:ring-blue" title="Show this step">
              {ev.excerpt}
            </a>
          ))}
        </div>
      ))}
    </div>
  );
}

function Artifacts({ events, task }: { events: RunEvent[]; task?: { artifacts: { kind: string; label: string; url: string | null }[] } }) {
  const fromEvents = events
    .filter((e) => e.kind === "artifact")
    .map((e) => ({ kind: "event", label: e.text ?? "Output", url: typeof e.args?.url === "string" ? e.args.url : null }));
  const all = [...(task?.artifacts ?? []), ...fromEvents].filter((a, i, arr) => arr.findIndex((b) => b.label === a.label) === i);
  if (!all.length) return <Empty title="No results yet" hint="Code changes, plans and test results show up here." />;
  return (
    <ul className="flex flex-col gap-2">
      {all.map((a) => (
        <li key={a.label}>
          {a.url ? (
            <a href={a.url} target="_blank" rel="noreferrer" className="flex items-center gap-2 rounded-xl border border-line px-3.5 py-3 hover:bg-hover">
              <span className="flex-1 font-medium">{a.label}</span>
              <ExternalLink size={16} className="text-ink-3" />
            </a>
          ) : (
            <div className="rounded-xl border border-line px-3.5 py-3 font-medium">{a.label}</div>
          )}
        </li>
      ))}
    </ul>
  );
}
