import { BalanceCard } from "@/features/moneyRisk/components/BalanceCard";
import { EMPTY_DRAFT } from "@/features/moneyRisk/utils/advancedDraft";
import type { AdvancedDraft } from "@/features/moneyRisk/types/advancedDraft";
import { LimitsSection } from "@/features/moneyRisk/components/LimitsSection";
import { PageHeader } from "@/components/ui/Layout";
import { Stack } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCheck } from "@tabler/icons-react";
import { useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import type { RiskChanges, RiskPreview } from "@/types/api";
import type { ShellContext } from "@/types/shell";
import { ErrorNote, Loading } from "@/components/States";
import { usePreferences } from "@/providers/preferences";
import { formatDollars, parseBalance } from "@/utils/riskMath";
import { SessionNotice, useSession } from "@/providers/session";
import { useApi } from "@/hooks/useApi";
import { ChangeModal } from "@/features/moneyRisk/components/ChangeModal";
import { HistorySection } from "@/features/moneyRisk/components/HistorySection";

export function MoneyRiskPage() {
  const { active: hasSession } = useSession();
  const { reloadRisk, mode } = useOutletContext<ShellContext>();
  const { prefs, balance, save: savePrefs } = usePreferences();

  const [version, setVersion] = useState(0);
  const { state } = useApi(api.riskSettings, `risk-page:${version}`);
  const [balanceDraft, setBalanceDraft] = useState<string | number>(balance);
  const [savingBalance, setSavingBalance] = useState(false);

  const [pendingChanges, setPendingChanges] = useState<RiskChanges | null>(
    null,
  );
  const [preview, setPreview] = useState<RiskPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<AdvancedDraft>(EMPTY_DRAFT);

  const effectiveBalance = parseBalance(balanceDraft);

  const saveBalance = async () => {
    setSavingBalance(true);
    try {
      await savePrefs({ account_balance: String(effectiveBalance) });
      notifications.show({
        color: "teal",
        title: "Account balance updated",
        message: `All dollar limits now scale to ${formatDollars(effectiveBalance)}.`,
      });
    } catch (e) {
      notifications.show({
        color: "red",
        title: "Could not save balance",
        message: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setSavingBalance(false);
    }
  };

  const requestPreview = async (changes: RiskChanges) => {
    if (Object.keys(changes).length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const p = await api.previewRisk(changes);
      setPendingChanges(changes);
      setPreview(p);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const confirmSave = async (confirmation: string) => {
    if (!pendingChanges) return;
    setBusy(true);
    setError(null);
    try {
      await api.saveRisk(pendingChanges, confirmation);
      setPreview(null);
      setPendingChanges(null);
      setDraft(EMPTY_DRAFT);
      setVersion((n) => n + 1);
      reloadRisk();
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title: "Limits saved",
        message: "A backup of your previous settings was saved automatically.",
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack gap="lg">
      <PageHeader
        title="My money & risk"
        description="Choose how much you are willing to lose, shown in dollars first. Lowering risk is quick; raising it always shows before and after and asks you to confirm."
      />

      <SessionNotice />

      <BalanceCard
        draft={balanceDraft}
        balance={balance}
        hasSession={hasSession}
        saving={savingBalance}
        unchanged={String(effectiveBalance) === prefs.account_balance}
        onDraft={setBalanceDraft}
        onSave={() => void saveBalance()}
      />

      {state.status === "loading" && <Loading />}
      {state.status === "error" && <ErrorNote message={state.message} />}
      {state.status === "ready" && !state.data.valid && (
        <ErrorNote
          message={state.data.error ?? "The safety settings file is invalid."}
          hint="The safety settings file needs to be fixed by hand before changes can be made here."
        />
      )}

      {state.status === "ready" && state.data.valid && (
        <LimitsSection
          fields={state.data.fields}
          availablePairs={state.data.available_pairs}
          balance={effectiveBalance}
          mode={mode}
          hasSession={hasSession}
          busy={busy}
          error={preview ? null : error}
          draft={draft}
          onDraft={(patch) => {
            setDraft((d) => ({ ...d, ...patch }));
          }}
          onRequest={(changes) => void requestPreview(changes)}
        />
      )}

      <HistorySection version={version} balance={effectiveBalance} />

      {preview && (
        <ChangeModal
          preview={preview}
          balance={effectiveBalance}
          busy={busy}
          error={error}
          onClose={() => {
            setPreview(null);
            setPendingChanges(null);
          }}
          onConfirm={(word) => {
            void confirmSave(word);
          }}
        />
      )}
    </Stack>
  );
}
