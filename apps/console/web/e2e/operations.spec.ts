// Dashboards e2e (mocked API): fleet architecture, health, costs and models keep evidence boundaries.
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import seed from "./seed.json" with { type: "json" };

// These projections exercise the Console contracts and interaction boundaries.
// They are controlled evidence, not native traces, billing or running AWS agents.
async function operationsFixture(page: Page, canDecide = true) {
  const now = new Date().toISOString(), future = new Date(Date.now() + 300_000).toISOString();
  const application = "application:reference", environment = "environment:reference";
  const digest = "sha256:" + "a".repeat(64);
  const resource = (ref: string, capability: string, group: string, overrides: object = {}) => ({
    resource_ref: ref, capability, group_id: group, label: ref.split(":").at(-1),
    application_ref: application, environment, instance_kind: "configured-binding", status: "configured",
    status_source: "immutable-system-binding", version: null, owner_ref: null, use_case: null,
    provider: null, location_ref: null, deployment_ref: null, system_ref: "system:reference",
    observed_at: null, expires_at: null, cost: null, model_refs: [], runtime_refs: [], lineage_refs: ["source:exact", "control:reference@1"],
    ...overrides,
  });
  const runtime = resource("resource:runtime-digest", "agentcore_runtime", "execution", {
    instance_kind: "deployment", status: "unknown", status_source: "verified-deployment-without-runtime-inventory",
    deployment_ref: "review:operational", version: "1", provider: "aws", owner_ref: "team:platform",
    use_case: "Digest a governed text input", runtime_refs: ["runtime:python@1"],
  });
  const gateway = resource("resource:enterprise-gateway", "gateway", "control_plane", { provider: "aws", instance_kind: "registered-resource", status: "registered" });
  const model = resource("resource:inference-binding", "inference", "execution", { model_refs: ["inference:deterministic@1"], runtime_refs: ["runtime:python@1"] });
  const cost = resource("resource:budget-ledger", "finops", "governance", { instance_kind: "registered-resource", cost: {
    amount: 12.34, currency: "USD", window_start: new Date(Date.now() - 3600_000).toISOString(), window_end: now,
    observed_at: now, expires_at: new Date(Date.now() - 1000).toISOString(), source: "billing:controlled",
  } });
  const fleet = [{
    deployment_ref: "review:operational", review_ref: "review:operational", candidate_ref: "candidate:operational",
    release_id: "release:operational", system_ref: "system:reference", application_ref: application, environment,
    target_ref: "target:reference", provider: "aws", agent_refs: ["agent:digest"], source_revision: "source:exact",
    system_digest: digest, control_profile_ref: "control:reference@1", control_profile_digest: digest,
    deployed_by_ref: "operator:deployment", verified_at: now, evidence_refs: ["evidence:controlled"],
    runtime_status: "unknown", telemetry_status: "unknown", health_status: "unknown", deployment_status: "current",
    health_observed_at: null, freshness_seconds: null, lineage_refs: ["candidate:operational", "review:operational"],
    runtime_agent_refs: [], runtime_evidence_refs: [], runtime_expires_at: null, runtime_location_ref: null,
    runtime_observation_ref: null, runtime_observed_at: null, runtime_owner_ref: null, runtime_source: null,
    setup_snapshot: structuredClone(seed.systems[0]), delivery_setup_snapshot: null,
  }];
  const groups = [
    { group_id: "core", label: "Core", capabilities: ["core", "testing"], instances: [] },
    { group_id: "shared", label: "Shared", capabilities: ["identity"], instances: [resource("resource:identity-provider", "identity", "shared")] },
    { group_id: "governance", label: "Governance", capabilities: ["finops"], instances: [cost] },
    { group_id: "control_plane", label: "Control", capabilities: ["gateway", "registry"], instances: [gateway, resource("resource:agent-registry", "registry", "control_plane")] },
    { group_id: "execution", label: "Execution", capabilities: ["agentcore_runtime", "inference"], instances: [runtime, model] },
    { group_id: "delivery", label: "Delivery", capabilities: ["deployment"], instances: [] },
  ];
  const reviews = [{
    review: { review_ref: "review:human", scope_ref: application, state: "pending", task_type: "Approve sensitive tool use",
      created_at: now, expires_at: future, assigned_to_ref: "team:reviewers", payload_ref: "payload:opaque" },
    digest, expired: false, escalation: false, can_decide: canDecide, resolution_status: "available",
    lineage_refs: ["journey:controlled", "authority:scoped"],
  }, {
    review: { review_ref: "review:escalation", scope_ref: application, state: "escalated", task_type: "Budget escalation",
      created_at: now, expires_at: future, assigned_to_ref: null, payload_ref: null },
    digest, expired: false, escalation: true, can_decide: false, resolution_status: "unavailable", lineage_refs: [],
  }];
  const nomination = { nomination_ref: "nomination:operational", candidate_ref: "candidate:operational", target_ref: "target:reference",
    application_ref: application, environment, state: "nominated", nominated_at: now, nominated_by_ref: "actor:builder", governance_digest: digest };
  const state = {
    calls: [] as { method: string; path: string; search: string; body: any; key?: string }[], groups, fleet, reviews,
    nominations: [nomination], decisionFailure: 0, resourceFailure: 0, telemetry: false, actions: ["fleet:read", "execute:read", "execute:prepare", "execute:approve", "execute:promote", "execute:retire", "releases:read", "evidence:query", ...(canDecide ? ["hitl:decide"] : [])],
  };
  await page.route("**/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, method = request.method();
    const body = request.postData() ? request.postDataJSON() : null;
    state.calls.push({ method, path, search: url.search, body, key: request.headers()["idempotency-key"] });
    let value: unknown;
    if (path === "/v1/session") value = { subject: "actor:operator", actions: state.actions, scope_refs: [application, environment],
      action_scope_refs: null, console_roles: ["operator"], visible_sections: ["overview", "execute", "fleet", "releases"] };
    else if (path === "/v1/scopes") value = seed.scopes;
    else if (path === "/v1/operations/insights") value = {
      schema_version: "aigp.enterprise-insights.v1", observed_at: now, application_ref: application, environment,
      assets: { items: [], edges: [], type_counts: {}, source: "controlled:empty-inventory", counts_scope: "returned-authorized-inventory", truncated: false },
      access: { identity_layers: [], grants: [], routes: [], identity: null, status: "unavailable", reason: "Controlled fixture has no identity feed." },
      attention: { items: [], counts_by_severity: {}, source: "controlled:empty-attention" },
      finops: { items: [], budgets: [], categories: [], source: "controlled:unavailable", reason: "No approved ledger feed.", truncated: false, aggregation: "separate-accounting-categories" },
      runtime_infrastructure: [],
    };
    else if (path === "/v1/operations/dashboard") value = { observed_at: now, groups: state.groups, fleet: state.fleet, health: [],
      cost_status: "stale", model_status: "configured", pending_reviews: state.reviews.length };
    else if (path.startsWith("/v1/operations/resources/")) {
      if (state.resourceFailure) return route.fulfill({ status: state.resourceFailure, json: { detail: "Resource observation unavailable. Retry." } });
      const instance = state.groups.flatMap(group => group.instances).find(item => item.resource_ref === decodeURIComponent(path.slice("/v1/operations/resources/".length)));
      if (!instance) return route.fulfill({ status: 404, json: { detail: "Resource is outside this scope." } });
      value = { instance, events: [{ job_ref: "job:controlled", sequence: 1, event_type: "deployment.verified",
        observed_at: now, message: "Persisted verification event.", evidence_ref: "evidence:controlled" }],
      control_events: [], evidence: [{ evidence_ref: "evidence:controlled", journey_ref: "journey:controlled",
        category: "verification", outcome: "passed", producer: "adopter:controlled", observed_at: now, attributes: { source_revision: "source:exact" } }],
      trace_status: state.telemetry ? "available" : "unavailable", log_status: state.telemetry ? "available" : "unavailable",
      telemetry_reason: state.telemetry ? "Bounded resource telemetry from the controlled adapter." : "Native trace and log adapters are not connected. Persisted events remain available.",
      telemetry_source: state.telemetry ? "telemetry:controlled" : null, telemetry_observed_at: state.telemetry ? now : null,
      spans: state.telemetry ? [{ trace_ref: "trace:controlled", span_ref: "span:controlled", parent_span_ref: null,
        resource_ref: instance.resource_ref, application_ref: application, environment, operation: "invoke governed tool",
        started_at: new Date(Date.parse(now) - 35).toISOString(), ended_at: now, status: "ok", source: "telemetry:controlled", evidence_refs: ["evidence:controlled"] }] : [],
      logs: state.telemetry ? [{ log_ref: "log:controlled", resource_ref: instance.resource_ref, application_ref: application,
        environment, observed_at: now, severity: "info", message: "Redacted tool dispatch completed.", source: "telemetry:controlled",
        redacted: true, evidence_refs: ["evidence:controlled"] }] : [] };
    } else if (path === "/v1/operations/hitl") value = state.reviews;
    else if (path.endsWith("/decisions")) {
      if (state.decisionFailure) return route.fulfill({ status: state.decisionFailure, json: { detail: "Review changed. Inspect a fresh record." } });
      state.reviews = state.reviews.filter(item => item.review.review_ref !== "review:human");
      value = { review_ref: "review:human", decision_ref: "decision:controlled", decision: body.decision, reason: body.reason,
        state: "resolved", actor_ref: "actor:operator", authorization_decision_ref: "authorization:controlled", observed_at: now, lineage_refs: [] };
    } else if (path === "/v1/execute/nominations") value = state.nominations;
    else if (path.endsWith("/retire")) {
      const nominationRef = decodeURIComponent(path.split("/").at(-2)!);
      const selected = state.nominations.find(item => item.nomination_ref === nominationRef);
      if (!selected || selected.state !== "nominated" || body.expected_nominated_at !== selected.nominated_at
        || body.expected_governance_digest !== selected.governance_digest)
        return route.fulfill({ status: 409, json: { detail: "The exact nomination changed. Review it again." } });
      state.nominations = state.nominations.map(item => item.nomination_ref === nominationRef ? { ...item, state: "retired" } : item);
      value = state.nominations.find(item => item.nomination_ref === nominationRef);
    }
    else if (path === "/v1/execute/candidates") value = [{ candidate_ref: "candidate:operational", state: "certified",
      release_id: "release:operational", system_ref: "system:reference", system_digest: digest, control_profile_ref: "control:reference@1",
      control_profile_digest: digest, source_revision: "source:exact", signature_ref: "signature:controlled", artifact_ref: "artifact:controlled",
      artifact_digest: digest, ci_profile_ref: "ci:controlled", governance_digest: digest, evidence_refs: [], created_at: now }];
    else if (path === "/v1/execute/targets") value = seed.targets;
    else if (path === "/v1/releases/agents" || path === "/v1/execute/fleet") value = state.fleet;
    else if (path === "/v1/releases") value = [{ version: "0.2.1", source_revision: "source:exact", distributions: ["aigp-agentic-harness"],
      signature_ref: "signature:release", registry: "registry:controlled", evidence_refs: [] }];
    else value = [];
    await route.fulfill({ json: value });
  });
  return { state, digest, nomination };
}

