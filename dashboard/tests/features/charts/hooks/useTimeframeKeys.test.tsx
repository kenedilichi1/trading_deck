import { renderHook } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { useTimeframeKeys } from "@/features/charts/hooks/useTimeframeKeys";

describe("useTimeframeKeys", () => {
  it("picks the timeframe matching the number key, only within range", async () => {
    const user = userEvent.setup();
    const pick = vi.fn();
    renderHook(() => {
      useTimeframeKeys(4, pick);
    });
    await user.keyboard("3");
    await user.keyboard("9");
    await user.keyboard("0");
    expect(pick).toHaveBeenCalledTimes(1);
    expect(pick).toHaveBeenCalledWith(2);
  });

  it("ignores keys with a modifier and keys typed into a field", async () => {
    const user = userEvent.setup();
    const pick = vi.fn();
    renderHook(() => {
      useTimeframeKeys(4, pick);
    });
    await user.keyboard("{Control>}1{/Control}");
    const box = document.createElement("input");
    document.body.appendChild(box);
    box.focus();
    await user.keyboard("2");
    box.remove();
    expect(pick).not.toHaveBeenCalled();
  });
});
