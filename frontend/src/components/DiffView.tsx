"use client";

import type { StickyNote } from "@/lib/contract";
import { NoteCard, PinNoteButton } from "./notes";

interface Line {
  text: string;
  type: "add" | "del" | "ctx" | "hunk" | "meta";
  oldNo: number | null;
  newNo: number | null;
}

function parse(diff: string): Line[] {
  const out: Line[] = [];
  let o = 0;
  let n = 0;
  for (const text of diff.replace(/\n$/, "").split("\n")) {
    const h = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(text);
    if (h) {
      o = Number(h[1]);
      n = Number(h[2]);
      out.push({ text: `From line ${n}`, type: "hunk", oldNo: null, newNo: null });
    } else if (text.startsWith("+++") || text.startsWith("---") || text.startsWith("\\")) {
      out.push({ text, type: "meta", oldNo: null, newNo: null });
    } else if (text.startsWith("+")) {
      out.push({ text, type: "add", oldNo: null, newNo: n++ });
    } else if (text.startsWith("-")) {
      out.push({ text, type: "del", oldNo: o++, newNo: null });
    } else {
      out.push({ text, type: "ctx", oldNo: o++, newNo: n++ });
    }
  }
  return out;
}

const ROW: Record<Line["type"], string> = {
  add: "bg-diff-add-bg text-diff-add",
  del: "bg-diff-del-bg text-diff-del",
  ctx: "text-ink-2 max-lg:bg-card",
  hunk: "bg-hover font-sans text-[15px] text-ink-3",
  meta: "text-ink-3",
};

export function DiffView({
  diff,
  file,
  prUrl,
  notes,
  defaultFor,
}: {
  diff: string;
  file: string;
  prUrl: string | null;
  notes: StickyNote[];
  defaultFor?: string | null;
}) {
  const lines = parse(diff).filter((l) => l.type !== "meta");
  return (
    <div className="overflow-hidden rounded-xl border border-line">
      <div className="flex items-center gap-2 border-b border-line bg-canvas px-4 py-2.5 text-[15px] text-ink-3">
        <span className="min-w-0 flex-1 truncate font-mono text-ink-2" title={file}>
          {file}
        </span>
        <span className="rounded-md bg-diff-add-bg px-2 py-0.5 font-medium text-diff-add">+ Added</span>
        <span className="rounded-md bg-diff-del-bg px-2 py-0.5 font-medium text-diff-del">− Removed</span>
      </div>
      <div className="overflow-x-auto bg-card font-mono text-[15px] leading-7">
        {lines.map((l, i) => {
          const line = l.newNo; // a note is pinned to the new file, so removed lines take none
          const pinned = line ? notes.filter((n) => n.anchor.kind === "diff_line" && n.anchor.file === file && n.anchor.line === line) : [];
          return (
            <div key={i}>
              <div className={`group/line flex min-w-max items-center ${ROW[l.type]}`}>
                <span className="w-11 shrink-0 pr-2 text-right text-ink-3 tabular-nums select-none">{l.oldNo ?? ""}</span>
                <span className="w-11 shrink-0 pr-3 text-right text-ink-3 tabular-nums select-none">{l.newNo ?? ""}</span>
                <span className="flex-1 pr-4 whitespace-pre">{l.text || " "}</span>
                <span className="touch-reveal sticky right-0 w-10 shrink-0 opacity-0 transition-opacity group-hover/line:opacity-100 focus-within:opacity-100 max-lg:w-11 max-lg:bg-inherit">
                  {line && l.type !== "hunk" && (
                    <PinNoteButton
                      compact
                      anchor={{ kind: "diff_line", file, line, pr_url: prUrl }}
                      defaultFor={defaultFor}
                      where={`line ${line} of ${file.split("/").pop()}`}
                    />
                  )}
                </span>
              </div>
              {pinned.length > 0 && (
                <div className="flex flex-col gap-2 border-y border-line bg-card px-4 py-3 font-sans">
                  {pinned.map((n) => (
                    <NoteCard key={n.id} note={n} />
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
