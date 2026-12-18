"use client";

import { useEffect, useRef, useState } from "react";

export const POLL_MS = 2000;
export const BACKOFF_AFTER_MS = 30_000;
export const MAX_POLL_MS = 10_000;
export const COLD_START_MS = 10_000;

/** Delay before the next poll: every 2 s, then exponential back-off after 30 s (spec 02 §2.1). */
export function nextDelay(elapsedMs: number, attempt: number): number {
  if (elapsedMs < BACKOFF_AFTER_MS) return POLL_MS;
  return Math.min(MAX_POLL_MS, POLL_MS * 2 ** Math.max(0, attempt - Math.floor(BACKOFF_AFTER_MS / POLL_MS)));
}

interface PollState<T> {
  data: T | null;
  error: unknown;
  /** The first answer took longer than 10 s: the free server was probably asleep (UI-09). */
  slowStart: boolean;
  elapsedMs: number;
}

/** Calls `load` until `done(data)` is true; survives re-renders, stops on unmount. */
export function usePolling<T>(load: () => Promise<T>, done: (data: T) => boolean, key: string): PollState<T> {
  const [state, setState] = useState<PollState<T>>({ data: null, error: null, slowStart: false, elapsedMs: 0 });
  const loadRef = useRef(load);
  const doneRef = useRef(done);
  useEffect(() => {
    loadRef.current = load;
    doneRef.current = done;
  });

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const started = Date.now();
    let attempt = 0;
    let first = true;
    const slowTimer = setTimeout(() => {
      if (first && !stopped) setState((s) => ({ ...s, slowStart: true }));
    }, COLD_START_MS);

    async function tick() {
      attempt += 1;
      try {
        const data = await loadRef.current();
        if (stopped) return;
        first = false;
        const elapsedMs = Date.now() - started;
        setState((s) => ({ ...s, data, error: null, elapsedMs }));
        if (doneRef.current(data)) return;
        timer = setTimeout(tick, nextDelay(elapsedMs, attempt));
      } catch (error) {
        if (!stopped) setState((s) => ({ ...s, error }));
      }
    }
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
      clearTimeout(slowTimer);
    };
  }, [key]);

  return state;
}
