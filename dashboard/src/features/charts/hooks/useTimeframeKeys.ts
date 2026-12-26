import { useEffect } from "react";

const TYPING = ["INPUT", "TEXTAREA", "SELECT"];

/** Number keys pick a timeframe (1 is the shortest). Ignored while typing or with a modifier held. */
export function useTimeframeKeys(
  count: number,
  onPick: (index: number) => void,
): void {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target;
      if (
        el instanceof HTMLElement &&
        (TYPING.includes(el.tagName) || el.isContentEditable)
      )
        return;
      const index = Number(e.key) - 1;
      if (Number.isInteger(index) && index >= 0 && index < count) onPick(index);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [count, onPick]);
}