test("Fleet architecture progressively reveals scoped instances, factual details and resource signals", async ({ page }) => {
  const keyWarnings: string[] = [];
  page.on("console", message => { if (message.type() === "error" && message.text().includes("unique \"key\" prop")) keyWarnings.push(message.text()); });
  const { state } = await operationsFixture(page);
  await page.goto("/dashboard?marker=preserved");
  await expect(page.getByRole("heading", { name: "Dashboards", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /Runtimes & execution/ })).toHaveCount(0);
  await expect(page.getByLabel("Fleet observation summary", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Refresh observations", exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/operations/dashboard")).toBe(false);
  expect(keyWarnings).toEqual([]);
  await page.getByRole("button", { name: /^Fleet architecture/ }).click();
  await expect(page.getByRole("button", { name: /Runtimes & execution/ })).toHaveAttribute("aria-pressed", "false");
  expect(keyWarnings).toEqual([]);
  await expect(page.getByText("Select an architecture group to see its instances. No runtime group is selected automatically.", { exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path.startsWith("/v1/operations/resources/"))).toBe(false);
  await page.getByRole("button", { name: /Control services/ }).click();
  await page.getByRole("button", { name: /^enterprise-gateway/ }).click();
  const inspector = page.getByRole("complementary", { name: "Resource inspector" });
  await expect(inspector).toContainText("No billing observation recorded");
  await expect(inspector).toContainText("registered resource");
  await expect(inspector.getByText("Persisted verification event.", { exact: true })).toBeVisible();
  await inspector.getByRole("tab", { name: "Traces", exact: true }).click();
  await expect(inspector.getByText("unavailable", { exact: true })).toBeVisible();
  await expect(inspector).toContainText("Native trace and log adapters are not connected.");
  await inspector.getByRole("tab", { name: "Logs", exact: true }).click();
  await expect(inspector.getByText("unavailable", { exact: true })).toBeVisible();
  await inspector.getByRole("tab", { name: /^Evidence/ }).click();
  await inspector.getByRole("button", { name: "verification: passed", exact: true }).click();
  await expect(inspector).toContainText("source:exact");
  expect(state.calls.find(call => call.path === "/v1/operations/dashboard")?.search).toContain("application_ref=application%3Areference");
  expect(state.calls.find(call => call.path.startsWith("/v1/operations/resources/"))?.path).toBe("/v1/operations/resources/resource%3Aenterprise-gateway");
  expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await inspector.getByRole("button", { name: "Close resource inspector", exact: true }).focus();
  await expect(inspector.getByRole("button", { name: "Close resource inspector", exact: true })).toBeFocused();
  const scan = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(scan.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
  await inspector.getByRole("link", { name: "Open full observability workspace", exact: true }).click();
  await expect(page).toHaveURL(/\/observability\?/);
  await expect(page.getByRole("complementary", { name: "Resource inspector" }).getByRole("heading", { name: "enterprise-gateway", exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
  expect(new URL(page.url()).searchParams.get("resource")).toBe("resource:enterprise-gateway");
  await expect(page.getByRole("link", { name: "Open full observability workspace", exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Health, stale costs and configured models retain evidence boundaries and tab deep links", async ({ page }) => {
  const { state } = await operationsFixture(page);
  await page.goto("/dashboard?dashboard=health&tag=a&tag=b");
  await expect(page.getByRole("tab", { name: "Health & attention", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByText("No runtime observation", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "FinOps", exact: true }).click();
  await expect(page.getByText("Expired · refresh billing evidence", { exact: true })).toBeVisible();
  await expect(page.getByText("12.34 USD", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "budget-ledger", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "Resource inspector" })).toContainText("Observation expired · refresh billing evidence");
  await page.getByRole("tab", { name: "Models", exact: true }).click();
  await expect(page.getByText("inference:deterministic@1", { exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.getAll("tag")).toEqual(["a", "b"]);
  await page.reload();
  await expect(page.getByRole("tab", { name: "Models", exact: true })).toHaveAttribute("aria-selected", "true");
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Contract binding details show configuration intent and help without irrelevant runtime unknown fields", async ({ page }, testInfo) => {
  const { state, digest } = await operationsFixture(page);
  const binding = state.groups.flatMap(group => group.instances).find(item => item.capability === "identity")!;
  Object.assign(binding, {
    resource_ref: "resource:contract-binding", capability: "contracts", label: "contracts:reference@1", version: "1",
    environment: null, system_ref: null, configuration_digest: digest,
    configuration: { binding_field: "contract_profile_refs", profile_ref: "contracts:reference@1",
      control_profile_ref: "control:reference@1", enterprise_governance_digest: digest,
      mode: "required", owner_configuration_status: "reviewed-certification-input",
      owner_configuration: { contract_ref: "contract:request@1", input_contract_ref: "contract:input@1",
        output_contract_ref: "contract:output@1", version: "1", owner: "team:platform" } },
  });
  await page.goto("/dashboard?dashboard=fleet&resource=resource%3Acontract-binding");
  const inspector = page.getByRole("complementary", { name: "Resource inspector" });
  await expect(inspector.getByRole("heading", { name: "contracts:reference@1", exact: true })).toBeVisible();
  await expect(inspector).toContainText("Application-wide baseline");
  await expect(inspector.getByText("Unknown", { exact: true })).toHaveCount(0);
  for (const field of ["Runtime", "SDK release", "Orchestration", "Location", "Current cost", "Observed", "Valid until"])
    await expect(inspector.getByText(field, { exact: true })).toHaveCount(0);
  await inspector.getByRole("button", { name: "Binding configuration", exact: true }).click();
  await expect(inspector).toContainText("contract:output@1");
  await expect(inspector).toContainText("required");
  await inspector.getByRole("button", { name: "What is in Traces?", exact: true }).click();
  await expect(page.getByText("Bounded, scoped trace spans returned by the configured telemetry adapter: operation, status, duration, trace/span references, and linked evidence.", { exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("contract-binding.png"), fullPage: true });
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("A Builder can view Activities without requesting fleet data or administrative maintenance", async ({ page }) => {
  const { state } = await operationsFixture(page);
  state.actions = ["build:read"];
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Activities/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Maintenance/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Fleet architecture/ })).toHaveCount(0);
  expect(state.calls.some(call => call.path.startsWith("/v1/operations/") || call.path.includes("/retention"))).toBe(false);
  await page.getByRole("button", { name: /^Activities/ }).click();
  await expect(page.getByRole("tab", { name: "Activities", exact: true })).toHaveAttribute("aria-selected", "true");
  expect(state.calls.some(call => call.path.startsWith("/v1/operations/") || call.path.includes("/retention"))).toBe(false);
});

test("Populated Observability keeps long resource references and recorded states readable at 320px without document overflow", async ({ page }) => {
  const { state } = await operationsFixture(page);
  const instances = state.groups.flatMap(group => group.instances);
  for (const instance of instances) instance.label = `${instance.capability}:enterprise-shared-platform-reference-with-long-version-lineage@2026-10-20`;
  const deployed = instances.find(instance => instance.instance_kind === "deployment")!;
  deployed.status = "reference-deployed";
  const cost = instances.find(instance => instance.cost)!;
  cost.cost!.source = "billing:controlled-enterprise-shared-platform-reference-with-long-attribution-lineage";
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto("/observability");
  const resources = page.getByRole("region", { name: "Observed resources" });
  await expect(resources.getByRole("button")).toHaveCount(instances.length);
  const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  await expect.poll(overflow).toBeLessThanOrEqual(1);
  await resources.getByRole("button").filter({ has: page.getByText(deployed.label, { exact: true }) }).click();
  const inspector = page.getByRole("complementary", { name: "Resource inspector" });
  await expect(inspector.getByRole("heading", { name: deployed.label, exact: true })).toBeVisible();
  await expect(inspector.getByText("reference-deployed", { exact: true })).toBeVisible();
  await expect.poll(overflow).toBeLessThanOrEqual(1);
  await resources.getByRole("button").filter({ has: page.getByText(cost.label, { exact: true }) }).click();
  await expect(inspector).toContainText(cost.cost!.source);
  await expect.poll(overflow).toBeLessThanOrEqual(1);
  await inspector.getByRole("button", { name: "Configuration and lineage", exact: true }).click();
  await expect(inspector).toContainText(cost.resource_ref);
  await expect.poll(overflow).toBeLessThanOrEqual(1);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Observability rejects unavailable deep links without requesting their data and recovers resource read errors", async ({ page }) => {
  const { state } = await operationsFixture(page);
  await page.goto("/observability?resource=resource%3Aoutside");
  await expect(page.getByText("This resource is not available in the selected scope. Choose an authorized resource.", { exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path.includes("outside"))).toBe(false);
  await page.getByRole("textbox", { name: "Find a resource", exact: true }).fill("gateway");
  state.resourceFailure = 503;
  await page.getByRole("button", { name: /enterprise-gateway/ }).click();
  await expect(page.getByText("Resource observation unavailable. Retry.", { exact: true })).toBeVisible();
  state.resourceFailure = 0;
  await page.getByRole("button", { name: "Retry loading", exact: true }).click();
  await expect(page.getByText("Persisted verification event.", { exact: true })).toBeVisible();
});

test("Connected telemetry renders actual bound trace spans and redacted log rows with progressive lineage", async ({ page }) => {
  const { state } = await operationsFixture(page);
  state.telemetry = true;
  await page.goto("/observability?resource=resource%3Aenterprise-gateway");
  const inspector = page.getByRole("complementary", { name: "Resource inspector" });
  await inspector.getByRole("tab", { name: "Traces", exact: true }).click();
  await expect(inspector.getByText("invoke governed tool", { exact: true })).toBeVisible();
  await expect(inspector.getByText("35 ms", { exact: true })).toBeVisible();
  await inspector.getByRole("button", { name: "Inspect span span:controlled", exact: true }).click();
  await expect(inspector.getByText("trace:controlled", { exact: true })).toBeVisible();
  await inspector.getByRole("tab", { name: "Logs", exact: true }).click();
  await expect(inspector.getByText("Redacted tool dispatch completed.", { exact: true })).toBeVisible();
  await inspector.getByRole("button", { name: "Inspect log log:controlled", exact: true }).click();
  await expect(inspector.getByText("Adopter redaction attested", { exact: true })).toBeVisible();
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Human decisions require an exact record, reason, resolver and reviewer permission", async ({ page }) => {
  const { state, digest } = await operationsFixture(page);
  await page.goto("/hitl");
  await page.getByRole("button", { name: /^Approve sensitive tool use/ }).click();
  await expect(page.getByRole("button", { name: "Apply human decision", exact: true })).toBeDisabled();
  await page.getByRole("textbox", { name: "Decision reason", exact: true }).fill("Checked the scoped tool request.");
  await page.getByRole("button", { name: "Review editable decision payload", exact: true }).click();
  const json = page.getByRole("textbox", { name: "Human decision JSON", exact: true });
  await expect(json).toHaveValue(/Checked the scoped tool request/);
  await json.fill(JSON.stringify({ expected_digest: "sha256:" + "b".repeat(64), decision: "approve", reason: "Changed binding" }));
  await expect(page.getByRole("button", { name: "Apply human decision", exact: true })).toBeDisabled();
  await json.fill(JSON.stringify({ expected_digest: digest, decision: "reject", reason: "A sensitive boundary requires revision." }));
  await page.getByRole("button", { name: "Apply human decision", exact: true }).click();
  await expect(page.getByText("No pending human reviews are recorded in this scope.", { exact: true })).toBeVisible();
  const request = state.calls.find(call => call.method === "POST")!;
  expect(request.path).toBe("/v1/operations/hitl/review%3Ahuman/decisions");
  expect(request.body).toEqual({ expected_digest: digest, decision: "reject", reason: "A sensitive boundary requires revision." });
  expect(request.key).toBeTruthy();
  await page.getByRole("tab", { name: /^Escalations/ }).click();
  await page.getByRole("button", { name: /^Budget escalation/ }).click();
  await expect(page.getByText("The application has no human decision resolver connected.", { exact: false })).toBeVisible();
  await expect(page.getByRole("button", { name: "Apply human decision", exact: true })).toBeDisabled();
});

test("Changed human reviews demand a fresh queue and observer decisions stay disabled", async ({ page }) => {
  const { state } = await operationsFixture(page, false);
  await page.goto("/hitl");
  await page.getByRole("button", { name: /^Approve sensitive tool use/ }).click();
  await page.getByRole("textbox", { name: "Decision reason", exact: true }).fill("Observer cannot apply.");
  await expect(page.getByRole("button", { name: "Apply human decision", exact: true })).toBeDisabled();
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
  state.actions.push("hitl:decide"); state.reviews[0].can_decide = true;
  await page.reload();
  await page.getByRole("button", { name: /^Approve sensitive tool use/ }).click();
  await page.getByRole("textbox", { name: "Decision reason", exact: true }).fill("Attempt an exact decision.");
  state.decisionFailure = 409;
  await page.getByRole("button", { name: "Apply human decision", exact: true }).click();
  await expect(page.getByText("This review changed. Close it and refresh the queue before preparing another decision.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Apply human decision", exact: true })).toBeDisabled();
  await expect(page.getByRole("textbox", { name: "Decision reason", exact: true })).toHaveValue("Attempt an exact decision.");
});

test("Retirement withdraws only the reviewed nomination and binds its editable payload", async ({ page }) => {
  const { state, nomination, digest } = await operationsFixture(page);
  await page.goto("/execute");
  await expect(page.getByRole("tab", { name: "Exact plan and approval", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Inspect operational", exact: true }).click();
  await page.getByRole("button", { name: "Review retirement", exact: true }).click();
  await expect(page.getByRole("tab", { name: "Retiring", exact: true })).toHaveAttribute("aria-selected", "true");
  await page.getByRole("button", { name: "Retire this nomination", exact: true }).click();
  await expect(page.getByRole("button", { name: "Apply nomination retirement", exact: true })).toBeDisabled();
  await page.getByRole("textbox", { name: "Retirement reason", exact: true }).fill("A newer candidate is ready.");
  const json = page.getByRole("textbox", { name: "Nomination retirement JSON", exact: true });
  await expect(json).toHaveValue(/A newer candidate is ready/);
  await json.fill(JSON.stringify({ expected_nominated_at: nomination.nominated_at, expected_governance_digest: "sha256:" + "b".repeat(64), reason: "Wrong binding" }));
  await expect(page.getByRole("button", { name: "Apply nomination retirement", exact: true })).toBeDisabled();
  await json.fill(JSON.stringify({ expected_nominated_at: nomination.nominated_at, expected_governance_digest: digest, reason: "Retire this exact nomination." }));
  await page.getByRole("button", { name: "Apply nomination retirement", exact: true }).click();
  await expect(page.getByText("Ask a Builder to nominate a signed CI candidate for this target.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Retire this nomination", exact: true })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: /^Retired nomination history/ })).toBeVisible();
  await expect(page.getByText("retired", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Exact plan and approval", exact: true }).click();
  await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeDisabled();
  const request = state.calls.find(call => call.method === "POST")!;
  expect(request.path).toBe("/v1/execute/nominations/nomination%3Aoperational/retire");
  expect(request.body).toEqual({ expected_nominated_at: nomination.nominated_at, expected_governance_digest: digest, reason: "Retire this exact nomination." });
  expect(request.key).toBeTruthy();
  expect(state.fleet).toHaveLength(1);
  expect(state.calls.filter(call => call.method !== "GET")).toHaveLength(1);
});

test("Retiring an explicitly selected older nomination preserves a newer nomination for the same candidate and target", async ({ page }) => {
  const { state, nomination, digest } = await operationsFixture(page);
  const older = { ...nomination, nomination_ref: "nomination:older", nominated_at: new Date(Date.now() - 60_000).toISOString(), nominated_by_ref: "actor:older-builder" };
  const newer = { ...nomination, nomination_ref: "nomination:newer", nominated_by_ref: "actor:newer-builder" };
  // Newest-first API order exposes accidental candidate/target pair matching.
  state.nominations = [newer, older];
  await page.goto("/execute?lifecycle=retiring&marker=preserved#selected-nomination");
  const olderRow = page.getByRole("row").filter({ has: page.getByText("older-builder", { exact: true }) });
  await olderRow.getByRole("button", { name: "Inspect operational", exact: true }).click();
  expect(new URL(page.url()).searchParams.get("nomination")).toBe(older.nomination_ref);
  await page.getByRole("button", { name: "Retire this nomination", exact: true }).click();
  const json = page.getByRole("textbox", { name: "Nomination retirement JSON", exact: true });
  await expect(json).toHaveValue(new RegExp(older.nominated_at));
  await page.getByRole("textbox", { name: "Retirement reason", exact: true }).fill("Withdraw only the older handoff.");
  expect(JSON.parse(await json.inputValue())).toEqual({ expected_nominated_at: older.nominated_at,
    expected_governance_digest: digest, reason: "Withdraw only the older handoff." });
  await page.getByRole("button", { name: "Apply nomination retirement", exact: true }).click();
  await expect(page.getByText("Nomination retired. Its candidate, deployment history and running resources remain under their existing owners.", { exact: true })).toBeVisible();
  const writes = state.calls.filter(call => call.method !== "GET");
  expect(writes).toHaveLength(1);
  expect(writes[0].path).toBe("/v1/execute/nominations/nomination%3Aolder/retire");
  expect(writes[0].body).toEqual({ expected_nominated_at: older.nominated_at,
    expected_governance_digest: digest, reason: "Withdraw only the older handoff." });
  expect(writes[0].key).toBeTruthy();
  expect(state.nominations).toEqual([newer, { ...older, state: "retired" }]);
  await expect(page.getByRole("row").filter({ has: page.getByText("newer-builder", { exact: true }) })).toBeVisible();
  await expect(page.getByRole("button", { name: "Retire this nomination", exact: true })).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get("nomination")).toBe(older.nomination_ref);
  expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
  expect(new URL(page.url()).hash).toBe("#selected-nomination");
  expect(state.fleet).toHaveLength(1);
});

test("Release details connect the selected agent deployment to current status and exact-source package lineage", async ({ page }) => {
  await operationsFixture(page);
  await page.goto("/releases");
  await page.getByRole("button", { name: "Registered deployments with this source revision", exact: true }).click();
  await expect(page.getByText("review:operational", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Deployed agents", exact: true }).click();
  await page.getByRole("button", { name: "reference", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Selected agent release", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Inspect the deployment review", exact: true })).toHaveAttribute("href", "/execute?review=review%3Aoperational");
  await page.getByRole("button", { name: "Close release details", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Selected agent release", exact: true })).toHaveCount(0);
});
