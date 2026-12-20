"use client";

import { useCallback, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode, type RefObject } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { BookOpen, Check, ChartColumn, ChevronsUpDown, Folder, Gauge, KanbanSquare, Layers, LayoutDashboard, ListTree, Menu, Moon, PanelLeftClose, PanelLeftOpen, Plus, SlidersHorizontal, Sparkles, Sun, UserRound, WifiOff, X } from "lucide-react";
import { usd } from "@/lib/format";
import { addProject, DEFAULT_PROJECT, selectProject, useProjects, type Project } from "@/lib/projects";
import { useFactory, useIsClient, type Connection } from "@/lib/useFactory";
import { Avatar, ImploaMark, lockScroll, NARROW, Skeleton, Spinner, useNarrow } from "./ui";

const NAV = [
  { href: "/dashboard", label: "Overview", icon: LayoutDashboard },
  { href: "/", label: "Board", icon: KanbanSquare },
  { href: "/runs", label: "Activity", icon: ListTree },
  { href: "/scorers", label: "Quality Checks", icon: Gauge },
  { href: "/self-improvement", label: "Auto-Fixes", icon: Sparkles },
  { href: "/factory", label: "Playbook", icon: BookOpen },
  { href: "/stats", label: "Spend & Impact", icon: ChartColumn },
  { href: "/admin", label: "Settings", icon: SlidersHorizontal },
] as const;

/** True on the page itself and its sub-pages (/runs/detail), with or without a trailing slash. */
function isActive(pathname: string, href: string) {
  const path = pathname.replace(/\/+$/, "") || "/";
  return path === href || (href !== "/" && path.startsWith(`${href}/`));
}

const CONN: Record<Connection, { label: string; dot: string }> = {
  live: { label: "Connected", dot: "bg-green dot-live" },
  connecting: { label: "Connecting…", dot: "bg-decide" },
  disconnected: { label: "Offline", dot: "bg-red" },
  fixtures: { label: "Sample data", dot: "bg-ink-3" },
};

