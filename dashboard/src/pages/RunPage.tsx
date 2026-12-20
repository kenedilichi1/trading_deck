import { useState, type ReactNode, type SyntheticEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { JobRequest, StrategyEntry } from "../api/types";
import { JobsPanel } from "../components/JobsPanel";
import { useApi } from "../lib/useApi";
import { SessionNotice, useSession } from "../lib/session";

const PAIRS_LIST = "run-pairs";

/** One form that starts one job. The write controls are off until there is a session. */
function JobForm(props: {
  title: string;
  submitLabel: string;
  highlighted?: boolean;
  build: () => JobRequest;
  onStarted: () => void;
  children: ReactNode;
}) {
  const { active } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: SyntheticEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.startJob(props.build());
      props.onStarted();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      aria-label={props.title}
      className={props.highlighted ? "card prefilled" : "card"}
    >
      <h3>{props.title}</h3>
      <form
        onSubmit={(e) => {
          void submit(e);
        }}
      >
        <fieldset disabled={!active} className="form-grid">
          {props.children}
          <div>
            <button type="submit" disabled={!active || busy}>
              {props.submitLabel}
            </button>
          </div>
        </fieldset>
        <SessionNotice />
        {error !== null && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </form>
    </section>
  );
}

function StrategyPicker(props: {
  strategies: StrategyEntry[];
  value: string;
  disabled?: boolean;
  onChange: (path: string) => void;
}) {
  return (
    <label>
      Strategy
      <select
        value={props.value}
        disabled={props.disabled}
        onChange={(e) => {
          props.onChange(e.target.value);
        }}
      >
        {props.strategies.map((s) => (
          <option key={s.path} value={s.path} disabled={!s.ok}>
            {s.name ?? s.path} ({s.group}
            {s.ok ? "" : ", invalid"})
          </option>
        ))}
      </select>
    </label>
  );
}

function Text(props: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  type?: "text" | "date" | "number";
  list?: string;
  required?: boolean;
  step?: string;
}) {
  return (
    <label>
      {props.label}
      <input
        type={props.type ?? "text"}
        value={props.value}
        list={props.list}
        required={props.required}
        step={props.step}
        onChange={(e) => {
          props.onChange(e.target.value);
        }}
      />
    </label>
  );
}

function BacktestForm(props: {
  strategies: StrategyEntry[];
  spec: string;
  setSpec: (s: string) => void;
  highlighted: boolean;
  onStarted: () => void;
}) {
  const [baselines, setBaselines] = useState(false);
  const [pair, setPair] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const build = (): JobRequest => {
    const params = {
      ...(pair === "" ? {} : { pair }),
      ...(start === "" ? {} : { start }),
      ...(end === "" ? {} : { end }),
    };
    return baselines
      ? { kind: "backtest", params: { baselines: true, ...params } }
      : { kind: "backtest", params: { spec: props.spec, baselines: false, ...params } };
  };
  return (
    <JobForm
      title="Backtest"
      submitLabel="Start backtest"
      highlighted={props.highlighted}
      build={build}
      onStarted={props.onStarted}
    >
      <label>
        <input
          type="checkbox"
          checked={baselines}
          onChange={(e) => {
            setBaselines(e.target.checked);
          }}
        />
        All baselines
      </label>
      <StrategyPicker
        strategies={props.strategies}
        value={props.spec}
        disabled={baselines}
        onChange={props.setSpec}
      />
      <Text label="Pair (optional)" value={pair} onChange={setPair} list={PAIRS_LIST} />
      <Text label="Start (optional)" value={start} onChange={setStart} type="date" />
      <Text label="End (optional)" value={end} onChange={setEnd} type="date" />
    </JobForm>
  );
}

function ReplayForm(props: {
  strategies: StrategyEntry[];
  spec: string;
  setSpec: (s: string) => void;
  highlighted: boolean;
  onStarted: () => void;
}) {
  const [pair, setPair] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [balance, setBalance] = useState("10000");
  const build = (): JobRequest => ({
    kind: "replay",
    params: {
      spec: props.spec,
      ...(pair === "" ? {} : { pair }),
      start,
      end,
      balance,
    },
  });
  return (
    <JobForm
      title="Replay"
      submitLabel="Start replay"
      highlighted={props.highlighted}
      build={build}
      onStarted={props.onStarted}
    >
      <StrategyPicker strategies={props.strategies} value={props.spec} onChange={props.setSpec} />
      <Text label="Pair (optional)" value={pair} onChange={setPair} list={PAIRS_LIST} />
      <Text label="Start" value={start} onChange={setStart} type="date" required />
      <Text label="End" value={end} onChange={setEnd} type="date" required />
      <Text label="Balance" value={balance} onChange={setBalance} type="number" step="any" required />
    </JobForm>
  );
}

function FetchForm({ onStarted }: { onStarted: () => void }) {
  const [symbol, setSymbol] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  return (
    <JobForm
      title="Fetch data"
      submitLabel="Start data fetch"
      build={() => ({ kind: "data_fetch", params: { symbol, start, end } })}
      onStarted={onStarted}
    >
      <Text label="Symbol" value={symbol} onChange={setSymbol} list={PAIRS_LIST} required />
      <Text label="Start" value={start} onChange={setStart} type="date" required />
      <Text label="End" value={end} onChange={setEnd} type="date" required />
    </JobForm>
  );
}

export function RunPage() {
  const [params] = useSearchParams();
  const { state: strategies } = useApi(api.strategies, "strategies");
  const { state: settings } = useApi(api.riskSettings, "risk-settings");
  const [version, setVersion] = useState(0);
  const [chosen, setChosen] = useState<string | null>(null);

  const list = strategies.status === "ready" ? strategies.data.strategies : [];
  const spec = chosen ?? params.get("spec") ?? list.find((s) => s.ok)?.path ?? "";
  const pairs = new Set<string>(list.flatMap((s) => s.pairs));
  if (settings.status === "ready") for (const p of settings.data.available_pairs) pairs.add(p);
  const form = params.get("form");
  const started = () => {
    setVersion((n) => n + 1);
  };

  return (
    <>
      <h2>Run</h2>
      <p className="muted">
        Each job runs in the background, one at a time. Progress and results are in the Jobs panel
        below.
      </p>
      {strategies.status === "error" && (
        <p className="error" role="alert">
          Could not load the strategies: {strategies.message}
        </p>
      )}
      <datalist id={PAIRS_LIST}>
        {[...pairs].sort().map((p) => (
          <option key={p} value={p} />
        ))}
      </datalist>
      <div className="columns">
        <BacktestForm
          strategies={list}
          spec={spec}
          setSpec={setChosen}
          highlighted={form === "backtest"}
          onStarted={started}
        />
        <ReplayForm
          strategies={list}
          spec={spec}
          setSpec={setChosen}
          highlighted={form === "replay"}
          onStarted={started}
        />
        <FetchForm onStarted={started} />
      </div>
      <JobsPanel limit={5} version={version} />
    </>
  );
}
