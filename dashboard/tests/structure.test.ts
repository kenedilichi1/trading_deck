import { describe, expect, it } from "vitest";

// File names only (nothing is loaded). Keys look like "../src/pages/HomePage.tsx".
const srcFiles = Object.keys(
  import.meta.glob("../src/**/*", { query: "?url" }),
).map((f) => f.replace("../src/", ""));
const testFiles = Object.keys(
  import.meta.glob("./**/*", { query: "?url" }),
).map((f) => f.replace("./", ""));

const TS = /\.tsx?$/;
const inFolder = (file: string, folder: string) =>
  file.startsWith(`${folder}/`);
const baseName = (file: string) => file.split("/").at(-1) ?? file;

describe("dashboard layout: tests/ mirrors src/", () => {
  it("sees the source tree", () => {
    expect(srcFiles).toContain("App.tsx");
  });

  it("keeps no test files or test folders under src/", () => {
    const stray = srcFiles.filter(
      (f) => /\.(test|spec)\./.test(f) || f.split("/").includes("test"),
    );
    expect(stray).toEqual([]);
  });

  it("gives every test a matching source module at the mirrored path", () => {
    const CROSS_CUTTING = new Set([
      "structure.test.ts",
      "liveWording.test.tsx",
      "App.test.tsx",
    ]);
    const orphans = testFiles
      .filter(
        (f) =>
          /\.test\.tsx?$/.test(f) &&
          !inFolder(f, "support") &&
          !CROSS_CUTTING.has(f),
      )
      .filter((t) => {
        const base = t.replace(/\.test\.tsx?$/, "");
        return (
          !srcFiles.includes(`${base}.ts`) && !srcFiles.includes(`${base}.tsx`)
        );
      });
    expect(orphans).toEqual([]);
  });
});

describe("dashboard layout: code is filed by what it is", () => {
  it("keeps components and pages for React components only (no .ts files)", () => {
    const wrong = srcFiles.filter(
      (f) =>
        (inFolder(f, "components") || inFolder(f, "pages")) &&
        TS.test(f) &&
        f.endsWith(".ts"),
    );
    expect(wrong).toEqual([]);
  });

  it("keeps utils and types free of React components (no .tsx files)", () => {
    const wrong = srcFiles.filter(
      (f) =>
        (inFolder(f, "utils") || inFolder(f, "types")) && f.endsWith(".tsx"),
    );
    expect(wrong).toEqual([]);
  });

  it("names files by what they hold: no helpers.ts, utils.ts or types.ts in a component, page or feature folder", () => {
    const generic = new Set([
      "helpers.ts",
      "utils.ts",
      "types.ts",
      "helpers.tsx",
      "utils.tsx",
      "types.tsx",
    ]);
    const wrong = srcFiles.filter(
      (f) =>
        (inFolder(f, "components") ||
          inFolder(f, "pages") ||
          inFolder(f, "features")) &&
        generic.has(baseName(f)),
    );
    expect(wrong).toEqual([]);
  });

  it("has no loose files at the top of a feature, and every feature has components/, hooks/, utils/ or types/", () => {
    const features = new Set(
      srcFiles
        .filter((f) => inFolder(f, "features"))
        .map((f) => f.split("/")[1] ?? ""),
    );
    expect(features.size).toBeGreaterThan(0);
    const loose = srcFiles.filter(
      (f) => inFolder(f, "features") && f.split("/").length === 3,
    );
    expect(loose).toEqual([]);
    const KINDS = ["components", "hooks", "utils", "types"];
    for (const feature of features) {
      const kinds = new Set(
        srcFiles
          .filter((f) => inFolder(f, `features/${feature}`))
          .map((f) => f.split("/")[2] ?? ""),
      );
      expect(
        KINDS.some((k) => kinds.has(k)),
        `features/${feature}`,
      ).toBe(true);
      expect(
        [...kinds].filter((k) => !KINDS.includes(k)),
        `features/${feature}`,
      ).toEqual([]);
    }
  });

  it("keeps the old lib/ and the shared-kind folders in place", () => {
    expect(srcFiles.filter((f) => inFolder(f, "lib"))).toEqual([]);
    for (const folder of [
      "types",
      "utils",
      "hooks",
      "providers",
      "theme",
      "config",
      "features",
    ]) {
      expect(
        srcFiles.some((f) => inFolder(f, folder)),
        folder,
      ).toBe(true);
    }
  });
});
