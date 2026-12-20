"use client";

// The one client store. Holds the Snapshot from /ws, applies every WsMessage upsert
// by id, and exposes the REST actions from SPEC.md section 5. Live by default:
// without NEXT_PUBLIC_API_URL it talks to the server that served the board
// (scripts/start.sh), or to port 8000 on the same host from `next dev` on :3000.
// Dev fixtures run only when NEXT_PUBLIC_API_URL=fixtures, so a demo build never
// silently shows sample data.

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import type {
  FactoryFile,
  NewNote,
  Proposal,
  Question,
  RunEvent,
  Snapshot,
  StickyNote,
  Task,
  TaskStatus,
  WsMessage,
} from "./contract";
import { afterAnswer, afterDeleteRule, draftedFix, fixtureEvents, fixtureFactory, fixtureSnapshot, type Script } from "./fixtures";
import { assignTask, DEFAULT_PROJECT, filterEvents, filterSnapshot, selectProject, useProjects } from "./projects";

const RAW_API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "").trim().replace(/\/$/, "");
export const USING_FIXTURES = RAW_API_URL === "fixtures";

/** The server's base URL: the explicit one, else the board's own origin (port 8000 from `next dev`). Browser only. */
export function apiUrl(): string {
  if (USING_FIXTURES) return "";
  if (RAW_API_URL) return RAW_API_URL;
  if (typeof window === "undefined") return "";
  const { protocol, hostname, port, origin } = window.location;
  return port === "3000" ? `${protocol}//${hostname}:8000` : origin;
}
/** Who a visitor of the sample data acts as until they pick someone else. */
const SAMPLE_ME = "nikola";
const TEAMMATE_STORAGE_KEY = "imploa-factory:teammate";

function readStoredTeammate(): string | null {
  if (typeof window === "undefined") return null;
  try {
    const v = window.localStorage.getItem(TEAMMATE_STORAGE_KEY);
    return v && v.trim() ? v.trim() : null;
  } catch {
    return null;
  }
}

function writeStoredTeammate(id: string | null) {
  if (typeof window === "undefined") return;
  try {
    if (id) window.localStorage.setItem(TEAMMATE_STORAGE_KEY, id);
    else window.localStorage.removeItem(TEAMMATE_STORAGE_KEY);
  } catch {
    /* ignore storage errors */
  }
}

export type Connection = "fixtures" | "connecting" | "live" | "disconnected";

interface State {
  snapshot: Snapshot | null;
  snapshotVersion: number;
  events: Record<string, RunEvent[]>;
}

type Action =
  | { type: "snapshot"; snapshot: Snapshot }
  | { type: "upsert"; msg: WsMessage; onlyIfNew?: boolean }
  | { type: "events"; events: RunEvent[] };

const LISTS = {
  task: "tasks",
  run: "runs",
  question: "questions",
  note: "notes",
  score: "scores",
  cluster: "clusters",
  proposal: "proposals",
  presence: "teammates",
} as const;

function upsertById<T extends { id: string }>(list: T[], item: T): T[] {
  const i = list.findIndex((x) => x.id === item.id);
  if (i === -1) return [...list, item];
  const next = list.slice();
  next[i] = item;
  return next;
}

function addEvents(map: Record<string, RunEvent[]>, incoming: RunEvent[]) {
  const next = { ...map };
  for (const e of incoming) {
    const list = next[e.run_id] ?? [];
    if (list.some((x) => x.seq === e.seq)) continue; // idempotent on (run_id, seq)
    next[e.run_id] = [...list, e].sort((a, b) => a.seq - b.seq);
  }
  return next;
}

function reducer(state: State, action: Action): State {
  switch (action.type) {
    case "snapshot":
      return { snapshot: action.snapshot, snapshotVersion: state.snapshotVersion + 1, events: {} };
    case "events":
      return { ...state, events: addEvents(state.events, action.events) };
    case "upsert": {
      const { msg } = action;
      if (msg.type === "snapshot") {
        // The server may have restarted with other state, so steps load again after each snapshot.
        return {
          snapshot: msg.data as unknown as Snapshot,
          snapshotVersion: state.snapshotVersion + 1,
          events: {},
        };
      }
      if (msg.type === "event") return { ...state, events: addEvents(state.events, [msg.data as unknown as RunEvent]) };
      if (!state.snapshot) return state;
      if (msg.type === "spend") {
        const usd = Number(msg.data.grok_spend_usd ?? msg.data.usd ?? state.snapshot.grok_spend_usd);
        return { ...state, snapshot: { ...state.snapshot, grok_spend_usd: usd } };
      }
      const key = LISTS[msg.type];
      const list = state.snapshot[key] as { id: string }[];
      if (action.onlyIfNew && list.some((x) => x.id === msg.data.id)) return state;
      return {
        ...state,
        snapshot: { ...state.snapshot, [key]: upsertById(list, msg.data as unknown as { id: string }) },
      };
    }
  }
}

