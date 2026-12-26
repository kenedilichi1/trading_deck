import { PageHeader } from "@/components/ui/Layout";
import { Button, SimpleGrid, Stack } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconRefresh } from "@tabler/icons-react";
import { useState } from "react";
import { runWords } from "@/utils/mode";
import { useNavigate, useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import type { StrategyEntry } from "@/types/api";
import { HelpTip } from "@/components/HelpTip";
import type { ShellContext } from "@/types/shell";
import { Empty, Loaded } from "@/components/States";
import { GLOSSARY } from "@/utils/plainEnglish";
import { usePreferences } from "@/providers/preferences";
import { readNumericField } from "@/utils/riskMath";
import { SessionNotice, useSession } from "@/providers/session";
import { useApi } from "@/hooks/useApi";
import { StrategyEntryCard } from "@/features/strategies/components/StrategyEntryCard";
import { RunStrategyModal } from "@/features/strategies/components/RunStrategyModal";

export function StrategiesPage() {
  const navigate = useNavigate();
  const { active: hasSession } = useSession();
  const { riskSettings, mode } = useOutletContext<ShellContext>();
  const { balance } = usePreferences();
  const { state } = useApi(api.strategies, "strategies");

  const [modal, setModal] = useState<{
    mode: "backtest" | "replay";
    entry: StrategyEntry;
  } | null>(null);
  const [validating, setValidating] = useState(false);

  const riskPct = riskSettings?.valid
    ? readNumericField(riskSettings.fields, "per_trade.risk_pct")
    : null;
  const leverageSet =
    riskSettings?.valid === true &&
    !riskSettings.fields.some(
      (f) => f.path === "leverage.max_leverage" && f.value === null,
    );

  const validateAll = async () => {
    setValidating(true);
    try {
      await api.startJob({ kind: "strategy_validate", params: { paths: [] } });
      notifications.show({
        color: "indigo",
        title: "Checking all strategies",
        message: "See Results → Activity for the report.",
      });
    } catch (e) {
      notifications.show({
        color: "red",
        title: "Could not start check",
        message: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setValidating(false);
    }
  };

  return (
    <Stack gap="lg">
      <PageHeader
        title="Strategies"
        description={`Pick an idea to test on past prices or replay in a full ${runWords(mode).lower}.`}
        badge={
          <HelpTip text={GLOSSARY.backtest} label="What is a history test?" />
        }
        actions={
          <Button
            variant="light"
            size="sm"
            leftSection={<IconRefresh size={16} />}
            loading={validating}
            disabled={!hasSession}
            onClick={() => {
              void validateAll();
            }}
          >
            Check all strategies
          </Button>
        }
      />

      <SessionNotice />

      <Loaded state={state}>
        {(data) =>
          data.strategies.length === 0 ? (
            <Empty
              title="No strategies found"
              actionLabel="Go to Get started"
              onAction={() => {
                void navigate("/get-started");
              }}
            >
              Add a strategy file to strategies/inbox or check that the starter
              baselines are present.
            </Empty>
          ) : (
            <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md">
              {data.strategies.map((entry) => (
                <StrategyEntryCard
                  key={entry.path}
                  entry={entry}
                  balance={balance}
                  riskPct={riskPct}
                  leverageSet={leverageSet}
                  canRun={hasSession && entry.ok}
                  mode={mode}
                  onTest={() => {
                    setModal({ mode: "backtest", entry });
                  }}
                  onReplay={() => {
                    setModal({ mode: "replay", entry });
                  }}
                />
              ))}
            </SimpleGrid>
          )
        }
      </Loaded>

      {modal && (
        <RunStrategyModal
          mode={modal.mode}
          accountMode={mode}
          strategy={modal.entry}
          defaultBalance={balance}
          onClose={() => {
            setModal(null);
          }}
        />
      )}
    </Stack>
  );
}
