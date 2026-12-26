import { PageHeader } from "@/components/ui/Layout";
import { Alert, Stack, Stepper } from "@mantine/core";
import { AccountStep } from "@/features/getStarted/components/AccountStep";
import { DataStep } from "@/features/getStarted/components/DataStep";
import { PresetStep } from "@/features/getStarted/components/PresetStep";
import { StrategyStep } from "@/features/getStarted/components/StrategyStep";
import { useState } from "react";
import { useOutletContext } from "react-router-dom";
import type { ShellContext } from "@/types/shell";
import { usePreferences } from "@/providers/preferences";
import { parseBalance } from "@/utils/riskMath";
import { useSession } from "@/providers/session";

export function GetStartedPage() {
  const { active: hasSession } = useSession();
  const { riskSettings, reloadRisk, mode } = useOutletContext<ShellContext>();
  const { prefs, save: savePrefs } = usePreferences();

  const [step, setStep] = useState(0);
  const [balanceInput, setBalanceInput] = useState<string | number>(
    parseBalance(prefs.account_balance),
  );
  const [actionError, setActionError] = useState<string | null>(null);
  const balance = parseBalance(balanceInput);

  const saveAccountStep = async () => {
    setActionError(null);
    try {
      await savePrefs({
        account_balance: String(balance),
        account_path: "demo",
      });
      setStep(1);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <Stack gap="lg" maw={820} mx="auto">
      <PageHeader
        title="Get started"
        description="Four short steps to set up your trading desk. You can re-run this guide anytime from Home."
      />

      <Stepper active={step} onStepClick={setStep} allowNextStepsSelect={false}>
        <Stepper.Step label="Your account" description="Balance & mode" />
        <Stepper.Step label="How careful?" description="Dollar limits" />
        <Stepper.Step label="Market data" description="Price history" />
        <Stepper.Step label="Try a strategy" description="First test" />
      </Stepper>

      {actionError && (
        <Alert color="red" variant="light" role="alert">
          {actionError}
        </Alert>
      )}

      {step === 0 && (
        <AccountStep
          balanceInput={balanceInput}
          balance={balance}
          onBalance={setBalanceInput}
          mode={mode}
          onContinue={() => void saveAccountStep()}
        />
      )}
      {step === 1 && (
        <PresetStep
          balance={balance}
          mode={mode}
          riskSettings={riskSettings}
          hasSession={hasSession}
          reloadRisk={reloadRisk}
          onBack={() => {
            setStep(0);
          }}
          onNext={() => {
            setStep(2);
          }}
        />
      )}
      {step === 2 && (
        <DataStep
          hasSession={hasSession}
          onBack={() => {
            setStep(1);
          }}
          onNext={() => {
            setStep(3);
          }}
        />
      )}
      {step === 3 && (
        <StrategyStep
          balance={balance}
          hasSession={hasSession}
          onBack={() => {
            setStep(2);
          }}
        />
      )}
    </Stack>
  );
}