const noop = () => () => {};
/** False during server render, true in the browser. */
export function useIsClient() {
  return useSyncExternalStore(
    noop,
    () => true,
    () => false,
  );
}

// ---------- toasts ----------

export interface Toast {
  id: number;
  text: string;
  tone: "info" | "error";
}

// ---------- context ----------

interface FactoryApi {
  snapshot: Snapshot | null;
  snapshotVersion: number;
  events: Record<string, RunEvent[]>;
  connection: Connection;
  me: string | null;
  setMe: (id: string | null) => void;
  pickerOpen: boolean;
  setPickerOpen: (open: boolean) => void;
  toasts: Toast[];
  toast: (text: string, tone?: Toast["tone"]) => void;
  createTask: (body: { title: string; description: string; assignee_id: string | null }) => Promise<boolean>;
  patchTask: (id: string, body: { status?: TaskStatus; assignee_id?: string | null }) => Promise<void>;
  answerQuestion: (q: Question, answer: string) => Promise<boolean>;
  followUp: (runId: string, text: string) => Promise<boolean>;
  addNote: (note: Omit<NewNote, "author_id">) => Promise<boolean>;
  seeNote: (id: string) => Promise<void>;
  runOptimizer: () => Promise<void>;
  applyProposal: (id: string) => Promise<void>;
  loadEvents: (runId: string) => void;
  loadFactory: () => Promise<FactoryFile[]>;
}

const Ctx = createContext<FactoryApi | null>(null);

let localId = 0;
const newId = (p: string) => `${p}-${Date.now().toString(36)}-${(localId++).toString(36)}`;
const nowIso = () => new Date().toISOString();

async function errorDetail(res: Response): Promise<string | null> {
  try {
    const data = (await res.json()) as { detail?: unknown };
    if (typeof data?.detail === "string" && data.detail.trim()) return data.detail.trim();
    if (Array.isArray(data?.detail)) {
      const msgs = data.detail
        .map((item) => (item && typeof item === "object" && "msg" in item ? String(item.msg) : ""))
        .filter(Boolean);
      if (msgs.length) return msgs.join("; ");
    }
  } catch {
    /* response wasn't JSON */
  }
  return null;
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(apiUrl() + path, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await errorDetail(res);
    throw new Error(detail ?? `That didn't work (error ${res.status}). Please try again.`);
  }
  return (await res.json()) as T;
}

