/** Controlled browser contracts only; these fixtures make no native-provider claims. */
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const resource = "entry:shared-gateway/shared@1", asset = "asset:gateway/shared@1";
const workspaces = [
  { safe: "application:organisation:controlled:alpha:environment:prod", canonical: "application:alpha",
    environment: "environment:prod", label: "Alpha service", environmentLabel: "Production" },
  { safe: "application:organisation:controlled:beta:environment:stage", canonical: "application:beta",
    environment: "environment:stage", label: "Beta service", environmentLabel: "Staging" },
  { safe: "application:organisation:controlled:gamma:environment:qa", canonical: "application:gamma",
    environment: "environment:qa", label: "Gamma service", environmentLabel: "Quality assurance" },
];
type Workspace = typeof workspaces[number];
const gatewayLabel = (workspace: Workspace) => `${workspace.label} gateway`;

async function fixture(page: Page, timing: { delayed?: string[]; unavailable?: string[] } = {}) {
  if (test.info().project.name === "narrow") await page.setViewportSize({ width: 320, height: 850 });
  const now = new Date().toISOString();
  const calls: { method: string; path: string; application: string | null; environment: string | null; body: unknown }[] = [];
  const errors: string[] = [], denied: string[] = [];
  const pending = new Set<string>(), completed = new Set<string>();
  const gates = new Map((timing.delayed ?? []).map(ref => {
    let release!: () => void;
    const promise = new Promise<void>(resolve => { release = resolve; });
    return [ref, { promise, release }] as const;
  }));
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error" && /two children with the same key|unique.*key/i.test(message.text())) errors.push(message.text());
  });
  await page.addInitScript(safe => sessionStorage.setItem("aigp.console.scope", safe), workspaces[0].safe);
  const instance = (workspace: Workspace) => ({
    resource_ref: resource, capability: "gateway", group_id: "shared", label: gatewayLabel(workspace),
    application_ref: workspace.safe, environment: workspace.environment, instance_kind: "registered-resource",
    status: "registered", status_source: "registry:controlled", provider: "aws", location_ref: "region:controlled",
    configuration: {}, configuration_digest: null, lineage_refs: [`lineage:${workspace.canonical}`],
    observed_at: null, expires_at: null, cost: null, delivery_setup_snapshot: null, deployment_ref: null,
    model_refs: [], runtime_refs: [], owner_ref: `team:${workspace.canonical}`, ownership: null,
    system_ref: null, use_case: workspace.label, version: "release:controlled",
  });
  await page.route("**/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = decodeURIComponent(url.pathname);
    const application = url.searchParams.get("application_ref"), environment = url.searchParams.get("environment");
    calls.push({ method: request.method(), path, application, environment,
      body: request.postData() ? request.postDataJSON() : null });
    const workspace = workspaces.find(item => item.safe === application && item.environment === environment);
    let result: unknown;
    if (request.method() !== "GET") {
      denied.push(path); await route.fulfill({ status: 403, json: { detail: "Read-only fixture grants no mutations." } }); return;
    }
    if (workspace && ["/v1/operations/insights", "/v1/operations/dashboard"].includes(path)) {
      const gate = gates.get(workspace.safe);
      if (gate) { pending.add(workspace.safe); await gate.promise; pending.delete(workspace.safe); }
      if (timing.unavailable?.includes(workspace.safe)) {
        completed.add(workspace.safe);
        await route.fulfill({ status: 503, json: { detail: "Controlled unavailable workspace evidence." } }); return;
      }
    }
    if (path === "/v1/session") result = {
      subject: "actor:portfolio-observer", actions: ["fleet:read", "registry:read", "observability:read", "evidence:query"],
      scope_refs: workspaces.map(item => item.safe), action_scope_refs: Object.fromEntries(
        ["fleet:read", "registry:read", "observability:read", "evidence:query"].map(action => [action, workspaces.map(item => item.safe)])),
      console_roles: ["observer"], visible_sections: ["overview", "dashboard", "fleet", "observability"],
    };
    else if (path === "/v1/scopes") result = workspaces.flatMap(item => [
      { scope_type: "application", safe_ref: item.safe, display_name: item.label, application_ref: item.canonical,
        environment_ref: item.environment, environment: item.environment, parent_ref: item.environment,
        security_domain_ref: "security-domain:controlled", organisation_ref: "organisation:controlled" },
      { scope_type: "environment", safe_ref: item.environment, display_name: item.environmentLabel,
        environment: item.environment, parent_ref: null, security_domain_ref: "security-domain:controlled" },
    ]);
    else if (["/v1/operations/insights", "/v1/operations/dashboard",
      `/v1/operations/resources/${resource}`].includes(path) && !workspace) {
      denied.push(`${path}?${url.searchParams}`);
      await route.fulfill({ status: 403, json: { detail: "Exact authorized workspace coordinates are required." } }); return;
    }
    else if (path === "/v1/operations/insights" && workspace) result = {
      schema_version: "aigp.enterprise-insights.v1", observed_at: now,
      application_ref: workspace.safe, environment: workspace.environment,
      assets: {
        items: [{
          asset_ref: asset, binding_ref: resource, asset_type: "gateway", label: gatewayLabel(workspace),
          application_ref: workspace.safe, environment: workspace.environment,
          authority_scope_ref: workspace.safe, canonical_application_ref: workspace.canonical,
          group_id: "shared", registration_status: "registered", admission_status: "active",
          deployment_status: "unavailable", observed_health: "unknown", infrastructure_status: "unavailable",
          instance: instance(workspace), provider_binding_ref: null, source: "registry:controlled",
          owner_ref: `team:${workspace.canonical}`, ownership: null, use_case_ref: workspace.canonical,
          version: "release:controlled", lineage_refs: [`lineage:${workspace.canonical}`],
          risk: null, risk_source: null, risk_observed_at: null,
        }],
        edges: [], type_counts: { gateway: 1 }, source: "registry:controlled",
        counts_scope: "returned-authorized-inventory", truncated: false,
        adapter_status: "available", adapter_reason: "Controlled registered-service inventory.",
      },
      access: { status: "not-authorized", reason: "Control inventory is outside the observer grants.",
        identity_layers: [], grants: [], routes: [], identity: null,
        evaluation_scope: "console-current-principal-and-configured-routes" },
      attention: { items: [], counts_by_severity: {}, source: "observations:controlled",
        counts_scope: "returned-authorized-inventory" },
      finops: { items: [], budgets: [], categories: [], source: "ledger:controlled",
        reason: "No ledger observation exists in this controlled fixture.", truncated: false,
        aggregation: "separate-accounting-categories" },
      runtime_infrastructure: [],
    };
    else if (path === "/v1/operations/dashboard" && workspace) result = {
      observed_at: now, groups: [{ group_id: "shared", label: "Shared services",
        capabilities: ["gateway"], instances: [instance(workspace)] }],
      fleet: [], health: [], cost_status: "unavailable", model_status: "unavailable", pending_reviews: 0,
    };
    else if (path === `/v1/operations/resources/${resource}` && workspace) result = {
      instance: instance(workspace), events: [], control_events: [], evidence: [], logs: [], spans: [],
      log_status: "unavailable", trace_status: "unavailable", telemetry_source: `telemetry:${workspace.canonical}`,
      telemetry_observed_at: null, telemetry_reason: "Native logs and traces have not been connected.",
    };
    // T9.10 (65ac6fbb): the FinOps budgets table reads its owner row; owners:read is granted to every persona.
    else if (["/v1/execute/fleet", "/v1/jobs", "/v1/releases", "/v1/releases/agents", "/v1/value-owners"].includes(path)) result = [];
    else {
      denied.push(path); await route.fulfill({ status: 403, json: { detail: "This read is outside the fixture contract." } }); return;
    }
    await route.fulfill({ json: result });
    if (workspace && ["/v1/operations/insights", "/v1/operations/dashboard"].includes(path)) completed.add(workspace.safe);
  });
  return { calls, errors, denied, pending, completed,
    release: (ref: string) => gates.get(ref)?.release(),
    releaseAll: () => { for (const gate of gates.values()) gate.release(); } };
}

