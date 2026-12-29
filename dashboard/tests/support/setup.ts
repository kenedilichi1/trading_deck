import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { setCsrf } from "@/api/client";

// Async queries wait up to 5 s: a loaded machine must not turn a slow render into a failure.
configure({ asyncUtilTimeout: 5000 });

// jsdom has no canvas, so lightweight-charts is replaced by a recording stub in every test.
vi.mock("lightweight-charts", async () => await import("@tests/support/chartStub"));

// Mantine uses window.matchMedia and ResizeObserver.
if (typeof window !== "undefined" && typeof window.matchMedia !== "function") {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => false,
    }),
  });
}

// jsdom has no scrollIntoView (the command palette scrolls the selected row into view).
if (typeof Element !== "undefined" && typeof Element.prototype.scrollIntoView !== "function") {
  Element.prototype.scrollIntoView = () => undefined;
}

if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {
      return undefined;
    }
    unobserve() {
      return undefined;
    }
    disconnect() {
      return undefined;
    }
  };
}

afterEach(() => {
  cleanup();
  setCsrf(null);
  if (typeof window !== "undefined") {
    window.localStorage.clear();
  }
  vi.unstubAllGlobals();
});
