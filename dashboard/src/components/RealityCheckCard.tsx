import { Alert, Badge, Group, List, Stack, Table, Text, ThemeIcon } from "@mantine/core";
import { IconCheck, IconInfoCircle, IconScale, IconX } from "@tabler/icons-react";
import type { AccountMode } from "@/types/api";
import { GLOSSARY } from "@/utils/plainEnglish";
import { buildRealityCheck, formatDollars, formatPct } from "@/utils/riskMath";
import { HelpTip } from "@/components/HelpTip";

export function RealityCheckCard({
  balance,
  riskPct,
  stopRange = [10, 30],
  compact = false,
  mode = "demo",
}: {
  balance: number;
  riskPct: number;
  stopRange?: readonly [number, number];
  compact?: boolean;
  mode?: AccountMode;
}) {
  const check = buildRealityCheck(balance, riskPct, stopRange);
  const color = check.refusesAlmostAll ? "yellow" : check.tight ? "blue" : "teal";

  return (
    <Alert
      color={color}
      variant="light"
      icon={<IconScale size={20} />}
      title={
        <Group gap={6}>
          <span>Reality check for {formatDollars(check.balance)}</span>
          <HelpTip text={GLOSSARY.pip} label="What is a pip?" />
        </Group>
      }
    >
      <Stack gap="sm">
        <Text size="sm">{check.summary}</Text>

        <Table withTableBorder withColumnBorders={!compact} striped>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Stop distance</Table.Th>
              <Table.Th>Smallest trade loss</Table.Th>
              <Table.Th>Share of {formatDollars(check.balance)}</Table.Th>
              <Table.Th>Allowed at {formatDollars(check.maxLossDollars, { exact: true })}?</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {check.rows.map((row) => (
              <Table.Tr key={row.pips}>
                <Table.Td>{row.pips} pips</Table.Td>
                <Table.Td>{formatDollars(row.lossDollars, { exact: true })}</Table.Td>
                <Table.Td>{formatPct(row.sharePct)}</Table.Td>
                <Table.Td>
                  <Badge
                    size="sm"
                    variant="light"
                    color={row.allowed ? "teal" : "red"}
                    leftSection={row.allowed ? <IconCheck size={12} /> : <IconX size={12} />}
                  >
                    {row.allowed ? "Fits" : "Too big"}
                  </Badge>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>

        {(check.refusesAlmostAll || check.tight) && (
          <Stack gap={4}>
            <Text size="xs" fw={600}>
              Your three honest options:
            </Text>
            <List
              size="xs"
              spacing={4}
              icon={
                <ThemeIcon size={16} radius="xl" variant="light" color="indigo">
                  <IconInfoCircle size={11} />
                </ThemeIcon>
              }
            >
              <List.Item>
                {mode === "demo" ? (
                  <>
                    <strong>Practice on demo first (recommended).</strong> Demo money costs nothing,
                    so the real-money size question can wait until a strategy proves itself.
                  </>
                ) : (
                  <>
                    <strong>Test it as a simulation first (recommended).</strong> A simulation on saved
                    prices risks nothing, so the size question can wait until a strategy proves itself.
                  </>
                )}
              </List.Item>
              <List.Item>
                <strong>Allow about 1–2% per trade</strong> on the smallest size, with a tight daily
                stop (about {formatDollars(check.balance * 0.03)}) and a total stop (about{" "}
                {formatDollars(check.balance * 0.1)}).
              </List.Item>
              <List.Item>
                <strong>Use a broker or &ldquo;cent account&rdquo;</strong> that allows smaller
                trades (100 units), so 0.5% per trade becomes possible.
              </List.Item>
            </List>
          </Stack>
        )}
      </Stack>
    </Alert>
  );
}
