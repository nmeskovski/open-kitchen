"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { ArrowRight, Check, ExternalLink, GitPullRequest, ShieldCheck, Sparkles } from "lucide-react";
import { DiffView } from "@/components/DiffView";
import { Avatar, Empty, PageHead, Skeleton, Spinner } from "@/components/ui";
import type { Proposal } from "@/lib/contract";
import { ago, usd } from "@/lib/format";
import { useFactory, useNow } from "@/lib/useFactory";

const TABS = ["Needs your approval", "Merged", "All"] as const;
type Tab = (typeof TABS)[number];

const KIND: Record<Proposal["kind"], string> = { agent_md: "Agent instructions", skill: "Skill", guardrail: "Safety rule" };

export default function SelfImprovementPage() {
  const { snapshot, runOptimizer } = useFactory();
  const [tab, setTab] = useState<Tab>("Needs your approval");
  const [starting, setStarting] = useState(false);
  const busy = useRef(false);
  if (!snapshot) return null;

  const ps = [...snapshot.proposals].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const drafting = ps.some((p) => p.status === "drafting");
  const count = (s: Proposal["status"]) => ps.filter((p) => p.status === s).length;
  const shown = ps.filter((p) =>
    tab === "All" ? true : tab === "Merged" ? p.status === "applied" : p.status !== "applied" && p.status !== "rejected",
  );
  const spent = ps.reduce((a, p) => a + (Number.isFinite(p.grok_cost_usd) ? p.grok_cost_usd : 0), 0);
  const running = drafting || starting;
  const start = async () => {
    if (busy.current) return;
    busy.current = true;
    setStarting(true);
    setTab("Needs your approval");
    try {
      await runOptimizer();
    } finally {
      busy.current = false;
      setStarting(false);
    }
  };

  return (
    <>
      <PageHead title="Auto-Fixes" sub="Grok studies a recurring problem and proposes a fix. Nothing is merged until a person approves it.">
        <button className="btn btn-primary" disabled={running} onClick={start}>
          {running ? <Spinner /> : <Sparkles size={17} />}
          {running ? "Grok is working…" : "Ask Grok for a fix"}
        </button>
      </PageHead>

      <div className="flex flex-col gap-6 p-7 max-lg:gap-5 max-lg:p-4">
        <ol className="flex flex-wrap items-center gap-x-3 gap-y-2 text-[15px] font-medium text-ink-2" aria-label="How a fix happens">
          {["What went wrong", "Grok's proposed fix", "A person approves and merges"].map((step, i) => (
            <li key={step} className="flex items-center gap-3">
              {i > 0 && <ArrowRight size={16} className="text-ink-3" aria-hidden />}
              <span>
                <span className="mr-1.5 text-ink-3 tabular-nums">{i + 1}</span>
                {step}
              </span>
            </li>
          ))}
        </ol>

        <div className="grid grid-cols-4 gap-3 max-lg:grid-cols-2">
          <Stat label="Waiting for approval" value={count("needs_review")} tone="decide" />
          <Stat label="Merged" value={count("applied")} tone="green" />
          <Stat label="Turned down or failed" value={count("rejected") + count("failed")} />
          <Stat label="Spent on Grok fixes" value={usd(spent)} />
        </div>

        <div className="flex gap-1 max-md:flex-wrap">
          {TABS.map((t) => (
            <button key={t} type="button" aria-pressed={tab === t} className={`pill ${tab === t ? "pill-active" : ""}`} onClick={() => setTab(t)}>
              {t}
            </button>
          ))}
        </div>

        {starting && !drafting && <Drafting />}
        {starting && !drafting ? null : shown.length === 0 ? (
          <div className="card">
            <Empty
              title={tab === "Merged" ? "No fixes merged yet" : tab === "All" ? "No fixes yet" : "Nothing needs your approval"}
              hint="When Quality Checks finds a recurring problem, ask Grok for a fix."
              icon={<Sparkles size={28} />}
            />
          </div>
        ) : (
          shown.map((p) => (p.status === "drafting" ? <Drafting key={p.id} /> : <ProposalCard key={p.id} p={p} />))
        )}
      </div>
    </>
  );
}

function Stat({ label, value, tone }: { label: string; value: number | string; tone?: "green" | "decide" }) {
  return (
    <div className="card px-5 py-4">
      <p className="text-[15px] text-ink-3">{label}</p>
      <p className={`text-3xl font-bold tracking-tight tabular-nums ${value && tone === "green" ? "text-green" : value && tone === "decide" ? "text-decide" : ""}`}>{value}</p>
    </div>
  );
}

function Drafting() {
  return (
    <div className="card rise flex flex-col gap-4 border-blue-line p-6 max-md:p-4" role="status" aria-live="polite">
      <div className="flex items-center gap-3 text-lg font-semibold">
        <Spinner size={22} /> Grok is reading the failed sessions and the current playbook…
      </div>
      <p className="-mt-2 text-[15px] text-ink-3">It drafts a fix and opens a pull request on GitHub for you to review.</p>
      <div className="grid grid-cols-2 gap-6 max-sm:grid-cols-1 max-sm:gap-3">
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
      <Skeleton className="h-32" />
    </div>
  );
}

