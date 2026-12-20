"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { ArrowRight, ExternalLink, FileCode2, GitBranch, RotateCcw, ShieldCheck } from "lucide-react";
import { Empty, PageHead, Skeleton } from "@/components/ui";
import type { FactoryFile, Harness, Proposal, ScorerName } from "@/lib/contract";
import { parseAgentHead, parseRoles, parseRules, parseScorers, parseStages } from "@/lib/factoryDoc";
import { HARNESS, SCORERS } from "@/lib/format";
import { useFactory } from "@/lib/useFactory";

const STATUS: Record<Proposal["status"], { label: string; cls: string }> = {
  drafting: { label: "Drafting", cls: "" },
  needs_review: { label: "Waiting for approval", cls: "badge-decide" },
  applied: { label: "Merged", cls: "badge-green" },
  rejected: { label: "Turned down", cls: "" },
  failed: { label: "Failed", cls: "badge-red" },
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** A one-colour logo drawn as a mask, so it follows the text colour in both themes. */
function Logo({ name, size = 18 }: { name: "grok" | "github"; size?: number }) {
  const mask = `url(${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/logos/${name}.svg) center / contain no-repeat`;
  return <span aria-hidden className="inline-block shrink-0 bg-ink-2" style={{ width: size, height: size, mask, WebkitMask: mask }} />;
}

function ModelBadge({ model }: { model: string }) {
  return (
    <span className="badge">
      {model.startsWith("grok") && <Logo name="grok" size={15} />}
      {model}
    </span>
  );
}

function Section({ title, sub, aside, children }: { title: string; sub: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="card p-5 max-md:p-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="flex-1 text-lg font-semibold tracking-tight">{title}</h2>
        {aside}
      </div>
      <p className="mt-0.5 text-[15px] text-ink-3">{sub}</p>
      <div className="mt-4">{children}</div>
    </section>
  );
}

function Missing({ children }: { children: ReactNode }) {
  return <p className="rounded-xl border border-dashed border-line-strong px-4 py-5 text-base text-ink-3">{children}</p>;
}

export default function FactoryPage() {
  const { loadFactory, snapshot } = useFactory();
  const [files, setFiles] = useState<FactoryFile[] | null>(null);
  const [error, setError] = useState(false);
  const [path, setPath] = useState<string | null>(null);
  const viewer = useRef<HTMLDivElement>(null);
  const applied = snapshot?.proposals.filter((p) => p.status === "applied").length ?? 0;

  useEffect(() => {
    let live = true;
    loadFactory().then(
      (f) => {
        if (!live) return;
        setFiles(f);
        setError(false);
      },
      () => live && setError(true),
    );
    return () => {
      live = false;
    };
    // Reload when a proposal is applied: the merge changes factory/ on disk.
  }, [loadFactory, applied]);

  const current = files?.find((f) => f.path === path) ?? files?.[0];
  const open = (p: string) => {
    setPath(p);
    viewer.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <>
      <PageHead title="Playbook" sub="How our AI agents should work: the steps, their instructions and the safety rules" />
      <div className="flex flex-col gap-5 p-7 max-lg:gap-4 max-lg:p-4">
        <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-line bg-canvas px-5 py-3.5 max-md:px-4">
          <GitBranch size={19} aria-hidden className="max-md:self-start max-md:mt-0.5" />
          <p className="flex-1 text-base max-md:basis-[calc(100%-2rem)]">
            <b>Every change is reviewed.</b> You can read the playbook here. Changes go through a pull request on GitHub, including the ones
            Grok proposes.
          </p>
          {current && (
            <a href={current.github_url} target="_blank" rel="noreferrer" className="btn btn-sm">
              Open on GitHub <ExternalLink size={14} />
            </a>
          )}
        </div>

        {error ? (
          <div className="card">
            <Empty title="Couldn't load the playbook" hint="The server didn't answer. Check that it is running, then reload this page." />
          </div>
        ) : !files ? (
          <>
            <Skeleton className="h-56" />
            <div className="grid grid-cols-2 gap-5 max-md:grid-cols-1">
              <Skeleton className="h-64" />
              <Skeleton className="h-64" />
            </div>
          </>
        ) : files.length === 0 ? (
          <div className="card">
            <Empty title="The playbook is empty" hint="Agent instructions and safety rules will show here once they are added." />
          </div>
        ) : (
          <>
            <Definition files={files} open={open} />
            <RewriteLoop />
            <div className="mt-2">
              <h2 className="text-lg font-semibold tracking-tight">Playbook files</h2>
              <p className="text-[15px] text-ink-3">The exact text behind everything above.</p>
            </div>
            <div ref={viewer} className="grid scroll-mt-5 grid-cols-[300px_1fr] gap-4 max-lg:grid-cols-1">
              <ul className="card h-fit p-2" aria-label="Playbook files">
                {files.map((f) => (
                  <li key={f.path}>
                    <button
                      onClick={() => setPath(f.path)}
                      aria-current={current?.path === f.path}
                      className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-left font-mono text-[15px] max-lg:min-h-11 ${
                        current?.path === f.path ? "bg-ink text-white" : "hover:bg-hover"
                      }`}
                    >
                      <FileCode2 size={17} className="shrink-0" />
                      <span className="truncate">{f.path.replace(/^factory\//, "")}</span>
                    </button>
                  </li>
                ))}
              </ul>
              {current && (
                <div className="card min-w-0 overflow-hidden">
                  <div className="flex items-center gap-2 border-b border-line bg-canvas px-5 py-3 font-mono text-[15px]">
                    <span className="flex-1">{current.path}</span>
                    <a href={current.github_url} target="_blank" rel="noreferrer" className="icon-btn size-8" aria-label="Open this file on GitHub">
                      <ExternalLink size={15} />
                    </a>
                  </div>
                  <pre tabIndex={0} aria-label={`Contents of ${current.path}`} className="overflow-x-auto p-5 font-mono text-[15px] leading-7 max-md:px-3 max-md:py-4">
                    {current.content.split("\n").map((l, i) => (
                      <div key={i} className="flex">
                        <span className="w-10 shrink-0 pr-4 text-right text-ink-3 tabular-nums select-none">{i + 1}</span>
                        <span>{l || " "}</span>
                      </div>
                    ))}
                  </pre>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </>
  );
}

/** Steps, agents, quality checks and safety rules, all read from the files in factory/. */
function Definition({ files, open }: { files: FactoryFile[]; open: (path: string) => void }) {
  const { snapshot } = useFactory();
  const definition = files.find((f) => f.path === "factory/factory.yaml");
  const guardrails = files.find((f) => f.path === "factory/guardrails.yaml");
  const stages = parseStages(definition?.content ?? "");
  const scorers = parseScorers(definition?.content ?? "");
  const rules = parseRules(guardrails?.content ?? "");
  const roles = parseRoles(definition?.content ?? "").map((role) => {
    const file = files.find((f) => f.path === `factory/${role.agent || `agents/${role.id}/agent.md`}`);
    const head = parseAgentHead(file?.content ?? "");
    return { ...role, file, model: role.model || head.model, harness: HARNESS[head.harness as Harness] ?? head.harness };
  });
  const absent = (what: string) => (definition ? `No ${what} listed in the playbook yet.` : "The main playbook file is missing.");

  return (
    <>
      <Section title="How work moves" sub="Every task should follow these steps, in this order.">
        {stages.length === 0 ? (
          <Missing>{absent("steps")}</Missing>
        ) : (
          <ol className="grid auto-rows-fr gap-x-7 gap-y-3 min-[1200px]:auto-cols-fr min-[1200px]:grid-flow-col">
            {stages.map((stage, i) => (
              <li key={stage.id} className="relative flex flex-col rounded-xl border border-line bg-canvas p-4">
                <div className="flex items-center gap-2.5">
                  <span className="grid size-7 shrink-0 place-items-center rounded-full bg-ink text-[15px] font-semibold text-white tabular-nums">{i + 1}</span>
                  <span className="text-lg font-semibold capitalize">{stage.id}</span>
                </div>
                {stage.goal && <p className="mt-2.5 flex-1 text-base text-ink-2">{stage.goal}</p>}
                {stage.role && (
                  <p className="mt-3 text-[15px] text-ink-3">
                    Done by: <span className="font-medium text-ink-2 capitalize">{stage.role} agent</span>
                  </p>
                )}
                {i < stages.length - 1 && (
                  <ArrowRight size={18} aria-hidden className="absolute top-1/2 -right-[23px] hidden -translate-y-1/2 text-ink-3 min-[1200px]:block" />
                )}
              </li>
            ))}
          </ol>
        )}
      </Section>

      <div className="grid gap-5 min-[1200px]:grid-cols-2">
        <Section title="The agents" sub="Each agent has one job, written instructions and an AI model.">
          {roles.length === 0 ? (
            <Missing>{absent("agents")}</Missing>
          ) : (
            <ul className="divide-y divide-line">
              {roles.map(({ file, ...role }) => (
                <li key={role.id} className="flex flex-wrap items-center gap-2 py-3 first:pt-0 last:pb-0">
                  <div className="min-w-0 flex-1 max-md:basis-full">
                    <p className="text-base font-semibold capitalize">{role.id}</p>
                    {file ? (
                      <button onClick={() => open(file.path)} className="text-[15px] text-ink-3 underline underline-offset-4 hover:text-ink max-lg:min-h-11">
                        Read its instructions
                      </button>
                    ) : (
                      <p className="text-[15px] text-ink-3">Instructions not found</p>
                    )}
                  </div>
                  {role.harness && <span className="badge">{role.harness}</span>}
                  {role.model ? <ModelBadge model={role.model} /> : <span className="text-[15px] text-ink-3">No AI model set</span>}
                </li>
              ))}
            </ul>
          )}
        </Section>

        <Section title="Quality checks" sub="What we look for in finished work. Some are fixed code rules, some are reviewed by Grok.">
          {scorers.length === 0 ? (
            <Missing>{absent("quality checks")}</Missing>
          ) : (
            <ul className="divide-y divide-line">
              {scorers.map((scorer) => {
                const known = SCORERS[scorer.id as ScorerName];
                const scores = snapshot?.scores.filter((s) => s.scorer === scorer.id) ?? [];
                const failed = scores.filter((s) => !s.passed).length;
                return (
                  <li key={scorer.id} className="flex items-center gap-2 py-3 first:pt-0 last:pb-0 max-md:flex-wrap">
                    <div className="min-w-0 flex-1 max-md:basis-full">
                      <p className="text-base font-semibold">{known?.label ?? scorer.id}</p>
                      {known && <p className="text-[15px] text-ink-3">{known.fails}</p>}
                    </div>
                    {scores.length > 0 && (
                      <span className={`badge tabular-nums ${failed ? "badge-red" : "badge-green"}`}>
                        {failed ? `${failed} of ${scores.length} failed` : `${scores.length} passed`}
                      </span>
                    )}
                    {scorer.model ? <ModelBadge model={scorer.model} /> : <span className="badge">{scorer.kind === "deterministic" ? "Code check" : "AI review"}</span>}
                  </li>
                );
              })}
            </ul>
          )}
        </Section>
      </div>

      <Section title="Safety rules" sub="In Claude Code sessions connected to this board, these rules are checked before each action. A match blocks it.">
        {rules.length === 0 ? (
          <Missing>{guardrails ? "No safety rules yet." : "The safety rules file is missing."}</Missing>
        ) : (
          <ul className="grid gap-3 min-[1200px]:grid-cols-3">
            {rules.map((rule) => (
              <li key={rule.id} className="flex min-w-0 flex-col gap-2 rounded-xl border border-line bg-canvas p-4">
                <div className="flex items-center gap-2">
                  <ShieldCheck size={18} className="shrink-0 text-green" />
                  <span className="min-w-0 flex-1 text-base font-semibold break-words first-letter:uppercase">{rule.id.replace(/[-_]/g, " ")}</span>
                </div>
                {rule.message && <p className="flex-1 text-base text-ink-2">{rule.message}</p>}
                {rule.pattern && (
                  <p className="text-[15px] text-ink-3">
                    Blocks{rule.tool === "Bash" ? " commands matching" : rule.tool ? ` ${rule.tool} actions matching` : " anything matching"}{" "}
                    <code className="rounded-md bg-hover px-1.5 py-0.5 font-mono break-all text-ink-2">{rule.pattern}</code>
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  );
}

/** How Grok changes the files above, with the live counts and the latest proposals. */
function RewriteLoop() {
  const { snapshot } = useFactory();
  const proposals = [...(snapshot?.proposals ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const count = (status: Proposal["status"]) => proposals.filter((p) => p.status === status).length;
  const steps = [
    {
      icon: <Logo name="grok" size={22} />,
      title: "Grok studies what went wrong",
      text: "It reads sessions that failed the same check, and this playbook.",
      live: snapshot && plural(new Set(snapshot.scores.filter((s) => !s.passed).map((s) => s.scorer)).size, "check") + " with failures",
    },
    {
      icon: <Logo name="github" size={22} />,
      title: "Grok proposes a fix",
      text: "A change to one playbook file, opened as a pull request on GitHub.",
      live: snapshot && `${plural(proposals.filter((p) => p.pr_url).length, "pull request")} opened`,
    },
    {
      icon: <ShieldCheck size={22} className="text-ink-2" />,
      title: "A person decides",
      text: "Nothing changes until someone on the team approves it.",
      live: snapshot && `${count("needs_review")} waiting for approval`,
    },
    {
      icon: <FileCode2 size={22} className="text-ink-2" />,
      title: "The playbook is updated",
      text: "Approving merges the fix and updates the files on this page.",
      live: snapshot && `${count("applied")} merged`,
    },
  ];

  return (
    <Section
      title="How the playbook improves"
      sub="Recurring problems become better instructions and safety rules, with a person approving each change."
      aside={
        <Link href="/self-improvement" className="btn btn-sm">
          See Auto-Fixes <ArrowRight size={15} />
        </Link>
      }
    >
      <ol className="grid gap-x-7 gap-y-3 min-[1200px]:grid-cols-4">
        {steps.map((step, i) => (
          <li key={step.title} className="relative flex flex-col rounded-xl border border-line bg-canvas p-4">
            {step.icon}
            <p className="mt-3 text-base font-semibold">{step.title}</p>
            <p className="mt-1 flex-1 text-[15px] text-ink-2">{step.text}</p>
            {step.live && <p className="mt-3 text-[15px] font-semibold tabular-nums">{step.live}</p>}
            {i < steps.length - 1 && (
              <ArrowRight size={18} aria-hidden className="absolute top-1/2 -right-[23px] hidden -translate-y-1/2 text-ink-3 min-[1200px]:block" />
            )}
          </li>
        ))}
      </ol>
      <p className="mt-3 flex items-center justify-center gap-2.5 rounded-xl border border-dashed border-line-strong px-4 py-3 text-[15px] text-ink-2">
        <RotateCcw size={17} className="shrink-0" aria-hidden /> Once each developer downloads the update, new sessions use it. Their quality checks show whether the fix worked.
      </p>

      {proposals.length === 0 ? (
        <p className="mt-4 text-[15px] text-ink-3">No fixes proposed yet.</p>
      ) : (
        <ul className="mt-4 divide-y divide-line">
          {proposals.slice(0, 4).map((p) => (
            <li key={p.id} className="flex flex-wrap items-center gap-3 py-3 last:pb-0">
              <div className="min-w-0 flex-1 max-md:basis-full">
                <p className="text-base font-semibold">{p.title}</p>
                <p className="font-mono text-[15px] break-all text-ink-3">{p.target_file}</p>
              </div>
              <span className={`badge ${STATUS[p.status].cls}`}>{STATUS[p.status].label}</span>
              {p.pr_url && (
                <a href={p.pr_url} target="_blank" rel="noreferrer" className="btn btn-sm">
                  <Logo name="github" size={16} /> {p.pr_number ? `#${p.pr_number}` : "Pull request"}
                </a>
              )}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