function observationReads(state: Awaited<ReturnType<typeof fixture>>) {
  return state.calls.filter(call => ["/v1/operations/insights", "/v1/operations/dashboard"].includes(call.path));
}
function detailReads(state: Awaited<ReturnType<typeof fixture>>) {
  return state.calls.filter(call => call.path === `/v1/operations/resources/${resource}`);
}
async function assertReadOnly(state: Awaited<ReturnType<typeof fixture>>) {
  expect(state.calls.every(call => call.method === "GET" && call.body === null)).toBe(true);
  expect(state.denied).toEqual([]);
  expect(state.errors).toEqual([]);
  for (const call of observationReads(state).concat(detailReads(state)))
    expect(workspaces.some(item => item.safe === call.application && item.environment === call.environment)).toBe(true);
}

test("Default dashboards stay unopened; all assets and compound duplicate identifiers retain exact inspector ownership", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/dashboard?marker=preserved");
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  expect(observationReads(state)).toEqual([]);
  await page.getByRole("button", { name: /^Assets / }).click();
  for (const workspace of workspaces) await expect(page.getByRole("button", { name: gatewayLabel(workspace), exact: true })).toBeVisible();
  await expect(page.getByText("All authorized use cases", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: gatewayLabel(workspaces[2]), exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Resource inspector", exact: true });
  await expect(inspector).toContainText(gatewayLabel(workspaces[2]));
  expect(new URL(page.url()).searchParams.get("asset")).toBe(asset);
  expect(new URL(page.url()).searchParams.get("asset_workspace")).toBe(
    JSON.stringify([workspaces[2].safe, workspaces[2].environment]));
  await expect.poll(() => detailReads(state).length).toBeGreaterThan(0);
  for (const call of detailReads(state)) {
    expect(call.application).toBe(workspaces[2].safe); expect(call.environment).toBe(workspaces[2].environment);
  }
  expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe(workspaces[0].safe);
  await inspector.getByRole("link", { name: "Open full observability workspace", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Observability", exact: true })).toBeVisible();
  await expect(inspector).toContainText(gatewayLabel(workspaces[2]));
  const params = new URL(page.url()).searchParams;
  expect(params.get("application")).toBe(workspaces[2].safe);
  expect(params.get("environment")).toBe(workspaces[2].environment);
  expect(params.get("resource")).toBe(resource);
  expect(params.get("marker")).toBe("preserved");
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe(workspaces[2].safe);
  await page.reload();
  await expect(inspector).toContainText(gatewayLabel(workspaces[2]));
  for (const call of detailReads(state)) expect(call.application).toBe(workspaces[2].safe);
  await page.screenshot({ path: test.info().outputPath("exact-portfolio-observability.png"), fullPage: true });
  await assertReadOnly(state);
});

test("Authorized subset, explicit empty selection and all selection persist across dashboard tabs without foreign reads", async ({ page }) => {
  const state = await fixture(page);
  const url = new URLSearchParams({ dashboard: "assets", portfolio: "selected", marker: "preserved" });
  url.append("workspace", workspaces[1].safe); url.append("workspace", "scope:unauthorized");
  await page.goto(`/dashboard?${url}`);
  await expect(page.getByRole("button", { name: gatewayLabel(workspaces[1]), exact: true })).toBeVisible();
  for (const index of [0, 2]) await expect(page.getByRole("button", { name: gatewayLabel(workspaces[index]), exact: true })).toHaveCount(0);
  for (const name of ["Health & attention", "FinOps", "Models", "Assets"]) {
    await page.getByRole("tab", { name, exact: true }).click();
    expect(new URL(page.url()).searchParams.get("portfolio")).toBe("selected");
    expect(new URL(page.url()).searchParams.getAll("workspace")).toEqual([workspaces[1].safe, "scope:unauthorized"]);
    expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
  }
  expect(observationReads(state).every(call => call.application === workspaces[1].safe)).toBe(true);
  await page.getByRole("button", { name: /^Use cases in these dashboards/ }).click();
  await page.getByRole("option", { name: /^Beta service/ }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByText("Select one or more authorized use cases to load their dashboard evidence.", { exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.get("portfolio")).toBe("selected");
  expect(new URL(page.url()).searchParams.getAll("workspace")).toEqual([]);
  const readsBeforeEmptyReload = observationReads(state).length;
  await page.reload();
  await expect(page.getByText("Select one or more authorized use cases to load their dashboard evidence.", { exact: true })).toBeVisible();
  expect(observationReads(state)).toHaveLength(readsBeforeEmptyReload);
  await page.getByRole("tab", { name: "FinOps", exact: true }).click();
  expect(new URL(page.url()).searchParams.get("portfolio")).toBe("selected");
  expect(new URL(page.url()).searchParams.getAll("workspace")).toEqual([]);
  await page.getByRole("button", { name: "All use cases", exact: true }).click();
  await expect.poll(() => new Set(observationReads(state).map(call => call.application)).size).toBe(3);
  await expect(page.getByText("All authorized use cases", { exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.has("portfolio")).toBe(false);
  expect(new URL(page.url()).searchParams.has("workspace")).toBe(false);
  expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe(workspaces[0].safe);
  await assertReadOnly(state);
});

test("Ambiguous resource bookmarks never fetch a guessed owner; exact workspace bookmarks remain read-only and accessible", async ({ page }) => {
  const state = await fixture(page);
  const url = new URLSearchParams({ dashboard: "fleet", resource });
  await page.goto(`/dashboard?${url}`);
  await expect(page.getByText("This resource is not available in the selected use cases, or its reference is ambiguous. Select an instance from its authorized workspace.", { exact: true })).toBeVisible();
  expect(detailReads(state)).toEqual([]);
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
  url.set("resource_workspace", "scope:unauthorized");
  await page.goto(`/dashboard?${url}`);
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
  expect(detailReads(state)).toEqual([]);
  url.set("resource_workspace", workspaces[1].safe);
  await page.goto(`/dashboard?${url}`);
  const inspector = page.getByRole("complementary", { name: "Resource inspector", exact: true });
  await expect(inspector).toContainText(gatewayLabel(workspaces[1]));
  await expect.poll(() => detailReads(state).length).toBeGreaterThan(0);
  for (const call of detailReads(state)) {
    expect(call.application).toBe(workspaces[1].safe); expect(call.environment).toBe(workspaces[1].environment);
  }
  await expect(page.getByRole("tab", { name: "Access & routes", exact: true })).toHaveCount(0);
  await inspector.getByRole("button", { name: "Close resource inspector", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(inspector).toHaveCount(0);
  expect(new URL(page.url()).searchParams.has("resource")).toBe(false);
  const scan = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(scan.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: test.info().outputPath("portfolio-compound-identifiers.png"), fullPage: true });
  await assertReadOnly(state);
});

test("Unqualified duplicate resource identifiers cannot choose the fastest workspace while other reads are pending", async ({ page }) => {
  // One request is active; another workspace can remain queued. The first
  // ready record must never supply authority for an unqualified duplicate.
  const state = await fixture(page, { delayed: workspaces.slice(1).map(workspace => workspace.safe) });
  try {
    await page.goto(`/dashboard?${new URLSearchParams({ dashboard: "fleet", resource })}`);
    await expect.poll(() => state.pending.size).toBe(1);
    await expect.poll(() => state.completed.has(workspaces[0].safe)).toBe(true);
    await expect(page.getByRole("button", { name: /^Shared foundations/ })).toContainText("1 registered or configured instances");
    await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
    expect(detailReads(state)).toEqual([]);
    expect(new URL(page.url()).searchParams.get("resource")).toBe(resource);
    state.release(workspaces[1].safe);
    await expect.poll(() => state.completed.has(workspaces[1].safe)).toBe(true);
    await expect.poll(() => state.pending.has(workspaces[2].safe)).toBe(true);
    await expect(page.getByRole("button", { name: /^Shared foundations/ })).toContainText("2 registered or configured instances");
    await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
    expect(detailReads(state)).toEqual([]);
    state.release(workspaces[2].safe);
    await expect(page.getByText("This resource is not available in the selected use cases, or its reference is ambiguous. Select an instance from its authorized workspace.", { exact: true })).toBeVisible();
    await expect.poll(() => state.completed.size).toBe(3);
    expect(detailReads(state)).toEqual([]);
    await assertReadOnly(state);
  } finally { state.releaseAll(); }
});

test("An exact resource workspace can open its ready record while unrelated workspace reads remain pending", async ({ page }) => {
  const state = await fixture(page, { delayed: workspaces.slice(0, 2).map(workspace => workspace.safe) });
  try {
    await page.goto(`/dashboard?${new URLSearchParams({
      dashboard: "fleet", resource, resource_workspace: workspaces[2].safe,
    })}`);
    await expect.poll(() => state.pending.size).toBe(1);
    const inspector = page.getByRole("complementary", { name: "Resource inspector", exact: true });
    await expect(inspector).toContainText(gatewayLabel(workspaces[2]));
    await expect.poll(() => detailReads(state).length).toBeGreaterThan(0);
    expect(state.pending.size).toBe(1);
    expect(state.completed.has(workspaces[0].safe)).toBe(false);
    expect(state.completed.has(workspaces[1].safe)).toBe(false);
    expect(detailReads(state).every(read => read.application === workspaces[2].safe
      && read.environment === workspaces[2].environment)).toBe(true);
    state.releaseAll();
    await expect.poll(() => state.completed.size).toBe(3);
    await expect(inspector).toContainText(gatewayLabel(workspaces[2]));
    await assertReadOnly(state);
  } finally { state.releaseAll(); }
});

test("Unavailable workspace evidence prevents an unqualified guess but preserves explicit authorized resource ownership", async ({ page }) => {
  const state = await fixture(page, { unavailable: workspaces.slice(0, 2).map(workspace => workspace.safe) });
  const url = new URLSearchParams({ dashboard: "fleet", resource });
  await page.goto(`/dashboard?${url}`);
  await expect.poll(() => state.completed.size).toBe(3);
  for (const workspace of workspaces.slice(0, 2)) await expect(page.getByText(
    new RegExp(`${workspace.label} .*operations: Controlled unavailable workspace evidence\\.`))).toBeVisible();
  await expect(page.getByRole("button", { name: /^Shared foundations/ })).toContainText("1 registered or configured instances");
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toHaveCount(0);
  expect(detailReads(state)).toEqual([]);
  url.set("resource_workspace", workspaces[2].safe);
  await page.goto(`/dashboard?${url}`);
  await expect(page.getByRole("complementary", { name: "Resource inspector", exact: true })).toContainText(gatewayLabel(workspaces[2]));
  await expect.poll(() => detailReads(state).length).toBeGreaterThan(0);
  expect(detailReads(state).every(read => read.application === workspaces[2].safe
    && read.environment === workspaces[2].environment)).toBe(true);
  await assertReadOnly(state);
});
