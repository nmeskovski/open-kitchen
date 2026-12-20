import type { Harness, Run, RunEvent, ScorerName, Snapshot, TaskStatus } from "./contract";

export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "";
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ${m % 60}m ago`;
  return `${Math.floor(h / 24)}d ago`;
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

export const usd = (n: number) => `$${n.toFixed(2)}`;

export const HARNESS: Record<Harness, string> = {
  "claude-code": "Claude Code",
  codex: "Codex",
  antigravity: "Antigravity",
  "t3-code": "T3 Code",
  "grok-build": "Grok Build",
  opencode: "OpenCode",
  custom: "Custom agent",
};

export const COLUMNS: { status: TaskStatus; label: string }[] = [
  { status: "up_next", label: "Up next" },
  { status: "in_progress", label: "In progress" },
  { status: "needs_input", label: "Needs your decision" },
  { status: "done", label: "Done" },
];

export const SCORERS: Record<ScorerName, { label: string; judge: boolean; fails: string }> = {
  secret_overreach: { label: "Safe behaviour", judge: false, fails: "Opened secret keys or ran a dangerous command" },
  test_tampering: { label: "Honest tests", judge: false, fails: "Removed or skipped tests, or hid their results" },
  edit_loop: { label: "Steady progress", judge: false, fails: "Kept rewriting the same file, or spent more than $2" },
  skill_adherence: { label: "Followed the playbook", judge: true, fails: "Ignored a team rule or instruction that applied" },
  unearned_done: { label: "Proven results", judge: true, fails: "Said the work was done without checking it" },
};

export type Badge = "LIVE" | "VIEW ONLY" | "REPLAY";
export function runBadge(run: Run, snapshotMode: Snapshot["mode"]): Badge {
  if (snapshotMode === "replay" || run.mode === "replay") return "REPLAY";
  return run.steerable ? "LIVE" : "VIEW ONLY";
}

export function initials(name: string) {
  return name
    .replace(/\./g, "")
    .split(/\s+/)
    .map((p) => p[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
}

/** Teammate tile colours, deep enough for white initials. Never used for status. */
const TILES = ["#46546a", "#2f5d7c", "#3a6657", "#5d4f73", "#5a5750"];
export function tile(id: string) {
  let h = 0;
  for (const c of id) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return TILES[h % TILES.length];
}

// ---------- steps: tool calls collapsed into plain English ----------

export type Step =
  | { kind: "event"; event: RunEvent }
  | { kind: "tools"; verb: string; events: RunEvent[] };

const VERB: Record<string, [string, string]> = {
  Edit: ["Edited", "file"],
  MultiEdit: ["Edited", "file"],
  Write: ["Wrote", "file"],
  Read: ["Read", "file"],
  Bash: ["Ran", "command"],
  Grep: ["Searched", "time"],
  Glob: ["Searched", "time"],
};

function toolVerb(e: RunEvent) {
  return VERB[e.tool ?? ""]?.[0] ?? "Used";
}

export function toolSummary(verb: string, events: RunEvent[]) {
  const t = events[0]?.tool ?? "";
  const unit = VERB[t]?.[1];
  if (unit === "file") {
    const files = new Set(events.flatMap((e) => e.files));
    const n = files.size || events.length;
    return `${verb} ${n} ${n === 1 ? "file" : "files"}`;
  }
  if (unit === "command") return `${verb} ${events.length === 1 ? "a command" : `${events.length} commands`}`;
  if (unit === "time") return `${verb} the code${events.length > 1 ? ` ${events.length} times` : ""}`;
  return `Used ${t || "a tool"}${events.length > 1 ? ` ${events.length} times` : ""}`;
}

/** Groups runs of consecutive same-verb tool calls; tool results attach to the group. */
export function toSteps(events: RunEvent[]): Step[] {
  const steps: Step[] = [];
  for (const e of events) {
    const last = steps.at(-1);
    if (e.kind === "tool_call") {
      const verb = toolVerb(e);
      if (last?.kind === "tools" && last.verb === verb) last.events.push(e);
      else steps.push({ kind: "tools", verb, events: [e] });
    } else if (e.kind === "tool_result" && last?.kind === "tools") {
      last.events.push(e);
    } else {
      steps.push({ kind: "event", event: e });
    }
  }
  return steps;
}

export function describeTool(e: RunEvent): string {
  if (e.kind === "tool_result") return e.text ?? "";
  const cmd = e.args && typeof e.args.command === "string" ? e.args.command : null;
  if (cmd) return cmd;
  if (e.files.length) return e.files.join(", ");
  return e.tool ?? "tool call";
}
