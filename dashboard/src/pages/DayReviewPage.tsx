import { Price } from "@/components/ui/Numbers";
import { pairLabel, plainBlockReason, plainDate, strategyMeta } from "@/lib/plainEnglish";
import { PageHeader } from "@/components/ui/Layout";
import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
} from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconRefresh } from "@tabler/icons-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { ErrorNote, Loading } from "../components/States";
import { useApi } from "../lib/useApi";

export function DayReviewPage() {
  const navigate = useNavigate();
  const [symbol, setSymbol] = useState("EURUSD");
  const [dateInput, setDateInput] = useState("");

  const queryKey = `day-review:${symbol}:${dateInput}`;
  const reviewApi = useApi(
    () =>
      api.dayReview({
        symbol,
        ...(dateInput ? { date: dateInput } : {}),
      }),
    queryKey,
  );

  const data = reviewApi.state.status === "ready" ? reviewApi.state.data : null;
  const pairOptions = (data?.available_pairs ?? ["EURUSD"]).map((p) => ({
    label: p,
    value: p,
  }));

  return (
    <Stack gap="md">
      <PageHeader
        title="Day review"
        description="Run every strategy independently on one UTC day and inspect entries, stops, filter blocks, and overlaps side by side."
        actions={
          <Button
            variant="light"
            size="xs"
            leftSection={<IconRefresh size={14} />}
            onClick={reviewApi.reload}
          >
            Refresh
          </Button>
        }
      />

      <Card withBorder radius="md" p="md">
        <Group gap="md" align="flex-end" wrap="wrap">
          <Select
            label="Pair"
            data={pairOptions}
            value={symbol}
            onChange={(v) => {
              if (v) setSymbol(v);
            }}
            w={130}
            aria-label="Pair"
          />
          <TextInput
            type="date"
            label="Date (UTC)"
            value={dateInput}
            onChange={(e) => {
              setDateInput(e.currentTarget.value);
            }}
            placeholder={data?.review_date ?? "YYYY-MM-DD"}
            w={180}
            aria-label="Date (UTC)"
          />
          {dateInput && (
            <Button
              size="xs"
              variant="subtle"
              onClick={() => {
                setDateInput("");
              }}
            >
              Latest available day
            </Button>
          )}
        </Group>
      </Card>

      {reviewApi.state.status === "loading" && <Loading />}
      {reviewApi.state.status === "error" && (
        <ErrorNote message={reviewApi.state.message} />
      )}

      {data &&
        data.warnings.map((w) => (
          <Alert key={w} color="yellow" variant="light" title="Heads up">
            <Group justify="space-between" wrap="wrap">
              <Text size="sm">{w}</Text>
              <Button
                size="xs"
                variant="light"
                onClick={() => {
                  void navigate("/data");
                }}
              >
                Open Market data
              </Button>
            </Group>
          </Alert>
        ))}

      {data && data.review_date && (
        <Alert
          color={
            data.consensus.conflict
              ? "red"
              : data.consensus.aligned_buy > 0 ||
                  data.consensus.aligned_sell > 0
                ? "teal"
                : "gray"
          }
          variant="light"
          icon={
            data.consensus.conflict ? (
              <IconAlertTriangle size={18} />
            ) : (
              <IconCheck size={18} />
            )
          }
          title={`Consensus for ${pairLabel(data.symbol)} on ${plainDate(data.review_date ?? "")}`}
        >
          <Text size="sm">{data.consensus.note}</Text>
        </Alert>
      )}

      {data && data.strategies.length > 0 && (
        <Card withBorder radius="md" p="md">
          <Table.ScrollContainer minWidth={720}>
            <Table striped highlightOnHover>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Strategy</Table.Th>
                  <Table.Th>Timeframe</Table.Th>
                  <Table.Th>Signals</Table.Th>
                  <Table.Th>Entry / Stop</Table.Th>
                  <Table.Th>Status / Notes</Table.Th>
                  <Table.Th>Chart</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.strategies.map((s) => (
                  <Table.Tr key={s.name}>
                    <Table.Td>
                      <Group gap="xs">
                        <Text fw={600} size="sm">
                          {strategyMeta(s.name).title}
                        </Text>
                        <Badge size="xs" variant="light">
                          {s.group}
                        </Badge>
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      <Badge size="xs" variant="outline">
                        {s.timeframe}
                      </Badge>
                    </Table.Td>
                    <Table.Td>
                      {s.signals.length === 0 ? (
                        <Text size="xs" c="dimmed">
                          No signal
                        </Text>
                      ) : (
                        <Stack gap={4}>
                          {s.signals.map((sig) => (
                            <Group key={`${sig.time}-${sig.side}`} gap={6}>
                              <Badge
                                size="xs"
                                color={sig.side === "buy" ? "teal" : "red"}
                                variant={
                                  sig.status === "permitted"
                                    ? "filled"
                                    : "outline"
                                }
                              >
                                {sig.side.toUpperCase()}
                              </Badge>
                              <Text size="xs" c="dimmed">
                                {sig.time.slice(11, 16)} UTC
                              </Text>
                              {sig.blocked_by && (
                                <Badge size="xs" color="yellow" variant="light">
                                  {plainBlockReason(sig.blocked_by)}
                                </Badge>
                              )}
                            </Group>
                          ))}
                        </Stack>
                      )}
                    </Table.Td>
                    <Table.Td>
                      {s.signals.length === 0 ? (
                        <Text size="xs" c="dimmed">
                          —
                        </Text>
                      ) : (
                        <Stack gap={4}>
                          {s.signals.map((sig) => (
                            <Text key={`${sig.time}-${sig.side}-px`} size="xs">
                              <Price
                                value={sig.entry_price}
                                precision={5}
                                symbol={symbol}
                              />{" "}
                              /{" "}
                              {sig.stop_price ? (
                                <Price
                                  value={sig.stop_price}
                                  precision={5}
                                  symbol={symbol}
                                />
                              ) : (
                                "no stop"
                              )}
                            </Text>
                          ))}
                        </Stack>
                      )}
                    </Table.Td>
                    <Table.Td>
                      <Text
                        size="xs"
                        c={s.status === "error" ? "red" : "dimmed"}
                      >
                        {s.note || "Evaluated"}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Button
                        size="xs"
                        variant="subtle"
                        onClick={() => {
                          void navigate("/charts");
                        }}
                      >
                        View chart
                      </Button>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Card>
      )}
    </Stack>
  );
}
