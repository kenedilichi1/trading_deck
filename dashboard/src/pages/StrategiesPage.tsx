import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { StrategyEntry } from "../api/types";
import { Empty, Loaded } from "../components/States";
import { SessionNotice, useSession } from "../lib/session";
import { useApi } from "../lib/useApi";

function Messages({ items, tone }: { items: string[]; tone: "error" | "muted" }) {
  if (items.length === 0) return null;
  return (
    <ul className={tone}>
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

function Latest({ entry }: { entry: StrategyEntry }) {
  const latest = entry.latest_backtest;
  if (latest === null) return <span className="muted">no backtest yet</span>;
  const m = latest.metrics;
  return (
    <span>
      {latest.pair} · return {m.return_pct.toFixed(2)}% · max DD {m.max_drawdown_pct.toFixed(2)}% ·
      Sharpe {m.sharpe.toFixed(2)} · {m.trades} trades · {latest.verdict ?? "no verdict"}
    </span>
  );
}

function Row({ entry, run }: { entry: StrategyEntry; run: string | null }) {
  const navigate = useNavigate();
  const toRun = (form: "backtest" | "replay") => {
    const params = new URLSearchParams({ form, spec: entry.path });
    if (run !== null) params.set("run", run);
    void navigate({ pathname: "/run", search: `?${params.toString()}` });
  };
  const beat = Object.entries(entry.baselines_to_beat).map(
    ([pair, names]) => `${pair}: ${names.join(", ")}`,
  );
  return (
    <tr aria-label={entry.name ?? entry.path}>
      <td>
        <strong>{entry.name ?? entry.path}</strong>
        <div className="muted">
          <code>{entry.path}</code>
        </div>
      </td>
      <td>{entry.group}</td>
      <td>
        <strong className={entry.ok ? "gain" : "loss"}>{entry.status}</strong>
        <Messages items={entry.errors} tone="error" />
        <Messages items={entry.warnings.map((w) => `warning: ${w}`)} tone="muted" />
      </td>
      <td>
        {entry.pairs.join(", ")} {entry.timeframe ?? ""}
      </td>
      <td>
        {beat.length === 0 ? <span className="muted">none</span> : <Messages items={beat} tone="muted" />}
      </td>
      <td>
        <Latest entry={entry} />
      </td>
      <td className="actions">
        <button
          type="button"
          onClick={() => {
            toRun("backtest");
          }}
        >
          Backtest
        </button>{" "}
        <button
          type="button"
          onClick={() => {
            toRun("replay");
          }}
        >
          Replay
        </button>
      </td>
    </tr>
  );
}

function ValidateAll() {
  const { active } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [started, setStarted] = useState<string | null>(null);
  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const job = await api.startJob({ kind: "strategy_validate", params: { paths: [] } });
      setStarted(job.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div>
      <button
        type="button"
        disabled={!active || busy}
        onClick={() => {
          void start();
        }}
      >
        Validate all
      </button>
      {started !== null && (
        <span className="muted" role="status">
          {" "}
          Validation started as job {started}; see the Jobs page.
        </span>
      )}
      <SessionNotice />
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

export function StrategiesPage() {
  const run = useSearchParams()[0].get("run");
  const { state } = useApi(api.strategies, "strategies");
  return (
    <>
      <h2>Strategies</h2>
      <ValidateAll />
      <Loaded state={state}>
        {(data) =>
          data.strategies.length === 0 ? (
            <Empty>No strategies found in strategies/baselines or strategies/inbox.</Empty>
          ) : (
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Strategy</th>
                    <th>Group</th>
                    <th>Status</th>
                    <th>Pairs</th>
                    <th>Baseline to beat</th>
                    <th>Latest backtest</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {data.strategies.map((entry) => (
                    <Row key={entry.path} entry={entry} run={run} />
                  ))}
                </tbody>
              </table>
            </div>
          )
        }
      </Loaded>
    </>
  );
}