export function Shell({ children }: { children: ReactNode }) {
  const isClient = useIsClient();
  const { snapshot, connection, toasts } = useFactory();
  const pathname = usePathname();
  const [collapsed, setCollapsed] = useCollapsed();
  const narrow = useNarrow();
  const navTrigger = useRef<HTMLButtonElement>(null);
  const navPanel = useRef<HTMLElement>(null);
  const nav = useNavDrawer(narrow, pathname, navTrigger, navPanel);

  // Render nothing data-driven on the server: every screen is live client state.
  if (!isClient) return <LoadingShell />;

  const needsInput = snapshot?.tasks.filter((t) => t.status === "needs_input").length ?? 0;
  const toReview = snapshot?.proposals.filter((p) => p.status === "needs_review").length ?? 0;
  const counts: Record<string, number> = { "/": needsInput, "/self-improvement": toReview };
  const page = NAV.find((n) => isActive(pathname, n.href))?.label ?? "Imploa Factory";

  return (
    <div
      // Phones and tablets have no rail: the sidebar is a drawer there, always full width.
      data-collapsed={(collapsed && !narrow) || undefined}
      className="group/shell grid h-screen grid-cols-[264px_1fr] overflow-hidden transition-[grid-template-columns] duration-200 data-[collapsed]:grid-cols-[76px_1fr] max-lg:flex max-lg:h-auto max-lg:min-h-dvh max-lg:flex-col max-lg:overflow-visible"
    >
      <header inert={nav.open || undefined} className="sticky top-0 z-30 flex items-center gap-1 border-b border-line bg-canvas/90 pt-[env(safe-area-inset-top)] pr-[max(8px,env(safe-area-inset-right))] pl-[max(4px,env(safe-area-inset-left))] backdrop-blur-md lg:hidden">
        <button
          ref={navTrigger}
          type="button"
          className="icon-btn size-11 text-ink"
          onClick={nav.show}
          aria-label="Open menu"
          aria-expanded={nav.open}
          aria-controls="main-nav"
        >
          <Menu size={22} />
        </button>
        <Link href="/" className="flex h-11 min-w-11 shrink-0 items-center justify-center" aria-label="Imploa Factory, go to the board">
          <ImploaMark size={26} />
        </Link>
        <p className="min-w-0 flex-1 truncate pl-1 text-[17px] font-semibold tracking-tight">{page}</p>
        {needsInput > 0 && (
          <Link
            href="/"
            className="flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-full px-1 text-[15px] font-semibold text-decide"
            title={`${needsInput} waiting for an answer`}
          >
            <span className="grid h-7 min-w-7 place-items-center rounded-full bg-decide px-2 leading-none text-white tabular-nums">{needsInput}</span>
            <span className="max-[359px]:sr-only">to decide</span>
          </Link>
        )}
      </header>

      {nav.open && <div className="fixed inset-0 z-40 bg-scrim backdrop-blur-[2px] lg:hidden" onClick={nav.hide} aria-hidden />}

      <aside
        ref={navPanel}
        id="main-nav"
        aria-label={narrow ? "Menu" : undefined}
        className={`flex min-h-0 flex-col px-3 pt-4 pb-3 max-lg:fixed max-lg:inset-y-0 max-lg:left-0 max-lg:z-50 max-lg:w-[min(320px,86vw)] max-lg:overflow-y-auto max-lg:overscroll-contain max-lg:bg-canvas max-lg:pt-[max(16px,env(safe-area-inset-top))] max-lg:pb-[max(12px,env(safe-area-inset-bottom))] max-lg:pl-[max(12px,env(safe-area-inset-left))] max-lg:shadow-2xl ${
          nav.open
            ? "max-lg:[transition:translate_200ms_ease-out]"
            : "max-lg:invisible max-lg:-translate-x-full max-lg:[transition:translate_200ms_ease-in,visibility_0s_linear_200ms]"
        }`}
      >
        <button
          type="button"
          className="icon-btn absolute top-[max(12px,env(safe-area-inset-top))] right-2 size-11 text-ink-2 lg:hidden"
          onClick={nav.hide}
          aria-label="Close menu"
        >
          <X size={20} />
        </button>
        <Link href="/" className="mb-5 flex items-center gap-3 px-3 py-1 text-lg font-semibold tracking-tight group-data-[collapsed]/shell:justify-center group-data-[collapsed]/shell:px-0 max-lg:mr-12 max-lg:min-h-11">
          <ImploaMark size={32} />
          <span className="sidebar-label group-data-[collapsed]/shell:hidden">Imploa Factory</span>
        </Link>
        <nav aria-label="Main" className="-mx-1 flex min-h-0 flex-col gap-0.5 overflow-y-auto p-1 max-lg:shrink-0 max-lg:overflow-visible">
          {NAV.map(({ href, label, icon: Icon }) => {
            const active = isActive(pathname, href);
            const n = counts[href] ?? 0;
            return (
              <Link
                key={href}
                href={href}
                title={label}
                aria-current={active ? "page" : undefined}
                className={`flex h-10 shrink-0 items-center gap-3 rounded-xl px-3 text-base transition-colors group-data-[collapsed]/shell:justify-center max-lg:h-11 ${
                  active ? "bg-card font-semibold shadow-[0_0_0_1px_var(--color-line)]" : "text-ink-2 hover:bg-hover"
                }`}
              >
                <Icon size={19} className={`shrink-0 ${active ? "text-blue" : ""}`} />
                <span className="sidebar-label flex-1 group-data-[collapsed]/shell:hidden">{label}</span>
                {n > 0 && (
                  <span
                    className={`grid h-6 min-w-6 place-items-center rounded-full px-1.5 text-[15px] leading-none font-semibold tabular-nums sidebar-label group-data-[collapsed]/shell:hidden ${
                      href === "/" ? "bg-decide text-white" : "bg-hover text-blue"
                    }`}
                    title={href === "/" ? `${n} waiting for an answer` : `${n} to review`}
                  >
                    {n}
                  </span>
                )}
              </Link>
            );
          })}
        </nav>
        <div className="min-h-2 flex-1" />
        <Footer collapsed={collapsed} onToggle={() => setCollapsed(!collapsed)} />
      </aside>

      {/* On phones and tablets the page itself scrolls, not a box inside it. */}
      <main inert={nav.open || undefined} className="relative m-2 ml-0 flex min-h-0 min-w-0 flex-col overflow-hidden rounded-[20px] border border-line bg-card max-lg:m-0 max-lg:flex-1 max-lg:overflow-visible max-lg:rounded-none max-lg:border-0 max-lg:pr-[env(safe-area-inset-right)] max-lg:pb-[env(safe-area-inset-bottom)] max-lg:pl-[env(safe-area-inset-left)]">
        <StatusStrip />
        <div className="min-h-0 flex-1 overflow-y-auto max-lg:overflow-visible">
          {snapshot ? children : connection === "disconnected" ? <NoServer /> : <LoadingPage />}
        </div>
      </main>

      <div className="pointer-events-none fixed right-5 bottom-5 z-50 flex flex-col gap-2 max-lg:inset-x-4 max-lg:bottom-[max(16px,env(safe-area-inset-bottom))]">
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`rise rounded-xl px-4 py-3 text-[15px] shadow-lg ${t.tone === "error" ? "bg-red text-white" : "bg-ink text-white"}`}
          >
            {t.text}
          </div>
        ))}
      </div>
    </div>
  );
}

