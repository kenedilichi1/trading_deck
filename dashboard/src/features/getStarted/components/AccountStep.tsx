import {
  Button,
  Card,
  Group,
  NumberInput,
  SegmentedControl,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { IconArrowRight } from "@tabler/icons-react";
import { useState } from "react";
import { formatDollars } from "@/utils/riskMath";
import type { AccountMode } from "@/types/api";

const QUICK_BALANCES = [100, 500, 1000, 10000];

/** Step 1: how much money the account has (used to show every limit in dollars). */
export function AccountStep({
  balanceInput,
  balance,
  onBalance,
  mode,
  onContinue,
}: {
  balanceInput: string | number;
  balance: number;
  onBalance: (value: string | number) => void;
  mode: AccountMode;
  onContinue: () => void;
}) {
  const [modeChoice, setModeChoice] = useState<"demo" | "live">("demo");
  return (
    <Card>
      <Stack gap="lg">
        <Stack gap={4}>
          <Title order={3}>How much money is this account?</Title>
          <Text size="sm" c="dimmed">
            We use this balance to show every safety limit in dollars. It does
            not move any real money.
          </Text>
        </Stack>

        <NumberInput
          label="Account balance (USD)"
          prefix="$"
          value={balanceInput}
          min={1}
          max={100000000}
          thousandSeparator=","
          size="md"
          onChange={(v) => {
            onBalance(v === "" ? 100 : v);
          }}
        />

        <Group gap="xs">
          {QUICK_BALANCES.map((amt) => (
            <Button
              key={amt}
              size="xs"
              variant={balance === amt ? "filled" : "light"}
              onClick={() => {
                onBalance(amt);
              }}
            >
              {formatDollars(amt)}
            </Button>
          ))}
        </Group>

        {mode === "live" ? (
          <Stack gap="xs">
            <Text size="sm" fw={500}>
              Real money
            </Text>
            <Text size="xs" c="dimmed">
              This desk is in Live mode. That is set by hand in the safety
              settings file and cannot be changed here.
            </Text>
          </Stack>
        ) : (
          <Stack gap="xs">
            <Text size="sm" fw={500}>
              Demo or real money?
            </Text>
            <SegmentedControl
              fullWidth
              value={modeChoice}
              onChange={(v) => {
                setModeChoice(v === "live" ? "live" : "demo");
              }}
              data={[
                {
                  label: "Demo · practice money",
                  value: "demo",
                },
                {
                  label: "Real money (later)",
                  value: "live",
                  disabled: true,
                },
              ]}
            />
            <Text size="xs" c="dimmed">
              Demo mode is always on by default so you can test safely. Real
              money waits for broker setup.
            </Text>
          </Stack>
        )}

        <Group justify="flex-end">
          <Button
            size="md"
            rightSection={<IconArrowRight size={18} />}
            onClick={() => {
              onContinue();
            }}
          >
            Continue
          </Button>
        </Group>
      </Stack>
    </Card>
  );
}
