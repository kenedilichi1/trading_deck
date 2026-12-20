import { AreaChart } from "@mantine/charts";
import { Group, Paper, Stack, Text } from "@mantine/core";
import { formatDollars, formatPct } from "../lib/riskMath";

export interface MoneyPoint {
  time: string;
  equity: number;
}

function labelFor(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

export function computeDrawdown(points: MoneyPoint[]): {
  series: { label: string; equity: number; peak: number; drop: number }[];
  maxDropDollars: number;
  maxDropPct: number;
  startEquity: number;
  endEquity: number;
} {
  let peak = Number.NEGATIVE_INFINITY;
  let maxDropDollars = 0;
  let maxDropPct = 0;
  const series = points.map((p) => {
    peak = Math.max(peak, p.equity);
    const drop = Math.max(0, peak - p.equity);
    const dropPct = peak > 0 ? (drop / peak) * 100 : 0;
    if (drop > maxDropDollars) maxDropDollars = drop;
    if (dropPct > maxDropPct) maxDropPct = dropPct;
    return {
      label: labelFor(p.time),
      equity: Number(p.equity.toFixed(2)),
      peak: Number(peak.toFixed(2)),
      drop: Number((-drop).toFixed(2)),
    };
  });
  return {
    series,
    maxDropDollars,
    maxDropPct,
    startEquity: points[0]?.equity ?? 0,
    endEquity: points[points.length - 1]?.equity ?? 0,
  };
}

/** Money-over-time chart built with @mantine/charts, plus a peak-to-trough drop summary. */
export function MoneyChart({ points, height = 280 }: { points: MoneyPoint[]; height?: number }) {
  const { series, maxDropDollars, maxDropPct, startEquity, endEquity } = computeDrawdown(points);
  const grew = endEquity >= startEquity;

  return (
    <Stack gap="md">
      <AreaChart
        h={height}
        data={series}
        dataKey="label"
        withLegend
        curveType="monotone"
        gridAxis="xy"
        strokeWidth={2}
        fillOpacity={0.22}
        valueFormatter={(value) => formatDollars(value, { exact: Math.abs(value) < 1000 })}
        series={[
          { name: "equity", label: "Account value", color: grew ? "teal.6" : "red.6" },
          { name: "peak", label: "Best value so far", color: "gray.5" },
        ]}
        tooltipProps={{
          content: ({ label, payload }) => {
            if (payload.length === 0) return null;
            const row = payload[0]?.payload as
              | { equity: number; peak: number; drop: number }
              | undefined;
            if (!row) return null;
            return (
              <Paper px="sm" py="xs" withBorder shadow="sm" radius="md">
                <Text fw={600} size="xs" mb={4}>
                  {String(label ?? "")}
                </Text>
                <Text size="xs">Account: {formatDollars(row.equity, { exact: true })}</Text>
                <Text size="xs" c="dimmed">
                  Best so far: {formatDollars(row.peak, { exact: true })}
                </Text>
                {row.drop < 0 && (
                  <Text size="xs" c="red">
                    Down from best: {formatDollars(Math.abs(row.drop), { exact: true })}
                  </Text>
                )}
              </Paper>
            );
          },
        }}
      />
      {maxDropDollars > 0 && (
        <Group gap="xs">
          <Text size="xs" c="dimmed">
            Worst drop from your best value:
          </Text>
          <Text size="xs" fw={600} c="red">
            {formatDollars(maxDropDollars, { exact: true })} ({formatPct(maxDropPct)})
          </Text>
        </Group>
      )}
    </Stack>
  );
}
