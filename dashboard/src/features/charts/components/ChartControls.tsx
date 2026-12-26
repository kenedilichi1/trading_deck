import {
  Button,
  Card,
  Group,
  MultiSelect,
  SegmentedControl,
  Select,
  Switch,
  Text,
} from "@mantine/core";
import { IconArrowLeft } from "@tabler/icons-react";
import type { ChartBarsQuery, LiveTimeframe } from "@/types/charts";
import { INDICATOR_OPTIONS, LIMIT_OPTIONS, LIVE_TIMEFRAMES, STORED_TIMEFRAMES } from "@/features/charts/utils/chartOptions";

type Option = { label: string; value: string };

function TimeframeField(props: { children: React.ReactNode }) {
  return (
    <div>
      <Text size="sm" fw={500} mb={4}>
        Timeframe
      </Text>
      {props.children}
    </div>
  );
}

interface Common {
  symbol: string;
  pairOptions: Option[];
  onSymbol: (symbol: string) => void;
  strategy: string;
  strategyOptions: Option[];
}

export function LiveControls(
  props: Common & {
    timeframe: LiveTimeframe;
    onTimeframe: (tf: LiveTimeframe) => void;
    onStrategy: (strategy: string) => void;
    indicators: string[];
    onIndicators: (value: string[]) => void;
    canLoadOlder: boolean;
    loadingOlder: boolean;
    onLoadOlder: () => void;
    autoRefresh: boolean;
    onAutoRefresh: (on: boolean) => void;
  },
) {
  return (
    <Card withBorder radius="md" p="md">
      <Group gap="md" align="flex-end" wrap="wrap">
        <PairSelect {...props} />
        <TimeframeField>
          <SegmentedControl
            style={{ maxWidth: "100%", overflowX: "auto" }}
            data={LIVE_TIMEFRAMES}
            value={props.timeframe}
            onChange={props.onTimeframe}
            aria-label="Live timeframe"
          />
        </TimeframeField>
        <Select
          label="Strategy overlay"
          data={props.strategyOptions}
          value={props.strategy}
          onChange={(v) => {
            props.onStrategy(v ?? "");
          }}
          w={230}
          aria-label="Live strategy overlay"
        />
        <MultiSelect
          label="Indicators"
          placeholder="EMA 20, SMA 200, ..."
          data={INDICATOR_OPTIONS}
          value={props.indicators}
          onChange={props.onIndicators}
          clearable
          w={260}
          aria-label="Standalone indicators"
        />
        <Button
          variant="default"
          size="xs"
          leftSection={<IconArrowLeft size={14} />}
          loading={props.loadingOlder}
          disabled={!props.canLoadOlder}
          onClick={props.onLoadOlder}
        >
          Load older
        </Button>
        <Switch
          label="Live tick stream"
          checked={props.autoRefresh}
          onChange={(e) => {
            props.onAutoRefresh(e.currentTarget.checked);
          }}
          pb={6}
          aria-label="Auto-refresh"
        />
      </Group>
    </Card>
  );
}

function PairSelect(props: Common) {
  return (
    <Select
      label="Pair"
      data={props.pairOptions}
      value={props.symbol}
      onChange={(v) => {
        if (v) props.onSymbol(v);
      }}
      w={130}
      aria-label="Pair"
    />
  );
}

export function StoredControls(
  props: Common & {
    timeframe: NonNullable<ChartBarsQuery["timeframe"]>;
    onTimeframe: (tf: NonNullable<ChartBarsQuery["timeframe"]>) => void;
    onStrategy: (strategy: string | null) => void;
    limit: string;
    onLimit: (limit: string) => void;
    showSignals: boolean;
    onShowSignals: (on: boolean) => void;
  },
) {
  return (
    <Card withBorder radius="md" p="md">
      <Group gap="md" align="flex-end" wrap="wrap">
        <PairSelect {...props} />
        <TimeframeField>
          <SegmentedControl
            data={STORED_TIMEFRAMES}
            value={props.timeframe}
            onChange={props.onTimeframe}
            aria-label="Timeframe"
          />
        </TimeframeField>
        <Select
          label="Strategy overlay"
          data={props.strategyOptions}
          value={props.strategy}
          onChange={props.onStrategy}
          w={260}
          aria-label="Strategy overlay"
        />
        <Select
          label="History window"
          data={LIMIT_OPTIONS}
          value={props.limit}
          onChange={(v) => {
            if (v) props.onLimit(v);
          }}
          w={130}
          aria-label="History window"
        />
        <Switch
          label="Show signals"
          checked={props.showSignals}
          onChange={(e) => {
            props.onShowSignals(e.currentTarget.checked);
          }}
          pb={6}
          aria-label="Show signals"
        />
      </Group>
    </Card>
  );
}
