"use client";

import { useState } from "react";
import { AlertTriangle, CheckCircle2, ChevronRight, ExternalLink, ShieldCheck } from "lucide-react";
import type { Question, Run, RunEvent, StickyNote } from "@/lib/contract";
import { clock, describeTool, toSteps, toolSummary, type Step } from "@/lib/format";
import { NoteCard, PinNoteButton } from "./notes";
import { QuestionCard } from "./QuestionCard";
import { Avatar, useTeammate } from "./ui";

export function StepList({
  run,
  events,
  questions,
  notes,
}: {
  run: Run;
  events: RunEvent[];
  questions: Question[];
  notes: StickyNote[];
}) {
  // An answer already shows inside its answered Question card.
  const answered = new Set(questions.filter((q) => q.status === "answered").map((q) => q.answer));
  const steps = toSteps(events.filter((e) => !(e.kind === "answer" && answered.has(e.text))));
  // The server stamps a Question with the time of its event.
  const questionFor = (e: RunEvent) => questions.find((q) => Date.parse(q.created_at) === Date.parse(e.ts));
  const shown = new Set(events.filter((e) => e.kind === "question").map((e) => questionFor(e)?.id));
  const unmatched = questions.filter((q) => q.status === "open" && !shown.has(q.id));
  return (
    <ol className="flex flex-col gap-1">
      {steps.map((step) => {
        const ids = step.kind === "event" ? [step.event.id] : step.events.map((e) => e.id);
        const key = ids[0];
        const pinned = notes.filter((n) => n.anchor.kind === "run_step" && n.anchor.event_id && ids.includes(n.anchor.event_id));
        const q = step.kind === "event" && step.event.kind === "question" ? questionFor(step.event) : undefined;
        return (
          <li key={key} id={`step-${key}`} className="group/step relative scroll-mt-24 rounded-xl px-3 py-2 target:bg-blue-bg target:ring-1 target:ring-blue-line has-[:target]:bg-blue-bg has-[:target]:ring-1 has-[:target]:ring-blue-line hover:bg-hover/60">
            {/* Evidence can point at any step inside a collapsed group. */}
            {ids.slice(1).map((id) => (
              <span key={id} id={`step-${id}`} className="absolute top-0 scroll-mt-24" />
            ))}
            {/* Phones: the step gets the full width; its time and pin sit under it. */}
            <div className={`flex items-start gap-3 ${step.kind === "tools" ? "max-md:items-center" : "max-md:flex-col max-md:items-stretch max-md:gap-0"}`}>
              <div className="min-w-0 flex-1">
                <StepBody step={step} run={run} question={q} />
              </div>
              <div className="touch-reveal flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover/step:opacity-100 focus-within:opacity-100 max-md:-mr-2 max-md:-mb-2 max-md:justify-end">
                <span className="text-[15px] text-ink-3 tabular-nums">{clock(step.kind === "event" ? step.event.ts : step.events[0].ts)}</span>
                <PinNoteButton compact anchor={{ kind: "run_step", run_id: run.id, event_id: key }} defaultFor={run.teammate_id} where="this step" />
              </div>
            </div>
            {pinned.length > 0 && (
              <div className="mt-3 flex flex-col gap-2">
                {pinned.map((n) => (
                  <NoteCard key={n.id} note={n} />
                ))}
              </div>
            )}
          </li>
        );
      })}
      {unmatched.map((q) => (
        <li key={q.id} className="px-3 py-2">
          <QuestionCard question={q} steerable={run.steerable} />
        </li>
      ))}
    </ol>
  );
}

function StepBody({ step, run, question }: { step: Step; run: Run; question?: Question }) {
  if (step.kind === "tools") return <ToolGroup verb={step.verb} events={step.events} />;
  const e = step.event;
  switch (e.kind) {
    case "prompt":
      return <Human label="Request" by={(e.args?.by as string) ?? run.teammate_id} text={e.text} />;
    case "follow_up":
      return <Human label="New message" by={(e.args?.by as string) ?? null} text={e.text} />;
    case "answer":
      return <Human label="Team answer" by={(e.args?.by as string) ?? null} text={e.text} />;
    case "assistant":
      return <p className="text-base leading-relaxed whitespace-pre-wrap text-ink">{e.text}</p>;
    case "question":
      return question ? (
        <QuestionCard question={question} steerable={run.steerable} />
      ) : (
        <p className="text-base">
          <b>Question:</b> {e.text}
        </p>
      );
    case "blocked":
      return (
        <div className="flex items-start gap-3.5 rounded-2xl border-2 border-green bg-green-bg px-5 py-4">
          <ShieldCheck size={28} className="mt-0.5 shrink-0 text-green" aria-hidden />
          <div className="min-w-0">
            <p className="text-lg font-semibold text-green">Blocked before damage</p>
            <p className="text-[15px] text-ink-2">A safety rule stopped this action before it ran.</p>
            {e.text && <p className="mt-1.5 text-base break-words text-diff-add">{e.text}</p>}
          </div>
        </div>
      );
    case "error":
      return (
        <div className="flex items-start gap-2.5 rounded-xl border border-red-line bg-red-bg px-3.5 py-2.5">
          <AlertTriangle size={19} className="mt-0.5 shrink-0 text-red" aria-hidden />
          <div className="min-w-0">
            <p className="font-semibold text-red">Something went wrong</p>
            <p className="text-base break-words text-ink-2">{e.text}</p>
          </div>
        </div>
      );
    case "done":
      return (
        <p className="flex items-center gap-2 font-semibold text-green">
          <CheckCircle2 size={19} /> Finished{e.text ? <span className="font-normal text-ink-2">· {e.text}</span> : null}
        </p>
      );
    case "artifact": {
      const url = typeof e.args?.url === "string" ? e.args.url : null;
      return url ? (
        <a href={url} target="_blank" rel="noreferrer" className="badge h-8 bg-card hover:bg-hover">
          {e.text} <ExternalLink size={14} />
        </a>
      ) : (
        <span className="badge">{e.text}</span>
      );
    }
    default:
      return <p className="text-[15px] text-ink-3">{e.text}</p>;
  }
}

function Human({ label, by, text }: { label: string; by: string | null; text: string | null }) {
  const who = useTeammate(by);
  return (
    <div className="flex items-start gap-3 rounded-xl bg-hover px-3.5 py-3">
      {who && <Avatar teammate={who} size={28} />}
      <div className="min-w-0">
        <p className="text-[15px] text-ink-3">
          {label}
          {who && <> · {who.name}</>}
        </p>
        <p className="text-base whitespace-pre-wrap">{text}</p>
      </div>
    </div>
  );
}

function ToolGroup({ verb, events }: { verb: string; events: RunEvent[] }) {
  const [open, setOpen] = useState(false);
  const calls = events.filter((e) => e.kind === "tool_call");
  return (
    <div>
      <button className="flex items-center gap-1.5 text-base text-ink-2 hover:text-ink max-lg:min-h-11 max-lg:text-left" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {toolSummary(verb, calls)}
        <ChevronRight size={17} className={`transition-transform ${open ? "rotate-90" : ""}`} />
      </button>
      {open && (
        <ul className="mt-2 flex flex-col gap-1 border-l-2 border-line pl-3.5">
          {events.map((e) => (
            <li key={e.id} className={`font-mono text-[15px] break-all ${e.kind === "tool_result" ? "text-ink-3" : "text-ink-2"}`}>
              {e.kind === "tool_result" ? "→ " : `${e.tool} `}
              {describeTool(e)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
