import { useState } from "react";
import { api } from "../api/client";
import { ACTIVE_STATUSES, type Job } from "../api/types";
import { when } from "../lib/format";
import { useSession } from "../lib/session";
import { useApi } from "../lib/useApi";
import { BacktestView, DataFetchView, RebuildView, ReplayView, ValidateView } from "./JobResults";
import { Empty, Loaded } from "./States";

const POLL_MS = 2000;
const LOG_TAIL = 8;

const KIND_LABEL: Record<Job["kind"], string> = {
  data_fetch: "Fetch data",
  rebuild_bars: "Rebuild bars",
  strategy_validate: "Validate strategies",
  backtest: "Backtest",
  replay: "Replay",
};

export const isActive = (job: Job): boolean => ACTIVE_STATUSES.includes(job.status);

function Result({ job }: { job: Job }) {
  const result = job.result;
  if (result === null || result === undefined) return null;
  switch (result.kind) {
    case "backtest":
      return <BacktestView result={result} />;
    case "replay":
      return <ReplayView result={result} />;
    case "data_fetch":
      return <DataFetchView result={result} />;
    case "rebuild_bars":
      return <RebuildView result={result} />;
    case "strategy_validate":
      return <ValidateView result={result} />;
  }
}

function JobCard({ job, onChanged }: { job: Job; onChanged: () => void }) {
  const { active: hasSession } = useSession();
  const [error, setError] = useState<string | null>(null);
  const cancel = async () => {
    setError(null);
    try {
      await api.cancelJob(job.id);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <article className="card job" aria-label={`Job ${job.id}`} data-status={job.status}>
      <h3>
        {KIND_LABEL[job.kind]} <span className="muted">{job.id}</span>{" "}
        <span className="job-status" data-status={job.status}>
          {job.status}
        </span>
      </h3>
      <p className="muted">Queued {when(job.created_at)}</p>
      {job.progress !== null && job.progress !== undefined && (
        <progress
          aria-label={`Progress of job ${job.id}`}
          value={job.progress}
          max={1}
        />
      )}
      {job.log !== undefined && job.log.length > 0 && (
        <pre className="log" aria-label={`Log of job ${job.id}`}>
          {job.log.slice(-LOG_TAIL).join("\n")}
        </pre>
      )}
      {job.error !== null && job.error !== undefined && (
        <p className="error" role="alert">
          {job.error}
        </p>
      )}
      <Result job={job} />
      {isActive(job) && (
        <button
          type="button"
          disabled={!hasSession || job.cancel_requested}
          onClick={() => {
            void cancel();
          }}
        >
          Cancel job
        </button>
      )}
      {error !== null && (
        <p className="error" role="alert">
          Could not cancel: {error}
        </p>
      )}
    </article>
  );
}

/** The newest jobs first. Polls every 2 s while any is queued or running. `version` is bumped
 * by a page that has just started a job, to show it at once. */
export function JobsPanel({ limit = 50, version = 0 }: { limit?: number; version?: number }) {
  const { state, reload } = useApi(
    () => api.jobs(limit),
    `jobs:${String(limit)}:${String(version)}`,
    (jobs) => (jobs.some(isActive) ? POLL_MS : null),
  );
  return (
    <section aria-label="Jobs">
      <h2>Jobs</h2>
      <Loaded state={state}>
        {(jobs) =>
          jobs.length === 0 ? (
            <Empty>No jobs yet. Start one from the Run page.</Empty>
          ) : (
            jobs.map((job) => <JobCard key={job.id} job={job} onChanged={reload} />)
          )
        }
      </Loaded>
    </section>
  );
}
