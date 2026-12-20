"use client";

// Pointer-based drag for board cards. The browser's built-in drag preview is always
// semi-transparent, so the board draws its own opaque copy that follows the cursor.

import { useCallback, useState, type PointerEvent as ReactPointerEvent } from "react";
import type { Task, TaskStatus } from "@/lib/contract";
import { NARROW } from "./ui";

export interface CardDrag {
  task: Task;
  x: number; // pointer position
  y: number;
  dx: number; // where the card was grabbed, relative to its corner
  dy: number;
  width: number;
  height: number;
  over: TaskStatus | null; // column under the pointer, if the card can move there
}

const START_AFTER_PX = 6; // shorter moves stay clicks

function columnAt(x: number, y: number): TaskStatus | null {
  const el = document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-col]");
  return (el?.dataset.col as TaskStatus | undefined) ?? null;
}

export function useCardDrag(onDrop: (task: Task, to: TaskStatus) => void) {
  const [drag, setDrag] = useState<CardDrag | null>(null);

  const begin = useCallback(
    (e: ReactPointerEvent<HTMLElement>, task: Task) => {
      if (e.button !== 0 || (e.target as HTMLElement).closest("button, input, textarea")) return;
      // On phones and tablets a finger scrolls the page; cards move through their "Move or reassign" menu.
      if (e.pointerType === "touch" && window.matchMedia(NARROW).matches) return;
      // React also bubbles events from dialogs the card opened, which sit elsewhere in the page.
      if (!e.currentTarget.contains(e.target as Node)) return;
      const rect = e.currentTarget.getBoundingClientRect();
      const sx = e.clientX;
      const sy = e.clientY;
      let started = false;

      const target = (x: number, y: number) => {
        const col = columnAt(x, y);
        return col && col !== task.status ? col : null;
      };
      const stop = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        window.removeEventListener("pointercancel", cancel);
        document.body.classList.remove("dragging-card");
      };
      const move = (ev: PointerEvent) => {
        if (!started) {
          if (Math.hypot(ev.clientX - sx, ev.clientY - sy) < START_AFTER_PX) return;
          started = true;
          document.body.classList.add("dragging-card");
        }
        setDrag({
          task,
          x: ev.clientX,
          y: ev.clientY,
          dx: sx - rect.left,
          dy: sy - rect.top,
          width: rect.width,
          height: rect.height,
          over: target(ev.clientX, ev.clientY),
        });
      };
      const up = (ev: PointerEvent) => {
        stop();
        if (!started) return;
        // A drag ends in a click on the card's link; swallow that one click.
        const swallow = (c: MouseEvent) => {
          c.preventDefault();
          c.stopPropagation();
        };
        window.addEventListener("click", swallow, { capture: true, once: true });
        setTimeout(() => window.removeEventListener("click", swallow, { capture: true }), 50);
        const to = target(ev.clientX, ev.clientY);
        setDrag(null);
        if (to) onDrop(task, to);
      };
      const cancel = () => {
        stop();
        setDrag(null);
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
      window.addEventListener("pointercancel", cancel);
    },
    [onDrop],
  );

  return { drag, begin };
}
