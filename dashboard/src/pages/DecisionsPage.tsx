import { useState, type SyntheticEvent } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { api, type DecisionFilters } from "../api/client";
import { OUTCOMES, type DecisionRow, type Outcome } from "../api/types";
import type { ShellContext } from "../components/Shell";
import { Empty, ErrorNote, Loaded } from "../components/States";
import { when, words } from "../lib/format";
import { useApi } from "../lib/useApi";

interface Filters {
  outcome: Outcome | "";
  strategy: string;
  since: string; // a date, yyyy-mm-dd, or ""
}

const NO_FILTERS: Filters = { outcome: "", strategy: "", since: "" };

function toQuery(f: Filters): DecisionFilters {
  return {
    outcome: f.outcome,
    strategy: f.strategy.trim(),
    since: f.since === "" ? undefined : `${f.since}T00:00:00Z`,
  };
}

function FilterBar(props: { applied: Filters; onApply: (f: Filters) => void }) {
  const [draft, setDraft] = useState<Filters>(props.applied);
  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    props.onApply(draft);
  };
  return (
    <form className="filters" onSubmit={submit}>
      <label>
        Outcome
        <select
          value={draft.outcome}
          onChange={(e) => {
            setDraft({ ...draft, outcome: e.target.value as Outcome | "" });
          }}
        >
          <option value="">All</option>
          {OUTCOMES.map((o) => (
            <option key={o} value={o}>
              {words(o)}
            </option>
          ))}
        </select>
      </label>
      <label>
        Strategy
        <input
          value={draft.strategy}
          onChange={(e) => {
            setDraft({ ...draft, strategy: e.target.value });
          }}
        />
      </label>
      <label>
        Since
        <input
          type="date"
          value={draft.since}
          onChange={(e) => {
            setDraft({ ...draft, since: e.target.value });
          }}
        />
      </label>
      <button type="submit">Apply filters</button>
      <button
        type="button"
        onClick={() => {
          setDraft(NO_FILTERS);
          props.onApply(NO_FILTERS);
        }}
      >
        Clear
      </button>
    </form>
  );
}

function casesSummary(row: DecisionRow): string {
  if (row.bull_case.length === 0 && row.bear_case.length === 0) return "none (M4)";
  return `${row.bull_case.length} bull · ${row.bear_case.length} bear`;
}

function DecisionTable({ rows, search }: { rows: DecisionRow[]; search: string }) {
  return (
    <div className="scroll">
      <table aria-label="Decisions">
        <thead>
          <tr>
            <th>Time</th>
            <th>Strategy</th>
            <th>Symbol</th>
            <th>Side</th>
            <th>Outcome</th>
            <th>Reasons</th>
            <th>Order</th>
            <th>Cases</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((d) => (
            <tr key={d.id}>
              <td>{when(d.time)}</td>
              <td>
                <Link to={{ pathname: `/decisions/${d.id}`, search }}>{d.strategy}</Link>
              </td>
              <td>{d.symbol}</td>
              <td>{d.side}</td>
              <td>
                <span className="outcome" data-outcome={d.outcome}>
                  {words(d.outcome)}
                </span>
              </td>
              <td>{d.reasons.join("; ")}</td>
              <td>{d.order_status ?? "none"}</td>
              <td className="muted">{casesSummary(d)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface MorePages {
  key: string;
  rows: DecisionRow[];
  next: string | null;
}

export function DecisionsPage() {
  const { run } = useOutletContext<ShellContext>();
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [more, setMore] = useState<MorePages | null>(null);
  const [moreError, setMoreError] = useState<string | null>(null);
  const key = `${run}|${JSON.stringify(filters)}`;
  const first = useApi(() => api.decisions(run, toQuery(filters)), key);
  const search = `?run=${encodeURIComponent(run)}`;
  const extra = more?.key === key ? more : null;

  const loadMore = async (cursor: string) => {
    setMoreError(null);
    try {
      const page = await api.decisions(run, { ...toQuery(filters), before: cursor });
      setMore({ key, rows: [...(extra?.rows ?? []), ...page.items], next: page.next_before });
    } catch (error) {
      setMoreError(error instanceof Error ? error.message : String(error));
    }
  };

  return (
    <>
      <h2>Decisions</h2>
      <FilterBar applied={filters} onApply={setFilters} />
      <Loaded state={first.state}>
        {(page) => {
          const rows = [...page.items, ...(extra?.rows ?? [])];
          const next = extra === null ? page.next_before : extra.next;
          if (rows.length === 0) {
            const filtered = JSON.stringify(filters) !== JSON.stringify(NO_FILTERS);
            return (
              <Empty>
                {filtered ? "No decisions match these filters." : "No decisions yet in this run."}
              </Empty>
            );
          }
          return (
            <>
              <DecisionTable rows={rows} search={search} />
              {moreError !== null && <ErrorNote message={moreError} />}
              {next !== null && (
                <button
                  type="button"
                  onClick={() => {
                    void loadMore(next);
                  }}
                >
                  Load more
                </button>
              )}
            </>
          );
        }}
      </Loaded>
    </>
  );
}
