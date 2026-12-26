import { Alert, Card, Text } from "@mantine/core";
import { CandleChart } from "@/components/CandleChart";
import type { ChartLine, ChartMarker, ChartOverlay, ChartEvent, SessionBand } from "@/types/chart";
import { ErrorNote } from "@/components/States";
import { Skeletons } from "@/components/ui/Skeletons";
import { EventList } from "@/features/charts/components/EventList";
import { formatBarTime } from "@/features/charts/utils/chartBars";
import { useLiveChart } from "@/features/charts/hooks/useLiveChart";

/** The broker chart: bars, marks, the news behind them, and feed problems in plain words. */
export function LivePanel({
  live,
  symbol,
  timeframe,
  overlays,
  markers,
  lines,
  events,
  sessions,
}: {
  live: ReturnType<typeof useLiveChart>;
  symbol: string;
  timeframe: string;
  overlays: ChartOverlay[];
  markers: ChartMarker[];
  lines: ChartLine[];
  events: ChartEvent[];
  sessions: SessionBand[];
}) {
  return (
    <>
      {live.loading && <Skeletons.Chart />}
      {live.error && (
        <ErrorNote
          message={live.error}
          hint="The broker price feed is not answering right now (it is normal at the weekend). Switch to Stored History to see saved prices, or press Refresh later."
        />
      )}
      {live.view?.warnings.map((w) => (
        <Alert key={w} color="yellow" variant="light" title="cTrader feed">
          <Text size="sm">{w}</Text>
        </Alert>
      ))}
      {!live.loading && live.bars.length > 0 && (
        <Card withBorder radius="md" p="md">
          <CandleChart
            bars={live.bars}
            overlays={overlays}
            markers={markers}
            lines={lines}
            sessions={sessions}
            sessionTimeframe={timeframe}
            precision={live.view?.precision ?? 5}
            height={520}
            title={`${symbol} · ${timeframe}${live.view?.strategy ? ` · ${live.view.strategy}` : ""} · ${live.bars.length} bars (${formatBarTime(live.bars[0]?.time ?? "")} → ${formatBarTime(live.bars.at(-1)?.time ?? "")})`}
            label={`${symbol} ${timeframe} live price chart`}
          />
        </Card>
      )}
      {!live.loading && live.bars.length > 0 && <EventList events={events} />}
    </>
  );
}
