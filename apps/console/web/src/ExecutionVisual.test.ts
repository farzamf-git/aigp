// Unit tests for the Execute step states and evidence completeness.
import { describe, expect, it, vi } from "vitest";

// The tested helpers interpret evidence and navigation; they do not render controls.
vi.mock("@cloudscape-design/components", () => ({}));
vi.mock("./PlatformExplorer", () => ({ HarnessExplorer: () => null, HarnessLink: () => null }));
import { executionStepFacts, executionTab, executionTabSearch, releaseTab, releaseTabSearch, reviewEvidenceComplete } from "./Execution";
import type { DeploymentReview } from "./api";

function facts(overrides: Partial<Parameters<typeof executionStepFacts>[0]> = {}) {
  return Object.fromEntries(executionStepFacts({
    certified: true, nominated: true, prepared: true, expired: false, reviewState: "ready", ...overrides,
  }).map(item => [item.label, item.state]));
}

describe("execution evidence interpretation", () => {
  it("does not turn an approved or executing plan into successful execution or verification", () => {
    const approved = facts({ reviewState: "approved" });
    expect(approved.Approved).toBe("complete");
    expect(approved.Executed).toBe("current");
    expect(approved.Verified).toBe("pending");
    const executing = facts({ reviewState: "executing" });
    expect(executing.Executed).toBe("current");
    expect(executing.Verified).toBe("pending");
  });

  it("marks an expired actionable receipt for refresh and leaves execution pending", () => {
    const expired = facts({ reviewState: "approved", expired: true });
    expect(expired.Prepared).toBe("blocked");
    expect(expired.Approved).toBe("complete"); // Recorded approval remains a historical fact.
    expect(expired.Executed).toBe("pending");
    expect(expired.Verified).toBe("pending");
  });

  it("preserves completed historical verification while missing nomination remains unknown", () => {
    const historical = facts({ reviewState: "verified", expired: true, nominated: false });
    expect(historical.Nominated).toBe("unknown");
    expect(historical.Prepared).toBe("complete");
    expect(historical.Executed).toBe("complete");
    expect(historical.Verified).toBe("complete");
  });

  it("does not invent certification or a prepared plan from a selected target", () => {
    const missing = facts({ certified: false, nominated: false, prepared: false, reviewState: undefined });
    expect(missing.Certified).toBe("unknown");
    expect(missing.Nominated).toBe("pending");
    expect(missing.Prepared).toBe("pending");
    expect(missing.Approved).toBe("pending");
    expect(missing.Executed).toBe("pending");
    expect(missing.Verified).toBe("pending");
  });
});

describe("declared deployment readiness", () => {
  const target = { provider: "adopter", scope_ref: "scope:target", environment: "environment:target",
    principal_ref: "executor:target", regions: ["region:target"] };
  const receipt = (requirements: string[], reports: { check_id: string; outcome: string }[], coverage_gaps: string[] = []) => ({
    plan_digest: "sha256:" + "a".repeat(64),
    receipt: {
      intent: { target, requirements: requirements.map(check_id => ({ check_id, max_age_seconds: 120, recheck_before_each_step: true })) },
      readiness: reports.map(report => ({ ...report, target })),
      previews: [{ coverage_gaps }],
    },
  } as Pick<DeploymentReview, "plan_digest" | "receipt">);
  it("accepts an adopter intent with no declared prerequisite checks and complete provider coverage", () => {
    expect(reviewEvidenceComplete(receipt([], []))).toBe(true);
  });
  it("requires a passing report for every declared check, even when other reports pass", () => {
    expect(reviewEvidenceComplete(receipt(["identity", "controls"], [{ check_id: "identity", outcome: "passed" }]))).toBe(false);
    expect(reviewEvidenceComplete(receipt(["identity"], []))).toBe(false);
    expect(reviewEvidenceComplete(receipt(["identity"], [{ check_id: "identity", outcome: "passed" }]))).toBe(true);
  });
  it("keeps failed reports, provider gaps, absent previews, and absent plan digests blocked", () => {
    expect(reviewEvidenceComplete(receipt([], [{ check_id: "extra", outcome: "failed" }]))).toBe(false);
    expect(reviewEvidenceComplete(receipt([], [], ["unresolved effect"]))).toBe(false);
    const noPreview = receipt([], []);
    noPreview.receipt!.previews = [];
    expect(reviewEvidenceComplete(noPreview)).toBe(false);
    expect(reviewEvidenceComplete({ ...receipt([], []), plan_digest: null })).toBe(false);
  });
  it("rejects undeclared, reordered or foreign-target readiness reports", () => {
    expect(reviewEvidenceComplete(receipt([], [{ check_id: "extra", outcome: "passed" }]))).toBe(false);
    expect(reviewEvidenceComplete(receipt(["identity", "controls"], [
      { check_id: "controls", outcome: "passed" }, { check_id: "identity", outcome: "passed" },
    ]))).toBe(false);
    const foreign = receipt(["identity"], [{ check_id: "identity", outcome: "passed" }]);
    foreign.receipt!.readiness[0].target = { ...target, environment: "environment:other" };
    expect(reviewEvidenceComplete(foreign)).toBe(false);
  });
});

describe("release deep links", () => {
  it("opens an explorer deep link and defaults an absent or unsupported view to platform", () => {
    expect(releaseTab("?view=harnesses&harness=context")).toBe("harnesses");
    expect(releaseTab("?view=agents")).toBe("agents");
    expect(releaseTab("?harness=context")).toBe("platform");
    expect(releaseTab("?view=unsupported")).toBe("platform");
  });

  it("preserves explorer selection, search, and repeated unrelated parameters on a tab change", () => {
    const result = new URLSearchParams(releaseTabSearch(
      "?view=harnesses&harness=context&harnessDomain=reasoning&harnessSearch=shared+memory&tag=a&tag=b",
      "agents",
    ));
    expect(result.get("view")).toBe("agents");
    expect(result.get("harness")).toBe("context");
    expect(result.get("harnessDomain")).toBe("reasoning");
    expect(result.get("harnessSearch")).toBe("shared memory");
    expect(result.getAll("tag")).toEqual(["a", "b"]);
    expect(releaseTab(`?${releaseTabSearch(result.toString(), "harnesses")}`)).toBe("harnesses");
  });
});

describe("execution lifecycle navigation", () => {
  it("requires explicit record selection and opens linked reviews in their lifecycle workspace", () => {
    expect(executionTab("")).toBe("nominated");
    expect(executionTab("?review=review:exact")).toBe("nominated");
    for (const tab of ["apply", "executing", "observe"]) expect(executionTab(`?lifecycle=${tab}`)).toBe(tab);
    expect(executionTab("?review=review:exact&lifecycle=retiring")).toBe("retiring");
    expect(executionTab("?lifecycle=unsupported")).toBe("nominated");
  });
  it("retains exact review, repeated markers and unrelated context when phases change", () => {
    const next = executionTabSearch("?review=review%3Aexact&tag=a&tag=b&resource=resource%3Aexact", "retiring");
    expect(executionTab(`?${next}`)).toBe("retiring");
    const params = new URLSearchParams(next);
    expect(params.get("review")).toBe("review:exact");
    expect(params.get("resource")).toBe("resource:exact");
    expect(params.getAll("tag")).toEqual(["a", "b"]);
  });
});
