import { useNavigate } from "react-router-dom";
import type {
  BacktestResult,
  DataFetchResult,
  Metrics,
  RebuildBarsResult,
  ReplayResult,
  StrategyValidateResult,
} from "../api/types";

const fixed = (value: number | null, digits = 2): string =>
  value === null ? "n/a" : value.toFixed(digits);

export function MetricsTable({ metrics }: { metrics: Metrics }) {
  const rows: [string, string][] = [
    ["Net P&L", fixed(metrics.net_pnl)],
    ["Return %", fixed(metrics.return_pct)],
    ["Max drawdown %", fixed(metrics.max_drawdown_pct)],
    ["Sharpe", fixed(metrics.sharpe)],
    ["Profit factor", fixed(metrics.profit_factor)],
    ["Win rate %", fixed(metrics.win_rate_pct, 1)],
    ["Trades", String(metrics.trades)],
    ["Average R", fixed(metrics.average_r)],
  ];
  return (
    <dl className="policy">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function List({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <div>
      <strong>{title}</strong>
      <ul>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

export function BacktestView({ result }: { result: BacktestResult }) {
  return (
    <div className="result" data-testid="backtest-result">
      {result.runs.map((run) => (
        <div key={`${run.strategy}-${run.pair}-${run.report_json}`} className="result-run">
          <h4>
            {run.strategy} · {run.pair} · {run.timeframe}
          </h4>
          <MetricsTable metrics={run.metrics} />
          <p>
            Verdict: <strong>{run.verdict ?? "no baseline comparison"}</strong>
          </p>
          <List title="Warnings" items={run.warnings} />
          <p className="muted">
            Report: <code>{run.report_markdown}</code> and <code>{run.report_json}</code>
          </p>
        </div>
      ))}
      <List title="Skipped" items={result.skipped} />
      <List title="Problems" items={result.problems} />
    </div>
  );
}

export function ReplayView({ result }: { result: ReplayResult }) {
  const navigate = useNavigate();
  const decisions = Object.entries(result.decisions).map(([k, n]) => `${k.replaceAll("_", " ")}: ${String(n)}`);
  return (
    <div className="result" data-testid="replay-result">
      <dl className="policy">
        {(
          [
            ["Strategy", result.strategy],
            ["Pair", result.pair],
            ["Bars", String(result.bars)],
            ["Trades", `${String(result.trades)} (${String(result.winners)} winners)`],
            ["Net P&L", `${result.net_pnl} ${result.currency}`],
            ["Final balance", `${result.final_balance} ${result.currency}`],
            ["Open positions", String(result.open_positions)],
            ["Decisions", decisions.join(", ") || "none"],
          ] as const
        ).map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <button
        type="button"
        onClick={() => {
          void navigate({ pathname: "/", search: `?run=${encodeURIComponent(result.run_id)}` });
        }}
      >
        Open run
      </button>
    </div>
  );
}

export function DataFetchView({ result }: { result: DataFetchResult }) {
  return (
    <div className="result" data-testid="fetch-result">
      <p>
        {result.symbol} {result.start} to {result.end}
        {result.end_moved && <span className="muted"> (end moved back to the last full day)</span>}
      </p>
      <p>
        Fetched days: <strong>{result.fetched.length}</strong> · Empty days:{" "}
        <strong>{result.empty.length}</strong> · Failed days:{" "}
        <strong className={result.failed.length > 0 ? "loss" : ""}>{result.failed.length}</strong>
      </p>
      <List title="Empty" items={result.empty} />
      {result.failed.length > 0 && (
        <div>
          <strong>Failed</strong>
          <ul>
            {result.failed.map((f) => (
              <li key={f.day}>
                {f.day}: {f.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function RebuildView({ result }: { result: RebuildBarsResult }) {
  return (
    <div className="result" data-testid="rebuild-result">
      <p>
        {result.symbol} {result.start} to {result.end}: bars rebuilt from{" "}
        <strong>{result.days_rebuilt}</strong> stored days.
      </p>
    </div>
  );
}

export function ValidateView({ result }: { result: StrategyValidateResult }) {
  return (
    <div className="result" data-testid="validate-result">
      <p>
        {result.valid} valid, {result.invalid} invalid
      </p>
      <ul>
        {result.files.map((file) => (
          <li key={file.path}>
            <code>{file.path}</code>{" "}
            {file.ok ? <strong className="gain">ok</strong> : <strong className="loss">errors</strong>}
            {file.errors.length > 0 && (
              <ul>
                {file.errors.map((e) => (
                  <li key={e} className="error">
                    {e}
                  </li>
                ))}
              </ul>
            )}
            {file.warnings.length > 0 && (
              <ul>
                {file.warnings.map((w) => (
                  <li key={w} className="muted">
                    warning: {w}
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
