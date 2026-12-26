import { Alert, Button, Card, Group, Text } from "@mantine/core";
import { useNavigate } from "react-router-dom";
import {
  CandleChart,
  type ChartLine,
  type ChartMarker,
  type ChartOverlay,
} from "@/components/CandleChart";
import { ErrorNote } from "@/components/States";
import { Skeletons } from "@/components/ui/Skeletons";
import { EventList } from "./EventList";
import { ReplayControls } from "./ReplayControls";
import { useReplay } from "./useReplay";
import type { ChartBarsView } from "@/api/client";
import type { BarsView } from "@/api/types";
import type { ChartEvent } from "@/lib/chartEvents";
import type { SessionBand } from "@/components/CandleChart";
import type { ApiState } from "@/lib/useApi";

/** The saved-history chart with its replay controls. */
export function StoredPanel({
  state,
  data,
  timeframe,
  visibleBars,
  overlays,
  markers,
  lines,
  events,
  sessions,
  replay,
  cutoffTime,
}: {
  state: ApiState<ChartBarsView | null>;
  data: ChartBarsView | null;
  timeframe: string;
  visibleBars: BarsView["bars"];
  overlays: ChartOverlay[];
  markers: ChartMarker[];
  lines: ChartLine[];
  events: ChartEvent[];
  sessions: SessionBand[];
  replay: ReturnType<typeof useReplay>;
  cutoffTime: string | null;
}) {
  const navigate = useNavigate();
  return (
    <>
      {state.status === "loading" && <Skeletons.Chart />}
      {state.status === "error" && <ErrorNote message={state.message} />}
      {data?.warnings.map((w) => (
        <Alert key={w} color="yellow" variant="light" title="Heads up">
          <Group justify="space-between" wrap="wrap">
            <Text size="sm">{w}</Text>
            {data.bars.length === 0 && (
              <Button
                size="xs"
                variant="light"
                onClick={() => {
                  void navigate("/data");
                }}
              >
                Open Market data
              </Button>
            )}
          </Group>
        </Alert>
      ))}
      {data && data.bars.length > 0 && (
        <>
          <Card withBorder radius="md" p="md">
            <CandleChart
              bars={visibleBars}
              overlays={overlays}
              markers={markers}
              lines={lines}
              sessions={sessions}
              sessionTimeframe={timeframe}
              precision={data.precision}
              height={480}
              title={`${data.symbol} · ${data.timeframe}${data.strategy ? ` · ${data.strategy}` : ""}`}
              label={`${data.symbol} ${data.timeframe} price chart`}
            />
          </Card>
          <EventList events={events} />
          <ReplayControls
            playing={replay.playing}
            speed={replay.speed}
            onSpeed={replay.setSpeed}
            cursor={replay.cursor}
            effectiveCount={replay.effectiveCount}
            totalBars={data.bars.length}
            cutoffTime={cutoffTime}
            onTogglePlay={replay.togglePlay}
            onStep={replay.step}
            onReset={replay.reset}
            onShowAll={replay.showAll}
            onSeek={replay.seek}
          />
        </>
      )}
    </>
  );
}
