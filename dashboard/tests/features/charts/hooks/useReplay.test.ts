import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useReplay } from "@/features/charts/hooks/useReplay";

describe("useReplay", () => {
  it("starts showing every bar, steps forward one at a time and can show all again", () => {
    const { result } = renderHook(() => useReplay(100));
    expect(result.current.cursor).toBeNull();
    expect(result.current.effectiveCount).toBe(100);
    act(() => {
      result.current.reset();
    });
    expect(result.current.cursor).toBe(33);
    act(() => {
      result.current.step();
    });
    expect(result.current.effectiveCount).toBe(34);
    act(() => {
      result.current.showAll();
    });
    expect(result.current.cursor).toBeNull();
  });

  it("never steps past the last bar", () => {
    const { result } = renderHook(() => useReplay(3));
    act(() => {
      result.current.seek(3);
    });
    act(() => {
      result.current.step();
    });
    expect(result.current.effectiveCount).toBe(3);
  });

  it("does nothing when there are no bars", () => {
    const { result } = renderHook(() => useReplay(0));
    act(() => {
      result.current.togglePlay();
    });
    expect(result.current.playing).toBe(false);
  });
});
