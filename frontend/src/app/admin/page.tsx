"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { ArrowRight, RotateCcw } from "lucide-react";
import { Avatar, PageHead, Spinner } from "@/components/ui";
import { ago, usd } from "@/lib/format";
import { USING_FIXTURES, apiUrl, useFactory, useNow, type Connection } from "@/lib/useFactory";

const CONNECTION: Record<Connection, { label: string; cls: string }> = {
  live: { label: "Connected", cls: "text-green" },
  connecting: { label: "Connecting…", cls: "text-ink-2" },
  disconnected: { label: "Not connected", cls: "text-red" },
  fixtures: { label: "Sample data", cls: "text-decide" },
};

export default function AdminPage() {
  const { snapshot, connection } = useFactory();
  const now = useNow();
  if (!snapshot) return null;
  const replay = snapshot.mode === "replay";
  const online = snapshot.teammates.filter((t) => t.online).length;

  return (
    <>
      <PageHead title="Settings" sub="See who is online, what Grok has cost, and control replays" />
      <div className="flex max-w-5xl flex-col gap-6 p-7 max-lg:gap-5 max-lg:p-4">
        <div className="grid grid-cols-4 gap-3 max-lg:grid-cols-2">
          <Stat label="Showing" value={USING_FIXTURES ? "Sample data" : replay ? "Recording" : "Live work"} />
          <Stat label="Connection" value={CONNECTION[connection].label} cls={CONNECTION[connection].cls} />
          <Stat label="People online" value={`${online} of ${snapshot.teammates.length}`} />
          <Stat label="Spent on Grok" value={usd(snapshot.grok_spend_usd)} />
        </div>

        <RestartReplay replay={replay} />

        <section className="card">
          <h2 className="border-b border-line px-6 py-4 text-lg font-semibold tracking-tight max-md:px-4">Team</h2>
          <ul className="divide-y divide-line">
            {snapshot.teammates.map((t) => (
              <li key={t.id} className="flex items-center gap-4 px-6 py-3.5 max-md:flex-wrap max-md:gap-x-3 max-md:gap-y-0.5 max-md:px-4">
                <span className="relative">
                  <Avatar teammate={t} size={38} />
                  {t.online && <span className="absolute -right-0.5 -bottom-0.5 size-3 rounded-full bg-green ring-2 ring-card" />}
                </span>
                <div className="min-w-0 flex-1 max-md:basis-[calc(100%-3.25rem)]">
                  <p className="font-medium">{t.name}</p>
                  <p className="text-[15px] text-ink-3">{t.role}</p>
                </div>
                <span className={`text-[15px] tabular-nums max-md:pl-[50px] ${t.online ? "font-medium text-green" : "text-ink-3"}`}>
                  {t.online ? "Online" : t.last_seen ? `Last seen ${ago(t.last_seen, now)}` : "Offline"}
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section className="card divide-y divide-line">
          <h2 className="px-6 py-4 text-lg font-semibold tracking-tight max-md:px-4">This board</h2>
          <div className="flex items-center gap-3 px-6 py-4 max-md:px-4">
            <span className="w-36 shrink-0 text-[15px] text-ink-3 max-md:w-28">Server address</span>
            <span className="min-w-0 flex-1 truncate text-base max-md:break-words max-md:whitespace-normal">{USING_FIXTURES ? "None, showing sample data" : apiUrl()}</span>
          </div>
          <Link href="/factory" className="flex items-center gap-3 px-6 py-4 transition-colors hover:bg-hover max-md:px-4">
            <span className="w-36 shrink-0 text-[15px] text-ink-3 max-md:w-28">Playbook</span>
            <span className="flex-1 text-base">See how our agents should work</span>
            <ArrowRight size={17} className="text-ink-3" aria-hidden />
          </Link>
        </section>
      </div>
    </>
  );
}

/** The server restarts playback for every open board, and answers 409 outside Replay Mode. */
function RestartReplay({ replay }: { replay: boolean }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const inFlight = useRef(false);

  const restart = async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setResult(null);
    try {
      const res = await fetch(`${apiUrl()}/api/replay/restart`, { method: "POST" });
      if (res.ok) {
        setResult({ ok: true, text: "The recording is playing from the beginning." });
      } else {
        const body = (await res.json().catch(() => null)) as { detail?: unknown } | null;
        const why = typeof body?.detail === "string" ? body.detail : `The server answered with error ${res.status}.`;
        setResult({ ok: false, text: `The replay did not restart. ${why}` });
      }
    } catch {
      setResult({ ok: false, text: "The replay did not restart. The server didn't answer." });
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return (
    <section className="card flex flex-wrap items-center gap-x-6 gap-y-4 p-6 max-md:p-4">
      <div className="min-w-0 flex-1 max-md:basis-full">
        <h2 className="text-lg font-semibold tracking-tight">Replay</h2>
        <p className="text-[15px] text-ink-3">
          {USING_FIXTURES
            ? "The board is showing sample data, so there is no recording to restart."
            : replay
              ? "Play the recording again from the beginning, on every open board."
              : "The board is showing live work, so there is no recording to restart. This button works when the server is started in replay mode."}
        </p>
      </div>
      <button type="button" className="btn btn-primary h-11 px-5 text-base max-md:w-full" disabled={!replay || USING_FIXTURES || busy} onClick={restart}>
        {busy ? <Spinner /> : <RotateCcw size={18} aria-hidden />} {busy ? "Restarting…" : "Restart replay"}
      </button>
      <div role="status" aria-live="polite" className={result ? "w-full" : "sr-only"}>
        {result && (
          <p className={`rounded-xl px-4 py-3 text-[15px] font-medium ${result.ok ? "bg-green-bg text-green" : "bg-red-bg text-red"}`}>{result.text}</p>
        )}
      </div>
    </section>
  );
}

function Stat({ label, value, cls = "" }: { label: string; value: string; cls?: string }) {
  return (
    <div className="card px-5 py-4">
      <p className="text-[15px] text-ink-3">{label}</p>
      <p className={`mt-0.5 text-2xl font-semibold tracking-tight tabular-nums ${cls}`}>{value}</p>
    </div>
  );
}
