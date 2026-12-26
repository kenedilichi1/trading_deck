

export type ApiState<T> =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; data: T };

/** Milliseconds until the next refresh of `data`, or null to stop refreshing. */
export type Refresh<T> = number | ((data: T) => number | null);
