"use client";

// The selected project is local to this browser. The default project shows all the
// team's work, unfiltered. Any other project shows only tasks created while it was
// selected in this browser, plus the runs and records that belong to those tasks.

import { useSyncExternalStore } from "react";
import type { RunEvent, Snapshot } from "./contract";

export type ProjectIcon = "team" | "folder";
export type Project = { id: string; name: string; icon: ProjectIcon };

export const DEFAULT_PROJECT: Project = {
  id: "all-work",
  name: "All work",
  icon: "team",
};

export const SEED_PROJECTS: Project[] = [DEFAULT_PROJECT];
const SEED_IDS = new Set(SEED_PROJECTS.map((p) => p.id));

// New key names on purpose: values saved under the older "factory.project*" keys are never read.
const PROJECTS_KEY = "imploa-factory:projects.v3";
const SELECTED_KEY = "imploa-factory:project.v3";
const TASKS_KEY = "imploa-factory:project-tasks.v3";

/** Task id to project id. */
export type TaskProjects = Record<string, string>;
const NO_TASKS: TaskProjects = {};

// Cached so useSyncExternalStore gets the same reference until something changes.
let projectsCache: Project[] | null = null;
let selectedCache: string | null = null;
let tasksCache: TaskProjects | null = null;
const listeners = new Set<() => void>();

function load(key: string): unknown {
  try {
    return JSON.parse(localStorage.getItem(key) ?? "null");
  } catch {
    return null;
  }
}

function save(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage blocked: keep it for this page only */
  }
}

function readProjects(): Project[] {
  if (projectsCache) return projectsCache;
  const stored = load(PROJECTS_KEY);
  const extra = (Array.isArray(stored) ? stored : []).flatMap((item: unknown): Project[] => {
    const row = (item ?? {}) as Partial<Project>;
    if (typeof row.id !== "string" || typeof row.name !== "string" || SEED_IDS.has(row.id)) return [];
    return [{ id: row.id, name: row.name, icon: "folder" }];
  });
  return (projectsCache = [...SEED_PROJECTS, ...extra]);
}

function readSelected(): string {
  if (selectedCache) return selectedCache;
  const stored = load(SELECTED_KEY);
  return (selectedCache = readProjects().find((p) => p.id === stored)?.id ?? DEFAULT_PROJECT.id);
}

function readTasks(): TaskProjects {
  if (tasksCache) return tasksCache;
  const stored = load(TASKS_KEY);
  const valid = stored && typeof stored === "object" && !Array.isArray(stored);
  return (tasksCache = valid ? (stored as TaskProjects) : NO_TASKS);
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
const notify = () => listeners.forEach((l) => l());

export function useProjects() {
  const projects = useSyncExternalStore(subscribe, readProjects, () => SEED_PROJECTS);
  const selectedId = useSyncExternalStore(subscribe, readSelected, () => DEFAULT_PROJECT.id);
  const taskProjects = useSyncExternalStore(subscribe, readTasks, () => NO_TASKS);
  const selected = projects.find((p) => p.id === selectedId) ?? DEFAULT_PROJECT;
  return { projects, selectedId: selected.id, selected, taskProjects };
}

export function selectProject(id: string) {
  if (!readProjects().some((p) => p.id === id)) return;
  selectedCache = id;
  save(SELECTED_KEY, id);
  notify();
}

export function addProject(name: string) {
  const trimmed = name.trim();
  if (!trimmed) return;
  const project: Project = { id: `project-${Date.now().toString(36)}`, name: trimmed, icon: "folder" };
  projectsCache = [...readProjects(), project];
  save(
    PROJECTS_KEY,
    projectsCache.filter((p) => !SEED_IDS.has(p.id)),
  );
  selectProject(project.id);
}

/** File a new task under a project. The default project shows every task, so it needs no entry. */
export function assignTask(taskId: string, projectId: string) {
  if (projectId === DEFAULT_PROJECT.id) return;
  tasksCache = { ...readTasks(), [taskId]: projectId };
  save(TASKS_KEY, tasksCache);
  notify();
}

/** The snapshot as one project sees it. Teammates always stay; Grok spend counts only that project's records. */
export function filterSnapshot(snapshot: Snapshot | null, projectId: string, taskProjects: TaskProjects): Snapshot | null {
  if (!snapshot || projectId === DEFAULT_PROJECT.id) return snapshot;
  const tasks = snapshot.tasks.filter((t) => taskProjects[t.id] === projectId);
  const taskIds = new Set(tasks.map((t) => t.id));
  const taskRunIds = new Set(tasks.map((t) => t.run_id));
  const runs = snapshot.runs.filter((r) => taskRunIds.has(r.id) || (r.task_id !== null && taskIds.has(r.task_id)));
  const runIds = new Set(runs.map((r) => r.id));
  const clusters = snapshot.clusters.filter((c) => c.run_ids.some((id) => runIds.has(id)));
  const clusterIds = new Set(clusters.map((c) => c.id));
  const scores = snapshot.scores.filter((s) => runIds.has(s.run_id));
  const proposals = snapshot.proposals.filter((p) => clusterIds.has(p.cluster_id));
  return {
    ...snapshot,
    tasks,
    runs,
    questions: snapshot.questions.filter((q) => runIds.has(q.run_id)),
    notes: snapshot.notes.filter(
      (n) => (n.anchor.run_id !== null && runIds.has(n.anchor.run_id)) || (n.anchor.task_id !== null && taskIds.has(n.anchor.task_id)),
    ),
    scores,
    clusters,
    proposals,
    grok_spend_usd: scores.reduce((sum, s) => sum + s.cost_usd, 0) + proposals.reduce((sum, p) => sum + p.grok_cost_usd, 0),
  };
}

/** Events for the runs in an already filtered snapshot. */
export function filterEvents(events: Record<string, RunEvent[]>, visible: Snapshot | null, projectId: string) {
  if (!visible || projectId === DEFAULT_PROJECT.id) return events;
  return Object.fromEntries(visible.runs.flatMap((r) => (events[r.id] ? [[r.id, events[r.id]]] : [])));
}
