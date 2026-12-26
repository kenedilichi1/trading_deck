/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const at = (p: string) => new URL(p, import.meta.url).pathname;

const API = "http://127.0.0.1:8765";

// In development the browser talks to Vite, which forwards /api to the desk API. The API only
// accepts its own Origin, so the proxy rewrites the Origin header to the API's address.
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@tests": at("./tests"), "@": at("./src") } },
  server: {
    proxy: {
      "/api": {
        target: API,
        changeOrigin: true,
        headers: { origin: API },
      },
    },
  },
  build: { outDir: "dist", emptyOutDir: true },
  test: {
    environment: "jsdom",
    globals: true,
    include: ["tests/**/*.test.{ts,tsx}"],
    setupFiles: ["./tests/support/setup.ts"],
    css: false,
    // Pages load on demand; App-level tests preload them in beforeAll (tests/support/preloadPages.ts).
    testTimeout: 15_000,
    hookTimeout: 60_000,
  },
});