/** Global strips: replay on everything, another project selected, lost connection. */
function StatusStrip() {
  const { snapshot, connection } = useFactory();
  const { selected } = useProjects();
  if (!snapshot) return null;
  return (
    <>
      {snapshot.mode === "replay" && (
        <div className="flex items-center justify-center gap-2 bg-ink px-4 py-2 text-[15px] font-semibold text-white">
          Replay: a recording, not live
        </div>
      )}
      {connection === "fixtures" && (
        <p className="border-b border-line bg-canvas px-4 py-2 text-center text-[15px] text-ink-3 lg:hidden">Live preview with sample data. Try anything.</p>
      )}
      {selected.id !== DEFAULT_PROJECT.id && (
        <div className="flex flex-wrap items-center justify-center gap-x-3 border-b border-line bg-blue-bg px-4 py-2 text-[15px] text-ink-2">
          <span>
            You are in <strong className="font-semibold text-ink">{selected.name}</strong>. It shows only tasks you add here.
          </span>
          <button type="button" className="font-semibold text-blue hover:underline max-lg:inline-flex max-lg:min-h-11 max-lg:items-center" onClick={() => selectProject(DEFAULT_PROJECT.id)}>
            Show the team&apos;s work
          </button>
        </div>
      )}
      {connection === "disconnected" && (
        <div className="flex items-center justify-center gap-2 bg-red-bg px-4 py-2 text-[15px] font-medium text-red">
          <WifiOff size={16} /> Connection lost. Showing the latest saved view while we reconnect…
        </div>
      )}
    </>
  );
}

/** The sidebar as a slide-over menu on phones and tablets. Escape, the scrim and any route change close it. */
function useNavDrawer(narrow: boolean, pathname: string, trigger: RefObject<HTMLButtonElement | null>, panel: RefObject<HTMLElement | null>) {
  const { pickerOpen, setPickerOpen } = useFactory();
  // The page the menu was opened on: navigating away closes it.
  const [openedAt, setOpenedAt] = useState<string | null>(null);
  const [wasNarrow, setWasNarrow] = useState(narrow);
  if (narrow !== wasNarrow) {
    setWasNarrow(narrow);
    setOpenedAt(null);
  }
  // Pages ask "who are you?" by opening the teammate menu, which lives in this drawer.
  const open = narrow && (openedAt === pathname || pickerOpen);
  const hide = useCallback(() => {
    setOpenedAt(null);
    setPickerOpen(false);
  }, [setPickerOpen]);

  useEffect(() => {
    if (!open) return;
    const unlock = lockScroll();
    const el = panel.current;
    // "Mine" or "Choose your name" can open the drawer; focus goes back there afterwards.
    const opener = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : trigger.current;
    if (el && !el.contains(document.activeElement))
      (el.querySelector<HTMLElement>('[role="menu"] button') ?? el.querySelector<HTMLElement>("a[href]"))?.focus();
    // A menu open inside the drawer handles Escape first and marks it handled.
    const esc = (e: KeyboardEvent) => e.key === "Escape" && !e.defaultPrevented && hide();
    window.addEventListener("keydown", esc);
    return () => {
      unlock();
      window.removeEventListener("keydown", esc);
      // Runs once the page behind is no longer inert, so the opener can take focus back.
      if (el?.contains(document.activeElement) || document.activeElement === document.body) if (opener?.isConnected) opener.focus();
    };
  }, [open, hide, panel, trigger]);

  return { open, show: () => setOpenedAt(pathname), hide };
}

const COLLAPSED_KEY = "factory.sidebar-collapsed";

