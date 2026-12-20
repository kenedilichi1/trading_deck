import type {
  BarsView,
  DecisionDetail,
  DecisionsPage,
  EquityCurve,
  GetResponse,
  KillSwitchState,
  Outcome,
  Overview,
  SystemView,
  TradesView,
} from "./types";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

type Query = Record<string, string | number | undefined>;

function withQuery(path: string, query: Query): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const text = params.toString();
  return text === "" ? path : `${path}?${text}`;
}

async function detailOf(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // not JSON: fall through to the status text
  }
  return response.statusText || `HTTP ${response.status}`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError(0, "Cannot reach the API. Is `desk dashboard` running?");
  }
  if (!response.ok) throw new ApiError(response.status, await detailOf(response));
  return (await response.json()) as T;
}

export interface DecisionFilters {
  outcome?: Outcome | "";
  strategy?: string;
  since?: string;
  before?: string;
  limit?: number;
}

export interface BarsQuery {
  symbol: string;
  timeframe: string;
  start?: string;
  end?: string;
}

export const api = {
  runs: () => request<GetResponse<"/api/runs">>("/api/runs"),
  overview: (run: string) =>
    request<Overview>(withQuery("/api/overview", { run })),
  equity: (run: string) => request<EquityCurve>(withQuery("/api/equity", { run })),
  decisions: (run: string, filters: DecisionFilters = {}) =>
    request<DecisionsPage>(withQuery("/api/decisions", { run, ...filters })),
  decision: (run: string, id: string) =>
    request<DecisionDetail>(withQuery(`/api/decisions/${encodeURIComponent(id)}`, { run })),
  trades: (run: string) => request<TradesView>(withQuery("/api/trades", { run })),
  bars: (run: string, query: BarsQuery) =>
    request<BarsView>(withQuery("/api/bars", { run, ...query })),
  system: (run: string) => request<SystemView>(withQuery("/api/system", { run })),
  engageKillSwitch: (run: string, reason: string) =>
    request<KillSwitchState>(withQuery("/api/kill-switch", { run }), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ reason }),
    }),
};
