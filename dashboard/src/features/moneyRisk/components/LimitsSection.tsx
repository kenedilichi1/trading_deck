import { Alert } from "@mantine/core";
import type { RiskChanges, AccountMode, SettingField } from "@/types/api";
import { RealityCheckCard } from "@/components/RealityCheckCard";
import { matchPreset, presetChanges, readNumericField } from "@/utils/riskMath";
import { draftChanges, draftValues, readCurrent } from "@/features/moneyRisk/utils/advancedDraft";
import type { AdvancedDraft } from "@/features/moneyRisk/types/advancedDraft";
import { AdvancedControls } from "@/features/moneyRisk/components/AdvancedControls";
import { CurrentLimits } from "@/features/moneyRisk/components/CurrentLimits";
import { FixedRules } from "@/features/moneyRisk/components/FixedRules";
import { PresetGrid } from "@/features/moneyRisk/components/PresetGrid";

/** The current limits, the presets, the reality check and the advanced controls for valid settings. */
export function LimitsSection({
  fields,
  availablePairs,
  balance,
  mode,
  hasSession,
  busy,
  error,
  draft,
  onDraft,
  onRequest,
}: {
  fields: SettingField[];
  availablePairs: string[];
  balance: number;
  mode: AccountMode;
  hasSession: boolean;
  busy: boolean;
  error: string | null;
  draft: AdvancedDraft;
  onDraft: (patch: Partial<AdvancedDraft>) => void;
  onRequest: (changes: RiskChanges) => void;
}) {
  const current = readCurrent(fields);
  const advChanges = draftChanges(current, draft);
  const perTradePct = readNumericField(fields, "per_trade.risk_pct") ?? 0.5;

  return (
    <>
      <CurrentLimits
        balance={balance}
        leverage={current.leverage}
        perTradePct={perTradePct}
        dailyPct={readNumericField(fields, "loss_limits.daily_pct") ?? 2}
        weeklyPct={readNumericField(fields, "loss_limits.weekly_pct") ?? 5}
        ddPct={readNumericField(fields, "loss_limits.max_drawdown_pct") ?? 10}
      />
      <PresetGrid
        balance={balance}
        current={matchPreset(fields)}
        hasSession={hasSession}
        busy={busy}
        onChoose={(preset) => {
          onRequest(presetChanges(preset, fields));
        }}
      />
      <RealityCheckCard balance={balance} riskPct={perTradePct} mode={mode} />
      {error && (
        <Alert color="red" variant="light" role="alert">
          {error}
        </Alert>
      )}
      <AdvancedControls
        values={draftValues(current, draft)}
        onChange={onDraft}
        balance={balance}
        perTradePct={perTradePct}
        availablePairs={availablePairs}
        hasSession={hasSession}
        busy={busy}
        hasChanges={Object.keys(advChanges).length > 0}
        onReview={() => {
          onRequest(advChanges);
        }}
      />
      <FixedRules />
    </>
  );
}
