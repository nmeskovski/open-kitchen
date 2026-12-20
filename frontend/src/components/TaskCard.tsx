"use client";

import Link from "next/link";
import { useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { MessageCircleQuestion, MoreHorizontal, ShieldCheck } from "lucide-react";
import type { Task } from "@/lib/contract";
import { COLUMNS, ago } from "@/lib/format";
import { useFactory, useNow } from "@/lib/useFactory";
import { NoteCount, PinNoteButton } from "./notes";
import { QuickReplies } from "./QuestionCard";
import { Avatar, HarnessBadge, Modal, ModeBadge, ScoreRing, useNarrow, useTeammate } from "./ui";

export function TaskCard({
  task,
  onPointerDown,
  floating,
}: {
  task: Task;
  onPointerDown?: (e: ReactPointerEvent<HTMLDivElement>) => void;
  /** The copy that follows the cursor while dragging: no entry animation, no actions. */
  floating?: boolean;
}) {
  const { snapshot, events, patchTask } = useFactory();
  const now = useNow();
  const [menu, setMenu] = useState(false);
  const [menuBelow, setMenuBelow] = useState(false);
  const narrow = useNarrow();
  const assignee = useTeammate(task.assignee_id);
  const run = snapshot?.runs.find((r) => r.id === task.run_id);
  const scores = snapshot?.scores.filter((s) => s.run_id === run?.id) ?? [];
  const notes = snapshot?.notes.filter((n) => n.anchor.task_id === task.id || (run && n.anchor.run_id === run.id)) ?? [];
  const question = snapshot?.questions.find((q) => q.status === "open" && (q.task_id === task.id || q.run_id === run?.id));
  const prevented = !!run && (events[run.id] ?? []).some((e) => e.kind === "blocked");
  const glow = task.status === "needs_input";

  const href = run ? `/runs/detail?id=${encodeURIComponent(run.id)}` : null;
  // Quick replies are buttons, so they sit between two links rather than inside one.
  const quick = !floating && !!question && !!run?.steerable && question.options.length > 0;
  const wrap = (children: ReactNode, cls: string, secondary?: boolean) =>
    href ? (
      <Link href={href} draggable={false} className={`block ${cls}`} tabIndex={secondary ? -1 : undefined}>
        {children}
      </Link>
    ) : (
      <div className={cls}>{children}</div>
    );

  const head = (
    <>
      {glow && (
        <p className="mb-2.5 flex w-fit items-center gap-1.5 rounded-full bg-decide px-2.5 py-1 text-[15px] leading-tight font-semibold text-white">
          <MessageCircleQuestion size={17} aria-hidden /> Needs your decision
        </p>
      )}
      <div className="flex items-start gap-2.5">
        <h3 className="min-w-0 flex-1 text-base leading-snug font-semibold">{task.title}</h3>
        <Avatar teammate={assignee} size={30} />
      </div>

      {run ? (
        <p className="mt-1.5 line-clamp-2 text-[15px] text-ink-2">{run.summary ?? <span className="text-ink-3">No summary yet</span>}</p>
      ) : (
        <p className="mt-1.5 text-[15px] text-ink-3">{task.description || (assignee ? "Work has not started" : "Nobody assigned yet")}</p>
      )}

      {question && !quick && <QuestionPrompt prompt={question.prompt} />}
    </>
  );

  const foot = (
    <>
      {run && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <ModeBadge run={run} />
          <HarnessBadge harness={run.harness} />
          {run.status === "failed" && <span className="badge badge-red">Failed</span>}
        </div>
      )}
      {prevented && (
        <p className="mt-2.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[15px] font-medium text-green" title="A safety rule stopped a risky action before it ran">
          <span className="badge border-green bg-green font-semibold text-white">
            <ShieldCheck size={15} aria-hidden /> Prevented
          </span>
          Blocked before damage
        </p>
      )}

      <div className="mt-3 flex items-center gap-2 border-t border-line pt-3 text-[15px] text-ink-3">
        {run && <ScoreRing scores={scores} size={32} />}
        <NoteCount notes={notes} />
        <span className="flex-1" />
        {/* Phones and tablets show the card's actions at all times, in this corner. */}
        <span className={`tabular-nums ${floating ? "" : "max-lg:mr-[100px]"}`}>{ago(task.updated_at, now)}</span>
      </div>
    </>
  );

  const menuItems = (
    <>
      <p className="px-3 py-1.5 text-[15px] text-ink-3">Move to</p>
      {COLUMNS.filter((c) => c.status !== task.status).map((c, i) => (
        <button
          key={c.status}
          data-autofocus={i === 0 || undefined}
          className="block w-full rounded-lg px-3 py-2 text-left text-[15px] hover:bg-hover max-lg:min-h-11 max-lg:text-base"
          onClick={() => {
            patchTask(task.id, { status: c.status });
            setMenu(false);
          }}
        >
          {c.label}
        </button>
      ))}
      <p className="mt-1 border-t border-line px-3 pt-2.5 pb-1.5 text-[15px] text-ink-3">Assign to</p>
      {snapshot?.teammates
        .filter((t) => t.id !== task.assignee_id)
        .map((t) => (
          <button
            key={t.id}
            className="flex w-full items-center gap-2 rounded-lg px-3 py-1.5 text-left text-[15px] hover:bg-hover max-lg:min-h-11 max-lg:text-base"
            onClick={() => {
              patchTask(task.id, { assignee_id: t.id });
              setMenu(false);
            }}
          >
            <Avatar teammate={t} size={24} /> {t.name}
          </button>
        ))}
    </>
  );

  return (
    <div
      onPointerDown={onPointerDown}
      onDragStart={(e) => e.preventDefault()}
      className={`group card relative transition-shadow select-none hover:shadow-md ${onPointerDown ? "cursor-grab active:cursor-grabbing" : ""} ${
        floating ? "shadow-2xl" : "rise"
      } ${menu ? "z-30" : ""} ${glow ? "glow border-2 bg-attention" : "bg-card"}`}
    >
      {quick && question ? (
        <>
          {wrap(head, "px-4 pt-4")}
          <div className="mx-4 mt-3 flex flex-col gap-2.5 rounded-xl border border-decide-line bg-decide-bg p-3">
            <QuestionPrompt prompt={question.prompt} bare />
            <QuickReplies key={question.id} question={question} />
          </div>
          {wrap(foot, "px-4 pb-4", true)}
        </>
      ) : (
        wrap(
          <>
            {head}
            {foot}
          </>,
          "p-4",
        )
      )}
      <div className={`${floating ? "hidden" : ""} touch-reveal absolute right-3 bottom-2.5 flex gap-1 rounded-full bg-card pl-2 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100 max-lg:bottom-1.5 max-lg:bg-transparent`}>
        <PinNoteButton compact anchor={{ kind: "task", task_id: task.id, run_id: run?.id ?? null }} defaultFor={task.assignee_id} where="this task" />
        <div className="relative">
          <button className="icon-btn size-8 bg-card" title="Move or reassign" aria-label="Move or reassign" aria-expanded={menu} onClick={(e) => {
              // Opens upwards, unless the card is too close to the top of the page for the whole menu.
              setMenuBelow(e.currentTarget.getBoundingClientRect().top < 500);
              setMenu((m) => !m);
            }}>
            <MoreHorizontal size={16} />
          </button>
          {/* Phones and tablets: a bottom sheet, so the menu is never cut off at the screen edge. */}
          {menu &&
            (narrow ? (
              <Modal title={task.title} onClose={() => setMenu(false)}>
                <div className="-mx-3 -mt-2">{menuItems}</div>
              </Modal>
            ) : (
              <div className={`card absolute right-0 z-20 w-60 bg-elevated p-1.5 shadow-lg ${menuBelow ? "top-9" : "bottom-9"}`} onMouseLeave={() => setMenu(false)}>
                {menuItems}
              </div>
            ))}
        </div>
      </div>
    </div>
  );
}

function QuestionPrompt({ prompt, bare }: { prompt: string; bare?: boolean }) {
  return (
    <div
      className={`flex items-start gap-2 text-[15px] font-medium text-question ${
        bare ? "" : "mt-3 rounded-xl border border-decide-line bg-decide-bg px-3 py-2.5"
      }`}
    >
      <MessageCircleQuestion size={17} className="mt-0.5 shrink-0 text-decide" />
      <span className="line-clamp-5 min-w-0 break-words">{prompt}</span>
    </div>
  );
}
