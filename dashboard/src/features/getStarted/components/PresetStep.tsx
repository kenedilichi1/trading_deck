import { PresetCard } from "@/features/getStarted/components/PresetCard";
import {
  Alert,
  Button,
  Card,
  Group,
  SimpleGrid,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconArrowLeft, IconArrowRight } from "@tabler/icons-react";
import { useState } from "react";
import { api } from "@/api/client";
import type { RiskPreview, AccountMode, RiskSettingsView } from "@/types/api";
import { RealityCheckCard } from "@/components/RealityCheckCard";
import { RISK_PRESETS, formatDollars, matchPreset, presetChanges } from "@/utils/riskMath";
import type { RiskPreset } from "@/types/risk";

/** Step 2: choose how careful to be; shows the limits in dollars and saves them after a typed confirmation. */
export function PresetStep({
  balance,
  mode,
  riskSettings,
  hasSession,
  reloadRisk,
  onBack,
  onNext,
}: {
  balance: number;
  mode: AccountMode;
  riskSettings: RiskSettingsView | null;
  hasSession: boolean;
  reloadRisk: () => void;
  onBack: () => void;
  onNext: () => void;
}) {
  const [selectedPreset, setSelectedPreset] = useState<RiskPreset["id"]>(() =>
    initialPreset(riskSettings),
  );
  const [preview, setPreview] = useState<RiskPreview | null>(null);
  const [confirmWord, setConfirmWord] = useState("");
  const [savingRisk, setSavingRisk] = useState(false);
  const [riskError, setRiskError] = useState<string | null>(null);
  const activePreset =
    RISK_PRESETS.find((p) => p.id === selectedPreset) ??
    RISK_PRESETS[0] ??
    FALLBACK_PRESET;

  const applyPresetStep = async () => {
    setRiskError(null);
    if (!riskSettings?.valid || !hasSession) {
      onNext();
      return;
    }
    const changes = presetChanges(activePreset, riskSettings.fields);
    if (Object.keys(changes).length === 0) {
      onNext();
      return;
    }
    setSavingRisk(true);
    try {
      setPreview(await api.previewRisk(changes));
      setConfirmWord("");
    } catch (e) {
      setRiskError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingRisk(false);
    }
  };

  const confirmPresetSave = async () => {
    if (!preview || !riskSettings?.valid) return;
    setSavingRisk(true);
    setRiskError(null);
    try {
      await api.saveRisk(
        presetChanges(activePreset, riskSettings.fields),
        confirmWord,
      );
      reloadRisk();
      setPreview(null);
      setConfirmWord("");
      notifications.show({
        color: "teal",
        title: "Limits saved",
        message: `Using ${activePreset.name} limits for ${formatDollars(balance)}.`,
      });
      onNext();
    } catch (e) {
      setRiskError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingRisk(false);
    }
  };

  return (
    <Card>
      <Stack gap="lg">
        <Stack gap={4}>
          <Title order={3}>How careful do you want to be?</Title>
          <Text size="sm" c="dimmed">
            Limits shown in dollars for your {formatDollars(balance)} account.
          </Text>
        </Stack>

        <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
          {RISK_PRESETS.map((preset) => (
            <PresetCard
              key={preset.id}
              preset={preset}
              balance={balance}
              selected={selectedPreset === preset.id}
              onSelect={() => {
                setSelectedPreset(preset.id);
                setPreview(null);
              }}
            />
          ))}
        </SimpleGrid>

        <RealityCheckCard
          balance={balance}
          riskPct={activePreset.perTradePct}
          compact
          mode={mode}
        />

        {riskError && (
          <Alert color="red" variant="light" role="alert">
            {riskError}
          </Alert>
        )}

        {preview && (
          <Alert
            color={preview.increases_risk ? "yellow" : "indigo"}
            variant="light"
            title="Confirm your new limits"
          >
            <Stack gap="xs">
              <Text size="sm">
                {preview.increases_risk
                  ? "These limits allow larger losses than before."
                  : "These limits are as safe as or safer than before."}
              </Text>
              <TextInput
                label={`Type ${preview.required_confirmation} to save these limits`}
                value={confirmWord}
                onChange={(e) => {
                  setConfirmWord(e.target.value);
                }}
              />
              <Group>
                <Button
                  loading={savingRisk}
                  disabled={confirmWord !== preview.required_confirmation}
                  color={preview.increases_risk ? "red" : "indigo"}
                  onClick={() => {
                    void confirmPresetSave();
                  }}
                >
                  Save limits
                </Button>
                <Button
                  variant="subtle"
                  onClick={() => {
                    setPreview(null);
                  }}
                >
                  Cancel
                </Button>
              </Group>
            </Stack>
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
                onNext();
              }}
            >
              Keep current limits
            </Button>
            <Button
              size="md"
              loading={savingRisk}
              rightSection={<IconArrowRight size={18} />}
              onClick={() => {
                void applyPresetStep();
              }}
            >
              Use {activePreset.name}
            </Button>
          </Group>
        </Group>
      </Stack>
    </Card>
  );
}

const FALLBACK_PRESET: RiskPreset = {
  id: "very_careful",
  name: "Very careful",
  tagline: "",
  perTradePct: 1,
  dailyPct: 3,
  weeklyPct: 5,
  maxDrawdownPct: 10,
  maxRiskPct: 1.5,
};

function initialPreset(
  riskSettings: RiskSettingsView | null,
): RiskPreset["id"] {
  if (!riskSettings?.valid) return "very_careful";
  const matched = matchPreset(riskSettings.fields);
  return matched === "custom" ? "very_careful" : matched;
}
