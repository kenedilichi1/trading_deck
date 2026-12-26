import {
  Accordion,
  Button,
  Checkbox,
  Group,
  Paper,
  SegmentedControl,
  SimpleGrid,
  Slider,
  Stack,
  Switch,
  Text,
} from "@mantine/core";
import { IconSettings } from "@tabler/icons-react";
import { HelpTip } from "@/components/HelpTip";
import { GLOSSARY, pairLabel } from "@/utils/plainEnglish";
import { formatDollarsAndPct } from "@/utils/riskMath";
import { draftValues } from "@/features/moneyRisk/utils/advancedDraft";
import type { AdvancedDraft } from "@/features/moneyRisk/types/advancedDraft";

/** The advanced limits: leverage, open trades, currency cap, news pause, shock size and pairs. */
export function AdvancedControls({
  values: v,
  onChange,
  balance,
  perTradePct,
  availablePairs,
  hasSession,
  busy,
  hasChanges,
  onReview,
}: {
  values: ReturnType<typeof draftValues>;
  onChange: (patch: Partial<AdvancedDraft>) => void;
  balance: number;
  perTradePct: number;
  availablePairs: string[];
  hasSession: boolean;
  busy: boolean;
  hasChanges: boolean;
  onReview: () => void;
}) {
  return (
    <Accordion variant="contained" radius="md">
      <Accordion.Item value="advanced">
        <Accordion.Control icon={<IconSettings size={18} />}>
          Advanced safety controls
        </Accordion.Control>
        <Accordion.Panel>
          <Stack gap="lg" pt="xs">
            {/* Turning trading on */}
            <Paper withBorder p="md" radius="md">
              <Stack gap="sm">
                <Group justify="space-between">
                  <Group gap={6}>
                    <Text fw={600} size="sm">
                      Turn trading on (leverage cap)
                    </Text>
                    <HelpTip text={GLOSSARY.leverageCap} />
                  </Group>
                  <Switch
                    checked={v.leverageOn}
                    disabled={!hasSession}
                    label={v.leverageOn ? "On" : "Off"}
                    onChange={(e) => {
                      onChange({ leverageOn: e.currentTarget.checked });
                    }}
                  />
                </Group>
                {v.leverageOn && (
                  <Stack gap={4}>
                    <Text size="xs" c="dimmed">
                      Maximum leverage cap: <strong>{v.leverageCap}x</strong>
                    </Text>
                    <Slider
                      min={5}
                      max={100}
                      step={5}
                      value={v.leverageCap}
                      disabled={!hasSession}
                      marks={[
                        { value: 10, label: "10x" },
                        { value: 30, label: "30x" },
                        { value: 50, label: "50x" },
                        { value: 100, label: "100x" },
                      ]}
                      onChange={(v) => {
                        onChange({ leverageCap: v });
                      }}
                    />
                  </Stack>
                )}
              </Stack>
            </Paper>

            {/* Open trades */}
            <Stack gap={4}>
              <Text size="sm" fw={500}>
                Trades open at once: <strong>{v.openTrades}</strong>
              </Text>
              <Slider
                min={1}
                max={10}
                step={1}
                value={v.openTrades}
                disabled={!hasSession}
                marks={[
                  { value: 1, label: "1" },
                  { value: 3, label: "3" },
                  { value: 5, label: "5" },
                  { value: 10, label: "10" },
                ]}
                onChange={(v) => {
                  onChange({ openTrades: v });
                }}
              />
            </Stack>

            {/* Currency cap */}
            <Stack gap={4}>
              <Group gap={6}>
                <Text size="sm" fw={500}>
                  Max open risk on one currency:{" "}
                  <strong>{formatDollarsAndPct(balance, v.currencyPct)}</strong>
                </Text>
                <HelpTip text={GLOSSARY.currencyCap} />
              </Group>
              <Slider
                min={Math.max(0.5, perTradePct)}
                max={10}
                step={0.5}
                value={v.currencyPct}
                disabled={!hasSession}
                onChange={(v) => {
                  onChange({ currencyPct: v });
                }}
              />
            </Stack>

            {/* News pause */}
            <Stack gap="xs">
              <Group gap={6}>
                <Text size="sm" fw={500}>
                  News pause
                </Text>
                <HelpTip text={GLOSSARY.newsPause} />
              </Group>
              <SegmentedControl
                value={v.newsImpact}
                disabled={!hasSession}
                onChange={(v) => {
                  onChange({ newsImpact: v });
                }}
                data={[
                  { label: "Pause for all news", value: "low" },
                  { label: "Medium & big news", value: "medium" },
                  { label: "Big news only", value: "high" },
                ]}
              />
              <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md" mt="xs">
                <Stack gap={4}>
                  <Text size="xs" c="dimmed">
                    Pause before: <strong>{v.newsBefore} minutes</strong>
                  </Text>
                  <Slider
                    min={0}
                    max={120}
                    step={5}
                    value={v.newsBefore}
                    disabled={!hasSession}
                    onChange={(v) => {
                      onChange({ newsBefore: v });
                    }}
                  />
                </Stack>
                <Stack gap={4}>
                  <Text size="xs" c="dimmed">
                    Pause after: <strong>{v.newsAfter} minutes</strong>
                  </Text>
                  <Slider
                    min={0}
                    max={120}
                    step={5}
                    value={v.newsAfter}
                    disabled={!hasSession}
                    onChange={(v) => {
                      onChange({ newsAfter: v });
                    }}
                  />
                </Stack>
              </SimpleGrid>
            </Stack>

            {/* Shock multiplier */}
            <Stack gap={4}>
              <Text size="sm" fw={500}>
                Trade size during unusual market jumps:{" "}
                <strong>{Math.round(v.shockMult * 100)}% of normal</strong>
              </Text>
              <Slider
                min={0}
                max={1}
                step={0.1}
                value={v.shockMult}
                disabled={!hasSession}
                marks={[
                  { value: 0, label: "Pause" },
                  { value: 0.5, label: "Half" },
                  { value: 1, label: "Full" },
                ]}
                onChange={(v) => {
                  onChange({ shockMult: v });
                }}
              />
            </Stack>

            {/* Pairs */}
            <Checkbox.Group
              label="Currency pairs allowed"
              value={v.pairs}
              onChange={(vals) => {
                if (vals.length > 0) onChange({ pairs: vals });
              }}
            >
              <Group mt="xs">
                {availablePairs.map((p) => (
                  <Checkbox
                    key={p}
                    value={p}
                    label={pairLabel(p)}
                    disabled={!hasSession}
                  />
                ))}
              </Group>
            </Checkbox.Group>

            <Group justify="flex-end">
              <Button
                disabled={!hasSession || !hasChanges || busy}
                loading={busy}
                onClick={() => {
                  onReview();
                }}
              >
                Review advanced changes
              </Button>
            </Group>
          </Stack>
        </Accordion.Panel>
      </Accordion.Item>
    </Accordion>
  );
}