function ProposalCard({ p }: { p: Proposal }) {
  const { snapshot, events, applyProposal } = useFactory();
  const now = useNow();
  const [applying, setApplying] = useState(false);
  const busy = useRef(false);
  const apply = async () => {
    if (busy.current) return;
    busy.current = true;
    setApplying(true);
    try {
      await applyProposal(p.id);
    } finally {
      busy.current = false;
      setApplying(false);
    }
  };
  const cluster = snapshot?.clusters.find((c) => c.id === p.cluster_id);
  const notes = snapshot?.notes.filter((n) => n.anchor.kind === "diff_line" && n.anchor.pr_url === p.pr_url) ?? [];
  const firstOwner = cluster?.teammate_ids[0] ?? null;
  const prevented =
    p.status === "applied" && p.kind === "guardrail"
      ? (snapshot?.runs ?? []).filter((r) => (events[r.id] ?? []).some((e) => e.kind === "blocked" && e.ts >= p.created_at))
      : [];

  return (
    <article className="card rise overflow-hidden">
      <header className="flex flex-wrap items-center gap-3 border-b border-line px-6 py-4 max-md:px-4">
        <div className="min-w-0 flex-1 max-md:basis-full">
          <h2 className="text-xl font-semibold">{p.status === "failed" && !p.unified_diff ? "Grok couldn't finish a fix" : p.title}</h2>
          <p className="text-[15px] text-ink-3 tabular-nums">
            Changes: {KIND[p.kind]} · <span className="font-mono">{p.target_file}</span> · {ago(p.created_at, now)} · Grok cost {usd(p.grok_cost_usd)}
          </p>
        </div>
        {p.status === "applied" ? (
          <span className="badge badge-green h-10 px-4 text-base font-semibold" role="status">
            <Check size={18} /> Approved and merged
          </span>
        ) : p.status === "failed" ? (
          <>
            <span className="badge badge-red h-9 px-3.5">{p.unified_diff ? "Pull request not opened" : "No fix produced"}</span>
            {p.unified_diff && (
              <button className="btn" disabled={applying} onClick={apply}>
                {applying && <Spinner />} {applying ? "Opening pull request…" : "Try opening it again"}
              </button>
            )}
          </>
        ) : p.status === "rejected" ? (
          <span className="badge h-9 px-3.5">Turned down</span>
        ) : (
          <button className="btn btn-primary h-11 px-5 text-base max-md:w-full" disabled={applying || p.pr_number === null || snapshot?.mode === "replay"} onClick={apply}>
            {applying ? <Spinner /> : <Check size={18} />}{" "}
            {applying ? "Merging fix…" : p.pr_number === null ? "No pull request to merge yet" : "Approve & Merge Fix"}
          </button>
        )}
      </header>

      <div className="grid grid-cols-2 divide-x divide-line border-b border-line max-lg:grid-cols-1 max-lg:divide-x-0 max-lg:divide-y">
        <div className="px-6 py-5 max-md:px-4">
          <h3 className="mb-2 font-semibold text-red">What went wrong</h3>
          <p className="text-lg leading-relaxed break-words">{p.problem}</p>
        </div>
        <div className="px-6 py-5 max-md:px-4">
          <h3 className="mb-2 font-semibold text-blue">Grok&apos;s proposed fix</h3>
          <p className="text-lg leading-relaxed break-words whitespace-pre-line">{p.solution || "No fix was produced."}</p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-canvas px-6 py-3 max-md:px-4">
        {cluster && (
          <>
            <span className="badge badge-red tabular-nums">
              {cluster.run_ids.length} failed {cluster.run_ids.length === 1 ? "session" : "sessions"} · {usd(cluster.wasted_usd)} spent on them
            </span>
            {cluster.run_ids.map((id) => {
              const r = snapshot?.runs.find((x) => x.id === id);
              const t = snapshot?.teammates.find((x) => x.id === r?.teammate_id);
              return (
                <Link key={id} href={`/runs/detail?id=${encodeURIComponent(id)}`} className="badge bg-card pl-1 hover:bg-hover max-lg:h-11 max-lg:pl-1.5" title={r?.title}>
                  <Avatar teammate={t} size={22} /> {t?.name ?? "Session"}
                </Link>
              );
            })}
          </>
        )}
        <span className="flex-1" />
        {p.pr_url && (
          <a href={p.pr_url} target="_blank" rel="noreferrer" className="btn border-ink font-semibold max-md:w-full">
            <GitPullRequest size={17} /> {p.pr_number ? `Review pull request #${p.pr_number}` : "Review pull request"} <ExternalLink size={15} />
          </a>
        )}
      </div>

      <div className="flex flex-col gap-3 px-6 py-5 max-md:px-4">
        {p.status === "needs_review" && (
          <p className="text-[15px] text-ink-3">
            {snapshot?.mode === "replay"
              ? "You're watching a recording, so this fix can't be merged from here."
              : "Approving merges the pull request on GitHub and updates the playbook. Nothing changes before that."}
          </p>
        )}
        {p.unified_diff ? (
          <DiffView diff={p.unified_diff} file={p.target_file} prUrl={p.pr_url} notes={notes} defaultFor={firstOwner} />
        ) : (
          <p className="text-[15px] text-ink-3">There is no change to show.</p>
        )}
        {prevented.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-green-line bg-green-bg px-4 py-3 text-green">
            <ShieldCheck size={18} />
            <span className="font-semibold">Blocked a risky action in {prevented.length} {prevented.length === 1 ? "session" : "sessions"} since this fix was proposed</span>
            {prevented.map((r) => (
              <Link key={r.id} href={`/runs/detail?id=${encodeURIComponent(r.id)}`} className="underline">
                {r.title}
              </Link>
            ))}
          </div>
        )}
      </div>
    </article>
  );
}