export function FactoryProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reducer, {
    snapshot: USING_FIXTURES ? fixtureSnapshot : null,
    snapshotVersion: USING_FIXTURES ? 1 : 0,
    events: USING_FIXTURES ? addEvents({}, fixtureEvents) : {},
  });
  const [connection, setConnection] = useState<Connection>(USING_FIXTURES ? "fixtures" : "connecting");
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [me, setMeState] = useState<string | null>(() => {
    const stored = readStoredTeammate();
    if (USING_FIXTURES && stored && !fixtureSnapshot.teammates.some((t) => t.id === stored)) {
      writeStoredTeammate(null);
      return SAMPLE_ME;
    }
    return stored ?? (USING_FIXTURES ? SAMPLE_ME : null);
  });
  const [pickerOpen, setPickerOpen] = useState(false);
  const stateRef = useRef(state);
  const inFlightEventsRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  const setMe = useCallback((id: string | null) => {
    const next = id && id.trim() ? id.trim() : null;
    writeStoredTeammate(next);
    setMeState(next);
  }, []);

  const toast = useCallback((text: string, tone: Toast["tone"] = "info") => {
    const id = ++localId;
    setToasts((t) => [...t, { id, text, tone }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4000);
  }, []);

  const upsert = useCallback((type: WsMessage["type"], data: object, onlyIfNew = false) => {
    dispatch({ type: "upsert", msg: { type, data: data as Record<string, unknown> }, onlyIfNew });
  }, []);

  // ---- WebSocket: snapshot, upserts, presence heartbeats, reconnect ----
  useEffect(() => {
    if (USING_FIXTURES) return;
    let ws: WebSocket | null = null;
    let closed = false;
    let retry = 0;
    let beat: ReturnType<typeof setInterval> | undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const open = () => {
      setConnection((c) => (c === "disconnected" ? c : "connecting")); // keep the banner while retrying
      const query = me ? `?teammate=${encodeURIComponent(me)}` : "";
      ws = new WebSocket(`${apiUrl().replace(/^http/, "ws")}/ws${query}`);
      ws.onopen = () => {
        retry = 0;
        setConnection("live");
        if (me) {
          beat = setInterval(() => {
            if (ws?.readyState === WebSocket.OPEN) {
              ws.send(JSON.stringify({ type: "heartbeat", teammate: me }));
            }
          }, 10_000);
        }
      };
      ws.onmessage = (m) => {
        try {
          const msg = JSON.parse(String(m.data)) as WsMessage;
          if (msg.type === "snapshot" && me) {
            const snap = msg.data as unknown as Snapshot;
            if (!snap.teammates.some((t) => t.id === me)) {
              setMe(null);
            }
          }
          dispatch({ type: "upsert", msg });
        } catch {
          /* ignore a frame that isn't JSON */
        }
      };
      ws.onclose = (ev) => {
        clearInterval(beat);
        if (closed) return;
        // 1008 means the server rejected an unknown ?teammate= id; clear it once instead of looping.
        if (ev.code === 1008 && me) {
          setMe(null);
          return;
        }
        setConnection("disconnected");
        timer = setTimeout(open, Math.min(5000, 500 * 2 ** retry++));
      };
    };
    open();
    return () => {
      closed = true;
      clearInterval(beat);
      clearTimeout(timer);
      ws?.close();
    };
  }, [me, setMe]);

  // Stable so pages can call it from an effect. The Snapshot carries no events,
  // so a browser that joins late or reconnects loads them here.
  const loadEvents = useCallback((runId: string) => {
    if (USING_FIXTURES || !runId) return;
    if (inFlightEventsRef.current.has(runId)) return;
    inFlightEventsRef.current.add(runId);
    call<RunEvent[]>("GET", `/api/runs/${encodeURIComponent(runId)}/events`)
      .then(
        (events) => dispatch({ type: "events", events }),
        () => {},
      )
      .finally(() => {
        inFlightEventsRef.current.delete(runId);
      });
  }, []);

  // After each snapshot, preload events for live and replayed runs so "Prevented" badges
  // show even when the blocked event arrived before this browser connected.
  useEffect(() => {
    if (USING_FIXTURES || state.snapshotVersion === 0) return;
    const snap = stateRef.current.snapshot;
    if (!snap) return;
    const liveIds = snap.runs.filter((r) => r.mode !== "backfill").map((r) => r.id);
    if (liveIds.length === 0) return;

    let cancelled = false;
    const CONCURRENCY = 4;
    let cursor = 0;

    const worker = async () => {
      while (!cancelled && cursor < liveIds.length) {
        const runId = liveIds[cursor++];
        if (inFlightEventsRef.current.has(runId)) continue;
        inFlightEventsRef.current.add(runId);
        try {
          const events = await call<RunEvent[]>("GET", `/api/runs/${encodeURIComponent(runId)}/events`);
          dispatch({ type: "events", events }); // also after a newer snapshot: that pass skipped this run
        } catch {
          /* ignore individual run event load failures */
        } finally {
          inFlightEventsRef.current.delete(runId);
        }
      }
    };

    const count = Math.min(CONCURRENCY, liveIds.length);
    for (let i = 0; i < count; i++) void worker();

    return () => {
      cancelled = true;
    };
  }, [state.snapshotVersion]);

  const loadFactory = useCallback(async () => {
    if (USING_FIXTURES) return fixtureFactory(!!stateRef.current.snapshot?.proposals.some((p) => p.id === "p-delete" && p.status === "applied"));
    const res = await call<{ files: FactoryFile[] }>("GET", "/api/factory");
    return res.files;
  }, []);

  const fail = useCallback(
    (e: unknown) => {
      // fetch rejects with a TypeError when the server can't be reached.
      if (e instanceof TypeError) toast("Can't reach the server. Check the connection and try again.", "error");
      else toast(e instanceof Error ? e.message : String(e), "error");
    },
    [toast],
  );

  // What the screens see. Everything inside this provider keeps reading the full `state`.
  const { selectedId, selected, taskProjects } = useProjects();
  const projectName = selected.name;
  const visible = useMemo(() => filterSnapshot(state.snapshot, selectedId, taskProjects), [state.snapshot, selectedId, taskProjects]);
  const visibleEvents = useMemo(() => filterEvents(state.events, visible, selectedId), [state.events, visible, selectedId]);
  const snapshotVersion = state.snapshotVersion;

  const requireMe = useCallback((): string | null => {
    if (me) return me;
    setPickerOpen(true);
    toast("First choose who you are, at the bottom of the sidebar", "error");
    return null;
  }, [me, toast]);

  const api = useMemo<FactoryApi>(() => {
    const snap = () => stateRef.current.snapshot;

    // ---- Sample data only: what the server and the bridge would broadcast ----
    const addStep = (run_id: string, step: Pick<RunEvent, "kind" | "text"> & Partial<RunEvent>) =>
      upsert("event", {
        id: newId("e"),
        run_id,
        seq: (stateRef.current.events[run_id]?.at(-1)?.seq ?? -1) + 1,
        ts: nowIso(),
        tool: null,
        args: null,
        files: [],
        cost_usd: 0,
        ...step,
      } satisfies RunEvent);
    const play = ({ run_id, steps, end }: Script) => {
      for (const { after, kind, text, command, file } of steps)
        setTimeout(
          () => addStep(run_id, { kind, text, tool: command ? "Bash" : file ? "Edit" : null, args: command ? { command } : null, files: file ? [file] : [] }),
          after,
        );
      setTimeout(() => {
        const run = snap()?.runs.find((r) => r.id === run_id);
        const task = snap()?.tasks.find((t) => t.run_id === run_id);
        if (run) upsert("run", { ...run, status: "done", summary: end.summary, ended_at: nowIso() });
        if (task) upsert("task", { ...task, status: "done", artifacts: end.artifacts, updated_at: nowIso() });
        for (const score of end.scores) upsert("score", score);
      }, end.after);
    };

    // A task created inside another project is filed there, and the creator is told where the team finds it.
    const fileTask = (id: string) => {
      if (selectedId === DEFAULT_PROJECT.id) return;
      assignTask(id, selectedId);
      toast(`Added to ${projectName}. The rest of the team sees it in ${DEFAULT_PROJECT.name}.`);
    };

    return {
      snapshot: visible,
      snapshotVersion,
      events: visibleEvents,
      connection,
      me,
      setMe,
      pickerOpen,
      setPickerOpen,
      toasts,
      toast,

      async createTask(body) {
        if (!USING_FIXTURES)
          return await call<Task>("POST", "/api/tasks", body).then(
            (t) => {
              upsert("task", t, true);
              fileTask(t.id);
              return true;
            },
            (e) => {
              fail(e);
              return false;
            },
          );
        const id = newId("t");
        upsert("task", {
          id,
          ...body,
          run_id: null,
          status: "up_next",
          artifacts: [],
          created_at: nowIso(),
          updated_at: nowIso(),
        } satisfies Task);
        fileTask(id);
        return true;
      },

      async patchTask(id, body) {
        // Show the change at once, so a dropped card doesn't jump back while the server answers.
        const before = snap()?.tasks.find((x) => x.id === id);
        if (before) upsert("task", { ...before, ...body, updated_at: nowIso() });
        if (USING_FIXTURES) return;
        await call<Task>("PATCH", `/api/tasks/${id}`, body).then(
          (t) => upsert("task", t),
          (e) => {
            if (before) upsert("task", before);
            fail(e);
          },
        );
      },

      async answerQuestion(q, answer) {
        const actor = requireMe();
        if (!actor) return false;
        if (!USING_FIXTURES) {
          return await call<Question>("POST", `/api/questions/${q.id}/answer`, { answer, by: actor }).then(
            (x) => {
              upsert("question", x);
              return true;
            },
            (e) => {
              fail(e);
              return false;
            },
          );
        }
        // Fixture mode mimics what the server and bridge would broadcast.
        const s = snap();
        upsert("question", { ...q, status: "answered", answer, answered_by: actor, answered_at: nowIso() });
        const run = s?.runs.find((r) => r.id === q.run_id);
        const task = s?.tasks.find((t) => t.id === q.task_id);
        if (run) upsert("run", { ...run, status: "running" });
        if (task) upsert("task", { ...task, status: "in_progress", updated_at: nowIso() });
        addStep(q.run_id, { kind: "answer", text: answer, args: { by: actor } });
        play(afterAnswer(answer));
        return true;
      },

      async followUp(runId, text) {
        const actor = requireMe();
        if (!actor) return false;
        if (!USING_FIXTURES) {
          return await call("POST", `/api/runs/${runId}/follow_up`, { text, by: actor }).then(
            () => {
              toast("Sent to the agent");
              return true;
            },
            (e) => {
              fail(e);
              return false;
            },
          );
        }
        addStep(runId, { kind: "follow_up", text, args: { by: actor } });
        setTimeout(() => addStep(runId, { kind: "assistant", text: "Thanks, I'll take that into account." }), 1500);
        return true;
      },

      async addNote(note) {
        const actor = requireMe();
        if (!actor) return false;
        const payload: NewNote = { ...note, author_id: actor };
        if (!USING_FIXTURES) {
          return await call<StickyNote>("POST", "/api/notes", payload).then(
            (n) => {
              upsert("note", n);
              return true;
            },
            (e) => {
              fail(e);
              return false;
            },
          );
        }
        upsert("note", { ...payload, id: newId("n"), created_at: nowIso(), seen_at: null } satisfies StickyNote);
        return true;
      },

      async seeNote(id) {
        if (!USING_FIXTURES) return void (await call<StickyNote>("POST", `/api/notes/${id}/seen`).then((n) => upsert("note", n), fail));
        const n = snap()?.notes.find((x) => x.id === id);
        if (n) upsert("note", { ...n, seen_at: nowIso() });
      },

      async runOptimizer() {
        // Grok looks at the whole team's work, so show the result where it can be seen.
        if (selectedId !== DEFAULT_PROJECT.id) {
          selectProject(DEFAULT_PROJECT.id);
          toast(`Switched to ${DEFAULT_PROJECT.name}: Grok checks the whole team's work`);
        }
        if (!USING_FIXTURES) return void (await call<Proposal>("POST", "/api/optimizer/run").then((p) => upsert("proposal", p, true), fail));
        const s = snap();
        const cluster = s?.clusters.find((c) => !s.proposals.some((p) => p.cluster_id === c.id));
        if (!cluster) return toast("Grok has already proposed a fix for every recurring problem");
        const id = newId("p");
        const draft: Proposal = {
          ...draftedFix,
          id,
          title: "Drafting a fix…",
          problem: "",
          solution: "",
          unified_diff: "",
          branch: null,
          pr_number: null,
          pr_url: null,
          status: "drafting",
          grok_cost_usd: 0,
          created_at: nowIso(),
        };
        upsert("proposal", draft);
        setTimeout(() => upsert("proposal", { ...draft, ...draftedFix, branch: `factory/fix-${id}`, status: "needs_review" } satisfies Proposal), 3000);
      },

      async applyProposal(id) {
        if (!USING_FIXTURES) return void (await call<Proposal>("POST", `/api/proposals/${id}/apply`).then((p) => upsert("proposal", p), fail));
        const p = snap()?.proposals.find((x) => x.id === id);
        if (!p) return;
        await new Promise((done) => setTimeout(done, 900));
        upsert("proposal", { ...p, status: "applied" });
        if (p.kind !== "guardrail") return;
        toast("The new safety rule is live. Watch “Clean up old test orders” on the board.");
        play(afterDeleteRule);
      },

      loadEvents,

      loadFactory,
    };
  }, [visible, visibleEvents, snapshotVersion, selectedId, projectName, connection, me, setMe, pickerOpen, toasts, toast, upsert, fail, requireMe, loadEvents, loadFactory]);

  return <Ctx.Provider value={api}>{children}</Ctx.Provider>;
}

export function useFactory() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useFactory must be used inside FactoryProvider");
  return v;
}

/** A clock that ticks every 15 s, for relative times. */
export function useNow(every = 15_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), every);
    return () => clearInterval(t);
  }, [every]);
  return now;
}
