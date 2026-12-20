import { useMemo } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { DecisionDetail, ReasonView } from "../api/types";
import { CandleChart, type ChartLine, type ChartMarker } from "../components/CandleChart";
import type { ShellContext } from "../components/Shell";
import { Empty, Loaded } from "../components/States";
import { money, when, words } from "../lib/format";
import { windowAround } from "../lib/timeframes";
import { useApi } from "../lib/useApi";

function Cases({ title, cases }: { title: string; cases: ReasonView[] }) {
  return (
    <section aria-label={title} className="card">
      <h3>{title}</h3>
      {cases.length === 0 ? (
        <p className="muted">Not recorded: available from M4.</p>
      ) : (
        <ul>
          {cases.map((c, i) => (
            <li key={`${c.source}-${i}`}>
              <strong>{c.source}</strong> <span className="muted">score {c.score}</span>
              <br />
              {c.text}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Verdict({ d }: { d: DecisionDetail }) {
  return (
    <section aria-label="Risk verdict" className="card">
      <h3>Risk verdict</h3>
      <p>
        <span className="outcome" data-outcome={d.outcome}>
          {words(d.outcome)}
        </span>{" "}
        <span className="muted">size multiplier {d.size_multiplier}</span>
      </p>
      <ul>
        {d.reasons.map((r) => (
          <li key={r}>{r}</li>
        ))}
        {d.vetoes.map((v) => (
          <li key={`${v.source}-${v.text}`}>
            veto from {v.source}: {v.text}
          </li>
        ))}
      </ul>
    </section>
  );
}

function SignalCard({ d }: { d: DecisionDetail }) {
  const s = d.signal;
  return (
    <section aria-label="Signal" className="card">
      <h3>Signal</h3>
      <dl>
        <dt>Strategy</dt>
        <dd>
          {d.strategy} v{s.strategy_version}
        </dd>
        <dt>Market</dt>
        <dd>
          {d.symbol} {s.timeframe}, {d.side}
        </dd>
        <dt>Time</dt>
        <dd>{when(d.time)}</dd>
        <dt>Reference price</dt>
        <dd>{s.reference_price}</dd>
        <dt>Stop</dt>
        <dd>{s.stop_price}</dd>
        <dt>Target</dt>
        <dd>{s.take_profit_price ?? "none"}</dd>
      </dl>
    </section>
  );
}

function OrderSection({ d }: { d: DecisionDetail }) {
  return (
    <section aria-label="Order" className="card">
      <h3>Order</h3>
      {d.intent === null ? (
        <p className="muted">No order was placed for this decision.</p>
      ) : (
        <>
          <p>
            Status <strong>{d.intent.status}</strong>, {d.intent.units} units, stop{" "}
            {d.intent.stop_price}, target {d.intent.take_profit_price ?? "none"}
            <br />
            <span className="muted">{d.intent.reason}</span>
          </p>
          {d.fills.length === 0 ? (
            <p className="muted">No fills.</p>
          ) : (
            <table aria-label="Fills">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Side</th>
                  <th className="num">Units</th>
                  <th className="num">Price</th>
                  <th>Reason</th>
                  <th className="num">Commission</th>
                </tr>
              </thead>
              <tbody>
                {d.fills.map((f) => (
                  <tr key={f.id}>
                    <td>{when(f.time)}</td>
                    <td>{f.side}</td>
                    <td className="num">{f.units}</td>
                    <td className="num">{f.price}</td>
                    <td>{f.reason}</td>
                    <td className="num">{money(f.commission, f.currency)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}

function SignalChart({ run, d }: { run: string; d: DecisionDetail }) {
  const timeframe = d.signal.timeframe;
  const range = useMemo(() => windowAround(d.time, timeframe, 40, 40), [d.time, timeframe]);
  const bars = useApi(
    () => api.bars(run, { symbol: d.symbol, timeframe, ...range }),
    `${run}|${d.id}`,
  );
  const markers = useMemo<ChartMarker[]>(
    () => [
      {
        time: d.time,
        position: d.side === "buy" ? "belowBar" : "aboveBar",
        shape: d.side === "buy" ? "arrowUp" : "arrowDown",
        color: d.side === "buy" ? "#15803d" : "#b91c1c",
        text: `${d.strategy} ${d.side}`,
      },
    ],
    [d],
  );
  const lines = useMemo<ChartLine[]>(
    () => [
      { price: d.signal.stop_price, title: "stop", color: "#b91c1c" },
      ...(d.signal.take_profit_price === null
        ? []
        : [{ price: d.signal.take_profit_price, title: "target", color: "#15803d" }]),
    ],
    [d],
  );
  return (
    <section aria-label="Price chart">
      <h3>
        {d.symbol} {timeframe} around the signal
      </h3>
      <Loaded state={bars.state}>
        {(view) =>
          view.bars.length === 0 ? (
            <Empty>No bars stored for this window.</Empty>
          ) : (
            <CandleChart bars={view.bars} markers={markers} lines={lines} label="Price chart" />
          )
        }
      </Loaded>
    </section>
  );
}

export function DecisionDetailPage() {
  const { run } = useOutletContext<ShellContext>();
  const { id = "" } = useParams();
  const detail = useApi(() => api.decision(run, id), `${run}|${id}`);
  return (
    <>
      <p>
        <Link to={{ pathname: "/decisions", search: `?run=${encodeURIComponent(run)}` }}>
          Back to decisions
        </Link>
      </p>
      <Loaded state={detail.state}>
        {(d) => (
          <>
            <h2>
              {d.strategy} {d.side} {d.symbol}
            </h2>
            <div className="columns">
              <Cases title="Bull case" cases={d.bull_case} />
              <Cases title="Bear case" cases={d.bear_case} />
              <Verdict d={d} />
            </div>
            <div className="columns two">
              <SignalCard d={d} />
              <OrderSection d={d} />
            </div>
            <SignalChart run={run} d={d} />
          </>
        )}
      </Loaded>
    </>
  );
}
