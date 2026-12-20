import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { api, setCsrf } from "../api/client";

export interface SessionState {
  /** The first answer has arrived (so "no session" is a fact, not just "not yet"). */
  loaded: boolean;
  /** The owner has a session: write controls may be used. */
  active: boolean;
}

const SessionContext = createContext<SessionState>({ loaded: false, active: false });

/** Opens the session on load. A `?token=` in the URL is traded once for the session and
 * removed from the address bar; without one, a session that is already open (after a reload)
 * is recovered. The CSRF value lives in memory only. */
export function SessionProvider({ children }: { children: ReactNode }) {
  const [params, setParams] = useSearchParams();
  const [state, setState] = useState<SessionState>({ loaded: false, active: false });
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    // `desk dashboard` prints http://127.0.0.1:8765/?token=..., which puts the token in the
    // real query string, before the `#`, where the hash router's params don't look.
    const pageQuery = new URLSearchParams(window.location.search);
    const token = params.get("token") ?? pageQuery.get("token");
    if (pageQuery.has("token")) {
      pageQuery.delete("token");
      const query = pageQuery.toString();
      const clean = `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`;
      window.history.replaceState(window.history.state, "", clean);
    }
    const settle = (active: boolean, csrf: string | null) => {
      setCsrf(active ? csrf : null);
      setState({ loaded: true, active });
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
          settle(s.active, s.csrf);
        })
        .catch(() => {
          settle(false, null);
        });
      return;
    }
    api
      .session()
      .then((s) => {
        settle(s.active, s.csrf);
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

/** Shown beside write controls while there is no session. */
export function SessionNotice() {
  const { loaded, active } = useSession();
  if (!loaded || active) return null;
  return (
    <p className="session-notice" role="status">
      Open the link printed by <code>desk dashboard</code> to make changes. Reading still works.
    </p>
  );
}
