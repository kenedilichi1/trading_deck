import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { setCsrf } from "../api/client";

// jsdom has no canvas, so lightweight-charts is replaced by a recording stub in every test.
vi.mock("lightweight-charts", async () => await import("./chartStub"));

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.unstubAllGlobals();
});