/** Sidebar open or closed. Remembered per browser; first visit closes it on screens under 1280px. */
function useCollapsed() {
  const [collapsed, setCollapsed] = useState(() => {
    if (typeof window === "undefined") return false;
    try {
      const saved = localStorage.getItem(COLLAPSED_KEY);
      if (saved !== null) return saved === "1";
    } catch {
      /* storage blocked: fall back to the screen width */
    }
    return window.matchMedia("(max-width: 1279px)").matches;
  });
  const set = (v: boolean) => {
    setCollapsed(v);
    try {
      localStorage.setItem(COLLAPSED_KEY, v ? "1" : "0");
    } catch {
      /* keep it for this page only */
    }
  };
  return [collapsed, set] as const;
}

const THEME_KEY = "imploa-factory:theme";

/** Light or dark. The script in layout.tsx sets data-theme before paint; this reads it and flips it. */
function ThemeToggle() {
  const [dark, setDark] = useState(() => typeof document !== "undefined" && document.documentElement.dataset.theme === "dark");
  const toggle = () => {
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    setDark(!dark);
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch {
      /* keep it for this page only */
    }
  };
  return (
    <button
      type="button"
      className="icon-btn size-8 text-ink-3 hover:text-ink"
      onClick={toggle}
      aria-label="Dark mode"
      aria-pressed={dark}
      title={dark ? "Switch to light mode" : "Switch to dark mode"}
    >
      {dark ? <Sun size={18} /> : <Moon size={18} />}
    </button>
  );
}

function projectHint(p: Project) {
  return p.id === DEFAULT_PROJECT.id ? "Everything the team is doing" : "Only in this browser";
}

