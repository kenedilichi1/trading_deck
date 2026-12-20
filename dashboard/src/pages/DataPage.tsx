import { useState } from "react";
import { api } from "../api/client";
import type { DataStatus } from "../api/types";
import { JobForm, Text } from "../components/JobForm";
import { JobsPanel, isActive } from "../components/JobsPanel";
import { Empty, Loaded } from "../components/States";
import { when } from "../lib/format";
import { SessionNotice, useSession } from "../lib/session";
import { useApi } from "../lib/useApi";

const PAIRS_LIST = "data-pairs";
const DEFAULT_SYMBOL = "EURUSD";
const REFRESH_MS = 4000;

function StatusTable({ status }: { status: DataStatus }) {
  const stored = status.timeframes.some((t) => t.bars > 0);
  if (!stored) {
    return (
      <Empty>
        No data stored for {status.symbol}. Use Fetch data below to download some.
      </Empty>
    );
  }
  return (
    <table aria-label="Stored bars">
      <thead>
        <tr>
          <th>Timeframe</th>
          <th>Bars</th>
          <th>First bar</th>
          <th>Last bar</th>
        </tr>
      </thead>
      <tbody>
        {status.timeframes.map((t) => (
          <tr key={t.timeframe}>
            <td>{t.timeframe}</td>
            <td>{t.bars.toLocaleString("en-US")}</td>
            <td>{t.first_time === null ? "none" : when(t.first_time)}</td>
            <td>{t.last_time === null ? "none" : when(t.last_time)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RebuildWarning({ days }: { days: string[] }) {
  if (days.length === 0) return null;
  return (
    <div className="kill-banner" role="alert" aria-label={`${String(days.length)} days need a rebuild`}>
      <strong>
        {days.length} {days.length === 1 ? "day needs" : "days need"} a rebuild:
      </strong>{" "}
      these days have stored minutes but no hourly bars. Press Rebuild bars to build them.
      <ul>
        {days.map((day) => (
          <li key={day}>{day}</li>
        ))}
      </ul>
    </div>
  );
}

export function DataPage() {
  const [symbol, setSymbol] = useState(DEFAULT_SYMBOL);
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { active } = useSession();
  const { state: settings } = useApi(api.riskSettings, "risk-settings");
  const { state: jobs } = useApi(() => api.jobs(5), `data-jobs:${String(version)}`, 2000);
  const anyActive = jobs.status === "ready" && jobs.data.some(isActive);
  const { state: status } = useApi(
    () => api.dataStatus(symbol.trim()),
    `data:${symbol.trim()}:${String(version)}:${String(anyActive)}`,
    REFRESH_MS,
  );

  const pairs = settings.status === "ready" ? settings.data.available_pairs : [];
  const started = () => {
    setVersion((n) => n + 1);
  };

  const rebuild = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.startJob({ kind: "rebuild_bars", params: { symbol: symbol.trim() } });
      started();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [fetchSymbol, setFetchSymbol] = useState("");

  return (
    <>
      <h2>Data</h2>
      <p className="muted">
        What price data is stored. Fetching and rebuilding run in the background, one job at a
        time; progress is in the Jobs panel below.
      </p>
      <datalist id={PAIRS_LIST}>
        {pairs.map((p) => (
          <option key={p} value={p} />
        ))}
      </datalist>
      <section aria-label="Stored data" className="card">
        <h3>Stored data</h3>
        <Text label="Status for" value={symbol} onChange={setSymbol} list={PAIRS_LIST} />
        <Loaded state={status}>
          {(data) => (
            <>
              <StatusTable status={data} />
              <p data-testid="sources">
                Sources: {data.sources.length === 0 ? "none" : data.sources.join(", ")}
              </p>
              <RebuildWarning days={data.days_needing_rebuild} />
            </>
          )}
        </Loaded>
        <p>
          <button
            type="button"
            disabled={!active || busy || symbol.trim() === ""}
            onClick={() => {
              void rebuild();
            }}
          >
            Rebuild bars
          </button>{" "}
          <span className="muted">
            Rebuilds M15, H1, H4 and D1 from the stored minutes. Safe to repeat.
          </span>
        </p>
        <SessionNotice />
        {error !== null && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </section>
      <JobForm
        title="Fetch data"
        submitLabel="Start data fetch"
        build={() => ({
          kind: "data_fetch",
          params: { symbol: fetchSymbol.trim() === "" ? symbol.trim() : fetchSymbol.trim(), start, end },
        })}
        onStarted={started}
      >
        <Text label="Symbol" value={fetchSymbol} onChange={setFetchSymbol} list={PAIRS_LIST} required />
        <Text label="Start" value={start} onChange={setStart} type="date" required />
        <Text label="End" value={end} onChange={setEnd} type="date" required />
      </JobForm>
      <JobsPanel limit={5} version={version} />
    </>
  );
}
