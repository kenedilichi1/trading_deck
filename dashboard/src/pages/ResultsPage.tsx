import { PageHeader } from "@/components/ui/Layout";
import {
  Group,
  SegmentedControl,
  Select,
  Stack,
  Title,
} from "@mantine/core";
import { IconActivity } from "@tabler/icons-react";
import {
  useNavigate,
  useOutletContext,
  useSearchParams,
} from "react-router-dom";
import { api } from "@/api/client";
import type { ReportSummary } from "@/types/api";
import { runWords } from "@/utils/mode";
import type { ShellContext } from "@/types/shell";
import { Empty, Loaded } from "@/components/States";
import { pairLabel, plainRunLabel, shortDateTime, strategyMeta } from "@/utils/plainEnglish";
import { formatDollars } from "@/utils/riskMath";
import { useApi } from "@/hooks/useApi";
import { ActivityTab } from "@/features/results/components/ActivityTab";
import { ReportView } from "@/features/results/components/ReportView";
import { ReplayView } from "@/features/results/components/ReplayView";

export function ResultsPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const { runs, mode } = useOutletContext<ShellContext>();
  const words = runWords(mode);
  const reportsApi = useApi(api.reports, "results-reports");
  const reports =
    reportsApi.state.status === "ready" ? reportsApi.state.data : [];

  const tabParam = params.get("tab");
  const showingActivity = tabParam === "activity";
  const sourceParam =
    params.get("source") ??
    (params.get("run") ? "run" : reports.length > 0 ? "report" : "run");
  const selectedReportId = params.get("report") ?? reports[0]?.id ?? null;
  const selectedRunId = params.get("run") ?? runs[0]?.id ?? null;

  const reportDetail = useApi(
    () =>
      sourceParam === "report" && selectedReportId
        ? api.report(selectedReportId)
        : Promise.resolve(null),
    `report-detail:${sourceParam}:${selectedReportId ?? "none"}`,
  );

  const activeRun = runs.find((r) => r.id === selectedRunId) ?? null;

  return (
    <Stack gap="lg">
      <PageHeader
        title="Results"
        description={`See whether each test or ${words.lower} made or lost money, and why every trade happened.`}
        actions={
          <SegmentedControl
            value={showingActivity ? "activity" : sourceParam}
            onChange={(v) => {
              if (v === "activity") {
                setParams({ tab: "activity" });
              } else {
                setParams({ source: v });
              }
            }}
            data={[
              { label: `History tests (${reports.length})`, value: "report" },
              { label: `${words.plural} (${runs.length})`, value: "run" },
              { label: "Activity", value: "activity" },
            ]}
          />
        }
      />

      {showingActivity ? (
        <Stack gap="sm">
          <Group gap="xs">
            <IconActivity size={18} />
            <Title order={4}>Background tasks</Title>
          </Group>
          <ActivityTab />
        </Stack>
      ) : sourceParam === "report" ? (
        reports.length === 0 ? (
          <Empty
            title="No history tests yet"
            actionLabel="Test a strategy"
            onAction={() => {
              void navigate("/strategies");
            }}
          >
            Run a quick history test on any strategy to see its profit, loss,
            and chart here.
          </Empty>
        ) : (
          <Stack gap="md">
            <Select
              label="Choose a history test"
              maw={420}
              value={selectedReportId}
              onChange={(v) => {
                if (v) setParams({ source: "report", report: v });
              }}
              data={reports.map((r: ReportSummary) => ({
                value: r.id,
                label: `${strategyMeta(r.strategy).title} · ${pairLabel(r.pair)} · ${formatDollars(r.metrics.net_pnl, { signed: true, exact: true })} (${shortDateTime(r.generated_at).split(",")[0]})`,
              }))}
            />
            <Loaded state={reportDetail.state}>
              {(detail) =>
                detail ? (
                  <ReportView detail={detail} />
                ) : (
                  <Empty>Pick a test above.</Empty>
                )
              }
            </Loaded>
          </Stack>
        )
      ) : runs.length === 0 ? (
        <Empty
          title={`No ${words.lowerPlural} yet`}
          actionLabel={`Start a ${words.lower}`}
          onAction={() => {
            void navigate("/strategies");
          }}
        >
          {words.blurb} Every trade and decision is recorded.
        </Empty>
      ) : (
        <Stack gap="md">
          <Select
            label={`Choose a ${words.lower}`}
            maw={420}
            value={selectedRunId}
            onChange={(v) => {
              if (v) setParams({ source: "run", run: v });
            }}
            data={runs.map((r) => ({
              value: r.id,
              label: `${plainRunLabel(r.label)} (${r.kind === "replay" ? words.lower : "desk"}) · ${r.trades} trades`,
            }))}
          />
          {activeRun ? (
            <ReplayView runInfo={activeRun} />
          ) : (
            <Empty
              actionLabel="Go to Strategies"
              onAction={() => void navigate("/strategies")}
            >
              Pick a run above or start a new {words.lower}.
            </Empty>
          )}
        </Stack>
      )}
    </Stack>
  );
}