/** Chooses which project every screen shows. */
function ProjectSwitcher() {
  const { projects, selected } = useProjects();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const SelectedIcon = selected.icon === "team" ? Layers : Folder;

  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };

  useEffect(() => {
    if (!open) return;
    // In the phone drawer the list can open above the drawer's visible part: bring it into view.
    if (window.matchMedia(NARROW).matches) box.current?.querySelector('[role="dialog"]')?.scrollIntoView({ block: "nearest" });
    const outside = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      setOpen(false);
      trigger.current?.focus();
    };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  const onArrow = (e: ReactKeyboardEvent<HTMLUListElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const items = [...e.currentTarget.querySelectorAll("button")];
    const i = items.findIndex((x) => x === document.activeElement);
    items.at((i + (e.key === "ArrowDown" ? 1 : -1)) % items.length)?.focus();
  };

  return (
    <div
      ref={box}
      className="relative flex group-data-[collapsed]/shell:justify-center"
      onBlur={(e) => e.relatedTarget && !e.currentTarget.contains(e.relatedTarget) && setOpen(false)}
    >
      <button
        ref={trigger}
        type="button"
        className="flex w-full items-center gap-2.5 rounded-xl border border-line bg-card px-2.5 py-2 text-left transition-colors hover:bg-hover group-data-[collapsed]/shell:size-9 group-data-[collapsed]/shell:justify-center group-data-[collapsed]/shell:p-0 max-lg:min-h-11"
        onClick={() => setOpen(!open)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`Project: ${selected.name}`}
        title={`Project: ${selected.name}`}
      >
        <SelectedIcon size={18} className="shrink-0 text-blue" />
        <span className="min-w-0 flex-1 text-[15px] leading-tight font-medium text-pretty group-data-[collapsed]/shell:hidden">{selected.name}</span>
        <ChevronsUpDown size={16} className="shrink-0 text-ink-3 group-data-[collapsed]/shell:hidden" />
      </button>

      {open && (
        <div role="dialog" aria-label="Choose a project" className="card rise absolute bottom-full left-0 z-40 mb-2 w-76 bg-elevated p-1.5 shadow-xl max-lg:right-0 max-lg:w-auto max-lg:scroll-my-3">
          <p className="px-2.5 pt-1.5 pb-1 text-[15px] font-medium text-ink-3">Projects</p>
          <ul className="max-h-72 overflow-y-auto max-lg:max-h-[min(18rem,40dvh)]" onKeyDown={onArrow}>
            {projects.map((p) => {
              const active = p.id === selected.id;
              const Icon = p.icon === "team" ? Layers : Folder;
              return (
                <li key={p.id}>
                  <button
                    type="button"
                    autoFocus={active}
                    aria-current={active || undefined}
                    className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[15px] transition-colors hover:bg-hover ${active ? "bg-hover font-semibold" : ""}`}
                    onClick={() => {
                      selectProject(p.id);
                      close();
                    }}
                  >
                    <Icon size={18} className={`shrink-0 ${active ? "text-blue" : "text-ink-3"}`} />
                    <span className="min-w-0 flex-1 leading-tight">
                      <span className="block truncate">{p.name}</span>
                      <span className="block truncate font-normal text-ink-3">{projectHint(p)}</span>
                    </span>
                    {active && <Check size={17} className="shrink-0 text-blue" />}
                  </button>
                </li>
              );
            })}
          </ul>
          <form
            className="mt-1 flex items-center gap-2 border-t border-line p-1.5 pt-2.5"
            onSubmit={(e) => {
              e.preventDefault();
              if (!draft.trim()) return;
              addProject(draft);
              setDraft("");
              close();
            }}
          >
            <input
              className="field h-9 min-w-0 px-3 py-0 text-[15px] max-lg:h-11"
              value={draft}
              maxLength={60}
              placeholder="New project name"
              aria-label="New project name"
              onChange={(e) => setDraft(e.target.value)}
            />
            <button type="submit" className="btn btn-sm" disabled={!draft.trim()}>
              <Plus size={16} /> Add
            </button>
          </form>
        </div>
      )}
    </div>
  );
}

/** Sidebar footer: connection dot, Grok spend, presence avatars, project and teammate switchers. */
function Footer({ collapsed, onToggle }: { collapsed: boolean; onToggle: () => void }) {
  const { snapshot, connection, me, setMe, pickerOpen, setPickerOpen } = useFactory();
  const box = useRef<HTMLDivElement>(null);
  const c = CONN[connection];
  const teammates = snapshot?.teammates ?? [];
  const current = teammates.find((t) => t.id === me) ?? null;
  const online = teammates.filter((t) => t.online);

  useEffect(() => {
    if (!pickerOpen) return;
    if (window.matchMedia(NARROW).matches) box.current?.querySelector('[role="menu"]')?.scrollIntoView({ block: "nearest" });
    const close = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setPickerOpen(false);
    const esc = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      setPickerOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, [pickerOpen, setPickerOpen]);

  return (
    <div className="flex flex-col gap-2.5 pt-3">
      <div className="flex items-center gap-1 group-data-[collapsed]/shell:flex-col">
        <button
          className="icon-btn size-8 text-ink-3 hover:text-ink max-lg:hidden"
          onClick={onToggle}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
        </button>
        <ThemeToggle />
      </div>
      <div className="flex flex-col gap-2 px-2 group-data-[collapsed]/shell:hidden">
        <div className="flex items-center justify-between gap-2 text-[15px]">
          <span className="flex items-center gap-2 whitespace-nowrap text-ink-2">
            <span className={`size-2.5 shrink-0 rounded-full ${c.dot}`} />
            {c.label}
          </span>
          {snapshot && (
            <span className="whitespace-nowrap text-ink-3 tabular-nums" title="What Grok has cost so far in this project">
              Grok {usd(snapshot.grok_spend_usd)}
            </span>
          )}
        </div>
        {snapshot && (
          <div className="flex items-center gap-2" aria-label="Online teammates">
            {online.length > 0 && (
              <div className="flex items-center gap-1.5">
                {online.map((t) => (
                  <span key={t.id} className="relative inline-flex" title={`${t.name} · Online`}>
                    <Avatar teammate={t} size={26} />
                    <span className="absolute -right-0.5 -bottom-0.5 size-2.5 rounded-full bg-green ring-2 ring-canvas" />
                  </span>
                ))}
              </div>
            )}
            <span className="truncate text-[15px] text-ink-3">
              {online.length > 0 ? `${online.length} online` : "No one online"}
            </span>
          </div>
        )}
      </div>

      <ProjectSwitcher />

      {/* The teammate menu anchors here, so it opens right above its own button. */}
      <div ref={box} className="relative flex group-data-[collapsed]/shell:justify-center">
        <button
          type="button"
          className={`flex w-full items-center gap-2.5 rounded-xl border px-2.5 py-2 text-left transition-colors group-data-[collapsed]/shell:w-auto group-data-[collapsed]/shell:rounded-full group-data-[collapsed]/shell:border-transparent group-data-[collapsed]/shell:bg-transparent group-data-[collapsed]/shell:p-0 ${
            current
              ? "border-line bg-card hover:bg-hover"
              : "border-decide-line bg-decide-bg/70 hover:bg-decide-bg"
          }`}
          onClick={() => setPickerOpen(!pickerOpen)}
          aria-haspopup="menu"
          aria-expanded={pickerOpen}
          title={current ? `${current.name} · ${c.label}` : `Choose your name · ${c.label}`}
        >
          <span className="relative shrink-0">
            {current ? (
              <Avatar teammate={current} size={36} />
            ) : (
              <span className="grid size-9 place-items-center rounded-full bg-decide-bg text-decide">
                <UserRound size={19} />
              </span>
            )}
            <span className={`absolute -right-0.5 -bottom-0.5 hidden size-3 rounded-full ring-2 ring-canvas group-data-[collapsed]/shell:block ${c.dot}`} />
          </span>
          <span className="min-w-0 flex-1 leading-tight group-data-[collapsed]/shell:hidden">
            <span className="block truncate text-[15px] font-semibold text-ink">
              {current ? current.name : "Choose your name"}
            </span>
            <span className={`block truncate text-[15px] ${current ? "text-ink-3" : "text-decide"}`}>
              {current ? current.role : "Select who you are"}
            </span>
          </span>
          <ChevronsUpDown size={16} className={`shrink-0 group-data-[collapsed]/shell:hidden ${current ? "text-ink-3" : "text-decide"}`} />
        </button>

      {pickerOpen && (
        <div role="menu" className="card rise absolute bottom-full left-0 z-40 mb-2 w-full min-w-60 bg-elevated p-1.5 shadow-xl max-lg:scroll-my-3">
          <div className="pb-1">
            <p className="px-2.5 pt-1.5 pb-1 text-[15px] font-medium text-ink-3">Who are you?</p>
            {teammates.length === 0 ? (
              <p className="px-2.5 py-2 text-[15px] text-ink-3">Connecting…</p>
            ) : (
              teammates.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="menuitemradio"
                  aria-checked={me === t.id}
                  onClick={() => {
                    setMe(t.id);
                    setPickerOpen(false);
                  }}
                  className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[15px] transition-colors hover:bg-hover ${
                    me === t.id ? "bg-hover font-semibold" : ""
                  }`}
                >
                  <span className="relative shrink-0">
                    <Avatar teammate={t} size={30} />
                    {t.online && (
                      <span
                        className="absolute -right-0.5 -bottom-0.5 size-2.5 rounded-full bg-green ring-2 ring-card"
                        title="Online"
                      />
                    )}
                  </span>
                  <span className="min-w-0 flex-1 leading-tight">
                    <span className="block truncate">{t.name}</span>
                    <span className="block truncate text-[15px] font-normal text-ink-3">{t.role}</span>
                  </span>
                  {me === t.id && <Check size={17} className="shrink-0 text-ink" />}
                </button>
              ))
            )}
          </div>
        </div>
      )}
      </div>
    </div>
  );
}

