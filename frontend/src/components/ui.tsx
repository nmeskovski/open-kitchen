"use client";

import { useEffect, useRef, useState, useSyncExternalStore, type CSSProperties, type ReactNode } from "react";
import Image from "next/image";
import { createPortal } from "react-dom";
import { ShieldCheck, X } from "lucide-react";
import type { Harness, Run, ScoreResult, Teammate } from "@/lib/contract";
import { HARNESS, initials, runBadge, tile, type Badge } from "@/lib/format";
import { useFactory } from "@/lib/useFactory";

export function ImploaMark({ size = 22 }: { size?: number }) {
  return (
    <svg width={size * 0.52} height={size} viewBox="0 0 52 102" aria-hidden>
      <path
        fill="currentColor"
        fillRule="evenodd"
        d="M25.15 97.75l-3.37-1.95L.43 83.48V34.18l21.35-12.33 3.37-1.95v15.58l-11.23 6.48v33.72l11.23 6.49zM25.15 82.17l3.37-1.95 21.35-12.32v-49.3L28.52 6.28l-3.37-1.95v15.58l11.23 6.48v33.72l-11.23 6.49z"
      />
    </svg>
  );
}

export function Avatar({
  teammate,
  size = 32,
  ring,
}: {
  teammate: (Pick<Teammate, "id" | "name"> & { avatar?: string }) | undefined;
  size?: number;
  ring?: boolean;
}) {
  const [broken, setBroken] = useState(false);
  if (!teammate) return null;
  const ringCls = ring ? "ring-2 ring-card" : "";
  if (teammate.avatar && !broken)
    return (
      <Image
        src={teammate.avatar}
        alt={teammate.name}
        title={teammate.name}
        width={size}
        height={size}
        onError={() => setBroken(true)}
        draggable={false}
        className={`shrink-0 rounded-full object-cover ${ringCls}`}
        style={{ width: size, height: size }}
      />
    );
  return (
    <span
      title={teammate.name}
      className={`avatar-tile inline-grid shrink-0 place-items-center rounded-full font-semibold text-white ${ringCls}`}
      style={{ width: size, height: size, "--tile": tile(teammate.id), fontSize: size * 0.4 } as CSSProperties}
    >
      {initials(teammate.name)}
    </span>
  );
}

/** Phones and tablets: exactly where Tailwind's `max-lg:` classes apply (below 64rem), in a form every browser parses. */
export const NARROW = "not all and (min-width: 64rem)";
const subscribeNarrow = (cb: () => void) => {
  const mq = window.matchMedia(NARROW);
  mq.addEventListener("change", cb);
  return () => mq.removeEventListener("change", cb);
};
export function useNarrow() {
  return useSyncExternalStore(subscribeNarrow, () => window.matchMedia(NARROW).matches, () => false);
}

/** Holds the page still behind a menu, sheet or dialog. Counted, so overlapping holders release in any order. */
let scrollLocks = 0;
let overflowBefore = "";
export function lockScroll() {
  const root = document.documentElement;
  if (scrollLocks++ === 0) {
    overflowBefore = root.style.overflow;
    root.style.overflow = "hidden";
  }
  let held = true;
  return () => {
    if (!held) return;
    held = false;
    if (--scrollLocks === 0) root.style.overflow = overflowBefore;
  };
}

export function useTeammate(id: string | null | undefined): Teammate | undefined {
  const { snapshot } = useFactory();
  if (!id) return undefined;
  return snapshot?.teammates.find((t) => t.id === id);
}

export function HarnessBadge({ harness }: { harness: Harness }) {
  return <span className="badge bg-card">{HARNESS[harness]}</span>;
}

const BADGE: Record<Badge, { label: string; style: string; title: string }> = {
  LIVE: { label: "Live", style: "badge-green", title: "Connected live: you can answer and message this agent" },
  "VIEW ONLY": { label: "Watch only", style: "bg-hover", title: "You can follow this work, but not message the agent" },
  REPLAY: { label: "Replay", style: "border-line-strong bg-card text-ink", title: "A recording of earlier work, not live" },
};

export function ModeBadge({ run }: { run: Run }) {
  const { snapshot } = useFactory();
  const b = runBadge(run, snapshot?.mode ?? "live");
  return (
    <span className={`badge ${BADGE[b].style}`} title={BADGE[b].title}>
      {b === "LIVE" && <span className="size-2 rounded-full bg-green" />}
      {BADGE[b].label}
    </span>
  );
}

export function PreventedBadge() {
  return (
    <span className="badge border-green bg-green font-semibold text-white" title="Blocked before damage: a safety rule stopped this action">
      <ShieldCheck size={15} /> Prevented
    </span>
  );
}

