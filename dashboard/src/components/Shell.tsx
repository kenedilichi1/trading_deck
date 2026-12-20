import { Navigate, NavLink, Outlet, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { AccountMode, Overview, RunInfo } from "../api/types";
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
];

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

function Header(props: {
  runs: RunInfo[];
  run: string | null;
  mode: AccountMode | null;
  onRun: (id: string) => void;
}) {
  const search = props.run === null ? "" : `?run=${encodeURIComponent(props.run)}`;
  return (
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
  );
}

function RunShell({ run, runs }: { run: string; runs: RunInfo[] }) {
  const navigate = useNavigate();
  const location = useLocation();
  const { state, reload } = useApi(() => api.overview(run), run);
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

export function Shell() {
  const [params] = useSearchParams();
  const { state } = useApi(api.runs, "runs");
  const run = params.get("run");

  if (state.status === "loading") return <Loading />;
  if (state.status === "error") {
    return (
      <>
        <Header runs={[]} run={null} mode={null} onRun={() => undefined} />
        <main>
          <ErrorNote message={state.message} />
        </main>
      </>
    );
  }
  const first = state.data[0];
  if (first === undefined) {
    return (
      <>
        <Header runs={[]} run={null} mode={null} onRun={() => undefined} />
        <main>
          <Empty>
            No runs yet. Run a replay (<code>desk replay</code>) or start the desk, then reload.
          </Empty>
        </main>
      </>
    );
  }
  if (run === null) return <Navigate replace to={{ search: `?run=${encodeURIComponent(first.id)}` }} />;
  return <RunShell run={run} runs={state.data} />;
}
