"use client";

import { useRef, useState } from "react";
import { ArrowUp, Check, MessageCircleQuestion } from "lucide-react";
import type { Question } from "@/lib/contract";
import { ago } from "@/lib/format";
import { useFactory, useNow } from "@/lib/useFactory";
import { Spinner, useTeammate } from "./ui";

/**
 * Sends one answer at a time. The ref blocks a second click in the same tick,
 * before React has re-rendered the disabled buttons. After a successful send the
 * buttons stay disabled until the server's update replaces the open question.
 */
function useAnswer(question: Question) {
  const { answerQuestion } = useFactory();
  const busy = useRef(false);
  const [sending, setSending] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  const send = async (answer: string) => {
    const a = answer.trim();
    if (!a || busy.current || sent) return false;
    busy.current = true;
    setSending(a);
    try {
      const ok = await answerQuestion(question, a);
      if (ok) setSent(a);
      return ok;
    } finally {
      busy.current = false;
      setSending(null);
    }
  };
  return { send, sending, sent, locked: !!sending || !!sent };
}

function OptionButton({ option, sending, sent, locked, onSend, size }: {
  option: string;
  sending: string | null;
  sent: string | null;
  locked: boolean;
  onSend: (o: string) => void;
  size: "md" | "lg";
}) {
  return (
    <button
      type="button"
      className={`btn h-auto max-w-full border-decide/60 bg-card text-left font-semibold whitespace-normal text-decide hover:border-decide hover:bg-decide-bg ${
        size === "lg" ? "min-h-11 px-5 py-2 text-base" : "min-h-9 px-3.5 py-1.5"
      } ${sent === option ? "border-green bg-green-bg text-green" : ""}`}
      disabled={locked}
      aria-busy={sending === option}
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onSend(option);
      }}
    >
      {sending === option && <Spinner />}
      {sent === option && <Check size={16} />}
      {option}
    </button>
  );
}

/** One-click answers for a board card. Renders nothing when the question has no options. */
export function QuickReplies({ question }: { question: Question }) {
  const { send, sending, sent, locked } = useAnswer(question);
  if (question.options.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {question.options.map((o) => (
        <OptionButton key={o} option={o} sending={sending} sent={sent} locked={locked} onSend={send} size="md" />
      ))}
    </div>
  );
}

export function QuestionCard({ question, steerable }: { question: Question; steerable: boolean }) {
  const { me, setPickerOpen } = useFactory();
  const now = useNow();
  const [text, setText] = useState("");
  const { send: sendAnswer, sending, sent, locked } = useAnswer(question);
  const by = useTeammate(question.answered_by);

  const send = async (answer: string) => {
    if (await sendAnswer(answer)) setText("");
  };

  if (question.status === "answered")
    return (
      <div className="rise rounded-2xl border border-line bg-card p-4">
        <div className="mb-1 flex items-center gap-2 text-[15px] text-ink-3">
          <MessageCircleQuestion size={17} /> The agent asked
        </div>
        <p className="text-base text-ink-2">{question.prompt}</p>
        <div className="mt-3 flex items-center gap-2 rounded-xl bg-green-bg px-3.5 py-2.5 text-base text-green">
          <Check size={18} className="shrink-0" />
          <span className="min-w-0 flex-1">
            <b className="font-semibold">{question.answer}</b>
            <span className="text-[15px]">
              {" "}
              · answered by {by?.name ?? question.answered_by} {ago(question.answered_at, now)}
            </span>
          </span>
        </div>
      </div>
    );

  return (
    <div className="glow rise rounded-2xl border-2 bg-card p-5 max-md:p-4">
      <div className="mb-2 flex items-center gap-2 text-base font-semibold text-decide">
        <MessageCircleQuestion size={20} /> Needs your decision · asked {ago(question.created_at, now)}
      </div>
      <p className="text-lg leading-snug font-medium">{question.prompt}</p>
      {steerable ? (
        <>
          {!me && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-decide-line bg-decide-bg/60 px-3.5 py-2.5 text-[15px] text-ink">
              <span>Tell us who you are first, so the answer carries your name.</span>
              <button type="button" className="btn btn-sm border-ink" onClick={() => setPickerOpen(true)}>
                Choose your name
              </button>
            </div>
          )}
          {question.options.length > 0 && (
            <div className="mt-4 flex flex-wrap gap-2">
              {question.options.map((o) => (
                <OptionButton key={o} option={o} sending={sending} sent={sent} locked={locked} onSend={send} size="lg" />
              ))}
            </div>
          )}
          <form
            className="mt-3 flex items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              send(text);
            }}
          >
            <input
              className="field h-11"
              placeholder="Or write your own answer…"
              value={text}
              onChange={(e) => setText(e.target.value)}
              disabled={locked}
            />
            <button className="btn btn-primary size-11 px-0" disabled={!text.trim() || locked} aria-label="Send answer">
              {sending && !question.options.includes(sending) ? <Spinner /> : <ArrowUp size={18} />}
            </button>
          </form>
          <p className="mt-2.5 text-[15px] text-ink-3">
            {sent ? "Sent. Waiting for the agent to pick it up…" : "The agent gets your answer and continues its work."}
          </p>
        </>
      ) : (
        <p className="mt-3 text-[15px] text-ink-3">You can read this question here, but it can&apos;t be answered from this page.</p>
      )}
    </div>
  );
}
