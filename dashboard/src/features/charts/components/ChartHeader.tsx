import {
  Badge,
  Button,
  Group,
  SegmentedControl,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { IconRefresh } from "@tabler/icons-react";
import { FreshnessChip } from "@/components/ui/Chips";
import { Price } from "@/components/ui/Numbers";
import type { Freshness } from "@/types/freshness";
import { pairLabel } from "@/utils/plainEnglish";
import type { StreamState } from "@/features/charts/types/liveChart";

const STREAM = {
  live: { color: "teal", text: "Streaming from cTrader" },
  error: { color: "red", text: "Stream retrying" },
  connecting: { color: "gray", text: "Connecting…" },
} as const;

/** Pair, timeframe, latest price and how current it is, with the data source switch. */
export function ChartHeader(props: {
  symbol: string;
  timeframe: string;
  price: string | null;
  precision: number;
  freshness: Freshness;
  mode: "live" | "stored";
  stream: StreamState;
  onMode: (mode: "live" | "stored") => void;
  onRefresh: () => void;
}) {
  const { symbol, timeframe, price, precision, freshness, mode, stream } =
    props;
  return (
    <Group justify="space-between" align="flex-end" wrap="wrap">
      <Stack gap={6}>
        <Group gap="sm" align="baseline" wrap="wrap">
          <Title order={1}>{pairLabel(symbol)}</Title>
          <Badge variant="light" color="gray" size="lg">
            {timeframe}
          </Badge>
          {price !== null && (
            <Text fz={26} fw={700} component="span" aria-label="Latest price">
              <Price value={price} precision={precision} symbol={symbol} />
            </Text>
          )}
          {mode === "live" && (
            <Badge color={STREAM[stream].color} variant="light" size="sm">
              {STREAM[stream].text}
            </Badge>
          )}
        </Group>
        <FreshnessChip freshness={freshness} />
        <Text size="xs" c="dimmed">
          Keys 1 to {mode === "live" ? 8 : 4} switch timeframe. Press Ctrl+K to
          jump to another page.
        </Text>
      </Stack>
      <Group gap="xs">
        <SegmentedControl
          size="xs"
          data={[
            { label: "Live (cTrader)", value: "live" },
            { label: "Stored History", value: "stored" },
          ]}
          value={mode}
          onChange={(v) => {
            props.onMode(v === "live" ? "live" : "stored");
          }}
          aria-label="Chart data source"
        />
        <Button
          variant="light"
          size="xs"
          leftSection={<IconRefresh size={14} />}
          onClick={props.onRefresh}
        >
          Refresh
        </Button>
      </Group>
    </Group>
  );
}
