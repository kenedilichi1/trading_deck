import { useMemo } from "react";
import { api } from "@/api/client";
import type { TradeView } from "@/types/api";
import { CandleChart } from "@/components/CandleChart";
import type { ChartLine, ChartMarker } from "@/types/chart";
import { Empty, Loaded } from "@/components/States";
import { formatDollars } from "@/utils/riskMath";
import { barSpanMs } from "@/utils/timeframes";
import { useApi } from "@/hooks/useApi";

export function ReplayTradeChart({
  run,
  trade,
}: {
  run: string;
  trade: TradeView;
}) {
  const decision = useApi(
    () => api.decision(run, trade.decision_id),
    `trade-dec:${run}:${trade.decision_id}`,
  );
  return (
    <Loaded state={decision.state}>
      {(d) => (
        <ReplayTradeBars
          run={run}
          trade={trade}
          timeframe={d.signal.timeframe}
        />
      )}
    </Loaded>
  );
}

export function ReplayTradeBars({
  run,
  trade,
  timeframe,
}: {
  run: string;
  trade: TradeView;
  timeframe: string;
}) {
  const range = useMemo(
    () => ({
      start: new Date(
        Date.parse(trade.entry_time) - barSpanMs(timeframe, 30),
      ).toISOString(),
      end: new Date(
        Date.parse(trade.exit_time) + barSpanMs(timeframe, 30),
      ).toISOString(),
    }),
    [trade, timeframe],
  );
  const bars = useApi(
    () => api.bars(run, { symbol: trade.symbol, timeframe, ...range }),
    `trade-bars:${run}:${trade.position_id}:${timeframe}`,
  );
  const markers = useMemo<ChartMarker[]>(() => {
    const buy = trade.side === "buy";
    return [
      {
        time: trade.entry_time,
        position: buy ? "belowBar" : "aboveBar",
        shape: buy ? "arrowUp" : "arrowDown",
        color: "#4c6ef5",
        text: `entry ${trade.side}`,
      },
      {
        time: trade.exit_time,
        position: buy ? "aboveBar" : "belowBar",
        shape: "circle",
        color: Number(trade.pnl) >= 0 ? "#12b886" : "#fa5252",
        text: `exit ${formatDollars(Number(trade.pnl), { signed: true, exact: true })}`,
      },
    ];
  }, [trade]);
  const lines = useMemo<ChartLine[]>(
    () =>
      trade.stop_price === null
        ? []
        : [{ price: trade.stop_price, title: "stop", color: "#fa5252" }],
    [trade],
  );
  return (
    <Loaded state={bars.state}>
      {(view) =>
        view.bars.length === 0 ? (
          <Empty>No price bars stored for this trade&apos;s time window.</Empty>
        ) : (
          <CandleChart
            bars={view.bars}
            markers={markers}
            lines={lines}
            label="Trade price chart"
          />
        )
      }
    </Loaded>
  );
}
