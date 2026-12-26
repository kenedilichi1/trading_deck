import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";

export type ApiState<T> =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; data: T };

interface Settled<T> {
  key: string;
  state: { status: "error"; message: string } | { status: "ready"; data: T };
  /** When this result arrived (ms since epoch). */
  at: number;
}

/** Milliseconds until the next refresh of `data`, or null to stop refreshing. */
export type Refresh<T> = number | ((data: T) => number | null);

/** Load `fetcher()` whenever `key` changes (put every input of the request in the key).
 * `reload()` fetches again, showing "loading" meanwhile. `refresh` fetches again in the
 * background after that delay, keeping the data on screen; a failed refresh keeps the old
 * data and tries again. */
export function useApi<T>(
  fetcher: () => Promise<T>,
  key: string,
  refresh?: Refresh<T>,
): { state: ApiState<T>; reload: () => void; updatedAt: string | null } {
  const [tick, setTick] = useState(0);
  const [poll, setPoll] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const latest = useRef(fetcher);
  const latestRefresh = useRef(refresh);
  const lastPoll = useRef(0);
  useEffect(() => {
    latest.current = fetcher;
    latestRefresh.current = refresh;
  });
  const requestKey = `${key}#${tick}`;

  useEffect(() => {
    let current = true;
    const polling = poll !== lastPoll.current;
    lastPoll.current = poll;
    latest
      .current()
      .then((data) => {
        if (current)
          setSettled({
            key: requestKey,
            state: { status: "ready", data },
            at: Date.now(),
          });
      })
      .catch((error: unknown) => {
        const message =
          error instanceof ApiError ? error.message : String(error);
        if (!current) return;
        setSettled((previous) =>
          polling &&
          previous?.key === requestKey &&
          previous.state.status === "ready"
            ? { ...previous } // keep what is on screen, and keep refreshing
            : {
                key: requestKey,
                state: { status: "error", message },
                at: Date.now(),
              },
        );
      });
    return () => {
      current = false;
    };
  }, [requestKey, poll]);

  useEffect(() => {
    if (settled?.state.status !== "ready") return;
    const rule = latestRefresh.current;
    const delay =
      typeof rule === "function" ? rule(settled.state.data) : (rule ?? null);
    if (delay === null) return;
    const timer = setTimeout(() => {
      setPoll((n) => n + 1);
    }, delay);
    return () => {
      clearTimeout(timer);
    };
  }, [settled]);

  const reload = useCallback(() => {
    setTick((n) => n + 1);
  }, []);
  const state: ApiState<T> =
    settled?.key === requestKey ? settled.state : { status: "loading" };
  const updatedAt =
    settled?.key === requestKey && settled.state.status === "ready"
      ? new Date(settled.at).toISOString()
      : null;
  return { state, reload, updatedAt };
}