function LoadingPage() {
  return (
    <div className="flex flex-col gap-6 p-7 max-lg:p-4">
      <div className="flex items-center gap-3 text-ink-3">
        <Spinner /> Connecting to the server…
      </div>
      <div className="grid grid-cols-4 gap-4 max-lg:grid-cols-2 max-md:grid-cols-1">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="flex flex-col gap-3">
            <Skeleton className="h-6 w-28" />
            <Skeleton className="h-36" />
            <Skeleton className="h-36" />
          </div>
        ))}
      </div>
    </div>
  );
}

function NoServer() {
  return (
    <div className="grid h-full place-items-center p-10 max-lg:h-auto max-lg:min-h-[60dvh] max-lg:p-6">
      <div className="max-w-md text-center">
        <WifiOff size={30} className="mx-auto mb-3 text-red" />
        <h2 className="text-lg font-semibold">Can&apos;t reach the server</h2>
        <p className="mt-1 text-[15px] text-ink-3">
          Trying again every few seconds. Check that the main laptop is running the app and that this laptop is on the same Wi-Fi.
        </p>
      </div>
    </div>
  );
}

export function LoadingShell() {
  return (
    <div className="grid h-screen grid-cols-[264px_1fr] max-xl:grid-cols-[76px_1fr] max-lg:flex max-lg:flex-col">
      <aside className="p-4 max-lg:h-[calc(45px+env(safe-area-inset-top))] max-lg:border-b max-lg:border-line max-lg:px-3 max-lg:pt-[calc(8px+env(safe-area-inset-top))] max-lg:pb-2">
        <Skeleton className="h-8 w-40 max-lg:h-7" />
      </aside>
      <main className="m-2 ml-0 rounded-[20px] border border-line bg-card max-lg:m-0 max-lg:flex-1 max-lg:rounded-none max-lg:border-0" />
    </div>
  );
}
