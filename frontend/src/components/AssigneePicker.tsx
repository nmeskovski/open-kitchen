"use client";

import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Search } from "lucide-react";
import type { Teammate } from "@/lib/contract";
import { Avatar } from "./ui";

/** Searchable dropdown for one assignee. The chosen person is ticked and tinted green. */
export function AssigneePicker({
  people,
  value,
  onChange,
}: {
  people: Teammate[];
  value: string | null;
  onChange: (id: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const selected = people.find((p) => p.id === value);
  const q = query.trim().toLowerCase();
  const matches = people.filter((p) => !q || p.name.toLowerCase().includes(q) || p.role.toLowerCase().includes(q));

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const toggle = (id: string) => onChange(value === id ? null : id);

  return (
    <div
      ref={box}
      className="relative"
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.preventDefault(); // close only the dropdown, not the dialog
          setOpen(false);
        }
      }}
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="listbox"
        aria-expanded={open}
        className={`flex h-12 w-full items-center gap-2.5 rounded-xl border px-3 text-left text-base transition-colors ${
          selected ? "border-green/40 bg-green-bg" : "border-line-strong bg-card hover:bg-hover"
        } ${open ? "ring-2 ring-ink/10" : ""}`}
      >
        {selected ? (
          <>
            <Avatar teammate={selected} size={28} />
            <span className="min-w-0 flex-1 truncate">
              <span className="font-medium">{selected.name}</span>
              <span className="text-ink-3"> · {selected.role}</span>
            </span>
            <Check size={18} className="text-green" />
          </>
        ) : (
          <span className="flex-1 text-ink-3">Choose a teammate</span>
        )}
        <ChevronDown size={18} className={`shrink-0 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>

      {open && (
        <div className="card rise absolute inset-x-0 top-full z-50 mt-1.5 overflow-hidden shadow-xl max-md:static max-md:shadow-none">
          <div className="flex items-center gap-2 border-b border-line px-3">
            <Search size={17} className="text-ink-3" />
            <input
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault(); // don't submit the form
                  if (matches[0]) toggle(matches[0].id);
                }
              }}
              placeholder="Search teammates"
              className="h-11 flex-1 bg-transparent text-base outline-none placeholder:text-ink-3"
            />
          </div>
          <ul role="listbox" className="max-h-64 overflow-y-auto p-1.5 max-md:max-h-none">
            {matches.map((p) => {
              const on = p.id === value;
              return (
                <li key={p.id}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={on}
                    onClick={() => toggle(p.id)}
                    className={`flex w-full items-center gap-3 rounded-lg border px-2.5 py-2 text-left transition-colors ${
                      on ? "border-green/40 bg-green-bg" : "border-transparent hover:bg-hover"
                    }`}
                  >
                    <Avatar teammate={p} size={30} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium">{p.name}</span>
                      <span className="block truncate text-[15px] text-ink-3">{p.role}</span>
                    </span>
                    <span
                      className={`grid size-5 shrink-0 place-items-center rounded-md border ${
                        on ? "border-green bg-green text-white" : "border-line-strong"
                      }`}
                    >
                      {on && <Check size={14} strokeWidth={3} />}
                    </span>
                  </button>
                </li>
              );
            })}
            {matches.length === 0 && <li className="px-3 py-4 text-center text-[15px] text-ink-3">No one matches “{query}”</li>}
          </ul>
        </div>
      )}
    </div>
  );
}
