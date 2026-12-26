import { useEffect, useState } from "react";

/** The current time, refreshed every `everyMs`, so "5 min ago" and countdowns stay true. */
export function useNow(everyMs = 30_000): Date {
  const [now, setNow] = useState(() => new Date(Date.now()));
  useEffect(() => {
    const id = setInterval(() => {
      setNow(new Date(Date.now()));
    }, everyMs);
    return () => {
      clearInterval(id);
    };
  }, [everyMs]);
  return now;
}
