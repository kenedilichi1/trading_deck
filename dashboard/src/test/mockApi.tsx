import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { RUN_ID } from "./fixtures";

export interface Call {
  method: string;
  url: URL;
  body: unknown;
}

export interface Reply {
  status?: number;
  body: unknown;
}

type Route = Reply | ((call: Call) => Reply);

/** Stub `fetch`: routes are keyed by `"GET /api/overview"`; anything else is a 404. */
export function mockApi(routes: Record<string, Route>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: string, init?: RequestInit) => {
      const url = new URL(input, "http://localhost");
      const method = init?.method ?? "GET";
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : null;
      const call: Call = { method, url, body };
      calls.push(call);
      const route = routes[`${method} ${url.pathname}`];
      const reply: Reply = route === undefined ? { status: 404, body: { detail: "no route" } } : typeof route === "function" ? route(call) : route;
      const status = reply.status ?? 200;
      return Promise.resolve(
        new Response(JSON.stringify(reply.body), {
          status,
          headers: { "content-type": "application/json" },
        }),
      );
    }),
  );
  return calls;
}

export function renderAt(ui: ReactElement, path = `/?run=${encodeURIComponent(RUN_ID)}`) {
  return render(<MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>);
}
