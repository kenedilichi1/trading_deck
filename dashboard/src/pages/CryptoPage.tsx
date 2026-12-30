import { Stack } from "@mantine/core";
import { useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import { Loaded } from "@/components/States";
import { PageHeader } from "@/components/ui/Layout";
import { CryptoBacktestCard } from "@/features/crypto/components/CryptoBacktestCard";
import { CryptoRiskPreflightCard } from "@/features/crypto/components/CryptoRiskPreflightCard";
import { CryptoStatusCard } from "@/features/crypto/components/CryptoStatusCard";
import { CryptoStrategiesCard } from "@/features/crypto/components/CryptoStrategiesCard";
import { FundingPanel } from "@/features/crypto/components/FundingPanel";
import { useApi } from "@/hooks/useApi";
import { SessionNotice, useSession } from "@/providers/session";
import type { ShellContext } from "@/types/shell";

export function CryptoPage() {
  const { reloadCryptoStatus } = useOutletContext<ShellContext>();
  const { active: hasSession } = useSession();
  const statusApi = useApi(api.cryptoStatus, "crypto-page-status");

  const handleFetched = () => {
    statusApi.reload();
    reloadCryptoStatus();
  };

  return (
    <Stack gap="lg">
      <PageHeader
        title="Crypto & Funding"
        description="Gate.io perpetual funding rates, supported crypto pairs, and starter crypto strategies."
      />

      <SessionNotice />

      <Loaded state={statusApi.state}>
        {(status) => (
          <Stack gap="lg">
            <CryptoStatusCard status={status} />
            <CryptoRiskPreflightCard status={status} hasSession={hasSession} />
            <CryptoBacktestCard strategies={status.strategies} hasSession={hasSession} />
            <FundingPanel hasSession={hasSession} onFetched={handleFetched} />
            <CryptoStrategiesCard strategies={status.strategies} />
          </Stack>
        )}
      </Loaded>
    </Stack>
  );
}
