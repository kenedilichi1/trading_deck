import { useOutletContext } from "react-router-dom";
import { api } from "../api/client";
import type { LimitGauge, Overview } from "../api/types";
import { EquityChart } from "../components/EquityChart";
import type { ShellContext } from "../components/Shell";
import { Empty, Loaded } from "../components/States";
import { money, percent, pnlClass, signedMoney, when } from "../lib/format";
import { useApi } from "../lib/useApi";

function Gauge(props: { id: string; label: string; gauge: LimitGauge; currency: string | null }) {
  const { gauge } = props;
  const used = gauge.used_pct === null ? null : Math.min(100, Math.max(0, Number(gauge.used_pct)));
  const level = used === null ? "ok" : used >= 80 ? "high" : used >= 50 ? "mid" : "ok";
  return (
    <div className="card" data-testid={`gauge-${props.id}`}>
      <h3>{props.label}</h3>
      <div
        className="meter"
        role="meter"
        aria-label={props.label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={used ?? 0}
        data-level={level}
      >
        <div className="meter-fill" style={{ width: `${used ?? 0}%` }} />
      </div>
      {used === null ? (
        <p className="muted">No limit data yet.</p>
      ) : (
        <p>
          {Number(gauge.used_pct)}% of the limit used
          <span className="muted">
            {" "}
            · P&amp;L {signedMoney(gauge.pnl, props.currency)} · {percent(gauge.limit_pct)} allowed
            of {money(gauge.baseline)}
          </span>
        </p>
      )}
    </div>
  );
}

function Figures({ overview }: { overview: Overview }) {
  const c = overview.currency;
  return (
    <section className="figures" aria-label="Account">
      <div className="card">
        <h3>Balance</h3>
        <p className="big" data-testid="balance">
          {money(overview.balance, c)}
        </p>
      </div>
      <div className="card">
        <h3>Equity</h3>
        <p className="big" data-testid="equity">
          {money(overview.equity, c)}
        </p>
      </div>
      <div className="card">
        <h3>Unrealised P&amp;L</h3>
        <p className={`big ${pnlClass(overview.unrealised_pnl)}`} data-testid="unrealised">
          {signedMoney(overview.unrealised_pnl, c)}
        </p>
        <p className="muted">Account level</p>
      </div>
    </section>
  );
}

function Positions({ overview }: { overview: Overview }) {
  const positions = overview.open_positions;
  return (
    <section>
      <h2>Open positions</h2>
      {positions.length === 0 ? (
        <Empty>No open positions.</Empty>
      ) : (
        <table aria-label="Open positions">
          <thead>
            <tr>
              <th>Symbol</th>
              <th>Side</th>
              <th className="num">Units</th>
              <th className="num">Entry</th>
              <th className="num">Stop</th>
              <th className="num">Target</th>
              <th>Opened</th>
            </tr>
          </thead>
          <tbody>
            {positions.map((p) => (
              <tr key={p.client_id}>
                <td>{p.symbol}</td>
                <td>{p.side}</td>
                <td className="num">{p.units}</td>
                <td className="num">{p.entry_price}</td>
                <td className="num">{p.stop_price}</td>
                <td className="num">{p.take_profit_price ?? "none"}</td>
                <td>{when(p.opened_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

export function OverviewPage() {
  const { run, overview } = useOutletContext<ShellContext>();
  const equity = useApi(() => api.equity(run), run);
  const c = overview.currency;
  return (
    <>
      <h2>Overview</h2>
      <Figures overview={overview} />
      <section aria-label="Limits" className="gauges">
        <Gauge id="day" label="Daily loss" gauge={overview.day} currency={c} />
        <Gauge id="week" label="Weekly loss" gauge={overview.week} currency={c} />
        <Gauge id="drawdown" label="Drawdown" gauge={overview.drawdown} currency={c} />
      </section>
      <section>
        <h2>Equity</h2>
        <Loaded state={equity.state}>
          {(curve) =>
            curve.points.length === 0 ? (
              <Empty>No equity marks yet. They are recorded at each bar close.</Empty>
            ) : (
              <EquityChart points={curve.points} />
            )
          }
        </Loaded>
      </section>
      <Positions overview={overview} />
      <p>
        Last bar processed: <span data-testid="last-bar">{when(overview.last_bar_time)}</span>
      </p>
    </>
  );
}
