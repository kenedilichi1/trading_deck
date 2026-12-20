import { useEffect, useRef, type ReactNode } from "react";
import { Navigate, NavLink, Outlet, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { AccountMode, Overview, RunInfo } from "../api/types";
import { useSession } from "../lib/session";
import { useApi } from "../lib/useApi";
import { Empty, ErrorNote, Loading } from "./States";

export interface ShellContext {
  run: string;
  overview: Overview;
  reloadOverview: () => void;
}

const NAV = [
  { to: "/", label: "Overview", end: true },
  { to: "/decisions", label: "Decisions", end: false },
  { to: "/journal", label: "Journal", end: false },
  { to: "/system", label: "System", end: false },
  { to: "/run", label: "Run", end: false },
  { to: "/data", label: "Data", end: false },
  { to: "/jobs", label: "Jobs", end: false },
  { to: "/strategies", label: "Strategies", end: false },
  { to: "/settings", label: "Settings", end: false },
];

/** Pages that work without a run (a fresh desk has none yet) */
const CONTROL_PATHS = ["/run", "/data", "/jobs", "/strategies", "/settings"];
const REFRESH_MS = 5000;

export function ModeBadge({ mode }: { mode: AccountMode | null }) {
  const shown = mode === null ? "…" : mode === "unknown" ? "MODE UNKNOWN" : mode.toUpperCase();
  return (
    <span
      className="mode-badge"
      data-testid="mode-badge"
      data-mode={mode ?? "loading"}
      title={mode === "live" ? "Real money" : "Account mode"}
    >
      {mode === "live" ? "LIVE · REAL MONEY" : shown}
    </span>
  );
}

/** Shown only when sign-in is on and the browser has no session: write controls are greyed
 * out until then. With sign-in off (the default) there is nothing to show. */
function SignInBanner() {
  const session = useSession();
  if (!session.loaded || session.active || !session.required) return null;
  return (
    <div className="signin-banner" role="status" aria-label="Not signed in">
      <strong>Not signed in: view only.</strong> To make changes, open the dashboard from its
      sign-in link.
    </div>
  );
}

function Header(props: {
  runs: RunInfo[];
  run: string | null;
  mode: AccountMode | null;
  onRun: (id: string) => void;
}) {
  const search = props.run === null ? "" : `?run=${encodeURIComponent(props.run)}`;
  return (
    <>
    <header className="app-header">
      <h1>Desk</h1>
      <ModeBadge mode={props.mode} />
      <label className="run-select">
        Run
        <select value={props.run ?? ""} onChange={(e) => {
            props.onRun(e.target.value);
          }}>
          {props.runs.map((r) => (
            <option key={r.id} value={r.id}>
              {r.label} ({r.kind})
            </option>
          ))}
        </select>
      </label>
      <nav aria-label="Pages">
        {NAV.map((item) => (
          <NavLink key={item.label} to={{ pathname: item.to, search }} end={item.end}>
            {item.label}
          </NavLink>
        ))}
      </nav>
    </header>
      <SignInBanner />
    </>
  );
}

function RunShell({ run, runs }: { run: string; runs: RunInfo[] }) {
  const navigate = useNavigate();
  const location = useLocation();
  const { state, reload } = useApi(() => api.overview(run), run, REFRESH_MS);
  const mode = state.status === "ready" ? state.data.account_mode : null;

  const choose = (id: string) => {
    // A decision belongs to one run, so go back to the list when the run changes.
    const pathname = location.pathname.startsWith("/decisions/") ? "/decisions" : location.pathname;
    void navigate({ pathname, search: `?run=${encodeURIComponent(id)}` });
  };

  return (
    <>
      <Header runs={runs} run={run} mode={mode} onRun={choose} />
      {state.status === "ready" && state.data.kill_switch.engaged && (
        <div className="kill-banner" role="alert">
          <strong>KILL SWITCH ENGAGED</strong>
          {state.data.kill_switch.reason !== null && <span> {state.data.kill_switch.reason}</span>}
        </div>
      )}
      <main>
        {state.status === "loading" && <Loading />}
        {state.status === "error" && <ErrorNote message={state.message} />}
        {state.status === "ready" && (
          <Outlet context={{ run, overview: state.data, reloadOverview: reload } satisfies ShellContext} />
        )}
      </main>
    </>
  );
}

/** The page chrome without a run to show: only the pages that need none are open. */
function RunlessShell({ runs, children }: { runs: RunInfo[]; children: ReactNode }) {
  const location = useLocation();
  const control = CONTROL_PATHS.some((p) => location.pathname.startsWith(p));
  return (
    <>
      <Header runs={runs} run={null} mode={null} onRun={() => undefined} />
      <main>{control ? <Outlet context={undefined} /> : children}</main>
    </>
  );
}

export function Shell() {
  const [params] = useSearchParams();
  const { state, reload } = useApi(api.runs, "runs");
  const run = params.get("run");

  // A run made after the list was loaded (a replay job just finished) is not in it yet.
  const known = state.status === "ready" && run !== null && state.data.some((r) => r.id === run);
  const reloadedFor = useRef<string | null>(null);
  useEffect(() => {
    if (state.status === "ready" && run !== null && !known && reloadedFor.current !== run) {
      reloadedFor.current = run;
      reload();
    }
  }, [state.status, run, known, reload]);

  if (state.status === "loading") return <Loading />;
  if (state.status === "error") {
    return (
      <RunlessShell runs={[]}>
        <ErrorNote message={state.message} />
      </RunlessShell>
    );
  }
  const first = state.data[0];
  if (first === undefined) {
    return (
      <RunlessShell runs={[]}>
        <Empty>
          No runs yet. Fetch some price data and replay a strategy from the Run page:{" "}
          <NavLink to="/run">Go to Run</NavLink>.
        </Empty>
      </RunlessShell>
    );
  }
  if (run === null) return <Navigate replace to={{ search: `?run=${encodeURIComponent(first.id)}` }} />;
  return <RunShell run={run} runs={state.data} />;
}
