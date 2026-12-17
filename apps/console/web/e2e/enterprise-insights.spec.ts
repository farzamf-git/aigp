/** Controlled contract fixtures. No native provider certification is inferred. */
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { expectReadableTable } from "./table-readability";

const application = "application:reference", environment = "environment:reference";
const allocatedApplication = "application:organisation:controlled:reference:environment:reference";
const digest = "sha256:" + "a".repeat(64);
type PortfolioFixtureOptions = {
  beforeSecondInsights?: () => Promise<void>;
  secondAssetRef?: string;
  secondInsightsFailure?: boolean;
  observedBudgetBalances?: boolean;
  connectedConsumerTelemetry?: boolean;
};
function pendingEvidence() {
  let release!: () => void;
  const ready = new Promise<void>(resolve => { release = resolve; });
  return { ready, release };
}
async function fixture(page: Page, observer = false, secondWorkspace = false, allocated = false, ownedInventory = false,
  canonicalAssetCoordinates = false, options: PortfolioFixtureOptions = {}) {
  if (test.info().project.name === "narrow") await page.setViewportSize({ width: 320, height: 800 });
  const now = new Date().toISOString(), future = new Date(Date.now() + 300_000).toISOString();
  const calls: { method: string; path: string; body: any; url: URL; key?: string }[] = [];
  const errors: string[] = [];
  const authorityApplication = allocated ? allocatedApplication : application;
  const instance = { resource_ref: "resource:registered-gateway", capability: "gateway", group_id: "control_plane", label: "Shared gateway",
    application_ref: authorityApplication, environment, instance_kind: "registered-resource", status: "registered", status_source: "source:controlled",
    provider: "aws", location_ref: "region:controlled", configuration: { service_ref: "service:gateway" }, configuration_digest: digest,
    lineage_refs: ["operation:registered"], observed_at: null, expires_at: null, cost: null, delivery_setup_snapshot: null, deployment_ref: null,
    model_refs: [], runtime_refs: [], owner_ref: null, system_ref: null, use_case: null, version: null };
  page.on("pageerror", error => errors.push(error.message));
  const assets = [
    { asset_ref: "asset:agent", asset_type: "agent", label: "Governed assistant", binding_ref: "agent:one", application_ref: application, environment,
      group_id: "execution", registration_status: "registered", admission_status: "quarantined", deployment_status: "unavailable", observed_health: "unknown",
      source: "source:controlled", instance: null, owner_ref: "owner:builders", version: "release:1", lineage_refs: ["config:exact"], risk: null,
      infrastructure_status: "unavailable", provider_binding_ref: null },
    { asset_ref: "asset:gateway", asset_type: "gateway", label: "Shared gateway", binding_ref: "gateway:shared", application_ref: application, environment,
      group_id: "control_plane", registration_status: "configured", admission_status: "unavailable", deployment_status: "unavailable", observed_health: "unknown",
      source: "source:controlled", instance: allocated ? instance : null, owner_ref: "owner:platform", version: "release:2", lineage_refs: [], risk: null,
      infrastructure_status: "unavailable", provider_binding_ref: null },
  ];
  if (ownedInventory) {
    Object.assign(assets[0], { ownership: { project: "COA", layer: "application", purpose: "operational", source_ref: "inventory:controlled", tags: {} } });
    const ownership = { project: "AIGP", layer: "platform", purpose: "operational", source_ref: "inventory:controlled", tags: { "aigp:capability": "console" } };
    Object.assign(assets[1], { registration_status: "registered", infrastructure_status: "ready", deployment_status: "provisioned",
      ownership, instance: { ...instance, ownership, status_source: "aws:reviewed-platform-inventory" } });
    assets.push({ ...assets[0], asset_ref: "asset:validation", label: "Isolated validation registration", binding_ref: "service:validation",
      ownership: { project: "AIGP", layer: "application", purpose: "validation", source_ref: "inventory:controlled", tags: {} },
    } as typeof assets[number]);
  }
  const insight = {
    schema_version: "aigp.enterprise-insights.v1", observed_at: now, application_ref: application, environment,
    runtime_infrastructure: [{ binding_ref: "runtime:approved", application_ref: application, environment, scope_ref: application, provider: "aws",
      observed_at: now, expires_at: future, infrastructure_status: "ready", configured_version: "version:controlled",
      observed_code_sha256: "code:controlled", expected_configuration_digest: digest, native_revision_ref: "revision:controlled",
      observation_digest: digest, source: "provider:controlled", coverage: "infrastructure-and-provider-metrics-only",
      ordinary_traffic_verified: false, metric_status: "partial", reason_code: "INFRASTRUCTURE_READY_TRAFFIC_NOT_VERIFIED",
      metrics: [{ metric: "invocations", statistic: "Sum", unit: "Count", window_start: new Date(Date.now() - 900_000).toISOString(), window_end: now,
        observed_at: now, period_seconds: 300, expected_periods: 3, values: [3], timestamps: [new Date(Date.now() - 300_000).toISOString()],
        coverage: "partial-provider-window", source: "cloudwatch:controlled" }] }],
    assets: { items: assets, edges: [{ edge_ref: "edge:one", source_asset_ref: "asset:agent", target_asset_ref: "asset:gateway", relationship: "calls", source: "source:contract", evidence_refs: [] }],
      type_counts: { agent: 1, gateway: 1 }, source: "source:controlled", counts_scope: "returned-authorized-inventory", truncated: false },
    access: { status: observer ? "not-authorized" : "available", reason: "Current principal grants and configured routes are distinct from live request decisions.",
      identity_layers: observer ? [] : [
        { layer: "console-human", refs: ["idp:controlled"], status: "configured", source: "authority:controlled", reason: "Approved console IdP." },
        { layer: "workload", refs: [], status: "unavailable", source: "authority:controlled", reason: "No workload binding registered." },
      ], grants: observer ? [] : [{ action: "gateway:invoke", application_ref: application, environment, allowed: true, source: "authority:controlled" }],
      routes: observer ? [] : [{ route_ref: "route:one", application_ref: application, environment, source_ref: "entry:web", target_ref: "agent:one", boundary_ref: "gateway:shared", authorization_action: "gateway:invoke", configuration_digest: digest, enforcement_status: "configured", source: "config:exact", evidence_refs: [] }],
      identity: null },
    attention: { items: [{ attention_ref: "attention:one", resource_ref: "runtime:missing", application_ref: application, environment,
      severity: "warning", category: "telemetry", reason: "Runtime telemetry has not been connected.", next_path: "/observability?resource=runtime%3Amissing",
      source: "observation:missing", observed_at: null, expires_at: null }], counts_by_severity: { warning: 1 }, source: "source:controlled" },
    finops: { items: [{ observation_ref: "cost:one", resource_ref: "agent:one", application_ref: application, environment, kind: "priced-usage",
      amount: "0.000435", currency: "USD", window_start: new Date(Date.now() - 3600_000).toISOString(), window_end: now,
      source: "ledger:controlled", observed_at: now, expires_at: future, coverage: "partial", status: "fresh", price_version: "prices:controlled", trace_ref: "trace:exact", release_ref: "release:1" }],
      budgets: [{ budget_ref: "budget:one", application_ref: application, environment, observed_at: null, expires_at: null, scope: "application", period: "month", currency: "USD", limit: "25.00", reserved: null, usage: null,
        supported_actions: [], configured_action: null, status: "configured-only", source: "config:exact", reason: "Runtime enforcement adapter has not been connected." }],
      categories: [
        { kind: "reservation", currency: null, amount: null, status: "unavailable", observation_count: 0, reason: "No ledger balance observed." },
        { kind: "priced-usage", currency: "USD", amount: "0.000435", status: "observed", observation_count: 1, reason: "Priced usage is not an invoice." },
        { kind: "shared-infrastructure", currency: null, amount: null, status: "unavailable", observation_count: 0, reason: "No attributed infrastructure amount." },
        { kind: "billed", currency: null, amount: null, status: "unavailable", observation_count: 0, reason: "No reconciled bill observed." },
      ], source: "ledger:controlled", reason: "Accounting classes are separate; missing evidence is not zero." },
  };
  const head = { schema_version: "aigp.onboarding.v1", ref: "input:exact", scope_ref: application, revision: 1,
    created_at: now, created_by_ref: "actor:controlled", updated_at: now, updated_by_ref: "actor:controlled" };
  const service = { service_ref: "service:gateway", owner: "gateway", display_name: "Approved shared gateway", provider_binding_ref: "binding:gateway",
    configuration_digest: digest, policy_ref: "policy:gateway", provider: "aws", location_ref: "region:controlled" };
  if (options.observedBudgetBalances) {
    const dimensions = [["application", "day"], ["application", "month"], ["agent", "day"], ["agent", "month"]];
    Object.assign(insight.finops, { items: [], categories: [], budgets: dimensions.map(([scope, period]) => ({
      budget_ref: `budget:${scope}:${period}`, application_ref: application, environment, scope, period, currency: "USD",
      limit: "1", reserved: "0", usage: "0.160005", committed_balance: "0.160005", remaining_balance: "0.839995",
      uncertain_liability: "0.160005", priced_usage_estimate: null, ledger_ref: "ledger:controlled",
      evidence_refs: ["reservation:unknown"], counter_ref: `counter:${scope}:${period}`, counter_version: 17,
      window_start: new Date(Date.now() - 3600_000).toISOString(), window_end: future,
      source: "ledger:controlled", status: "observed", observed_at: now, expires_at: future,
      evidence_class: "local-deterministic", billing_class: "application-usage", release_ref: "release:controlled",
      supported_actions: ["reject"], configured_action: "reject", reason: "Controlled immutable owner snapshot.",
    })) });
  }
  await page.route("**/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = decodeURIComponent(url.pathname);
    const body = request.postData() ? request.postDataJSON() : null;
    calls.push({ method: request.method(), path, body, url, key: request.headers()["idempotency-key"] });
    let result: any = [];
    if (path === "/v1/session") result = { subject: "actor:controlled", actions: observer ? ["fleet:read", "releases:read"] : ["*"],
      scope_refs: [authorityApplication, environment, ...(secondWorkspace ? ["application:second", "environment:second"] : [])], action_scope_refs: null, console_roles: [observer ? "observer" : "admin"],
      visible_sections: ["overview", "dashboard", "observability"] };
    else if (path === "/v1/scopes") result = [{ scope_type: "application", safe_ref: authorityApplication, display_name: "Controlled application", security_domain_ref: "security-domain:controlled", environment,
      ...(allocated ? { application_ref: application, environment_ref: environment, organisation_ref: "organisation:controlled" } : {}) },
      ...(secondWorkspace ? [{ scope_type: "application", safe_ref: "application:second", display_name: "Second application", security_domain_ref: "security-domain:controlled", environment: "environment:second" },
        { scope_type: "environment", safe_ref: "environment:second", display_name: "Second environment", security_domain_ref: "security-domain:controlled", environment: "environment:second" }] : []),
      { scope_type: "environment", safe_ref: environment, display_name: "Controlled environment", security_domain_ref: "security-domain:controlled", environment }];
    else if (path === "/v1/operations/insights") {
      result = structuredClone(insight);
      if (allocated) {
        result.application_ref = authorityApplication;
        result.assets.items.forEach((item: any) => { item.application_ref = canonicalAssetCoordinates ? application : authorityApplication; });
        result.runtime_infrastructure.forEach((item: any) => { item.scope_ref = authorityApplication; });
      }
      if (secondWorkspace && url.searchParams.get("application_ref") === "application:second") {
        await options.beforeSecondInsights?.();
        if (options.secondInsightsFailure) return route.fulfill({ status: 503, json: { detail: "Controlled second workspace evidence is unavailable." } });
        result.application_ref = "application:second"; result.environment = "environment:second";
        result.assets.items = [{ ...assets[1], asset_ref: options.secondAssetRef ?? "asset:second", label: "Second shared service", application_ref: "application:second", environment: "environment:second", instance: null }];
        result.assets.edges = []; result.assets.type_counts = { gateway: 1 };
        result.access = { status: "unavailable", reason: "No selected control binding.", grants: [], routes: [], identity_layers: [], identity: null };
        result.attention.items = [{ ...insight.attention.items[0], attention_ref: "attention:second",
          resource_ref: "runtime:second", reason: "Second runtime telemetry needs attention.",
          application_ref: "application:second", environment: "environment:second",
          next_path: "/observability?resource=runtime%3Asecond" }];
        result.attention.counts_by_severity = { warning: 1 };
        result.finops.items = []; result.finops.budgets = []; result.finops.categories = [];
        result.runtime_infrastructure = [];
      }
    }
    else if (path === "/v1/operations/resources/resource:registered-gateway") result = { instance, events: [], control_events: [], evidence: [], logs: [], spans: options.connectedConsumerTelemetry ? [{
      trace_ref: "trace:controlled", span_ref: "span:controlled", parent_span_ref: null, resource_ref: instance.resource_ref,
      application_ref: authorityApplication, environment, operation: "tool.invoke", started_at: now, ended_at: now,
      status: "ok", source: "consumer:controlled", evidence_refs: ["provider:approved", "release:controlled"],
    }] : [], telemetry_resource_ref: options.connectedConsumerTelemetry ? "provider:approved" : null,
      log_status: "unavailable", trace_status: options.connectedConsumerTelemetry ? "available" : "unavailable",
      telemetry_source: "source:controlled", telemetry_observed_at: now, telemetry_reason: "Scoped catalogue record; controlled measured consumer span." };
    else if (path === "/v1/operations/dashboard") result = { observed_at: now, groups: options.connectedConsumerTelemetry ? [{
      group_id: "control_plane", label: "Control plane", capabilities: ["gateway"], instances: [instance],
    }] : [], fleet: [], health: [], cost_status: "unavailable", model_status: "unavailable", pending_reviews: 0 };
    else if (path.endsWith("/registration-profile")) result = { allocation_policy: { policy_ref: "policy:controlled" }, source_revision: "source:exact", sdk_release_ref: "release:aigp@0.3.0", services: [service] };
    else if (path.endsWith("/registered-services")) result = { items: [], next_cursor: null };
    else if (path.endsWith("/registration-inputs")) result = { ...head, subject: { kind: "bootstrap-input-bundle", approved_source_binding: { source_revision: "source:exact" },
      input_artifacts: [], bundle_digest: digest }, service_refs: body.payload.service_refs, configuration_digest: digest, coverage: "platform-catalogue-registration-only" };
    else if (path.endsWith("/plans") && request.method() === "POST") result = { plan: { ...head, ref: "plan:controlled", plan_digest: digest, effects: [] }, status: { ...head, ref: "status:controlled", state: "ready", approval_ref: null }, status_revision: 1, eligibility: "ready" };
    else if (path.endsWith("/drafts")) result = { items: [], next_cursor: null };
    else if (path.endsWith("/schema-inventory")) result = { schemas: [] };
    else if (path.startsWith("/v1/onboarding/applications/") && path.includes("/environments/")) result = {
      binding: { ...head, ref: "binding:controlled", platform_baseline_ref: "baseline:platform", platform_baseline_version: 1, platform_baseline_digest: digest,
        application_baseline_ref: "baseline:app", application_baseline_digest: digest, service_allocations: [] },
      admission: { ...head, ref: "admission:controlled", state: "quarantined" }, ordinary_traffic_verified: false,
    };
    await route.fulfill({ json: result });
  });
  return { calls, errors };
}

