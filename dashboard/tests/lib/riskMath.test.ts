import { describe, expect, it } from "vitest";
import type { SettingField } from "@/api/types";
import {
  RISK_PRESETS,
  buildRealityCheck,
  dollarsFromPct,
  formatDollars,
  isOnlyEnablingTrading,
  matchPreset,
  presetChanges,
  strategyTradeability,
} from "@/lib/riskMath";

function field(path: string, value: SettingField["value"]): SettingField {
  return { path, label: path, value, editable: true, kind: "percent", choices: [] };
}

describe("riskMath", () => {
  it("scales preset dollar amounts with the balance", () => {
    expect(dollarsFromPct(100, 1)).toBe(1);
    expect(dollarsFromPct(100, 3)).toBe(3);
    expect(dollarsFromPct(250, 2)).toBe(5);
    expect(formatDollars(4.1, { signed: true, exact: true })).toBe("+$4.10");
    expect(formatDollars(-2, { exact: true })).toBe("−$2.00");
  });

  it("matches presets accurately and falls back to custom", () => {
    const careful = [
      field("per_trade.risk_pct", "2"),
      field("loss_limits.daily_pct", "5"),
      field("loss_limits.weekly_pct", "8"),
      field("loss_limits.max_drawdown_pct", "15"),
    ];
    expect(matchPreset(careful)).toBe("careful");

    const custom = [...careful.slice(0, 1), field("loss_limits.daily_pct", "4")];
    expect(matchPreset(custom)).toBe("custom");
  });

  it("raises max_risk_pct and currency cap when a preset exceeds them", () => {
    const current = [
      field("per_trade.risk_pct", "0.5"),
      field("per_trade.max_risk_pct", "1"),
      field("loss_limits.daily_pct", "2"),
      field("loss_limits.weekly_pct", "5"),
      field("loss_limits.max_drawdown_pct", "10"),
      field("exposure.max_risk_per_currency_pct", "1.5"),
    ];
    const standard = RISK_PRESETS[2];
    if (!standard) throw new Error("missing standard preset");
    const changes = presetChanges(standard, current);
    expect(changes["per_trade.risk_pct"]).toBe("3");
    expect(changes["per_trade.max_risk_pct"]).toBe("3.5");
    expect(changes["exposure.max_risk_per_currency_pct"]).toBe("3");
    expect(changes["loss_limits.daily_pct"]).toBe("6");
    expect(changes["loss_limits.weekly_pct"]).toBe("10");
    expect(changes["loss_limits.max_drawdown_pct"]).toBe("20");
  });

  it("explains the $100 and 0.5% reality check accurately", () => {
    const check = buildRealityCheck(100, 0.5, [10, 30]);
    expect(check.refusesAlmostAll).toBe(true);
    expect(check.rows.every((r) => !r.allowed)).toBe(true);
    expect(check.rows[0]?.lossDollars).toBe(1);
    expect(check.rows[1]?.lossDollars).toBe(2);
    expect(check.rows[2]?.lossDollars).toBe(3);

    const checkAtTwo = buildRealityCheck(100, 2, [10, 30]);
    expect(checkAtTwo.refusesAlmostAll).toBe(false);
    expect(checkAtTwo.tight).toBe(true);
    expect(checkAtTwo.rows[0]?.allowed).toBe(true);
    expect(checkAtTwo.rows[1]?.allowed).toBe(true);
    expect(checkAtTwo.rows[2]?.allowed).toBe(false);
  });

  it("reports strategy tradeability for off, blocked, tight, and ready states", () => {
    expect(strategyTradeability(100, 2, false, [10, 25]).status).toBe("trading_off");
    expect(strategyTradeability(100, 0.5, true, [10, 25]).status).toBe("blocked");
    expect(strategyTradeability(100, 2, true, [10, 25]).status).toBe("tight");
    expect(strategyTradeability(1000, 2, true, [10, 25]).status).toBe("ready");
  });

  it("detects when a change is only enabling trading via leverage cap", () => {
    expect(
      isOnlyEnablingTrading([{ field: "leverage.max_leverage", old: null, new: 30 }]),
    ).toBe(true);
    expect(
      isOnlyEnablingTrading([{ field: "leverage.max_leverage", old: 20, new: 30 }]),
    ).toBe(false);
    expect(
      isOnlyEnablingTrading([
        { field: "leverage.max_leverage", old: null, new: 30 },
        { field: "per_trade.risk_pct", old: "0.5", new: "2" },
      ]),
    ).toBe(false);
  });
});
