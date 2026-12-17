import { describe, expect, it } from "vitest";

describe("AIGP Console plane boundaries", () => {
  it("allows Build to certify and nominate without acquiring deployment authority", async () => {
    const source = await import("./ControlBuild?raw");
    const start = source.default.indexOf("export function BuildPlane()");
    expect(start).toBeGreaterThan(-1);
    const buildSection = source.default.slice(start);
    expect(buildSection).toContain("api.submitSystemToCI(");
    expect(buildSection).toContain("api.nominateCandidate(");
    expect(buildSection).not.toMatch(/\bapi\.(?:prepareDeployment|approveDeployment|executeDeployment|requestPromotion|deploymentReviews|executionNominations)\s*\(/);
    expect(buildSection).not.toMatch(/["'`]\/v1\/execute\//);
  });
  it("uses Build's read contracts instead of borrowing Control or Operator reads", async () => {
    const source = await import("./ControlBuild?raw");
    const buildSection = source.default.slice(source.default.indexOf("export function BuildPlane()"));
    expect(buildSection).toContain("api.buildCandidates(");
    expect(buildSection).toContain("api.buildTargets");
    expect(buildSection).toContain("api.enterpriseGovernance(");
    expect(buildSection).not.toMatch(/\bapi\.(?:activeControl|controlProfiles|candidates|deploymentTargets)\s*\(/);
  });
});
