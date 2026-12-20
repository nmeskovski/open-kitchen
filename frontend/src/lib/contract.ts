// Mirror of backend/app/schemas.py (the contract, owned by Nikola).
// Hand-written only until the server is reachable. Then run
//   pnpm dlx openapi-typescript $NEXT_PUBLIC_API_URL/openapi.json -o src/lib/api.d.ts
// and replace each type below with `components["schemas"]["<Name>"]`.

export type Id = string;
export type IsoDate = string;

export type Harness =
  | "claude-code"
  | "codex"
  | "antigravity"
  | "t3-code"
  | "grok-build"
  | "opencode"
  | "custom";

export type RunMode = "live_bridge" | "backfill" | "replay";
export type RunStatus = "running" | "needs_input" | "done" | "failed";
export type TaskStatus = "up_next" | "in_progress" | "needs_input" | "done";

export interface Teammate {
  id: Id;
  name: string;
  role: string;
  online: boolean;
  last_seen: IsoDate | null;
}

export interface Artifact {
  kind: "pr" | "plan" | "diff" | "test_run" | "file";
  label: string;
  url: string | null;
}

export interface Task {
  id: Id;
  title: string;
  description: string;
  assignee_id: Id | null;
  run_id: Id | null;
  status: TaskStatus;
  artifacts: Artifact[];
  created_at: IsoDate;
  updated_at: IsoDate;
}

export interface Run {
  id: Id;
  teammate_id: Id;
  harness: Harness;
  model: string | null;
  mode: RunMode;
  steerable: boolean;
  task_id: Id | null;
  title: string;
  summary: string | null;
  status: RunStatus;
  repo: string | null;
  branch: string | null;
  started_at: IsoDate;
  ended_at: IsoDate | null;
  cost_usd: number;
  tokens_in: number;
  tokens_out: number;
}

export type EventKind =
  | "prompt"
  | "assistant"
  | "tool_call"
  | "tool_result"
  | "question"
  | "answer"
  | "follow_up"
  | "blocked"
  | "artifact"
  | "error"
  | "done";

export interface RunEvent {
  id: Id;
  run_id: Id;
  seq: number;
  ts: IsoDate;
  kind: EventKind;
  text: string | null;
  tool: string | null;
  args: Record<string, unknown> | null;
  files: string[];
  cost_usd: number;
}

export interface Question {
  id: Id;
  run_id: Id;
  task_id: Id | null;
  prompt: string;
  options: string[];
  status: "open" | "answered";
  answer: string | null;
  answered_by: Id | null;
  created_at: IsoDate;
  answered_at: IsoDate | null;
}

export interface NoteAnchor {
  kind: "task" | "run_step" | "diff_line";
  task_id: Id | null;
  run_id: Id | null;
  event_id: Id | null;
  file: string | null;
  line: number | null;
  pr_url: string | null;
}

export interface StickyNote {
  id: Id;
  author_id: Id;
  for_teammate_id: Id;
  anchor: NoteAnchor;
  body: string;
  created_at: IsoDate;
  seen_at: IsoDate | null;
}

export interface Evidence {
  event_id: Id;
  excerpt: string;
}

export type ScorerName =
  | "secret_overreach"
  | "test_tampering"
  | "edit_loop"
  | "skill_adherence"
  | "unearned_done";

export interface ScoreResult {
  id: Id;
  run_id: Id;
  scorer: ScorerName;
  kind: "deterministic" | "llm_judge";
  passed: boolean;
  score: number;
  classification: string;
  evidence: Evidence[];
  cost_usd: number;
}

export interface Cluster {
  id: Id;
  scorer: string;
  title: string;
  run_ids: Id[];
  teammate_ids: Id[];
  wasted_usd: number;
}

export interface Proposal {
  id: Id;
  cluster_id: Id;
  title: string;
  problem: string;
  solution: string;
  kind: "agent_md" | "skill" | "guardrail";
  target_file: string;
  unified_diff: string;
  branch: string | null;
  pr_number: number | null;
  pr_url: string | null;
  status: "drafting" | "needs_review" | "applied" | "rejected" | "failed";
  grok_cost_usd: number;
  created_at: IsoDate;
}

export interface Snapshot {
  mode: "live" | "replay";
  teammates: Teammate[];
  tasks: Task[];
  runs: Run[];
  questions: Question[];
  notes: StickyNote[];
  scores: ScoreResult[];
  clusters: Cluster[];
  proposals: Proposal[];
  grok_spend_usd: number;
}

export type WsType =
  | "snapshot"
  | "presence"
  | "task"
  | "run"
  | "event"
  | "question"
  | "note"
  | "score"
  | "cluster"
  | "proposal"
  | "spend";

export interface WsMessage {
  type: WsType;
  data: Record<string, unknown>;
}

export interface FactoryFile {
  path: string;
  content: string;
  github_url: string;
}

export type NewNote = Omit<StickyNote, "id" | "created_at" | "seen_at">;
