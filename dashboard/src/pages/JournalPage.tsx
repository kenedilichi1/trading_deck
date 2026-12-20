import { useMemo } from "react";
import { useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { TradeView } from "../api/types";
import { CandleChart, type ChartLine, type ChartMarker } from "../components/CandleChart";
import type { ShellContext } from "../components/Shell";
import { Empty, Loaded } from "../components/States";
import { pnlClass, signedMoney, when, words } from "../lib/format";
import { barSpanMs } from "../lib/timeframes";
import { useApi } from "../lib/useApi";

function TradeChart({ run, trade }: { run: string; trade: TradeView }) {
  // A trade does not carry its timeframe; the decision that opened it does.
  const decision = useApi(() => api.decision(run, trade.decision_id), `${run}|${trade.decision_id}`);
  return (
    <Loaded state={decision.state}>
      {(d) => <TradeBars run={run} trade={trade} timeframe={d.signal.timeframe} />}
    </Loaded>
  );
}

function TradeBars({ run, trade, timeframe }: { run: string; trade: TradeView; timeframe: string }) {
  const range = useMemo(
    () => ({
      start: new Date(Date.parse(trade.entry_time) - barSpanMs(timeframe, 30)).toISOString(),
      end: new Date(Date.parse(trade.exit_time) + barSpanMs(timeframe, 30)).toISOString(),
    }),
    [trade, timeframe],
  );
  const bars = useApi(
    () => api.bars(run, { symbol: trade.symbol, timeframe, ...range }),
    `${run}|${trade.position_id}|${timeframe}`,
  );
  const markers = useMemo<ChartMarker[]>(() => {
    const buy = trade.side === "buy";
    return [
      {
        time: trade.entry_time,
        position: buy ? "belowBar" : "aboveBar",
        shape: buy ? "arrowUp" : "arrowDown",
        color: "#2563eb",
        text: `entry ${trade.side} ${trade.entry_price}`,
      },
      {
        time: trade.exit_time,
        position: buy ? "aboveBar" : "belowBar",
        shape: "circle",
        color: Number(trade.pnl) >= 0 ? "#15803d" : "#b91c1c",
        text: `exit ${words(trade.exit_reason)} ${trade.exit_price}`,
      },
    ];
  }, [trade]);
  const lines = useMemo<ChartLine[]>(
    () => (trade.stop_price === null ? [] : [{ price: trade.stop_price, title: "stop", color: "#b91c1c" }]),
    [trade],
  );
  return (
    <Loaded state={bars.state}>
      {(view) =>
        view.bars.length === 0 ? (
          <Empty>No bars stored for this trade&apos;s window.</Empty>
        ) : (
          <CandleChart bars={view.bars} markers={markers} lines={lines} label="Trade chart" />
        )
      }
    </Loaded>
  );
}

export function JournalPage() {
  const { run } = useOutletContext<ShellContext>();
  const [params, setParams] = useSearchParams();
  const trades = useApi(() => api.trades(run), run);
  const selectedId = params.get("trade");

  const select = (id: string) => {
    setParams({ run, trade: id });
  };

  return (
    <>
      <h2>Journal</h2>
      <Loaded state={trades.state}>
        {({ trades: list }) => {
          if (list.length === 0) return <Empty>No closed trades in this run yet.</Empty>;
          const selected = list.find((t) => t.position_id === selectedId);
          return (
            <>
              <div className="scroll">
                <table aria-label="Closed trades">
                  <thead>
                    <tr>
                      <th>Entry</th>
                      <th>Exit</th>
                      <th>Symbol</th>
                      <th>Side</th>
                      <th className="num">Units</th>
                      <th className="num">Entry price</th>
                      <th className="num">Exit price</th>
                      <th className="num">P&amp;L</th>
                      <th>Exit reason</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {list.map((t) => (
                      <tr key={t.position_id} aria-selected={t.position_id === selectedId}>
                        <td>{when(t.entry_time)}</td>
                        <td>{when(t.exit_time)}</td>
                        <td>{t.symbol}</td>
                        <td>{t.side}</td>
                        <td className="num">{t.units}</td>
                        <td className="num">{t.entry_price}</td>
                        <td className="num">{t.exit_price}</td>
                        <td className={`num ${pnlClass(t.pnl)}`}>{signedMoney(t.pnl, t.currency)}</td>
                        <td>{words(t.exit_reason)}</td>
                        <td>
                          <button
                            type="button"
                            onClick={() => {
                              select(t.position_id);
                            }}
                          >
                            Chart
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {selected === undefined ? (
                <Empty>Select a trade to see its chart.</Empty>
              ) : (
                <section aria-label="Selected trade">
                  <h3>
                    {selected.symbol} {selected.side}, {selected.units} units
                  </h3>
                  <TradeChart run={run} trade={selected} />
                </section>
              )}
            </>
          );
        }}
      </Loaded>
    </>
  );
}