/** Passed quality checks as a ring. Grey while unchecked. */
export function ScoreRing({ scores, size = 34 }: { scores: ScoreResult[]; size?: number }) {
  const total = scores.length;
  const passed = scores.filter((s) => s.passed).length;
  const r = size / 2 - 3;
  const c = 2 * Math.PI * r;
  const color = total === 0 ? "var(--ring-empty)" : passed === total ? "var(--color-green)" : "var(--color-red)";
  const label = total === 0 ? "Quality not checked yet" : `${passed} of ${total} quality checks passed`;
  return (
    <span className="relative inline-grid shrink-0 place-items-center" role="img" title={label} aria-label={label}>
      <svg width={size} height={size} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--ring-track)" strokeWidth={4} />
        {total > 0 && (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            stroke={color}
            strokeWidth={4}
            strokeLinecap="round"
            strokeDasharray={`${(passed / total) * c} ${c}`}
          />
        )}
      </svg>
      <span className="num absolute text-[15px] leading-none font-semibold" style={{ color: total ? color : "var(--color-ink-3)" }}>
        {total ? passed : "–"}
      </span>
    </span>
  );
}

export function Modal({ onClose, title, children, wide }: { onClose: () => void; title: string; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    // A dropdown inside the modal handles its own Escape and marks it handled.
    // On document, so it runs before window listeners (the run details sheet) and can mark Escape handled.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      e.preventDefault();
      onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  const box = useRef<HTMLDivElement>(null);
  // Read while rendering: a field inside with autoFocus takes focus before any effect runs.
  const [opener] = useState(() => (typeof document === "undefined" ? null : (document.activeElement as HTMLElement | null)));
  useEffect(() => {
    // Phones and tablets scroll the document: hold it still behind the dialog,
    // move focus into it and give focus back to whatever opened it.
    if (!window.matchMedia(NARROW).matches) return;
    const unlock = lockScroll();
    const el = box.current;
    if (el && !el.contains(document.activeElement))
      (el.querySelector<HTMLElement>("[data-autofocus]") ?? el.querySelector<HTMLElement>("input, textarea, select") ?? el.querySelector<HTMLElement>("button"))?.focus();
    return () => {
      unlock();
      if (opener?.isConnected && (!document.activeElement || document.activeElement === document.body || el?.contains(document.activeElement)))
        opener.focus();
    };
  }, [opener]);
  // Portal to <body>: an animated (transformed) ancestor would otherwise trap the
  // fixed overlay, and a diff row would hand it its monospace font and colour.
  return createPortal(
    <div
      className="fixed inset-0 z-50 grid place-items-center bg-scrim p-6 font-sans text-ink backdrop-blur-sm max-lg:grid-rows-[minmax(0,1fr)] max-lg:p-4 max-md:place-items-end max-md:px-0 max-md:pt-[max(16px,env(safe-area-inset-top))] max-md:pb-0"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      {/* Phones: a bottom sheet that never grows past the visible screen. */}
      <div
        ref={box}
        className={`card rise flex max-h-full w-full flex-col overscroll-contain bg-elevated shadow-2xl max-md:max-w-none max-md:rounded-b-none max-md:border-b-0 ${wide ? "max-w-2xl" : "max-w-lg"}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="flex items-center gap-3 px-6 pt-5 pb-1 max-md:px-4 max-md:pt-3">
          <h2 className="flex-1 text-xl font-semibold tracking-tight">{title}</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </div>
        <div className="min-h-0 overflow-y-auto px-6 pt-4 pb-6 max-md:px-4 max-md:pb-[max(24px,env(safe-area-inset-bottom))]">{children}</div>
      </div>
    </div>,
    document.body,
  );
}

export function Empty({ title, hint, icon }: { title: string; hint?: string; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-1.5 px-6 py-14 text-center">
      {icon && <div className="mb-2 grid size-12 place-items-center rounded-full bg-hover text-ink-3">{icon}</div>}
      <p className="card-title">{title}</p>
      {hint && <p className="max-w-sm text-[15px] text-ink-3">{hint}</p>}
    </div>
  );
}

export function Spinner({ size = 16 }: { size?: number }) {
  return (
    <span
      className="inline-block shrink-0 animate-spin rounded-full border-2 border-line-strong border-t-ink"
      style={{ width: size, height: size }}
      aria-label="Loading"
    />
  );
}

export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="flex min-h-[84px] flex-wrap items-center gap-3 border-b border-line px-7 py-4 max-lg:min-h-0 max-lg:px-4 max-md:flex-col max-md:flex-nowrap max-md:items-stretch">
      <div className="min-w-0 flex-1 max-md:flex-none">
        <h1 className="truncate text-[26px] leading-tight font-semibold tracking-tight max-md:text-2xl max-md:whitespace-normal">{title}</h1>
        {sub && <p className="mt-0.5 line-clamp-2 text-[15px] text-ink-3">{sub}</p>}
      </div>
      {children}
    </header>
  );
}

export function Skeleton({ className = "" }: { className?: string }) {
  return <div className={`animate-pulse rounded-xl bg-hover ${className}`} />;
}