test("Budget balance constraints retain unknown usage and do not multiply one commitment", async ({ page }) => {
  const state = await fixture(page, false, false, false, false, false, { observedBudgetBalances: true });
  await page.goto("/dashboard?dashboard=finops");
  const budgets = page.getByRole("region", { name: "Budget enforcement evidence", exact: true });
  await expect(budgets.getByText("Committed budget: 0.160005 USD", { exact: true })).toHaveCount(4);
  await expect(budgets.getByText("Remaining allowance: 0.839995 USD", { exact: true })).toHaveCount(4);
  await expect(budgets.getByText("Uncertain liability: 0.160005 USD", { exact: true })).toHaveCount(4);
  await expect(budgets.getByText("Priced usage estimate: No amount observed", { exact: true })).toHaveCount(4);
  await expect(page.getByText(/Their balances are not added together/)).toBeVisible();
  await expect(page.getByText(/0\.640020/)).toHaveCount(0);
  await budgets.getByRole("button", { name: "Budget source", exact: true }).first().click();
  await expect(budgets.getByText("Counter version 17", { exact: true }).first()).toBeVisible();
  await expect(budgets.getByText("ledger:controlled", { exact: true }).first()).toBeVisible();
  await expect(budgets.getByText(/Evidence: local deterministic/i).first()).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("observed-budget-constraints.png"), fullPage: true });
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(item => ["serious", "critical"].includes(item.impact ?? ""))).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
});

