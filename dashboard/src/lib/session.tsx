import { Alert } from "@mantine/core";
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { api, setCsrf } from "../api/client";

export interface SessionState {
  /** The first answer has arrived (so "no session" is a fact, not just "not yet"). */
  loaded: boolean;
  /** Write controls may be used: signed in, or sign-in is off. */
  active: boolean;
  /** Sign-in is on (`--require-sign-in`). When false, no session is ever needed. */
  required: boolean;
}

const SessionContext = createContext<SessionState>({ loaded: false, active: false, required: true });

/** Opens the session on load. A `?token=` in the URL is traded once for the session and
 * removed from the address bar; without one, a session that is already open (after a reload)
 * is recovered. The CSRF value lives in memory only. */
export function SessionProvider({ children }: { children: ReactNode }) {
  const [params, setParams] = useSearchParams();
  const [state, setState] = useState<SessionState>({ loaded: false, active: false, required: true });
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    // With sign-in on, the sign-in link is http://127.0.0.1:8765/?token=..., which puts the
    // token in the real query string, before the `#`, where the hash router's params don't look.
    const pageQuery = new URLSearchParams(window.location.search);
    const token = params.get("token") ?? pageQuery.get("token");
    if (pageQuery.has("token")) {
      pageQuery.delete("token");
      const query = pageQuery.toString();
      const clean = `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`;
      window.history.replaceState(window.history.state, "", clean);
    }
    const settle = (active: boolean, csrf: string | null, required = true) => {
      setCsrf(active ? csrf : null);
      setState({ loaded: true, active, required });
    };
    if (token !== null) {
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          next.delete("token");
          return next;
        },
        { replace: true },
      );
      api
        .openSession(token)
        .then((s) => {
          settle(s.active, s.csrf, s.required);
        })
        .catch(() => {
          settle(false, null);
        });
      return;
    }
    api
      .session()
      .then((s) => {
        settle(s.active, s.csrf, s.required);
      })
      .catch(() => {
        settle(false, null);
      });
  }, [params, setParams]);

  return <SessionContext.Provider value={state}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionState {
  return useContext(SessionContext);
}

/** Shown beside write controls while sign-in is on and there is no session. */
export function SessionNotice() {
  const { loaded, active, required } = useSession();
  if (!loaded || active || !required) return null;
  return (
    <Alert color="yellow" variant="light" role="status">
      Sign-in is on: open the dashboard from its sign-in link to make changes. Reading still works.
    </Alert>
  );
}
