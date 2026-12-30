import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconShieldCheck } from "@tabler/icons-react";
import { useState } from "react";
import { api } from "@/api/client";
import { CryptoModeBadge } from "@/components/Shell";
import { Stat } from "@/components/ui/Layout";
import type { CryptoPreflightResponse, CryptoStatusResponse } from "@/types/crypto";

function formatPct(value: number, decimals = 1): string {
  return `${value.toFixed(decimals)}%`;
}

function formatWholeOrDecimalPct(value: number): string {
  return Number.isInteger(value) ? `${value}%` : `${value.toFixed(1)}%`;
}

function formatLeverage(value: number): string {
  return Number.isInteger(value) ? `${value}×` : `${value.toFixed(1)}×`;
}

function formatUsdCap(value: number): string {
  return Number.isInteger(value) ? `$${value}` : `$${value.toFixed(2)}`;
}

export function CryptoRiskPreflightCard({
  status,
  hasSession,
}: {
  status: CryptoStatusResponse;
  hasSession: boolean;
}) {
  const [running, setRunning] = useState(false);
  const [preflight, setPreflight] = useState<CryptoPreflightResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const policy = status.policy ?? null;
  const policyError = status.policy_error ?? null;

  const handlePreflight = async () => {
    setRunning(true);
    setError(null);
    try {
      const result = await api.runCryptoPreflight();
      setPreflight(result);
    } catch (e) {
      setPreflight(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunning(false);
    }
  };

  return (
    <Card data-testid="crypto-risk-preflight-card">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Group gap="sm" wrap="wrap">
            <Title order={4}>Crypto risk policy &amp; testnet preflight</Title>
            {policy && <CryptoModeBadge mode={policy.account_mode} />}
            {policy && policy.micro_mode_enabled && (
              <Badge size="sm" variant="light" color="teal">
                {`Micro mode ≤ ${formatUsdCap(policy.micro_equity_threshold_usdt)}${
                  policy.micro_capital_cap_usdt != null
                    ? ` · ${formatUsdCap(policy.micro_capital_cap_usdt)} float cap`
                    : ""
                }`}
              </Badge>
            )}
          </Group>
          <Button
            size="sm"
            variant="light"
            leftSection={<IconShieldCheck size={16} />}
            loading={running}
            disabled={!hasSession}
            onClick={() => {
              void handlePreflight();
            }}
          >
            Run Testnet Preflight
          </Button>
        </Group>

        {policyError && (
          <Alert
            color="red"
            variant="light"
            role="alert"
            icon={<IconAlertTriangle size={16} />}
            title="Crypto risk policy error"
          >
            {policyError}
          </Alert>
        )}

        {policy && (
          <Stack gap="sm">
            <SimpleGrid cols={{ base: 2, sm: 3, lg: 5 }} spacing="md">
              <Stat
                label="Risk per trade"
                value={formatPct(policy.risk_pct)}
                hint={`max ${formatPct(policy.max_risk_pct)}`}
              />
              <Stat
                label="Leverage"
                value={formatLeverage(policy.default_leverage)}
                hint={`max ${formatLeverage(policy.max_leverage)}`}
              />
              <Stat
                label="Daily / Weekly / Max DD"
                value={`${formatWholeOrDecimalPct(policy.daily_loss_pct)} / ${formatWholeOrDecimalPct(policy.weekly_loss_pct)} / ${formatWholeOrDecimalPct(policy.max_drawdown_pct)}`}
              />
              <Stat
                label="Max open positions"
                value={String(policy.max_open_positions)}
              />
              <Stat
                label="BTC+ETH+SOL group cap"
                value={formatPct(policy.max_group_risk_pct)}
              />
            </SimpleGrid>

            <Group gap="xs" wrap="wrap">
              <Text size="xs" c="dimmed" fw={600}>
                Allowed pairs:
              </Text>
              <Text size="xs" className="num">
                {policy.allowed_pairs.join(", ")}
              </Text>
            </Group>
          </Stack>
        )}

        {error && (
          <Alert color="red" variant="light" role="alert" icon={<IconAlertTriangle size={16} />}>
            {error}
          </Alert>
        )}

        {preflight && (
          <Stack gap="sm" data-testid="crypto-preflight-result">
            <Alert
              color={preflight.ok ? "teal" : "red"}
              variant="light"
              role="alert"
              icon={preflight.ok ? <IconCheck size={16} /> : <IconAlertTriangle size={16} />}
              title={
                preflight.ok
                  ? "Testnet preflight passed"
                  : "Testnet preflight failed"
              }
            >
              {preflight.ok
                ? `Gate.io ${preflight.account_mode} API key verified trade-only with zero withdrawal permissions.`
                : (preflight.error ?? "One or more preflight checks failed.")}
            </Alert>

            <Table.ScrollContainer minWidth={420}>
              <Table striped verticalSpacing="xs">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Check</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th>Detail</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {preflight.checks.map((check) => (
                    <Table.Tr key={check.name}>
                      <Table.Td fw={600}>{check.name}</Table.Td>
                      <Table.Td>
                        <Badge
                          size="sm"
                          variant="light"
                          color={check.ok ? "teal" : "red"}
                        >
                          {check.ok ? "Pass" : "Fail"}
                        </Badge>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{check.detail}</Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Stack>
        )}
      </Stack>
    </Card>
  );
}
