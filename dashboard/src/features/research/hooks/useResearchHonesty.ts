import { api } from "@/api/client";
import { useApi } from "@/hooks/useApi";
import type { ResearchHonestyResponse } from "@/types/research";

export function useResearchHonesty(strategy?: string) {
  return useApi<ResearchHonestyResponse>(
    () => api.researchHonesty(strategy === undefined ? {} : { strategy }),
    `research-honesty:${strategy ?? ""}`,
  );
}
