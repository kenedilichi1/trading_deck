import {
  Alert,
  Button,
  Group,
  Modal,
  NumberInput,
  Select,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconFlask, IconPlayerPlay } from "@tabler/icons-react";
import { useState } from "react";
import type { AccountMode } from "@/api/types";
import { runWords } from "@/lib/mode";
import { useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import type { StrategyEntry } from "@/api/types";
import { pairLabel, shortDate, strategyMeta } from "@/lib/plainEnglish";
import { formatDollars } from "@/lib/riskMath";
import { useApi } from "@/lib/useApi";

export function RunStrategyModal({
  mode,
  accountMode,
  strategy,
  defaultBalance,
  onClose,
}: {
  mode: "backtest" | "replay";
  accountMode: AccountMode;
  strategy: StrategyEntry;
  defaultBalance: number;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const [pair, setPair] = useState(strategy.pairs[0] ?? "EURUSD");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [balance, setBalance] = useState<string | number>(defaultBalance);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const meta = strategyMeta(strategy.name);
  const words = runWords(accountMode);

  const dataApi = useApi(() => api.dataStatus(pair), `modal-data:${pair}`);
  const storedRange =
    dataApi.state.status === "ready"
      ? (dataApi.state.data.timeframes.find(
          (t) => t.timeframe === strategy.timeframe && t.bars > 0,
        ) ?? dataApi.state.data.timeframes.find((t) => t.bars > 0))
      : undefined;
  const noData = dataApi.state.status === "ready" && storedRange === undefined;

  const defaultStart =
    mode === "replay" ? (storedRange?.first_time?.slice(0, 10) ?? "") : "";
  const defaultEnd =
    mode === "replay" ? (storedRange?.last_time?.slice(0, 10) ?? "") : "";
  const effectiveStart = start || defaultStart;
  const effectiveEnd = end || defaultEnd;

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      if (mode === "backtest") {
        await api.startJob({
          kind: "backtest",
          params: {
            spec: strategy.path,
            baselines: false,
            pair,
            ...(effectiveStart ? { start: effectiveStart } : {}),
            ...(effectiveEnd ? { end: effectiveEnd } : {}),
          },
        });
        notifications.show({
          color: "indigo",
          title: `Testing ${meta.title}`,
          message: "Running on past prices. Results will appear shortly.",
        });
      } else {
        await api.startJob({
          kind: "replay",
          params: {
            spec: strategy.path,
            pair,
            start: effectiveStart,
            end: effectiveEnd,
            balance: String(balance),
          },
        });
        notifications.show({
          color: "indigo",
          title: `Starting ${words.lower}`,
          message: `${meta.title} is replaying ${pairLabel(pair)} with ${formatDollars(Number(balance))}.`,
        });
      }
      onClose();
      void navigate("/results?tab=activity");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      opened
      onClose={onClose}
      title={
        mode === "backtest"
          ? `Test ${meta.title} on history`
          : `${words.title}: ${meta.title}`
      }
    >
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          {mode === "backtest"
            ? "Runs quickly on saved price history to show if this idea made or lost money."
            : `Replays the entire trading desk bar by bar, including every safety check and decision reason. ${accountMode === "demo" ? "It uses fake money." : "It places no orders and never touches your account."}`}
        </Text>

        {noData ? (
          <Alert
            color="yellow"
            variant="light"
            title={`No ${pairLabel(pair)} price data yet`}
          >
            <Stack gap="xs">
              <Text size="xs">
                Download price history before testing this strategy.
              </Text>
              <Button
                size="xs"
                variant="light"
                onClick={() => {
                  onClose();
                  void navigate("/data");
                }}
              >
                Go to Market data
              </Button>
            </Stack>
          </Alert>
        ) : (
          storedRange?.first_time &&
          storedRange.last_time && (
            <Text size="xs" c="dimmed">
              Saved {pairLabel(pair)} data: {shortDate(storedRange.first_time)}{" "}
              to {shortDate(storedRange.last_time)}
              {mode === "backtest"
                ? " — leave dates blank to test all of it."
                : "."}
            </Text>
          )
        )}

        <Select
          label="Currency pair"
          value={pair}
          onChange={(v) => {
            if (v) {
              setPair(v);
              setStart("");
              setEnd("");
            }
          }}
          data={strategy.pairs.map((p) => ({ value: p, label: pairLabel(p) }))}
        />

        <Group grow wrap="wrap">
          <TextInput
            label={mode === "backtest" ? "Start date (optional)" : "Start date"}
            type="date"
            value={effectiveStart}
            onChange={(e) => {
              setStart(e.target.value);
            }}
          />
          <TextInput
            label={mode === "backtest" ? "End date (optional)" : "End date"}
            type="date"
            value={effectiveEnd}
            onChange={(e) => {
              setEnd(e.target.value);
            }}
          />
        </Group>

        {mode === "replay" && (
          <NumberInput
            label={words.balanceLabel}
            prefix="$"
            min={1}
            thousandSeparator=","
            value={balance}
            onChange={(v) => {
              setBalance(v === "" ? defaultBalance : v);
            }}
          />
        )}

        {error && (
          <Alert color="red" variant="light" role="alert">
            {error}
          </Alert>
        )}

        <Group justify="flex-end">
          <Button variant="subtle" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={
              noData ||
              (mode === "replay" && (!effectiveStart || !effectiveEnd))
            }
            leftSection={
              mode === "backtest" ? (
                <IconFlask size={16} />
              ) : (
                <IconPlayerPlay size={16} />
              )
            }
            onClick={() => {
              void submit();
            }}
          >
            {mode === "backtest" ? "Start test" : `Start ${words.lower}`}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
