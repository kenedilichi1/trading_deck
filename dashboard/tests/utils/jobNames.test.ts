import { describe, expect, it } from "vitest";
import { JOB_NAMES, jobName } from "@/utils/jobNames";

describe("jobNames", () => {
  it("provides a human-readable title for crypto_run_step", () => {
    expect(JOB_NAMES.crypto_run_step).toBeTruthy();
    expect(jobName("crypto_run_step", "demo")).toBe("Crypto cycle");
    expect(jobName("crypto_run_step", "live")).toBe("Crypto cycle");
    expect(jobName("crypto_run_step", null)).not.toContain("undefined");
  });

  it("provides a human-readable title for crypto_validate", () => {
    expect(JOB_NAMES.crypto_validate).toBe("Crypto validation");
    expect(jobName("crypto_validate", "demo")).toBe("Crypto validation");
    expect(jobName("crypto_validate", "live")).toBe("Crypto validation");
    expect(jobName("crypto_validate", null)).not.toContain("undefined");
  });
});
