

export type StreamState = "connecting" | "live" | "error";

export interface LiveQuote {
  bid: string | null;
  ask: string | null;
  dir: "up" | "down" | "flat";
}
