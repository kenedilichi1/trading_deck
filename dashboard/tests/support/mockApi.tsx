import { MantineProvider } from "@mantine/core";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { deskTheme } from "@/theme/theme";
import { RUN_ID } from "@tests/support/fixtures";

export interface Call {
  method: string;
  url: URL;
  body: unknown;
  headers: Headers;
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
      const call: Call = { method, url, body, headers: new Headers(init?.headers) };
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

/** The reply of `GET /api/session` when sign-in is on and the owner opened the sign-in link. */
export const SESSION_CSRF = "csrf-1";
export const withSession = {
  "GET /api/session": { body: { active: true, csrf: SESSION_CSRF, required: true } },
};
/** The reply of `GET /api/session` with sign-in off (the default): always active, no CSRF. */
export const withoutSignIn = {
  "GET /api/session": { body: { active: true, csrf: null, required: false } },
};

export function renderAt(ui: ReactElement, path = `/?run=${encodeURIComponent(RUN_ID)}`) {
  return render(
    <MantineProvider theme={deskTheme}>
      <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>
    </MantineProvider>,
  );
}
