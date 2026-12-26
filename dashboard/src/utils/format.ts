

/** Display formatting only. Values come from the API as decimal strings and are never used in
 * order arithmetic here. */

export function money(value: string | null, currency: string | null = null): string {
  if (value === null) return "n/a";
  const text = Number(value).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return currency === null ? text : `${text} ${currency}`;
}

export function signedMoney(value: string | null, currency: string | null = null): string {
  if (value === null) return "n/a";
  const sign = Number(value) > 0 ? "+" : "";
  return sign + money(value, currency);
}

export function pnlClass(value: string | null): string {
  if (value === null || Number(value) === 0) return "";
  return Number(value) > 0 ? "gain" : "loss";
}

export function when(iso: string | null): string {
  if (iso === null) return "none yet";
  return `${iso.slice(0, 16).replace("T", " ")} UTC`;
}

export function percent(value: string | null): string {
  return value === null ? "n/a" : `${Number(value)}%`;
}

export function words(snake: string): string {
  return snake.replaceAll("_", " ");
}
