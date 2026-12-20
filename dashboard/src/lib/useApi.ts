import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";

export type ApiState<T> =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; data: T };

interface Settled<T> {
  key: string;
  state: { status: "error"; message: string } | { status: "ready"; data: T };
}

/** Load `fetcher()` whenever `key` changes (put every input of the request in the key).
 * `reload()` fetches again. */
export function useApi<T>(
  fetcher: () => Promise<T>,
  key: string,
): { state: ApiState<T>; reload: () => void } {
  const [tick, setTick] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const latest = useRef(fetcher);
  useEffect(() => {
    latest.current = fetcher;
  });
  const requestKey = `${key}#${tick}`;

  useEffect(() => {
    let current = true;
    latest
      .current()
      .then((data) => {
        if (current) setSettled({ key: requestKey, state: { status: "ready", data } });
      })
      .catch((error: unknown) => {
        const message = error instanceof ApiError ? error.message : String(error);
        if (current) setSettled({ key: requestKey, state: { status: "error", message } });
      });
    return () => {
      current = false;
    };
  }, [requestKey]);

  const reload = useCallback(() => {
    setTick((n) => n + 1);
  }, []);
  const state: ApiState<T> =
    settled?.key === requestKey ? settled.state : { status: "loading" };
  return { state, reload };
}