test("Registered resource selection opens exact consumer span and preserves its physical binding", async ({ page }) => {
  const state = await fixture(page, false, false, true, false, false, { connectedConsumerTelemetry: true });
  await page.goto("/dashboard?dashboard=assets");
  await page.getByRole("button", { name: "Shared gateway", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Resource inspector", exact: true });
  await expect(inspector.getByText("provider:approved", { exact: true })).toBeVisible();
  await inspector.getByRole("tab", { name: "Traces", exact: true }).click();
  await expect(inspector.getByText("tool.invoke", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Open full observability workspace", exact: true }).click();
  await expect(page.getByRole("button", { name: /Shared gateway gateway/ }).first()).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toContainText("provider:approved");
  for (const call of state.calls.filter(item => item.path.startsWith("/v1/operations/resources/"))) {
    expect(call.url.searchParams.get("application_ref")).toBe(allocatedApplication);
    expect(call.url.searchParams.get("environment")).toBe(environment);
  }
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(item => ["serious", "critical"].includes(item.impact ?? ""))).toEqual([]);
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
});

test("A delayed duplicate asset never grants an unqualified bookmark temporary authority", async ({ page }) => {
  const pending = pendingEvidence();
  const state = await fixture(page, false, true, true, false, false, {
    secondAssetRef: "asset:gateway", beforeSecondInsights: () => pending.ready,
  });
  try {
    await page.goto("/dashboard?dashboard=assets&asset=asset%3Agateway");
    await expect(page.getByRole("button", { name: "All groups (2)", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Shared gateway", exact: true })).toHaveCount(0);
    await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
    expect(state.calls.some(call => call.path.startsWith("/v1/operations/resources/"))).toBe(false);
    pending.release();
    await expect(page.getByRole("button", { name: "Second shared service", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Shared gateway", exact: true })).toHaveCount(0);
    await page.getByRole("textbox", { name: "Find an asset", exact: true }).fill("Shared gateway asset:gateway");
    await expect(page.getByRole("button", { name: "Shared gateway", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Second shared service", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Shared gateway", exact: true })).toHaveCount(0);
    expect(state.calls.some(call => call.path.startsWith("/v1/operations/resources/"))).toBe(false);
    expect(new URL(page.url()).searchParams.has("asset_workspace")).toBe(false);
    expect(state.errors).toEqual([]);
  } finally { pending.release(); }
});

test("A qualified asset bookmark stays usable while another selected workspace is loading", async ({ page }) => {
  const pending = pendingEvidence();
  const state = await fixture(page, false, true, true, false, false, {
    secondAssetRef: "asset:gateway", beforeSecondInsights: () => pending.ready,
  });
  try {
    const query = new URLSearchParams({ dashboard: "assets", asset: "asset:gateway",
      asset_workspace: JSON.stringify([allocatedApplication, environment]) });
    await page.goto(`/dashboard?${query}`);
    await expect(page.getByRole("button", { name: "All groups (2)", exact: true })).toBeVisible();
    const inspector = page.getByRole("complementary", { name: "Resource inspector", exact: true });
    await expect(inspector).toBeVisible();
    await expect.poll(() => state.calls.some(call => call.path.startsWith("/v1/operations/resources/"))).toBe(true);
    pending.release();
    await expect(page.getByRole("button", { name: "Second shared service", exact: true })).toBeVisible();
    await expect(inspector).toContainText("Shared gateway");
    for (const call of state.calls.filter(item => item.path.startsWith("/v1/operations/resources/"))) {
      expect(call.url.searchParams.get("application_ref")).toBe(allocatedApplication);
      expect(call.url.searchParams.get("environment")).toBe(environment);
    }
    expect(state.errors).toEqual([]);
  } finally { pending.release(); }
});

test("An unqualified unique asset resolves only after every selected workspace returns evidence", async ({ page }) => {
  const pending = pendingEvidence();
  const state = await fixture(page, false, true, true, false, false, { beforeSecondInsights: () => pending.ready });
  try {
    await page.goto("/dashboard?dashboard=assets&asset=asset%3Agateway");
    await expect(page.getByRole("button", { name: "All groups (2)", exact: true })).toBeVisible();
    await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
    expect(state.calls.some(call => call.path.startsWith("/v1/operations/resources/"))).toBe(false);
    pending.release();
    await expect(page.getByRole("button", { name: "Second shared service", exact: true })).toBeVisible();
    await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toContainText("Shared gateway");
    expect(state.errors).toEqual([]);
  } finally { pending.release(); }
});

test("A failed portfolio read requires exact asset selection rather than a guessed bookmark", async ({ page }) => {
  const pending = pendingEvidence();
  const state = await fixture(page, false, true, true, false, false, {
    secondInsightsFailure: true, beforeSecondInsights: () => pending.ready,
  });
  try {
    await page.goto("/dashboard?dashboard=assets&asset=asset%3Agateway");
    await expect(page.getByRole("button", { name: "All groups (2)", exact: true })).toBeVisible();
    await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
    pending.release();
    await expect(page.getByText(/Controlled second workspace evidence is unavailable/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Shared gateway", exact: true })).toHaveCount(0);
    expect(state.calls.some(call => call.path.startsWith("/v1/operations/resources/"))).toBe(false);
    await page.getByRole("button", { name: "Shared gateway", exact: true }).click();
    await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toBeVisible();
    expect(JSON.parse(new URL(page.url()).searchParams.get("asset_workspace")!)).toEqual([allocatedApplication, environment]);
    expect(state.errors).toEqual([]);
  } finally { pending.release(); }
});

test("Assets inspect exact states, filter registered relationships and export only filtered rows", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/dashboard?dashboard=assets");
  await expect(page.getByRole("button", { name: "Governed assistant", exact: true })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("enterprise-assets.png"), fullPage: true });
  await page.getByRole("button", { name: "Governed assistant", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Governed assistant", exact: true })).toBeVisible();
  await expect(page.getByText("No attributed risk assessment recorded", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Close asset details", exact: true }).click();
  await page.getByRole("tab", { name: "Relationships", exact: true }).click();
  await expect(page.getByRole("list", { name: "Authorized asset relationships" })).toContainText("Shared gateway");
  await page.getByRole("textbox", { name: "Find an asset", exact: true }).fill("Governed assistant");
  await expect(page.getByText("No registered relationships join the filtered assets.", { exact: true })).toBeVisible();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export filtered inventory", exact: true }).click();
  const download = await downloadPromise, stream = await download.createReadStream();
  const parts = []; for await (const part of stream!) parts.push(part);
  const exported = JSON.parse(Buffer.concat(parts).toString("utf8"));
  expect(exported.assets.map((item: any) => item.asset_ref)).toEqual(["asset:agent"]);
  expect(exported.edges).toEqual([]);
  for (const call of state.calls.filter(item => item.path === "/v1/operations/insights")) {
    expect(call.url.searchParams.get("application_ref")).toBe(application); expect(call.url.searchParams.get("environment")).toBe(environment);
  }
  const accessibility = await new AxeBuilder({ page }).include("main").analyze();
  expect(accessibility.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  expect(state.errors).toEqual([]);
});

test("Asset ownership filters separate platform infrastructure from use cases and validation records", async ({ page }) => {
  const state = await fixture(page, false, false, false, true);
  await page.goto("/dashboard?dashboard=assets");
  const pick = async (filter: string, option: string) => {
    await page.getByRole("button", { name: new RegExp(`^${filter} `) }).click();
    await page.getByRole("option", { name: option, exact: true }).click();
  };
  await expect(page.getByRole("button", { name: "Shared gateway", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Isolated validation registration", exact: true })).toBeVisible();
  await pick("Projects", "AIGP");
  await expect(page.getByRole("button", { name: "Governed assistant", exact: true })).toHaveCount(0);
  await pick("Purposes", "operational");
  await expect(page.getByRole("button", { name: "Isolated validation registration", exact: true })).toHaveCount(0);
  await pick("Record kinds", "provider inventory");
  await page.getByRole("button", { name: "Shared gateway", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Shared gateway", exact: true }).first()).toBeVisible();
  await page.getByRole("button", { name: "Recorded asset tags", exact: true }).click();
  await expect(page.getByText("aigp:capability", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Close asset details", exact: true }).click();
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  await expect(page.getByRole("button", { name: "Governed assistant", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Isolated validation registration", exact: true })).toBeVisible();
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
});

test("Asset grouping narrows inventory and export without inferring runtime health", async ({ page }) => {
  const state = await fixture(page, false, false, false, true);
  await page.goto("/dashboard?dashboard=assets");
  await expect(page.getByRole("button", { name: "All groups (3)", exact: true })).toBeVisible();
  await page.getByRole("button", { name: /^Group assets by/ }).click();
  await page.getByRole("option", { name: "Project", exact: true }).click();
  await page.getByRole("group", { name: "Asset groups", exact: true }).getByRole("button", { name: /^AIGP / }).click();
  await expect(page.getByRole("button", { name: "Governed assistant", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Shared gateway", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Isolated validation registration", exact: true })).toBeVisible();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export filtered inventory", exact: true }).click();
  const stream = await (await downloadPromise).createReadStream();
  const parts = []; for await (const part of stream!) parts.push(part);
  const exported = JSON.parse(Buffer.concat(parts).toString("utf8"));
  expect(exported.grouping).toBe("project");
  expect(exported.assets.map((item: any) => item.asset_ref)).toEqual(["asset:gateway", "asset:validation"]);
  expect(exported.edges).toEqual([]);
  await page.getByRole("button", { name: /^Group assets by/ }).click();
  await page.getByRole("option", { name: "Purpose", exact: true }).click();
  await page.getByRole("group", { name: "Asset groups", exact: true }).getByRole("button", { name: /^validation /i }).click();
  await expect(page.getByRole("button", { name: "Shared gateway", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Isolated validation registration", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "All groups (3)", exact: true }).click();
  await expect(page.getByRole("button", { name: "Governed assistant", exact: true })).toBeVisible();
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
});

test("Dashboard authority follows the portfolio while missing workspace evidence never triggers fallback reads", async ({ page }) => {
  const state = await fixture(page, true, true);
  await page.route("**/v1/session", route => route.fulfill({ json: {
    subject: "actor:controlled", actions: ["fleet:read"],
    scope_refs: [application, environment, "application:second", "environment:second"],
    action_scope_refs: { "fleet:read": ["application:second", "environment:second"] },
    console_roles: ["observer"], visible_sections: ["overview", "dashboard"],
  } }));
  await page.goto("/dashboard?dashboard=health");
  await expect(page.getByRole("heading", { name: "Dashboards", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Authorized scope/ })).toHaveCount(0);
  await expect.poll(() => state.calls.some(call => call.path === "/v1/operations/insights"
    && call.url.searchParams.get("application_ref") === "application:second")).toBe(true);
  await expect(page.getByText("Second application · Second environment", { exact: true }).first()).toBeVisible();
  expect(state.calls.filter(call => ["/v1/operations/insights", "/v1/operations/dashboard"].includes(call.path))
    .every(call => call.url.searchParams.get("application_ref") === "application:second"
      && call.url.searchParams.get("environment") === "environment:second")).toBe(true);
  expect(state.errors).toEqual([]);
});

test("Access layers and route diagrams preserve configured versus observed enforcement", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/dashboard?dashboard=access");
  await expect(page.getByRole("heading", { name: "console human", exact: true })).toBeVisible();
  await expect(page.getByText("No workload binding registered.", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Current grants", exact: true }).click();
  await expect(page.getByText("Allowed in this scope", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Governed routes", exact: true }).click();
  await expect(page.getByRole("list", { name: "Configured governed routes" })).toContainText("gateway:shared");
  await expect(page.getByRole("list", { name: "Configured governed routes" })).toContainText("configured");
  await page.getByRole("textbox", { name: "Find a governed route", exact: true }).fill("not-authorized");
  await expect(page.getByText("No governed routes match the selected scope and filter.", { exact: true })).toBeVisible();
  expect(state.calls.some(call => call.method !== "GET")).toBe(false); expect(state.errors).toEqual([]);
});

test("Portfolio attention opens observability in the exact owning workspace", async ({ page }) => {
  const state = await fixture(page, false, true);
  await page.goto("/dashboard?dashboard=health");
  const secondWorkspace = page.getByRole("region", { name: "Second application · Second environment", exact: true }).first();
  await expect(secondWorkspace.getByText("Second runtime telemetry needs attention.", { exact: true })).toBeVisible();
  await secondWorkspace.getByRole("link", { name: "Inspect telemetry", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Observability", exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.get("application")).toBe("application:second");
  expect(new URL(page.url()).searchParams.get("environment")).toBe("environment:second");
  expect(new URL(page.url()).searchParams.get("resource")).toBe("runtime:second");
  await expect(page.getByRole("button", { name: /^Authorized scope/ })).toContainText("Second application");
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
});

test("Observer bookmarks cannot open control access and financial classes never invent zero billing", async ({ page }) => {
  const state = await fixture(page, true);
  await page.goto("/dashboard?dashboard=access");
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Access & routes/ })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/operations/insights")).toBe(false);
  await page.goto("/dashboard?dashboard=finops");
  await expect(page.getByRole("heading", { name: "Reconciled billed cost", exact: true })).toBeVisible();
  await expect(page.getByText("No reconciled bill observed.", { exact: true })).toBeVisible();
  await expect(page.getByText("0.000435 USD", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Reserved: No amount observed", { exact: true })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("enterprise-finops.png"), fullPage: true });
  await page.goto("/dashboard?dashboard=health");
  await expect(page.getByText("Runtime telemetry has not been connected.", { exact: true })).toBeVisible();
  await expect(page.getByText("Not verified by infrastructure observation", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "runtime:approved", exact: true }).click();
  await page.getByRole("button", { name: "invocations · Sum · Count", exact: true }).click();
  await expect(page.getByText(/Missing points are not zero/)).toBeVisible();
  await page.getByRole("link", { name: "Inspect telemetry", exact: true }).click();
  expect(new URL(page.url()).searchParams.get("resource")).toBe("runtime:missing");
  expect(state.calls.some(call => call.method !== "GET")).toBe(false); expect(state.errors).toEqual([]);
});

test("Shared-service selection produces an exact guarded registration input without applying it", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/onboarding");
  await page.getByRole("button", { name: "Approved shared service registration", exact: true }).click();
  await page.getByRole("button", { name: /^Approved services Approved shared services/ }).click();
  await page.getByRole("option", { name: /^Approved shared gateway/ }).click();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Prepare registration bundle", exact: true }).click();
  await expect(page.getByRole("button", { name: "Review guarded registration plan", exact: true })).toBeVisible();
  const input = state.calls.find(call => call.path.endsWith("/registration-inputs"))!;
  expect(input.body).toEqual({ schema_version: "aigp.onboarding.v1", expected_revision: 0, payload: { service_refs: ["service:gateway"] } });
  expect(input.key).toBeTruthy();
  await page.getByRole("button", { name: "Review guarded registration plan", exact: true }).click();
  await expect(page.getByRole("tab", { name: "3 · Review and apply", exact: true })).toHaveAttribute("aria-selected", "true");
  await page.getByRole("button", { name: "Prepare read-only plan", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Exact plan", exact: true })).toBeVisible();
  const plan = state.calls.find(call => call.path.endsWith("/plans") && call.method === "POST")!;
  expect(plan.body.payload.purpose).toBe("bootstrap"); expect(plan.body.payload.allow_removals).toBe(false);
  expect(state.calls.some(call => /\/(apply|approval)$/.test(call.path))).toBe(false);
  expect(state.errors).toEqual([]);
});

test("Nine registered services remain readable and keyboard-scrollable at 320 pixels", async ({ page }) => {
  const state = await fixture(page);
  await page.setViewportSize({ width: 320, height: 950 });
  await page.route("**/registered-services", route => route.fulfill({ json: {
    items: Array.from({ length: 9 }, (_, index) => ({
      ref: `registered-service:controlled:${index}`, application_ref: application, environment,
      service: { service_ref: `service:controlled:${index}`, display_name: `Approved shared service ${index}`,
        owner: "gateway", configuration_digest: digest, policy_ref: "policy:controlled" },
      operation_ref: "operation:550e8400-e29b-41d4-a716-446655440000", content_digest: digest,
      status: "registered", coverage: "platform-catalogue-registration-only",
    })), next_cursor: null,
  } }));
  await page.goto("/onboarding");
  await page.getByRole("button", { name: "Approved shared service registration", exact: true }).click();
  const table = page.getByRole("table", { name: "Registered shared service entries", exact: true });
  await expectReadableTable(page, table, [170, 135, 200, 230], 9);
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight)).toBeLessThan(6000);
  await page.screenshot({ path: test.info().outputPath("registered-services-readable-mobile.png"), fullPage: true });
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
});

test("Dashboard subsets clear asset detail while preserving filters and exact workspace reads", async ({ page }) => {
  const state = await fixture(page, false, true);
  await page.goto("/dashboard?dashboard=assets&marker=preserved");
  await expect(page.getByRole("button", { name: "Second shared service", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Authorized scope/ })).toHaveCount(0);
  await page.getByRole("textbox", { name: "Find an asset", exact: true }).fill("Governed assistant");
  await page.getByRole("button", { name: "Governed assistant", exact: true }).click();
  expect(new URL(page.url()).searchParams.get("asset")).toBe("asset:agent");
  await page.getByRole("button", { name: /^Use cases in these dashboards/ }).click();
  await page.getByRole("option", { name: /^Controlled application/ }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { name: "Governed assistant", exact: true })).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Find an asset", exact: true })).toHaveValue("Governed assistant");
  expect(new URL(page.url()).searchParams.has("asset")).toBe(false);
  expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
  expect(new URL(page.url()).searchParams.get("portfolio")).toBe("selected");
  expect(new URL(page.url()).searchParams.getAll("workspace")).toEqual(["application:second"]);
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  await expect(page.getByRole("button", { name: "Second shared service", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Shared gateway", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "All use cases", exact: true }).click();
  await expect(page.getByRole("button", { name: "Shared gateway", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Second shared service", exact: true })).toBeVisible();
  await expect.poll(() => state.calls.some(call => call.path === "/v1/operations/insights"
    && call.url.searchParams.get("application_ref") === "application:second"
    && call.url.searchParams.get("environment") === "environment:second")).toBe(true);
  expect(state.errors).toEqual([]);
});

test("Allocated asset evidence and full observability keep exact composite authority and clear it on switch", async ({ page }) => {
  const state = await fixture(page, false, true, true);
  await page.goto("/dashboard?dashboard=assets");
  await page.getByRole("button", { name: "Shared gateway", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Open full observability workspace", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Observability", exact: true })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toContainText("Shared gateway");
  expect(new URL(page.url()).searchParams.get("application")).toBe(allocatedApplication);
  expect(new URL(page.url()).searchParams.get("environment")).toBe(environment);
  expect(new URL(page.url()).searchParams.get("resource")).toBe("resource:registered-gateway");
  await page.reload();
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toContainText("Shared gateway");
  const detailReads = state.calls.filter(call => call.path === "/v1/operations/resources/resource:registered-gateway");
  expect(detailReads.length).toBeGreaterThan(0);
  for (const read of detailReads) {
    expect(read.url.searchParams.get("application_ref")).toBe(allocatedApplication);
    expect(read.url.searchParams.get("environment")).toBe(environment);
  }
  await page.getByRole("button", { name: /^Authorized scope/ }).click();
  await page.getByRole("option", { name: /^Second application/ }).click();
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
  expect(new URL(page.url()).searchParams.has("resource")).toBe(false);
  expect(new URL(page.url()).searchParams.get("application")).toBe("application:second");
  expect(state.calls.some(call => call.path === "/v1/operations/resources/resource:registered-gateway"
    && call.url.searchParams.get("application_ref") === "application:second")).toBe(false);
  expect(state.errors).toEqual([]);
});

test("Allocated observers need exact composite grants without an unrelated environment grant", async ({ page }) => {
  const state = await fixture(page, true, false, true, false, true);
  await page.route("**/v1/session", route => route.fulfill({ json: { subject: "actor:controlled", actions: ["fleet:read", "registry:read"],
    scope_refs: [allocatedApplication], action_scope_refs: { "fleet:read": [allocatedApplication], "registry:read": [allocatedApplication] },
    console_roles: ["observer"], visible_sections: ["overview", "dashboard", "observability"] } }));
  await page.goto("/dashboard?dashboard=assets");
  await page.getByRole("button", { name: "Shared gateway", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toBeVisible();
  expect(JSON.parse(new URL(page.url()).searchParams.get("asset_workspace")!)).toEqual([allocatedApplication, environment]);
  await expect(page.getByRole("button", { name: /^Access & routes/ })).toHaveCount(0);
  await expect.poll(() => state.calls.some(call => call.path === "/v1/operations/insights"
    && call.url.searchParams.get("application_ref") === allocatedApplication
    && call.url.searchParams.get("environment") === environment)).toBe(true);
  expect(state.errors).toEqual([]);
});
