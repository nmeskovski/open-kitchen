"use client";

import { useState } from "react";
import { Lock, Pin, StickyNote as NoteIcon } from "lucide-react";
import type { NoteAnchor, StickyNote } from "@/lib/contract";
import { ago } from "@/lib/format";
import { useFactory, useNow } from "@/lib/useFactory";
import { Avatar, Modal, Spinner, useTeammate } from "./ui";

type AnchorInput = Partial<NoteAnchor> & { kind: NoteAnchor["kind"] };

const fullAnchor = (a: AnchorInput): NoteAnchor => ({
  task_id: null,
  run_id: null,
  event_id: null,
  file: null,
  line: null,
  pr_url: null,
  ...a,
});

const WHERE: Record<NoteAnchor["kind"], string> = {
  task: "this task",
  run_step: "this step",
  diff_line: "this line",
};

export function PinNoteButton({
  anchor,
  defaultFor,
  compact,
  where,
}: {
  anchor: AnchorInput;
  defaultFor?: string | null;
  compact?: boolean;
  where?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        className={compact ? "icon-btn size-8" : "btn btn-sm"}
        title="Pin a sticky note for a developer"
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setOpen(true);
        }}
      >
        <Pin size={compact ? 15 : 16} />
        {!compact && "Pin note"}
      </button>
      {open && (
        <PinNoteDialog
          anchor={fullAnchor(anchor)}
          defaultFor={defaultFor ?? null}
          where={where ?? WHERE[anchor.kind]}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

function PinNoteDialog({
  anchor,
  defaultFor,
  where,
  onClose,
}: {
  anchor: NoteAnchor;
  defaultFor: string | null;
  where: string;
  onClose: () => void;
}) {
  const { snapshot, me, setMe, addNote } = useFactory();
  const [forId, setForId] = useState(defaultFor ?? snapshot?.teammates.find((t) => t.id !== me)?.id ?? "");
  const [body, setBody] = useState("");
  const [sending, setSending] = useState(false);
  const target = useTeammate(forId);
  const send = async () => {
    if (!forId || !body.trim() || sending) return;
    setSending(true);
    const ok = await addNote({ for_teammate_id: forId, anchor, body: body.trim() });
    setSending(false);
    if (ok) onClose();
  };
  return (
    <Modal title={`Pin a note on ${where}`} onClose={onClose}>
      <div className="flex flex-col gap-5" onClick={(e) => e.stopPropagation()}>
        {!me && (
          <div className="flex flex-col gap-2 rounded-xl border border-decide-line bg-decide-bg/60 p-3.5">
            <span className="text-[15px] font-medium text-ink">Pick who you are before pinning a note</span>
            <div className="flex flex-wrap gap-2">
              {snapshot?.teammates.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  className="pill border border-line bg-card pl-1.5 hover:border-ink"
                  onClick={() => setMe(t.id)}
                >
                  <Avatar teammate={t} size={26} />
                  {t.name}
                </button>
              ))}
            </div>
          </div>
        )}
        <div className="flex flex-col gap-2">
          <span className="label">For</span>
          <div className="flex flex-wrap gap-2">
            {snapshot?.teammates.map((t) => (
              <button
                key={t.id}
                className={`pill border border-line pl-1.5 ${forId === t.id ? "pill-active border-ink" : ""}`}
                onClick={() => setForId(t.id)}
              >
                <Avatar teammate={t} size={26} />
                {t.name}
              </button>
            ))}
          </div>
        </div>
        <label className="flex flex-col gap-2">
          <span className="label">Note</span>
          <textarea
            autoFocus
            rows={4}
            className="field resize-none"
            placeholder="What should they know here?"
            value={body}
            maxLength={2000}
            onChange={(e) => setBody(e.target.value)}
            onKeyDown={(e) => (e.metaKey || e.ctrlKey) && e.key === "Enter" && send()}
          />
        </label>
        <p className="flex items-start gap-2 rounded-xl border border-note-line bg-note px-3.5 py-3 text-[15px] text-ink-2">
          <Lock size={17} className="mt-0.5 shrink-0" aria-hidden />
          <span>
            <b className="font-semibold text-ink">Private note for engineer — never sent to AI.</b> {target?.name ?? "The engineer"} will see it on {where}.
          </span>
        </p>
        <div className="flex justify-end gap-2">
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className="btn btn-primary" disabled={!me || !forId || !body.trim() || sending} onClick={send}>
            {sending ? <Spinner /> : <Pin size={16} />} Pin note
          </button>
        </div>
      </div>
    </Modal>
  );
}

/** One sticky note: who it's from, who it's for, unread dot until the recipient presses Seen. */
export function NoteCard({ note, showWhere }: { note: StickyNote; showWhere?: boolean }) {
  const { me, seeNote } = useFactory();
  const now = useNow();
  const author = useTeammate(note.author_id);
  const target = useTeammate(note.for_teammate_id);
  const unread = !note.seen_at;
  const where =
    note.anchor.kind === "diff_line"
      ? `${note.anchor.file}:${note.anchor.line}`
      : note.anchor.kind === "run_step"
        ? "a step in the session"
        : "the task";
  return (
    <div className="rise relative rounded-xl border border-note-line bg-note px-4 py-3">
      <div className="mb-1.5 flex min-h-9 items-center gap-2 text-[15px] text-ink-3">
        <Avatar teammate={author} size={24} />
        <span className="min-w-0 truncate">
          <b className="font-semibold text-ink">{author?.name}</b> → {target?.name}
          {showWhere && <> · {where}</>} · {ago(note.created_at, now)}
        </span>
        <span className="flex-1" />
        {unread && me === note.for_teammate_id ? (
          <button className="btn btn-sm" onClick={() => seeNote(note.id)}>
            Seen
          </button>
        ) : (
          unread && <span className="size-2.5 shrink-0 rounded-full bg-decide" title="Not seen yet" />
        )}
      </div>
      <p className="text-base whitespace-pre-wrap text-ink">{note.body}</p>
      <p className="mt-2 inline-flex items-center gap-1.5 rounded-xl border border-note-line bg-card px-2.5 py-0.5 text-[15px] font-medium text-ink-2">
        <Lock size={14} className="shrink-0" aria-hidden /> Private note for engineer — never sent to AI
      </p>
    </div>
  );
}

export function NoteCount({ notes }: { notes: StickyNote[] }) {
  if (!notes.length) return null;
  const unread = notes.some((n) => !n.seen_at);
  return (
    <span className="badge relative border-note-line bg-note tabular-nums" title={`${notes.length} private ${notes.length === 1 ? "note" : "notes"}`}>
      <NoteIcon size={15} />
      {notes.length}
      {unread && <span className="absolute -top-0.5 -right-0.5 size-2.5 rounded-full bg-decide ring-2 ring-card" />}
    </span>
  );
}
