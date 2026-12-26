import { IconArrowDownRight, IconArrowUpRight } from "@tabler/icons-react";
import { formatDollars } from "../../lib/riskMath";
import { pipsBetween, relativeTime, splitPrice } from "../../lib/numbers";
import { useNow } from "../../lib/useNow";

export { pipsBetween };

type Tone = "gain" | "loss" | "neutral";

function toneOf(n: number): Tone {
  return n > 0 ? "gain" : n < 0 ? "loss" : "neutral";
}

const MISSING = "—";

/** A dollar amount. Gains and losses carry an arrow as well as a colour, so they can be told
 * apart without colour vision. `tone="none"` is plain (for balances and limits). */
export function Money({
  value,
  signed = false,
  tone = "auto",
  compact = false,
}: {
  value: string | number | null;
  signed?: boolean;
  tone?: "auto" | "none";
  /** Whole dollars when the amount is a round number of $10 or more (limits, not P&L). */
  compact?: boolean;
}) {
  if (value === null || !Number.isFinite(Number(value))) {
    return (
      <span className="num" data-testid="money" data-tone="neutral">
        {MISSING}
      </span>
    );
  }
  const n = Number(value);
  const shown = tone === "none" ? "neutral" : toneOf(n);
  const text = formatDollars(n, { signed, exact: !compact });
  const Arrow = shown === "gain" ? IconArrowUpRight : IconArrowDownRight;
  return (
    <span
      className={`num ${shown === "neutral" ? "" : shown}`}
      data-testid="money"
      data-tone={shown}
      style={{ display: "inline-flex", alignItems: "center", gap: 2 }}
    >
      {shown !== "neutral" && (
        <Arrow size="1em" stroke={2.4} aria-label={shown} role="img" />
      )}
      {text}
    </span>
  );
}

/** A price. The pip digits are normal size; the fractional pip (the last digit of a 5-digit
 * price) is smaller, as on a trading terminal. Reads as one number to a screen reader. */
export function Price({
  value,
  precision,
  symbol,
}: {
  value: string | number | null;
  precision: number;
  symbol: string;
}) {
  if (value === null || !Number.isFinite(Number(value))) {
    return (
      <span className="num" data-testid="price">
        {MISSING}
      </span>
    );
  }
  const { head, pipette } = splitPrice(value, precision, symbol);
  return (
    <span className="num" data-testid="price">
      {head}
      {pipette !== "" && (
        <span
          data-testid="price-pipette"
          style={{ fontSize: "0.72em", opacity: 0.85 }}
        >
          {pipette}
        </span>
      )}
    </span>
  );
}

/** A distance in pips, signed. */
export function Pips({
  value,
  unsigned = false,
}: {
  value: number | null;
  unsigned?: boolean;
}) {
  if (value === null || !Number.isFinite(value)) {
    return (
      <span className="num" data-testid="pips">
        {MISSING}
      </span>
    );
  }
  const text = Math.abs(value).toFixed(1);
  const sign = value < 0 ? "−" : value > 0 && !unsigned ? "+" : "";
  return (
    <span className="num" data-testid="pips">
      {sign}
      {text} pips
    </span>
  );
}

const MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

export function utcLabel(iso: string): string {
  const d = new Date(iso);
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mm = String(d.getUTCMinutes()).padStart(2, "0");
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${hh}:${mm} UTC`;
}

/** "15 min ago" or "in 2 h", with the exact UTC time as a tooltip. Updates on its own. */
export function RelativeTime({
  iso,
  now,
  past = false,
}: {
  iso: string | null;
  now?: Date;
  /** The moment has already happened, so a slightly-ahead clock reads "just now", not a countdown. */
  past?: boolean;
}) {
  const tick = useNow(30_000);
  if (iso === null) return <span>{MISSING}</span>;
  return (
    <time dateTime={iso} title={utcLabel(iso)}>
      {relativeTime(
        iso,
        past
          ? new Date(Math.max((now ?? tick).getTime(), Date.parse(iso)))
          : (now ?? tick),
      )}
    </time>
  );
}
