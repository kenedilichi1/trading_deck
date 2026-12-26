import { describe, expect, it } from "vitest";
import { draftChanges, draftValues, EMPTY_DRAFT, readCurrent } from "@/features/moneyRisk/utils/advancedDraft";
import * as ctl from "@tests/support/controlFixtures";

const current = readCurrent(ctl.riskSettings.fields);

describe("advanced limits draft", () => {
  it("reads today's values from the settings", () => {
    expect(current.openTrades).toBe(3);
    expect(current.pairs).toEqual(["EURUSD"]);
    expect(current.leverage).toBe(30);
  });

  it("shows today's values until something is changed", () => {
    const v = draftValues(current, EMPTY_DRAFT);
    expect(v.openTrades).toBe(current.openTrades);
    expect(v.leverageOn).toBe(true);
    expect(v.leverageCap).toBe(30);
  });

  it("has no changes for an untouched draft or one set back to today's value", () => {
    expect(draftChanges(current, EMPTY_DRAFT)).toEqual({});
    expect(draftChanges(current, { ...EMPTY_DRAFT, openTrades: current.openTrades })).toEqual({});
  });

  it("lists only what changed, with the values the API expects", () => {
    const changes = draftChanges(current, {
      ...EMPTY_DRAFT,
      openTrades: 5,
      currencyPct: 2,
      newsImpact: "low",
      shockMult: 0.3,
      pairs: ["EURUSD", "USDJPY"],
    });
    expect(changes).toEqual({
      allowed_pairs: ["EURUSD", "USDJPY"],
      "exposure.max_open_trades": 5,
      "exposure.max_risk_per_currency_pct": "2",
      "news_blackout.impact": "low",
      "shock.elevated_size_multiplier": "0.3",
    });
  });

  it("turning trading off sends a null leverage cap", () => {
    expect(draftChanges(current, { ...EMPTY_DRAFT, leverageOn: false })).toEqual({ "leverage.max_leverage": null });
  });
});
