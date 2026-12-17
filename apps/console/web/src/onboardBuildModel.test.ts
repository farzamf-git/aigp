// Hermetic journey test per Onboard a build step (plan WP BLD-3, rule G11).
import { describe, expect, it } from "vitest";
import type * as Wire from "./contracts.generated";
import {
  createProblem, gateRows, hookupRequest, iamModeLabel, iamResults, keyRows, kitEnvelopeProblem, kitKind, memoryRows, myUseCasesHref,
  repositoryLinkProblem, repositoryRef, ruleLabel, ruleResults, ruleRows, steps,
} from "./onboardBuildModel";
import { section } from "./navigation/sections/onboard-build";
import { section as onboarding } from "./navigation/sections/onboarding";

const ARN = "arn:aws:codeconnections:us-west-2:111122223333:connection/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0";

describe("Onboard a build", () => {
  it("is the Builder's own section and replaces Application onboarding in the Builder's menu", () => {
    expect(section.personas).toEqual(["builder"]);
    expect(onboarding.personas).not.toContain("builder");
    expect(steps.map(step => step.id)).toEqual(["create", "repository", "rules", "memory", "review", "proofs", "package", "submit", "try"]);
  });

  it("step 1 create: routes the kind to the BLD-1 kit kind and needs a policy, name and reference", () => {
    expect(kitKind("use-case")).toEqual({ kind: "use_case" });
    expect(kitKind("mcp-spoke")).toEqual({ kind: "mcp_server", level: "spoke" });
    expect(kitKind("mcp-shared")).toEqual({ kind: "mcp_server", level: "hub" });
    expect(createProblem({ name: "Probe", useCaseRef: "use-case:probe" }, false)).toMatch(/policy/);
    expect(createProblem({ name: " ", useCaseRef: "use-case:probe" }, true)).toMatch(/name/);
    expect(createProblem({ name: "Probe", useCaseRef: "bad ref" }, true)).toMatch(/reference/);
    expect(createProblem({ name: "Probe", useCaseRef: "use-case:probe" }, true)).toBeNull();
  });

  it("step 2 repository: accepts only a CodeConnections reference, never a credential or URL", () => {
    const link = { connectionArn: ARN, repository: "team/probe-kit", branch: "main" };
    expect(repositoryLinkProblem(link)).toBeNull();
    expect(repositoryRef(link)).toBe(`${ARN}#team/probe-kit@main`);
    expect(repositoryLinkProblem({ ...link, connectionArn: "https://user:token@github.com/team/probe" })).toMatch(/CodeConnections/);
    expect(repositoryLinkProblem({ ...link, repository: "probe" })).toMatch(/owner\/name/);
    expect(repositoryLinkProblem({ ...link, branch: "" })).toMatch(/branch/);
  });

  it("step 3 rules: shows the hub bundle as inherited and the spoke's effective rules", () => {
    const effective = { hub_ref: "bundle:hub", spoke_ref: "bundle:retail", models: [{ model_id: "model:haiku" }],
      tools: [{ tool_id: "tool:search" }], mcp_servers: [{ server_id: "mcp:orders" }] } as unknown as Wire.EffectiveControls;
    expect(ruleRows(effective)).toEqual([
      { name: "Hub bundle", origin: "hub (inherited)", detail: "bundle:hub" },
      { name: "Spoke bundle", origin: "spoke (effective)", detail: "bundle:retail" },
      { name: "Model", origin: "spoke (effective)", detail: "model:haiku" },
      { name: "Tool", origin: "spoke (effective)", detail: "tool:search" },
      { name: "MCP server", origin: "spoke (effective)", detail: "mcp:orders" },
    ]);
  });

  it("step 4 compose and step 5 submit: the kit must be base64 and the request matches the EXE-1 route", () => {
    expect(kitEnvelopeProblem("")).toMatch(/Paste/);
    expect(kitEnvelopeProblem("not base64!")).toMatch(/base64/);
    expect(kitEnvelopeProblem("e30=")).toBeNull();
    const request: Wire.HookupPrepareRequest = hookupRequest("application:reference", "use-case:probe", "dev", 1, " e30= ");
    expect(request).toEqual({ application_ref: "application:reference", use_case_ref: "use-case:probe", stage: "dev",
      attempt_seq: 1, kit_envelope: "e30=", inputs: {} });
  });

  it("step 6 try: the journey ends in Builder › My use cases", () => {
    expect(myUseCasesHref).toBe("/dashboard?dashboard=usecases");
  });

  it("step 4 memory: lists the bundle's short-term expiry and each long-term strategy, falling back to the hub record expiry", () => {
    const rules = { event_expiry_days: 30, record_expiry_days: 365, max_strategies: 6, namespace_keys: [], iam_condition_keys: [], encryption_key_arn: null,
      strategies: [{ name: "facts", type: "SEMANTIC", record_expiry_days: null }, { name: "digest", type: "SUMMARIZATION", record_expiry_days: 90 }] } as Wire.MemoryRules;
    expect(memoryRows(rules)).toEqual([
      { memory: "Short-term", strategy: "session events, expiry 30 days" },
      { memory: "Long-term", strategy: "SEMANTIC · facts · records 365 days" },
      { memory: "Long-term", strategy: "SUMMARIZATION · digest · records 90 days" },
    ]);
  });

  it("steps 5 and 6 review and IAM analysis: splits IAM results from the rules and names the edition's mode", () => {
    const review = { candidate_ref: "candidate:x", iam_analysis: "report", hub_bundle_digest: null, spoke_bundle_digest: null, results: [
      { rule_id: "gate:tests", source: "hub", status: "met", reason: "", blocking: true },
      { rule_id: "iam:check_access_not_granted", source: "iam", status: "missing", reason: "1 finding", blocking: true },
    ] } as Wire.BuildReview;
    expect(ruleResults(review).map(item => item.rule_id)).toEqual(["gate:tests"]);
    expect(iamResults(review).map(item => item.rule_id)).toEqual(["iam:check_access_not_granted"]);
    expect(ruleLabel("iam:check_access_not_granted")).toBe("check access not granted");
    expect(iamModeLabel("report")).toMatch(/^Report only/);
    expect(iamModeLabel("block")).toMatch(/^Blocks/);
    expect(gateRows({ ci_required_gates: ["iam_analysis"] } as Wire.CiCdBaseline)).toEqual([
      { gate: "iam_analysis", proof: "IAM analysis: validation, custom checks, external and unused access", producer: "IAM Access Analyzer" }]);
  });

  it("step 7 package and keys: shows the key rules read only and keeps unset values explicit", () => {
    expect(keyRows({ customer_managed_keys_required: true, encryption_required_resource_types: ["memory"], key_policy_pattern_ref: null,
      kms_key_arns: ["key:use-case-data"], retention_days: null })).toEqual([
      { name: "Customer managed keys", value: "required" },
      { name: "Encryption required for", value: "memory" },
      { name: "Key policy pattern", value: "none set" },
      { name: "Retention", value: "none set" },
      { name: "KMS key", value: "key:use-case-data" },
    ]);
  });
});
