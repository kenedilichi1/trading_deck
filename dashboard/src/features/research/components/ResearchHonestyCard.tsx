import { Card, Stack, Table, Text, Title } from "@mantine/core";
import { ErrorNote, Loading } from "@/components/States";
import { useResearchHonesty } from "@/features/research/hooks/useResearchHonesty";
import { dsrColor, dsrText, pboText } from "@/features/research/utils/honesty";

export function ResearchHonestyCard({ strategy }: { strategy?: string }) {
  const { state } = useResearchHonesty(strategy);
  return (
    <Card withBorder radius="md" p="md" data-testid="research-honesty-card">
      <Stack gap="xs">
        <Title order={4}>Research honesty</Title>
        <Text size="xs" c="dimmed">
          The more variants you try, the more likely the best one is luck. This adjusts for that.
        </Text>
        {state.status === "loading" && <Loading />}
        {state.status === "error" && <ErrorNote message={state.message} />}
        {state.status === "ready" && state.data.families.length === 0 && (
          <Text size="sm">
            No research runs recorded yet. Backtests and validations you run are counted here.
          </Text>
        )}
        {state.status === "ready" && state.data.families.length > 0 && (
          <Table.ScrollContainer minWidth={720}>
            <Table striped verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Strategy</Table.Th>
                  <Table.Th ta="right">Tries</Table.Th>
                  <Table.Th ta="right">Best Sharpe</Table.Th>
                  <Table.Th>Chance it is real skill</Table.Th>
                  <Table.Th>Overfitting (PBO)</Table.Th>
                  <Table.Th>In plain words</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {state.data.families.map((f) => {
                  const color = dsrColor(f.dsr);
                  return (
                    <Table.Tr key={f.strategy} data-testid={`honesty-row-${f.strategy}`}>
                      <Table.Td fw={500}>{f.strategy}</Table.Td>
                      <Table.Td ta="right">{f.trials}</Table.Td>
                      <Table.Td ta="right">{f.best_sharpe === null ? "—" : f.best_sharpe.toFixed(2)}</Table.Td>
                      <Table.Td>
                        <Text
                          size="sm"
                          fw={600}
                          c={color === "neutral" ? undefined : color}
                          data-color={color}
                          data-testid="honesty-dsr"
                        >
                          {dsrText(f.dsr)}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{pboText(f.pbo, f.pbo_variants, f.pbo_note)}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{f.verdict}</Text>
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Stack>
    </Card>
  );
}
