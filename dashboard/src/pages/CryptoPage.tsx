import { Stack } from "@mantine/core";
import { useEffect, useRef, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import { Loaded } from "@/components/States";
import { PageHeader } from "@/components/ui/Layout";
import { CryptoAccountCard } from "@/features/crypto/components/CryptoAccountCard";
import { CryptoAutopilotCard } from "@/features/crypto/components/CryptoAutopilotCard";
import { CryptoBacktestCard } from "@/features/crypto/components/CryptoBacktestCard";
import { CryptoBarsChartCard } from "@/features/crypto/components/CryptoBarsChartCard";
import { CryptoJournalCard } from "@/features/crypto/components/CryptoJournalCard";
import { CryptoMicroPaperCard } from "@/features/crypto/components/CryptoMicroPaperCard";
import { CryptoRiskPreflightCard } from "@/features/crypto/components/CryptoRiskPreflightCard";
import { CryptoRunStepCard } from "@/features/crypto/components/CryptoRunStepCard";
import { CryptoStatusCard } from "@/features/crypto/components/CryptoStatusCard";
import { CryptoStrategiesCard } from "@/features/crypto/components/CryptoStrategiesCard";
import { AutoPauseCard } from "@/features/crypto/components/AutoPauseCard";
import { ScorecardCard } from "@/features/crypto/components/ScorecardCard";
import { ShadowCard } from "@/features/crypto/components/ShadowCard";
import { FundingPanel } from "@/features/crypto/components/FundingPanel";
import { useApi } from "@/hooks/useApi";
import { SessionNotice, useSession } from "@/providers/session";
import type { CryptoStatusResponse } from "@/types/crypto";
import type { ShellContext } from "@/types/shell";

export function CryptoPage() {
  const { cryptoStatus: shellCryptoStatus, reloadCryptoStatus } =
    useOutletContext<ShellContext>();
  const { active: hasSession } = useSession();
  const statusApi = useApi(api.cryptoStatus, "crypto-page-status");
  const [statusOverride, setStatusOverride] = useState<CryptoStatusResponse | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [cycleRefreshKey, setCycleRefreshKey] = useState(0);
  const mountedRef = useRef(true);
  const statusSeqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const handleFetched = () => {
    statusSeqRef.current += 1;
    setRefreshKey((n) => n + 1);
    setStatusOverride(null);
    statusApi.reload();
    reloadCryptoStatus();
  };

  const handleCycleCompleted = () => {
    const seq = ++statusSeqRef.current;
    setCycleRefreshKey((n) => n + 1);
    reloadCryptoStatus();
    void api.cryptoStatus().then(
      (fresh) => {
        if (mountedRef.current && statusSeqRef.current === seq) {
          setStatusOverride(fresh);
        }
      },
      () => {
        // Keep current status on transient refresh error.
      },
    );
  };

  return (
    <Stack gap="lg">
      <PageHeader
        title="Crypto & Funding"
        description="Gate.io perpetual funding rates, supported crypto pairs, and starter crypto strategies."
      />

      <SessionNotice />

      <CryptoAutopilotCard
        hasSession={hasSession}
        effectiveKilled={shellCryptoStatus?.effective_killed === true}
        onCycle={handleCycleCompleted}
      />

      <ScorecardCard refreshKey={cycleRefreshKey} />
      <AutoPauseCard
        hasSession={hasSession}
        refreshKey={cycleRefreshKey}
        onResumed={() => {
          setCycleRefreshKey((n) => n + 1);
        }}
      />
      <ShadowCard refreshKey={cycleRefreshKey} />

      <Loaded state={statusApi.state}>
        {(status) => {
          const baseStatus = statusOverride ?? status;
          const currentStatus: CryptoStatusResponse =
            shellCryptoStatus?.effective_killed && !baseStatus.effective_killed
              ? {
                  ...baseStatus,
                  kill_switch: shellCryptoStatus.kill_switch,
                  global_kill_switch: shellCryptoStatus.global_kill_switch,
                  effective_killed: true,
                }
              : baseStatus;
          return (
            <Stack gap="lg">
              <CryptoStatusCard status={currentStatus} />
              <CryptoAccountCard
                refreshKey={cycleRefreshKey}
                hasSession={hasSession}
              />
              <CryptoRunStepCard
                strategies={currentStatus.strategies}
                hasSession={hasSession}
                effectiveKilled={currentStatus.effective_killed}
                onCompleted={handleCycleCompleted}
              />
              <CryptoRiskPreflightCard status={currentStatus} hasSession={hasSession} />
              <CryptoBacktestCard strategies={currentStatus.strategies} hasSession={hasSession} />
              <CryptoStrategiesCard strategies={currentStatus.strategies} />
            </Stack>
          );
        }}
      </Loaded>

      <CryptoMicroPaperCard
        hasSession={hasSession}
        refreshKey={cycleRefreshKey}
      />
      <CryptoBarsChartCard refreshKey={refreshKey} />
      <FundingPanel hasSession={hasSession} onFetched={handleFetched} />
      <CryptoJournalCard refreshKey={cycleRefreshKey} />
    </Stack>
  );
}
