import { useEffect, useRef, useState } from "react";

export type Server = {
  id: string;
  pool: "spot" | "on-demand";
  status: "running" | "starting" | "leaving";
  price: number; // Millionths of a dollar per hour.
  pods: number | null;
  seconds_left: number | null;
  notice_seconds: number | null;
};

export type Happening = {
  at: number;
  kind:
    | "ordered"
    | "started"
    | "notice"
    | "empty"
    | "gone"
    | "lost"
    | "returned"
    | "autopilot-on"
    | "autopilot-off";
  server: string | null;
};

export type View = {
  servers: Server[];
  killed: number;
  failed: number | null;
  saved: number | null;
  requests: number | null;
  traffic: number | null;
  autopilot: boolean;
  events: Happening[];
  problem: string | null;
};

export type Series = { label: string; color: string; values: (number | null)[] };

export type Chart = {
  title: string;
  about: string;
  unit: string;
  stacked: boolean;
  series: Series[];
};

export type Charts = { start: number; step: number; charts: Chart[] };

const POLL_MS = 300;
const token = document.querySelector<HTMLMetaElement>('meta[name="ninelives-token"]')!.content;

/** The latest view, whether the dashboard server still answers, and a way to show a newer view. */
export function useView() {
  const [view, setView] = useState<View | null>(null);
  const [connected, setConnected] = useState(true);
  const shownAt = useRef(0);

  function show(next: View) {
    shownAt.current = performance.now();
    setView(next);
  }

  useEffect(() => {
    let stopped = false;
    let timer: number;
    async function poll() {
      const asked = performance.now();
      try {
        const response = await fetch("/api/view", { signal: AbortSignal.timeout(3000) });
        if (!response.ok) throw new Error();
        const next: View = await response.json();
        if (!stopped) {
          // An answer from before a button press is out of date.
          if (asked > shownAt.current) setView(next);
          setConnected(true);
        }
      } catch {
        if (!stopped) setConnected(false);
      }
      if (!stopped) timer = window.setTimeout(poll, POLL_MS);
    }
    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);
  return { view, connected, show };
}

/** The graphs, every 5 seconds. Old ones stay when Prometheus does not answer. */
export function useCharts(): { charts: Charts | null; stale: boolean } {
  const [charts, setCharts] = useState<Charts | null>(null);
  const [stale, setStale] = useState(false);
  useEffect(() => {
    let stopped = false;
    async function read() {
      const response = await fetch("/api/charts").catch(() => null);
      const next: Charts | null = response?.ok ? await response.json() : null;
      if (stopped) return;
      if (next) setCharts(next);
      setStale(!next);
    }
    read();
    const timer = window.setInterval(read, 5000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, []);
  return { charts, stale };
}

/** Press a button and get the new view. Throws an Error with the reason if it was refused. */
async function press(method: string, path: string, body: object): Promise<View> {
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers: { "Content-Type": "application/json", "X-NineLives-Token": token },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("The dashboard server does not answer.");
  }
  if (!response.ok) {
    const answer = await response.json().catch(() => null);
    throw new Error(answer?.detail ?? `Error ${response.status}`);
  }
  return response.json();
}

export const kill = (id: string) => press("POST", "/api/kill", { server_id: id });
export const switchAutopilot = (on: boolean) => press("PUT", "/api/autopilot", { on });
