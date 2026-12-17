// Onboard a build e2e (mocked API): the Builder steps, memory, agent review and IAM analysis.
import { expect, test, type Page } from "@playwright/test";
import seed from "./seed.json" with { type: "json" };

const STEPS = ["1 Use case", "2 Repository", "3 Hub and spoke rules", "4 Memory", "5 Agent review", "6 Proofs", "7 Package", "8 Submit", "9 Try the agent"];

// BLD-3 Isolated rung: the Builder's Onboard a build stepper against the local API. Local state has no
// runtime to try, so the first governed call fails closed (503) and no answer is invented.
test("a Builder steps through Onboard a build and the first call fails closed without a runtime", async ({ page }) => {
  await page.goto("/build/onboard");
  await expect(page.getByRole("heading", { name: "Onboard a build", exact: true })).toBeVisible();
  for (const label of STEPS) await expect(page.getByRole("tab", { name: label })).toBeVisible();
  await page.getByRole("radio", { name: "MCP server (spoke)" }).check();
  await expect(page.getByText('{"kind":"mcp_server","level":"spoke"}', { exact: true })).toBeVisible();
  await page.getByRole("textbox", { name: "Use case reference", exact: true }).fill("use-case:fixture");
  await page.getByRole("button", { name: "Next: Repository" }).click();
  await page.getByRole("textbox", { name: "CodeConnections connection ARN" }).fill("https://token@example.com/repo");
  await expect(page.getByText("Enter an AWS CodeConnections connection ARN.", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "9 Try the agent" }).click();
  await page.getByRole("textbox", { name: "Message" }).fill("hello");
  await page.getByRole("button", { name: "Try the agent", exact: true }).click();
  await expect(page.getByText("Try the agent is not configured in this environment.", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open My use cases" })).toHaveAttribute("href", "/dashboard?dashboard=usecases");
});

// Controlled projections (route mocks, development auth): the rules, memory, agent review, IAM analysis and
// package steps read the effective bundle and POST /v1/build/reviews. No model or AWS call.
const effective = {
  hub_ref: "bundle:hub", spoke_ref: "bundle:retail-banking",
  models: [{ model_id: "model:haiku-5-5" }], tools: [{ tool_id: "tool:doc-search@2.1.0" }], mcp_servers: [{ server_id: "mcp:calendar" }],
  ci_cd: { ci_required_gates: ["tests", "contracts", "security", "iam_analysis", "evaluations"], packaging_required: true, signing_required: true },
  bundle: {
    memory_rules: { event_expiry_days: 30, record_expiry_days: 365, max_strategies: 6, iam_condition_keys: [], encryption_key_arn: "alias/onboarding-agent-memory",
      namespace_keys: [{ key: "tenant", allowed_values: [], regex_pattern: null }, { key: "actor", allowed_values: [], regex_pattern: null }],
      strategies: [{ name: "facts", type: "SEMANTIC", record_expiry_days: null }, { name: "prefs", type: "USER_PREFERENCE", record_expiry_days: null },
        { name: "digest", type: "SUMMARIZATION", record_expiry_days: 90 }] },
    keys_storage: { customer_managed_keys_required: true, encryption_required_resource_types: ["runtime", "memory", "dynamodb", "s3", "logs"],
      key_policy_pattern_ref: "key-policy:use-case-v1", kms_key_arns: [], retention_days: null },
  },
};
const reviewResponse = (agent: string | null) => ({
  passed: false, review_digest: "sha256:" + "e".repeat(64),
  review: { candidate_ref: "candidate:onboarding-agent@1.4.0", iam_analysis: "report", hub_bundle_digest: null, spoke_bundle_digest: null, results: [
    { rule_id: "gate:contracts", source: "hub", status: "missing", reason: "doc-search has no contract test", blocking: true },
    { rule_id: "catalog:model:haiku-5-5", source: "spoke", status: "met", reason: "", blocking: true },
    { rule_id: "iam:validate_policy", source: "iam", status: "met", reason: "", blocking: true },
    { rule_id: "iam:check_access_not_granted", source: "iam", status: "missing", reason: "1 check_access_not_granted finding(s): s3:PutBucketPolicy", blocking: true },
    { rule_id: "iam:unused_access", source: "iam", status: "missing", reason: "1 unused_access finding(s): dynamodb:Scan", blocking: false },
  ] },
  proposal: agent ? { agent_id: agent, status: "proposed", summary: "The runtime role allows s3:PutBucketPolicy, a hub-denied action. Drop it and scope s3:GetObject to the use-case bucket.",
    recommendations: ["Remove s3:PutBucketPolicy from the runtime role.", "Add the doc-search contract test."], model_ref: "model:haiku-5-5", answer: null, cited_docs: [],
    docs_pack_digest: null, evaluation: null, persona: "build", prompt_version: "v13", proposed_configuration: {}, rejected_citations: [] } : null,
});

async function controlled(page: Page) {
  const reviews: any[] = [];
  await page.route("**/v1/**", async route => {
    const request = route.request(), path = new URL(request.url()).pathname;
    let value: unknown;
    if (path === "/v1/session") value = { subject: "actor:builder", actions: ["build:read", "build:test", "control:read", "execute:prepare", "releases:read"],
      scope_refs: ["application:reference", "environment:reference"], action_scope_refs: null, console_roles: ["builder"],
      visible_sections: ["overview", "build", "releases"], hardening_profile: "demo" };
    else if (path === "/v1/scopes") value = seed.scopes;
    else if (path === "/v1/spokes/retail-banking/effective") value = effective;
    else if (path === "/v1/spokes/retail-banking") value = { spoke_id: "retail-banking", scope_ref: "spoke:retail-banking", hub_scope_ref: "hub:enterprise",
      display_name: "Retail Banking", owner_ref: "team:retail", group_name: null, saga_ref: "saga:1", created_at: "2026-12-01T00:00:00Z", created_by_ref: "actor:ctl", version: 2 };
    else if (path === "/v1/build/candidates") value = [{ candidate_ref: "candidate:onboarding-agent@1.4.0", state: "certified" }];
    else if (path === "/v1/build/reviews") { const body = request.postDataJSON(); reviews.push(body); value = reviewResponse(body.agent); }
    else if (["/v1/jobs", "/v1/releases", "/v1/build/systems", "/v1/execute/fleet"].includes(path)) value = [];
    else return route.fulfill({ status: 404, json: { detail: "Unknown controlled route" } });
    return route.fulfill({ json: value });
  });
  return reviews;
}

test("a Builder reads memory, runs the agent review, reads the IAM analysis and the package rules", async ({ page }, testInfo) => {
  const reviews = await controlled(page);
  const shot = async (name: string) => { if (testInfo.project.name === "desktop") await page.screenshot({ path: testInfo.outputPath(`onboard-${name}.png`), fullPage: true }); };
  await page.goto("/build/onboard");
  await page.getByRole("tab", { name: "4 Memory" }).click();
  await expect(page.getByText("Load the hub and spoke rules in step 3 first.", { exact: false })).toBeVisible();
  await page.getByRole("tab", { name: "3 Hub and spoke rules" }).click();
  await page.getByRole("textbox", { name: "Spoke" }).fill("retail-banking");
  await page.getByRole("button", { name: "Show the rules" }).click();
  await expect(page.getByRole("list", { name: "How the rules inherit" })).toBeVisible();
  await shot("3-rules");
  await page.getByRole("button", { name: "Next: Memory" }).click();
  await expect(page.getByRole("cell", { name: "SUMMARIZATION · digest · records 90 days" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "SEMANTIC · facts · records 365 days" })).toBeVisible();
  await expect(page.getByText("tenant, actor", { exact: true })).toBeVisible();
  await shot("4-memory");
  await page.getByRole("button", { name: "Next: Agent review" }).click();
  await page.getByRole("button", { name: "Candidate" }).click();
  await page.getByRole("option", { name: /candidate:onboarding-agent@1.4.0/ }).click();
  await page.getByRole("radio", { name: "IAM Review agent" }).check();
  await page.getByRole("button", { name: "Run the review" }).click();
  await expect(page.getByRole("heading", { name: "IAM Review agent proposes" })).toBeVisible();
  await expect(page.getByText("Blocked", { exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "doc-search has no contract test" })).toBeVisible();
  expect(reviews[0]).toMatchObject({ candidate_ref: "candidate:onboarding-agent@1.4.0", hub_scope_ref: "hub:enterprise", spoke_scope_ref: "spoke:retail-banking",
    agent: "iam_review", iam_report: null, persona: "build" });
  await shot("5-review");
  await page.getByRole("button", { name: "Next: Proofs" }).click();
  await expect(page.getByRole("cell", { name: "IAM Access Analyzer" })).toBeVisible();
  await expect(page.getByText(/^Report only: advisory findings/)).toBeVisible();
  await expect(page.getByText("missing · report only", { exact: true })).toBeVisible();
  await expect(page.getByText("missing · blocks", { exact: true })).toBeVisible();
  await shot("6-proofs");
  await page.getByRole("button", { name: "Next: Package" }).click();
  await expect(page.getByRole("cell", { name: "key-policy:use-case-v1" })).toBeVisible();
  await expect(page.getByText("read back from S3 and KMS", { exact: false })).toBeVisible();
  await shot("7-package");
});
