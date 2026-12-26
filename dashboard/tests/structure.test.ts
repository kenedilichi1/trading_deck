import { describe, expect, it } from "vitest";

// File names only (nothing is loaded). Keys look like "../src/pages/HomePage.tsx".
const srcFiles = Object.keys(import.meta.glob("../src/**/*", { query: "?url" })).map((f) =>
  f.replace("../src/", ""),
);
const testFiles = Object.keys(import.meta.glob("./**/*", { query: "?url" })).map((f) =>
  f.replace("./", ""),
);

describe("dashboard layout: tests/ mirrors src/", () => {
  it("sees the source tree", () => {
    expect(srcFiles).toContain("App.tsx");
  });

  it("keeps no test files or test folders under src/", () => {
    const stray = srcFiles.filter((f) => /\.(test|spec)\./.test(f) || f.split("/").includes("test"));
    expect(stray).toEqual([]);
  });

  it("gives every test in pages, components and lib a matching source module", () => {
    const orphans = testFiles
      .filter((f) => /\.test\.tsx?$/.test(f) && /^(pages|components|lib)\//.test(f))
      .filter((t) => {
        const base = t.replace(/\.test\.tsx?$/, "");
        return !srcFiles.includes(`${base}.ts`) && !srcFiles.includes(`${base}.tsx`);
      });
    expect(orphans).toEqual([]);
  });
});
