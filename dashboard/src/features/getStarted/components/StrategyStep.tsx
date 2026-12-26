import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconArrowLeft, IconSparkles } from "@tabler/icons-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { strategyMeta, timeframeWords } from "@/utils/plainEnglish";
import { usePreferences } from "@/providers/preferences";
import { useApi } from "@/hooks/useApi";

/** Step 4: run the recommended starter strategy on the downloaded prices. */
export function StrategyStep({
  balance,
  hasSession,
  onBack,
}: {
  balance: number;
  hasSession: boolean;
  onBack: () => void;
}) {
  const navigate = useNavigate();
  const { save: savePrefs } = usePreferences();
  const [busyAction, setBusyAction] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const strategiesApi = useApi(api.strategies, "wizard-strategies");
  const starterStrategy =
    strategiesApi.state.status === "ready"
      ? (strategiesApi.state.data.strategies.find(
          (s) => s.name === "london_breakout" && s.ok,
        ) ?? strategiesApi.state.data.strategies.find((s) => s.ok))
      : undefined;

  const testStarterStrategy = async () => {
    if (!starterStrategy) return;
    setBusyAction(true);
    setActionError(null);
    try {
      await api.startJob({
        kind: "backtest",
        params: {
          spec: starterStrategy.path,
          baselines: false,
          pair: starterStrategy.pairs[0] ?? "EURUSD",
        },
      });
      await savePrefs({
        account_balance: String(balance),
        wizard_completed: true,
      });
      notifications.show({
        color: "indigo",
        title: "Testing starter strategy",
        message: `${strategyMeta(starterStrategy.name).title} is running now.`,
      });
      void navigate("/results?tab=activity");
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(false);
    }
  };

  return (
    <>
      {actionError && (
        <Alert color="red" variant="light" role="alert">
          {actionError}
        </Alert>
      )}
      <Card>
        <Stack gap="lg">
          <Stack gap={4}>
            <Title order={3}>Try your first strategy</Title>
            <Text size="sm" c="dimmed">
              We recommend starting with a simple, well-known baseline so you
              can see how results look.
            </Text>
          </Stack>

          {starterStrategy ? (
            <Card bg="var(--mantine-color-default-hover)">
              <Stack gap="xs">
                <Group justify="space-between">
                  <Title order={4}>
                    {strategyMeta(starterStrategy.name).title}
                  </Title>
                  <Badge color="indigo" variant="light">
                    Recommended starter
                  </Badge>
                </Group>
                <Text size="sm">{strategyMeta(starterStrategy.name).idea}</Text>
                <Text size="xs" c="dimmed">
                  EUR/USD · {timeframeWords(starterStrategy.timeframe)}
                </Text>
              </Stack>
            </Card>
          ) : (
            <Alert color="yellow" variant="light">
              No starter strategy is ready yet. Check the Strategies page for
              details.
            </Alert>
          )}

          <Group justify="space-between">
            <Button
              variant="subtle"
              leftSection={<IconArrowLeft size={16} />}
              onClick={() => {
                onBack();
              }}
            >
              Back
            </Button>
            <Group>
              <Button
                variant="light"
                onClick={() => {
                  void savePrefs({ wizard_completed: true }).then(() =>
                    navigate("/"),
                  );
                }}
              >
                Go to Home
              </Button>
              <Button
                size="md"
                leftSection={<IconSparkles size={18} />}
                loading={busyAction}
                disabled={!hasSession || !starterStrategy}
                onClick={() => {
                  void testStarterStrategy();
                }}
              >
                Test it
              </Button>
            </Group>
          </Group>
        </Stack>
      </Card>
    </>
  );
}
